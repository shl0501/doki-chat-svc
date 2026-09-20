"""Bounded, read-only PostgreSQL reads behind the reply-suggestion port.

This module owns only the two cheap reads that never rehydrate a run: `context`/
`context_on` (owner check + current status + basis digest + pinned content ref) and
`source` (pinned content plus at most three current/recent pairs and two carryover
pairs). It never builds a prompt, never creates a client and never touches
`RunHandle`/full lineage. Claim/finish/fail live in `ReplySuggestionWrites`, which
this class mixes in; those reuse `context_on` inside their own transactions.
"""

from __future__ import annotations

import sqlalchemy as sa

from relationship_quest_chat.adapters.content.aggregate_repository import (
    PostgresContentRepository,
)
from relationship_quest_chat.adapters.storage.postgres.run_execution import load_execution
from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun
from relationship_quest_chat.ports.reply_suggestion_repository import (
    ReplySuggestionContext,
    ReplySuggestionNotFound,
    ReplySuggestionSource,
    ReplySuggestionStale,
    reply_suggestion_response_digest,
)

from .reply_suggestion_writes import ReplySuggestionWrites
from .schema import chapter_runs, dialogue_turns, generation_jobs, relationship_events

#: 추천 role은 pinned profile의 model_configs에 이 이름으로만 존재한다.
_REPLY_SUGGESTER_ROLE = "reply_suggester"
#: 추천은 한국어 콘텐츠에서만 켠다(설계 §1).
_SUPPORTED_LOCALE = "ko"
#: 직전 확정 쌍 수 상한(설계 §4).
_RECENT_PAIR_LIMIT = 2
#: carryover 쌍 수 상한(설계 §4).
_CARRYOVER_PAIR_LIMIT = 2
#: evidence reason context의 턴 수 상한 — 챕터 턴 예산 안에서 자른다.
_REASON_TURN_LIMIT = CHAPTER_TURN_LIMIT


def _read_timeouts(conn: sa.Connection) -> None:
    """Our own reads tolerate a slightly looser lock window than the fence writes.

    `context_on` itself sets nothing, so the mixin keeps its 100 ms/500 ms budget while
    holding a run lock; only the standalone reads opened here widen the ceiling.
    """

    conn.execute(sa.text("SET LOCAL lock_timeout='500ms'"))
    conn.execute(sa.text("SET LOCAL statement_timeout='2s'"))


class PostgresReplySuggestionRepository(ReplySuggestionWrites):
    """Bounded reader mixed with the claim/finish/fail transaction helper."""

    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine
        self._content = PostgresContentRepository(engine)

    # -- reads ---------------------------------------------------------------

    def owner_id(self, run_id: str) -> str:
        """Lightweight owner read for the counted prefetch path (no rehydration)."""

        with self._engine.begin() as conn:
            _read_timeouts(conn)
            owner = conn.scalar(
                sa.select(chapter_runs.c.user_id).where(chapter_runs.c.id == run_id)
            )
            if owner is None:
                raise ReplySuggestionNotFound(f"unknown run: {run_id}")
            return owner

    def context(
        self, *, run_id: str, user_id: str, based_on_turn_no: int
    ) -> ReplySuggestionContext:
        with self._engine.begin() as conn:
            _read_timeouts(conn)
            return self.context_on(
                conn, run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no
            )

    def context_on(
        self, conn: sa.Connection, *, run_id: str, user_id: str, based_on_turn_no: int
    ) -> ReplySuggestionContext:
        """Same read as `context`, but on the caller's connection and transaction.

        The mixin calls this while it already holds a run row lock, so this method must
        not open a nested transaction and must not widen the caller's lock budget.
        """

        execution = self._execution_on(conn, run_id, user_id)
        content = self._content.load_pinned_ref(conn, execution.content_ref)
        character_reply, _ = self._current_pair(conn, execution, based_on_turn_no)
        return ReplySuggestionContext(
            run_id=run_id,
            user_id=user_id,
            based_on_turn_no=based_on_turn_no,
            current_turn_no=execution.used_turns,
            status=execution.status,
            response_digest=(
                None if not character_reply else reply_suggestion_response_digest(character_reply)
            ),
            content_ref=execution.content_ref,
            admission_closed=execution.admission_closed,
            generation_pending=self._generation_pending(conn, run_id, based_on_turn_no),
            supported=self._supported(content, self._locale(conn, run_id)),
        )

    def source(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> ReplySuggestionSource:
        """Read the pinned bundle and a bounded dialogue window; never used for replay."""

        with self._engine.begin() as conn:
            _read_timeouts(conn)
            execution = self._execution_on(conn, run_id, user_id)
            content = self._content.load_pinned_ref(conn, execution.content_ref)
            character_reply, user_message = self._current_pair(conn, execution, based_on_turn_no)
            if not character_reply:
                raise ReplySuggestionStale("the addressed character response is not confirmed")
            reason_codes, assessed = self._reason_context(conn, content, run_id, execution)
            return ReplySuggestionSource(
                content=content,
                locale=self._locale(conn, run_id),
                character_reply=character_reply,
                user_message=user_message,
                recent_pairs=self._recent_pairs(conn, run_id, based_on_turn_no),
                carryover_pairs=self._carryover_pairs(conn, execution),
                reason_codes_by_turn=reason_codes,
                assessed_through_turn=assessed,
                background=execution.background,
            )

    # -- internals -----------------------------------------------------------

    @staticmethod
    def _execution_on(conn: sa.Connection, run_id: str, user_id: str):
        try:
            return load_execution(conn, run_id, user_id)
        except UnknownRun:
            raise ReplySuggestionNotFound(f"unknown run: {run_id}") from None

    @staticmethod
    def _locale(conn: sa.Connection, run_id: str) -> str:
        locale = conn.scalar(sa.select(chapter_runs.c.locale).where(chapter_runs.c.id == run_id))
        if locale is None:
            raise ReplySuggestionNotFound(f"unknown run: {run_id}")
        return locale

    @staticmethod
    def _current_pair(conn: sa.Connection, execution, basis: int):
        """The addressed product plus the user message that produced it.

        `basis == 0` is the pinned opening; otherwise it is the committed dialogue row
        for that turn number. A row-less basis (future or uncommitted turn) returns
        nothing, which the callers turn into `response_digest=None` or `Stale`.
        """

        if basis == 0:
            return execution.opening_dialogue, None
        row = conn.execute(
            sa.select(dialogue_turns.c.user_message, dialogue_turns.c.character_dialogue).where(
                dialogue_turns.c.run_id == execution.run_id,
                dialogue_turns.c.turn_no == basis,
            )
        ).one_or_none()
        if row is None:
            return None, None
        return row.character_dialogue, row.user_message

    @staticmethod
    def _recent_pairs(conn: sa.Connection, run_id: str, basis: int) -> tuple[tuple[str, str], ...]:
        rows = conn.execute(
            sa.select(dialogue_turns.c.user_message, dialogue_turns.c.character_dialogue)
            .where(dialogue_turns.c.run_id == run_id, dialogue_turns.c.turn_no < basis)
            .order_by(dialogue_turns.c.turn_no.desc())
            .limit(_RECENT_PAIR_LIMIT)
        ).all()
        return tuple((row.user_message, row.character_dialogue) for row in reversed(rows))

    @staticmethod
    def _carryover_pairs(conn: sa.Connection, execution) -> tuple[tuple[str, str], ...]:
        donor_run_id = execution.carryover_from_run_id
        if not donor_run_id:
            return ()
        donor_owner = conn.scalar(
            sa.select(chapter_runs.c.user_id).where(chapter_runs.c.id == donor_run_id)
        )
        if donor_owner != execution.owner_id:
            return ()
        rows = conn.execute(
            sa.select(dialogue_turns.c.user_message, dialogue_turns.c.character_dialogue)
            .where(dialogue_turns.c.run_id == donor_run_id)
            .order_by(dialogue_turns.c.turn_no.desc())
            .limit(_CARRYOVER_PAIR_LIMIT)
        ).all()
        return tuple((row.user_message, row.character_dialogue) for row in reversed(rows))

    @staticmethod
    def _generation_pending(conn: sa.Connection, run_id: str, basis: int) -> bool:
        """Any accepted user generation strictly after the basis — failed rows count."""

        pending = conn.scalar(
            sa.select(sa.literal(1))
            .select_from(generation_jobs)
            .where(generation_jobs.c.run_id == run_id, generation_jobs.c.turn_no > basis)
            .limit(1)
        )
        return pending is not None

    @staticmethod
    def _reason_context(
        conn: sa.Connection, content: RunContentBundle, run_id: str, execution
    ) -> tuple[tuple[frozenset[str], ...], int]:
        """TURN-envelope reason codes up to the assessment watermark.

        FREE_CHAT runs carry no gate table, so they contribute no scoring context —
        mirroring the in-memory double's `contract.gate_table is None` rule.
        """

        assessed = execution.assessed_through_turn
        if content.chapter.contract.gate_table is None:
            return (), assessed
        rows = conn.execute(
            sa.select(
                relationship_events.c.turn_no,
                relationship_events.c.payload["reasonCodes"],
            )
            .where(
                relationship_events.c.run_id == run_id,
                relationship_events.c.kind == "TURN",
                relationship_events.c.seq == 0,
                relationship_events.c.turn_no <= assessed,
            )
            .order_by(relationship_events.c.turn_no)
            .limit(_REASON_TURN_LIMIT)
        ).all()
        return tuple(frozenset(codes or ()) for _, codes in rows), assessed

    @staticmethod
    def _supported(content: RunContentBundle, locale: str) -> bool:
        frame = content.generation.prompt_frame
        return (
            locale == _SUPPORTED_LOCALE
            and content.chapter.prompt_bundle.reply_suggestions is not None
            and getattr(frame, "reply_suggestions", None) is not None
            and _REPLY_SUGGESTER_ROLE in content.generation.model_configs
        )


__all__ = ["PostgresReplySuggestionRepository"]
