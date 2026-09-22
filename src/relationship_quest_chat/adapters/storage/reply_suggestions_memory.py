"""In-memory `ReplySuggestionRepository` — the PostgreSQL adapter's behavioral double.

The chapter repository owns run state; this adapter only owns suggestion-set rows and
derives eligibility, staleness and execution admission from reads through the chapter
repository's own lock. Every mutation first re-reads the current run state, so a
concurrent dialogue commit (next user turn) is seen before any suggestion row is written
or reported READY. Source reads use `load_run` (memory tests only); there is no fake
chapter-repository path.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.reply_suggestion_repository import (
    FAILURE_EXECUTION_LOST,
    REPLY_SUGGESTION_MAX_ATTEMPTS,
    ReplySuggestionClaim,
    ReplySuggestionContext,
    ReplySuggestionNotFound,
    ReplySuggestionPins,
    ReplySuggestionRecord,
    ReplySuggestionRepository,
    ReplySuggestionStale,
    ReplySuggestionStatus,
    reply_suggestion_response_digest,
    validate_lease_seconds,
    validate_reply_suggestion_replies,
)

_REPLY_SUGGESTER_ROLE = "reply_suggester"
# Result cutoff: a finish arriving after this window from its claim's start is a
# timed-out late result and terminates the set. Mirrors the started_at /
# result_deadline columns proposed for the PostgreSQL adapter.
_RESULT_CUTOFF_SECONDS = 3.0
_FAILURE_TIMEOUT = "TIMEOUT"


class InMemoryReplySuggestionRepository(ReplySuggestionRepository):
    """Dev/test double mirroring the PostgreSQL claim/fence/replay semantics."""

    def __init__(self, chapter_run_repository, *, clock=None) -> None:
        self._runs = chapter_run_repository
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        # (run_id, based_on_turn_no) -> row dict; the DB UNIQUE key.
        self._rows: dict[tuple[str, int], dict] = {}

    @contextmanager
    def _locked(self):
        """Hold the chapter repository lock, then our own, in that fixed order.

        Run mutations in the chapter repository happen under runs._lock; taking
        it first here makes every suggestion read or write atomic with a
        concurrent dialogue commit, instead of only serializing against other
        suggestion calls. Both locks are re-entrant, so internal
        self._runs.load_run calls made while held simply re-acquire the chapter
        lock in the same thread.
        """

        with self._runs._lock:
            with self._lock:
                yield

    # -- reads ---------------------------------------------------------------

    def owner_id(self, run_id: str) -> str:
        """Lightweight owner read for the counted prefetch path (no rehydration)."""

        with self._locked():
            return self._execution(run_id)["user_id"]

    def context(
        self,
        *,
        run_id: str,
        user_id: str,
        based_on_turn_no: int,
    ) -> ReplySuggestionContext:
        with self._locked():
            execution = self._execution(run_id, user_id)
            reply = self._confirmed_character_reply(execution, based_on_turn_no)
            return ReplySuggestionContext(
                run_id=run_id,
                user_id=user_id,
                based_on_turn_no=based_on_turn_no,
                current_turn_no=execution["current_turn_no"],
                status=execution["status"],
                response_digest=(
                    None if reply is None else reply_suggestion_response_digest(reply)
                ),
                content_ref=execution["content_ref"],
                admission_closed=execution["admission_closed"],
                generation_pending=self._generation_pending(run_id, based_on_turn_no),
                supported=self._supported(execution),
            )

    def source(self, *, run_id: str, user_id: str, based_on_turn_no: int):
        from relationship_quest_chat.ports.reply_suggestion_repository import (
            ReplySuggestionSource,
        )

        with self._locked():
            persisted = self._runs.load_run(run_id, user_id=user_id)
            snapshot = persisted.snapshot
            if based_on_turn_no == 0:
                character_reply = snapshot.opening_dialogue
                user_message = None
            else:
                turn = next(
                    (item for item in snapshot.dialogue_turns if item.turn_no == based_on_turn_no),
                    None,
                )
                character_reply = turn.character_dialogue if turn is not None else None
                user_message = turn.user_message if turn is not None else None
            if not character_reply:
                raise ReplySuggestionStale("the addressed character response is not confirmed")
            recent = tuple(
                (item.user_message, item.character_dialogue)
                for item in snapshot.dialogue_turns
                if item.turn_no < based_on_turn_no
            )[-2:]
            carryover = self._carryover_pairs(persisted)
            gated = snapshot.contract.gate_table is not None
            reason_codes_by_turn: tuple[frozenset[str], ...] = ()
            if gated:
                reason_codes_by_turn = tuple(
                    record.reason_codes
                    for record in snapshot.evidence_ledger.records
                    if record.turn_no <= snapshot.assessed_through_turn
                )[:CHAPTER_TURN_LIMIT]
            return ReplySuggestionSource(
                content=persisted.content,
                locale=persisted.locale,
                character_reply=character_reply,
                user_message=user_message,
                recent_pairs=recent,
                carryover_pairs=carryover,
                reason_codes_by_turn=reason_codes_by_turn,
                assessed_through_turn=snapshot.assessed_through_turn,
                background=persisted.background,
            )

    def read(
        self,
        *,
        run_id: str,
        user_id: str,
        based_on_turn_no: int,
    ) -> ReplySuggestionRecord | None:
        with self._locked():
            context = self.context(
                run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no
            )
            row = self._rows.get((run_id, based_on_turn_no))
            if row is None:
                return None
            return self._record(row, context)

    # -- claim / finish / fail ----------------------------------------------

    def claim(
        self,
        *,
        context: ReplySuggestionContext,
        pins: ReplySuggestionPins,
        input_digest: str,
        lease_seconds: float,
    ):
        run_id = context.run_id
        basis = context.based_on_turn_no
        with self._locked():
            current = self.context(run_id=run_id, user_id=context.user_id, based_on_turn_no=basis)
            if not current.eligible:
                raise ReplySuggestionStale(
                    "the addressed turn is no longer current",
                    failure_code=current.stale_failure_code,
                )
            if current.response_digest != context.response_digest:
                raise ReplySuggestionStale("the confirmed reply changed before claim")
            if (
                pins.generation_profile_version_id
                != current.content_ref.generation_profile_version_id
            ):
                raise ValueError("profile pin differs from run")
            row = self._rows.get((run_id, basis))
            if row is None:
                return self._start_attempt(current, pins, input_digest, lease_seconds)
            if row["status"] is ReplySuggestionStatus.READY:
                return self._record(row, current)
            if row["status"] is ReplySuggestionStatus.UNAVAILABLE:
                return self._record(row, current)
            # GENERATING: live lease is observed, expired lease may re-claim once.
            now = self._now()
            if row["lease_expires_at"] > now:
                return self._record(row, current)
            if (
                row["attempt"] >= REPLY_SUGGESTION_MAX_ATTEMPTS
                or row["input_digest"] != input_digest
                or row["pins"] != pins
            ):
                row["status"] = ReplySuggestionStatus.UNAVAILABLE
                row["failure_code"] = FAILURE_EXECUTION_LOST
                row["completed_at"] = now
                return self._record(row, current)
            row["attempt"] += 1
            row["claim_token"] = uuid4().hex
            row["attempt_started_at"] = now
            row["lease_expires_at"] = now + timedelta(seconds=validate_lease_seconds(lease_seconds))
            return self._claim(current, row)

    def finish(self, *, claim: ReplySuggestionClaim, replies: tuple[str, str, str]) -> bool:
        validate_reply_suggestion_replies(replies)
        key = (claim.run_id, claim.based_on_turn_no)
        with self._locked():
            row = self._rows.get(key)
            if row is None or not self._fenced(row, claim):
                return False
            now = self._now()
            if now - row["attempt_started_at"] >= timedelta(seconds=_RESULT_CUTOFF_SECONDS):
                row["status"] = ReplySuggestionStatus.UNAVAILABLE
                row["failure_code"] = _FAILURE_TIMEOUT
                row["completed_at"] = now
                return False
            context = self.context(
                run_id=claim.run_id,
                user_id=row["user_id"],
                based_on_turn_no=claim.based_on_turn_no,
            )
            if not context.eligible or context.response_digest != row["response_digest"]:
                row["status"] = ReplySuggestionStatus.STALE
                row["completed_at"] = self._now()
                return False
            row["status"] = ReplySuggestionStatus.READY
            row["suggestions"] = tuple(replies)
            row["failure_code"] = None
            row["completed_at"] = self._now()
            return True

    def fail(self, *, claim: ReplySuggestionClaim, failure_code: str) -> bool:
        key = (claim.run_id, claim.based_on_turn_no)
        with self._locked():
            row = self._rows.get(key)
            if row is None or not self._fenced(row, claim):
                return False
            context = self.context(
                run_id=claim.run_id,
                user_id=row["user_id"],
                based_on_turn_no=claim.based_on_turn_no,
            )
            if not context.eligible or context.response_digest != row["response_digest"]:
                row["status"] = ReplySuggestionStatus.STALE
            else:
                row["status"] = ReplySuggestionStatus.UNAVAILABLE
                row["failure_code"] = failure_code
            row["completed_at"] = self._now()
            return True

    # -- internals -----------------------------------------------------------

    def _now(self) -> datetime:
        moment = self._clock()
        if not isinstance(moment, datetime) or moment.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        if moment.utcoffset() != UTC.utcoffset(None):
            raise ValueError("clock must return a UTC datetime")
        return moment

    def _fenced(self, row: dict, claim: ReplySuggestionClaim) -> bool:
        return (
            row["claim_token"] == claim.claim_token
            and row["attempt"] == claim.attempt
            and row["status"] is ReplySuggestionStatus.GENERATING
            and row["lease_expires_at"] > self._now()
            and row["response_digest"] == claim.response_digest
            and row["input_digest"] == claim.input_digest
        )

    def _start_attempt(self, context, pins, input_digest, lease_seconds):
        now = self._now()
        row = {
            "set_id": str(uuid4()),
            "user_id": context.user_id,
            "response_digest": context.response_digest,
            "input_digest": input_digest,
            "pins": pins,
            "status": ReplySuggestionStatus.GENERATING,
            "attempt": 1,
            "claim_token": uuid4().hex,
            "attempt_started_at": now,
            "lease_expires_at": now + timedelta(seconds=validate_lease_seconds(lease_seconds)),
            "suggestions": (),
            "failure_code": None,
            "created_at": now,
            "completed_at": None,
        }
        claim = self._claim(context, row)
        self._rows[(context.run_id, context.based_on_turn_no)] = row
        return claim

    def _claim(self, context, row) -> ReplySuggestionClaim:
        return ReplySuggestionClaim(
            run_id=context.run_id,
            set_id=row["set_id"],
            based_on_turn_no=context.based_on_turn_no,
            attempt=row["attempt"],
            claim_token=row["claim_token"],
            response_digest=row["response_digest"],
            input_digest=row["input_digest"],
            lease_expires_at=row["lease_expires_at"],
        )

    def _record(self, row, context) -> ReplySuggestionRecord:
        """Project a stored row through the current context (stale wins over stored)."""

        status = row["status"]
        suggestions: tuple[str, ...] = ()
        if status is ReplySuggestionStatus.READY:
            if context.eligible and context.response_digest == row["response_digest"]:
                suggestions = row["suggestions"]
            else:
                status = ReplySuggestionStatus.STALE
        elif status is ReplySuggestionStatus.GENERATING and row["lease_expires_at"] <= self._now():
            status = ReplySuggestionStatus.UNAVAILABLE
        if status is ReplySuggestionStatus.STALE:
            suggestions = ()
        if status is ReplySuggestionStatus.UNAVAILABLE and row["failure_code"] is None:
            failure_code = FAILURE_EXECUTION_LOST
        else:
            failure_code = row["failure_code"]
        return ReplySuggestionRecord(
            set_id=row["set_id"],
            run_id=context.run_id,
            based_on_turn_no=context.based_on_turn_no,
            status=status,
            attempt=row["attempt"],
            response_digest=row["response_digest"],
            input_digest=row["input_digest"],
            pins=row["pins"],
            suggestions=suggestions,
            failure_code=failure_code,
            created_at=row["created_at"],
            completed_at=row["completed_at"],
        )

    def _execution(self, run_id: str, user_id: str | None = None) -> dict:
        """One consistent execution read through the chapter repository's lock."""

        stored = self._runs._runs.get(run_id)
        if stored is None or (user_id is not None and stored.user_id != user_id):
            raise ReplySuggestionNotFound(f"unknown run: {run_id}")
        persisted = self._runs.load_run(run_id)
        run_fields = stored.run_fields
        used = int(run_fields["current_turn_no"])
        turn_limit = persisted.content.chapter.contract.turn_limit
        admission_closed = (
            persisted.snapshot.status is not ChapterStatus.ACTIVE
            or getattr(stored, "operation_id", None) is not None
            or (turn_limit is not None and used >= turn_limit)
        )
        return {
            "user_id": stored.user_id,
            "status": persisted.snapshot.status,
            "current_turn_no": used,
            "admission_closed": admission_closed,
            "content_ref": persisted.content.ref,
            "persisted": persisted,
        }

    def _generation_pending(self, run_id: str, basis: int) -> bool:
        """Any accepted user generation at a turn strictly after the basis."""

        return any(job.turn_no > basis for job in self._runs.generation_jobs_for(run_id))

    @staticmethod
    def _supported(execution: dict) -> bool:
        persisted = execution["persisted"]
        content = persisted.content
        frame = content.generation.prompt_frame
        bundle = getattr(frame, "reply_suggestions", None)
        if bundle is None:
            return False
        return (
            persisted.locale == "ko"
            and content.chapter.prompt_bundle.reply_suggestions is not None
            and _REPLY_SUGGESTER_ROLE in content.generation.model_configs
        )

    def _confirmed_character_reply(self, execution: dict, basis: int) -> str | None:
        persisted = execution["persisted"]
        snapshot = persisted.snapshot
        if basis == 0:
            return snapshot.opening_dialogue
        for item in snapshot.dialogue_turns:
            if item.turn_no == basis:
                return item.character_dialogue
        return None

    def _carryover_pairs(self, persisted):
        carryover_run_id = persisted.carryover_from_run_id
        if not carryover_run_id:
            return ()
        try:
            donor = self._runs.load_run(carryover_run_id)
        except Exception:
            return ()
        if donor.user_id != persisted.user_id:
            return ()
        return tuple(
            (turn.user_message, turn.character_dialogue) for turn in donor.snapshot.dialogue_turns
        )[-2:]
