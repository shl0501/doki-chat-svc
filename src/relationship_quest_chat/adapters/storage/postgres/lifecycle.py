from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import wraps
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage import chapter_serde
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    _ACTIVE_GENERATION_STATUSES,
    PostgresChapterRunRepository,
    _added_rows,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.settlement import SettlementNotReady
from relationship_quest_chat.operations import command_stages
from relationship_quest_chat.operations.events import MAX_EVENT_TURN_COUNT, emit_operational_event
from relationship_quest_chat.ports.chapter_run_repository import (
    ConcurrentRunUpdate,
    UnknownRun,
)
from relationship_quest_chat.ports.lifecycle_runtime import LifecycleRuntime

LIFECYCLE_CLAIM_LIMIT = 20
LIFECYCLE_COMMAND_LEASE_SECONDS = 120
LIFECYCLE_COMPLETION_LEASE_SECONDS = 120
LIFECYCLE_RESULT_VERSION = 1
LIFECYCLE_MAX_RESULT_BYTES = 16 * 1024
LIFECYCLE_MAX_CLAIM_BYTES = 384 * 1024
LIFECYCLE_MAX_PENDING = 10_000
LOGGER = logging.getLogger("relationship_quest_chat.lifecycle")
LIFECYCLE_LOCK_TIMEOUT_MS = 5_000
LIFECYCLE_CAPACITY_ADVISORY_LOCK_KEY = 9_090_014
LIFECYCLE_STATEMENT_TIMEOUT_MS = 10_000


class LifecycleAdmissionDisabled(RuntimeError):
    """Raised when only exact replay is allowed and the operation does not exist."""


class LifecycleCommandConflict(RuntimeError):
    """Raised when an idempotency identity or run conflicts with accepted work."""


class LifecycleBacklogFull(RuntimeError):
    """Raised when accepting a new lifecycle command would exceed the durable cap."""

    retry_after_seconds = 1


class LifecycleCommandKind(StrEnum):
    FINALIZE = "FINALIZE"
    CLOSE_WITHOUT_SETTLEMENT = "CLOSE_WITHOUT_SETTLEMENT"


class LifecycleCommandState(StrEnum):
    PENDING = "PENDING"
    WAITING_ASSESSMENT = "WAITING_ASSESSMENT"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class LifecycleCommand:
    operation_id: str
    run_id: str
    user_id: str
    character_uid: UUID
    chapter_uid: UUID
    command_kind: LifecycleCommandKind
    client_action_id: str

    def __post_init__(self) -> None:
        for name in ("operation_id", "run_id", "user_id", "client_action_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.strip():
                raise ValueError(f"{name} must be a nonempty string of at most 128 characters")
        if not isinstance(self.character_uid, UUID):
            raise TypeError("character_uid must be a UUID")
        if not isinstance(self.chapter_uid, UUID):
            raise TypeError("chapter_uid must be a UUID")
        if not isinstance(self.command_kind, LifecycleCommandKind):
            raise TypeError("command_kind must be a LifecycleCommandKind")


@dataclass(frozen=True, slots=True)
class LifecycleCommandStatus:
    operation_id: str
    run_id: str
    command_kind: LifecycleCommandKind
    state: LifecycleCommandState


@dataclass(frozen=True, slots=True)
class LifecycleRunStatus:
    run_id: str
    character_uid: UUID
    chapter_uid: UUID
    status: ChapterStatus
    turn_limit: int | None
    used_turns: int
    remaining_turns: int | None


@dataclass(frozen=True, slots=True)
class LifecycleProgress:
    claimed: int = 0
    waiting: int = 0
    succeeded: int = 0
    failed: int = 0


@dataclass(frozen=True, slots=True)
class LifecycleCompletion:
    operation_id: str
    claim_token: str
    result_version: int
    result_digest: str
    user_id: str
    run_id: str
    character_uid: UUID
    chapter_uid: UUID
    command_kind: LifecycleCommandKind
    result: Mapping[str, Any]
    run_state: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class LifecycleAck:
    operation_id: str
    claim_token: str
    result_version: int
    result_digest: str


@dataclass(frozen=True, slots=True)
class LifecycleAcceptance:
    """What one accept-and-execute call left behind.

    `executed` says whether this call itself tried to advance the command in the
    admission transaction. `completion` is present only when the command is
    SUCCEEDED and its result is now leased to the caller under a completion
    claim token, exactly as `claim_completions` would have handed it over.
    """

    status: LifecycleCommandStatus
    completion: LifecycleCompletion | None = None
    executed: bool = False


@dataclass(frozen=True, slots=True)
class _WorkClaim:
    operation_id: str
    claim_token: UUID
    # A lease reclaimed after expiry arrives with a higher attempt_count, so the
    # claim carries it and spans for two tries never merge into one sample.
    attempt_count: int = 0
    # Execution telemetry used to leave `run_id` null, so an `execution_run` row
    # could only be joined to its run through the `command_commit` record. The
    # claim query already reads the row, so it carries the run id with it.
    run_id: str | None = None


def _set_local_timeouts(conn: sa.Connection) -> None:
    conn.exec_driver_sql(f"SET LOCAL lock_timeout = '{LIFECYCLE_LOCK_TIMEOUT_MS}ms'")
    conn.exec_driver_sql(f"SET LOCAL statement_timeout = '{LIFECYCLE_STATEMENT_TIMEOUT_MS}ms'")


def _map_capacity_error(operation):
    @wraps(operation)
    def wrapped(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except sa.exc.DBAPIError as error:
            message = getattr(getattr(error.orig, "diag", None), "message_primary", None)
            if message in {"CAPACITY_FULL", "LIFECYCLE_CAPACITY_BACKFILL_REQUIRED"}:
                raise LifecycleBacklogFull("lifecycle command backlog is full") from error
            raise
    return wrapped


class PostgresLifecycleCommandStore:
    def __init__(
        self,
        engine: sa.Engine,
        *,
        repository: PostgresChapterRunRepository | None = None,
        runtime: LifecycleRuntime,
    ) -> None:
        self._engine = engine
        self._repository = repository or PostgresChapterRunRepository(engine)
        self._runtime = runtime

    def status(self, run_id: str, *, user_id: str) -> LifecycleRunStatus:
        with self._engine.begin() as conn:
            _set_local_timeouts(conn)
            header = self._repository._header(conn, run_id, user_id=user_id)
            contract = self._repository._pinned_content(header, conn).chapter.contract
        used_turns = max(int(header.current_turn_no), 0)
        turn_limit = contract.turn_limit
        remaining_turns = None if turn_limit is None else max(int(turn_limit) - used_turns, 0)
        return LifecycleRunStatus(
            run_id=header.run_id,
            character_uid=header.character_uid,
            chapter_uid=header.chapter_uid,
            status=ChapterStatus(header.status),
            turn_limit=turn_limit,
            used_turns=used_turns,
            remaining_turns=remaining_turns,
        )

    @_map_capacity_error
    def accept(
        self, command: LifecycleCommand, *, allow_new: bool = True
    ) -> LifecycleCommandStatus:
        fingerprint = _fingerprint(command)
        # client_action_id is the caller supplied idempotency key, the same class
        # of opaque id the admission sink already keeps as its correlation id. No
        # dialogue, payload or SQL parameter is recorded here.
        command_stages.bind(
            run_id=command.run_id,
            operation_id=command.operation_id,
            request_id=command.client_action_id,
        )
        with command_stages.phase("command_commit"), self._engine.begin() as conn:
            _set_local_timeouts(conn)
            row, _created = self._admit_locked(
                conn, command, fingerprint=fingerprint, allow_new=allow_new
            )
            # Admission only persists the barrier. The due worker advances in a
            # separate transaction after the global capacity lock is released.
            return self._status_from_row(row)

    @_map_capacity_error
    def accept_and_execute(
        self, command: LifecycleCommand, *, allow_new: bool = True
    ) -> LifecycleAcceptance:
        """Admit the command and, in the same transaction, try to finish it.

        Most FINALIZE commands need nothing but one database transaction: no
        generation is active and the assessment cursor has already reached the
        cutoff, so `_advance_locked` settles the run at once. Taking that step
        here, under the aggregate, run and command locks admission already
        holds in the same order the drain consumer takes them, means the caller
        gets the settled result in its own response instead of a durable
        barrier that a consumer picks up later and the API polls for.

        The barrier is still what is durable. The advance runs inside a
        savepoint: an error there is rolled back to the admitted PENDING row and
        left for the drain consumer, which retries it exactly as before. A
        command that must wait (generation active, assessment behind the cutoff)
        commits in its waiting state and the consumer finishes it later. A
        SUCCEEDED result is leased to the caller under a completion claim token
        in this same transaction, so the ACK path is unchanged.

        A replayed operation id executes nothing: its row is locked before the
        run, the reverse of the consumer's order, so advancing there could
        deadlock with a consumer holding the run. It returns the current state
        and, when the result is already SUCCEEDED and unacknowledged, a fresh
        completion lease so the retrying caller still gets the result.
        """
        fingerprint = _fingerprint(command)
        command_stages.bind(
            run_id=command.run_id,
            operation_id=command.operation_id,
            request_id=command.client_action_id,
        )
        # Same pre-step the consumer takes before its own transaction.
        self._repository.recover_expired_inline_generation_leases(run_id=command.run_id, batch=1)
        waiting: list[str] = []
        terminal_row: Mapping[str, Any] | None = None
        executed = False
        with command_stages.phase("command_commit"), self._engine.begin() as conn:
            _set_local_timeouts(conn)
            row, created = self._admit_locked(
                conn, command, fingerprint=fingerprint, allow_new=allow_new,
                # The admitted state is published below only if it survives as
                # the latest one; a settlement in this same transaction
                # supersedes it, and publishing both would cost a second event
                # for a version the consumer never needs.
                publish=False,
            )
            state = LifecycleCommandState(row["state"])
            if created:
                executed = True
                from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                    publish_state,
                )
                try:
                    with conn.begin_nested():
                        advanced = self._advance_locked(conn, row, waiting=waiting)
                        advanced_state = LifecycleCommandState(advanced["state"])
                        self._after_advance_locked(
                            conn, row, advanced_state, run_status=_run_status_of(advanced)
                        )
                        if advanced_state is LifecycleCommandState.SUCCEEDED:
                            leased = self._lease_completion_locked(conn, advanced)
                            assert leased is not None
                            advanced = leased
                    # Only a savepoint that released cleanly changes what the
                    # caller is told; a rolled-back attempt leaves the admitted row.
                    row, state = advanced, advanced_state
                    if state is LifecycleCommandState.SUCCEEDED:
                        terminal_row = row
                except Exception as error:
                    # The barrier is committed; only the attempt is discarded.
                    waiting.clear()
                    state = LifecycleCommandState.PENDING
                    LOGGER.warning(
                        "lifecycle.inline_execution_failed error_type=%s",
                        type(error).__name__,
                    )
                if state is not LifecycleCommandState.SUCCEEDED:
                    # Waiting or rolled back: the admitted barrier is the latest
                    # state and is published exactly as plain admission does.
                    publish_state(conn, command.run_id)
            elif (
                state is LifecycleCommandState.SUCCEEDED
                and row["acked_at"] is None
                and row["result_payload"] is not None
            ):
                # A lease that is still live is handed back as it is: the token
                # names no holder, and the API is the one consumer on the other
                # side, so a retry after a lost response gets the same result
                # it would have received. Only a lapsed lease is renewed.
                row = self._lease_completion_locked(conn, row, only_if_free=True) or row
            completion = (
                self._completion_from_locked(conn, row)
                if state is LifecycleCommandState.SUCCEEDED and row.get("completion_claim_token")
                else None
            )
            status = self._status_from_row(row)
        for reason in waiting:
            command_stages.readiness(
                due_at_source="committed_transition",
                ready_commit_ns=time.monotonic_ns(),
                reason=reason,
            )
        if terminal_row is not None:
            self._emit_terminal_event(terminal_row)
        return LifecycleAcceptance(status=status, completion=completion, executed=executed)

    def _admit_locked(
        self,
        conn: sa.Connection,
        command: LifecycleCommand,
        *,
        fingerprint: str,
        allow_new: bool,
        publish: bool = True,
    ) -> tuple[Mapping[str, Any], bool]:
        """Lock aggregate, run and command in that order and insert the barrier.

        Returns the locked command row and whether this call created it.
        """
        table = schema.lifecycle_commands
        existing_op = self._command_by_operation(conn, command.operation_id, lock=True)
        if existing_op is not None:
            if existing_op["request_fingerprint"] != fingerprint:
                raise LifecycleCommandConflict(
                    "idempotency key reused for a different lifecycle command"
                )
            return existing_op, False
        if not allow_new:
            raise LifecycleAdmissionDisabled("new lifecycle command admission is disabled")
        self._lock_aggregate_if_present(conn, command.run_id)
        run_row = self._lock_run(conn, command.run_id, user_id=command.user_id)
        existing_op = self._command_by_operation(conn, command.operation_id, lock=True)
        if existing_op is not None:
            if existing_op["request_fingerprint"] != fingerprint:
                raise LifecycleCommandConflict(
                    "idempotency key reused for a different lifecycle command"
                )
            return existing_op, False
        if (
            run_row["character_uid"] != command.character_uid
            or run_row["chapter_uid"] != command.chapter_uid
        ):
            raise UnknownRun(f"unknown run: {command.run_id}")
        existing_run = self._command_by_run(conn, command.run_id, lock=True)
        if existing_run is not None:
            raise LifecycleCommandConflict(
                f"run already has a lifecycle command: {command.run_id}"
            )
        from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
            publish_state,
            register_producer,
        )
        register_producer(
            conn, command.run_id, f"lifecycle:{command.operation_id}", kind="lifecycle",
            enable=getattr(self._repository, "_run_events_enabled", False),
        )
        conn.execute(
            sa.insert(table).values(
                operation_id=command.operation_id,
                run_id=command.run_id,
                user_id=command.user_id,
                character_uid=command.character_uid,
                chapter_uid=command.chapter_uid,
                command_kind=command.command_kind.value,
                client_action_id=command.client_action_id,
                request_fingerprint=fingerprint,
                state=LifecycleCommandState.PENDING.value,
                available_at=sa.func.clock_timestamp(),
                updated_at=sa.func.clock_timestamp(),
            )
        )
        row = self._command_by_operation(conn, command.operation_id, lock=True)
        assert row is not None
        if publish:
            publish_state(conn, command.run_id)
        return row, True

    def _after_advance_locked(
        self,
        conn: sa.Connection,
        row: Mapping[str, Any],
        state: LifecycleCommandState,
        *,
        run_status: str | None = None,
    ) -> None:
        """The bookkeeping every committed advance owes, shared with _run_claim.

        A SUCCEEDED result already names the run's status, so the caller passes
        it and the run row is read only when nothing else knows it.
        """
        from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
            finish_assessments,
            finish_producer,
            publish_state,
        )
        status = run_status
        if status is None:
            status = conn.execute(sa.select(schema.chapter_runs.c.status).where(
                schema.chapter_runs.c.id == row["run_id"]
            )).scalar_one()
        if status == ChapterStatus.ABANDONED.value:
            finish_assessments(conn, row["run_id"], 2_147_483_647)
        publish_state(conn, row["run_id"])
        if state in {LifecycleCommandState.SUCCEEDED, LifecycleCommandState.FAILED}:
            finish_producer(conn, row["run_id"], f"lifecycle:{row['operation_id']}")

    @staticmethod
    def _lease_completion_locked(
        conn: sa.Connection, row: Mapping[str, Any], *, only_if_free: bool = False
    ) -> Mapping[str, Any] | None:
        """Lease one SUCCEEDED result to the caller, as claim_completions would."""
        table = schema.lifecycle_commands
        statement = sa.update(table).where(table.c.operation_id == row["operation_id"])
        if only_if_free:
            statement = statement.where(
                sa.or_(
                    table.c.completion_claim_until.is_(None),
                    table.c.completion_claim_until <= sa.func.clock_timestamp(),
                )
            )
        return (
            conn.execute(
                statement.values(
                    completion_claim_token=uuid4(),
                    completion_claim_until=_db_now_plus(LIFECYCLE_COMPLETION_LEASE_SECONDS),
                    updated_at=sa.func.clock_timestamp(),
                ).returning(table)
            )
            .mappings()
            .one_or_none()
        )

    @staticmethod
    def _terminal_run_states(conn: sa.Connection, run_ids: list[str]) -> dict[str, Any]:
        """Latest terminal RUN_STATE per run, read without claiming the event lane."""
        events = schema.run_events
        if not run_ids:
            return {}
        return dict(conn.execute(
            sa.select(events.c.run_id, events.c.payload)
            .where(
                events.c.run_id.in_(run_ids),
                events.c.event_kind == "RUN_STATE",
                events.c.payload["status"].astext.in_([
                    ChapterStatus.COMPLETED.value, ChapterStatus.ABANDONED.value,
                ]),
            )
            .distinct(events.c.run_id)
            .order_by(events.c.run_id, events.c.state_version.desc())
        ).all())

    def _completion_from_locked(
        self, conn: sa.Connection, row: Mapping[str, Any]
    ) -> LifecycleCompletion:
        states = self._terminal_run_states(conn, [row["run_id"]])
        return _completion_from_row(row, run_state=states.get(row["run_id"]))

    def run_ready(self, *, limit: int = LIFECYCLE_CLAIM_LIMIT) -> LifecycleProgress:
        self._repository.recover_expired_inline_generation_leases(batch=limit)
        command_stages.bind()
        batch_id = uuid4().hex
        with command_stages.phase("execution_claim", batch_id=batch_id):
            claims = self._claim_work(limit=limit)
            claimed_ns = time.monotonic_ns()
        return self._execute_claims(claims, batch_id=batch_id, claimed_ns=claimed_ns)

    def run_one_ready(
        self, *, recover_expired: bool = False, pass_id: str | None = None
    ) -> LifecycleProgress:
        """Claim at most one ready command and execute it on the calling thread.

        The caller reaches this method only after it holds an execution slot, so
        the durable claim is never made ahead of the slot and a consumer never
        parks leases it cannot start. `claimed` is 0 or 1.

        The readiness filters, the assessment cutoff, `available_at`, the lease
        expiry condition and the aggregate to run to command lock order are the
        ones `run_ready` already used; only the batch size changed.

        The global expired-generation sweep is not repeated per claim. It keeps
        its own period and batch in the caller that schedules it, and the per-run
        necessity check inside `_run_claim` is untouched.

        `pass_id` is the consumer's own correlation id for this pass, allocated
        before it asked for a runner slot. The queue and runner-wait records it
        already wrote carry no identity at all, because no command was known
        then; carrying the same id through the claim and publishing what this
        pass took is what lets that wait be joined to the command it produced.
        With concurrent consumers, temporal adjacency cannot recover that join.
        """
        if recover_expired:
            self._repository.recover_expired_inline_generation_leases(
                batch=LIFECYCLE_CLAIM_LIMIT
            )
        command_stages.bind()
        batch_id = uuid4().hex
        with command_stages.phase("execution_claim", batch_id=batch_id, pass_id=pass_id):
            claims = self._claim_work(limit=1)
            # The wait ends where the row is actually in hand, not where this
            # method happens to call the sink next.
            claimed_ns = time.monotonic_ns()
            if claims:
                # The phase opened before any row was known, so the run id is a
                # value this span learned while it ran. Rebinding here puts it in
                # the close record's `learned` delta and leaves the open record's
                # null alone, so open and close still pair on the same key. The
                # batch path cannot do this: one batch spans several runs.
                command_stages.rebind(run_id=claims[0].run_id)
        if not claims:
            # An empty scan still spent a runner slot. It is published with
            # claimed=0 so it stays distinguishable from a command-bearing pass
            # instead of disappearing.
            command_stages.note_pass(pass_id, claimed=0)
        return self._execute_claims(
            claims, batch_id=batch_id, pass_id=pass_id, claimed_ns=claimed_ns
        )

    def _execute_claims(self, claims, *, batch_id: str, pass_id: str | None = None,
                        claimed_ns: int | None = None) -> LifecycleProgress:
        waiting = succeeded = failed = 0
        for position, claim in enumerate(claims):
            # Every claim handed to one call runs on the one thread that entered
            # it, so `batch_position` is the serial order that call executed, not
            # a scheduling hint. Single-claim execution makes every batch one
            # command, and overlap then shows up across batches rather than
            # inside one.
            command_stages.bind(
                operation_id=claim.operation_id,
                attempt=claim.attempt_count,
                run_id=claim.run_id,
            )
            # Now that the identity is bound, this pass can say which command it
            # claimed, against the id its queue wait already carries.
            command_stages.note_pass(pass_id, claimed=1)
            command_stages.close_ready_wait(ended_ns=claimed_ns)
            reasons: list[str] = []
            try:
                with command_stages.phase(
                    "execution_run", batch_id=batch_id, batch_position=position,
                    batch_size=len(claims), pass_id=pass_id,
                ):
                    state = self._run_claim(claim, waiting_reasons=reasons)
            except Exception:
                self._record_retry(claim, "LIFECYCLE_COMMAND_ERROR")
                waiting += 1
                continue
            # The command returns to durable waiting only once this execution is
            # over, so the wait opens here rather than inside the run. Opening it
            # inside made every recorded wait start before its own execution_run
            # closed, which is why the documented additive contract was false.
            for reason in reasons:
                command_stages.note_ready_wait(reason)
            if state is LifecycleCommandState.SUCCEEDED:
                succeeded += 1
            elif state is LifecycleCommandState.FAILED:
                failed += 1
            else:
                waiting += 1
        return LifecycleProgress(
            claimed=len(claims), waiting=waiting, succeeded=succeeded, failed=failed
        )

    def claim_completions(self, *, limit: int) -> tuple[LifecycleCompletion, ...]:
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= LIFECYCLE_CLAIM_LIMIT
        ):
            raise ValueError("limit must be an integer from 1 to 20")
        token = uuid4()
        table = schema.lifecycle_commands
        command_stages.bind()
        # The SUCCEEDED transition itself commits inside execution_run, so this
        # phase is the delivery commit that follows it and the two are never
        # added together.
        with command_stages.phase("completion_commit", operation="claim"), \
                self._engine.begin() as conn:
            _set_local_timeouts(conn)
            rows = (
                conn.execute(
                    sa.select(table)
                    .where(
                        table.c.state == LifecycleCommandState.SUCCEEDED.value,
                        table.c.acked_at.is_(None),
                        table.c.available_at <= sa.func.clock_timestamp(),
                        sa.or_(
                            table.c.completion_claim_until.is_(None),
                            table.c.completion_claim_until <= sa.func.clock_timestamp(),
                        ),
                    )
                    .order_by(
                        table.c.available_at, table.c.completed_at, table.c.operation_id
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .all()
            )
            if not rows:
                return ()
            # Delivery leases/retry times govern the event lane, not this snapshot.
            # Read both slots without claiming them: an older claimed predecessor
            # must not hide the terminal successor or prevent future coalescing.
            # If ACK already deleted the fact, the API already has it; never rebuild it.
            states = self._terminal_run_states(conn, [row["run_id"] for row in rows])
            completions = []
            encoded_size = len(b'{"completions":[]}')
            for row in rows:
                completion = _completion_from_row(
                    dict(row, completion_claim_token=token),
                    run_state=states.get(row["run_id"]),
                )
                size = len(_canonical_json(_completion_body(completion)))
                next_size = encoded_size + size + bool(completions)
                if next_size > LIFECYCLE_MAX_CLAIM_BYTES:
                    if not completions:
                        raise RuntimeError("claimed lifecycle completions exceed transport bound")
                    break
                encoded_size = next_size
                completions.append(completion)
            # Only claim the bounded prefix we can actually return, in this same
            # transaction. Overflow remains due and exceptions leave no lease behind.
            conn.execute(
                sa.update(table)
                .where(table.c.operation_id.in_([c.operation_id for c in completions]))
                .values(
                    completion_claim_token=token,
                    completion_claim_until=_db_now_plus(LIFECYCLE_COMPLETION_LEASE_SECONDS),
                    updated_at=sa.func.clock_timestamp(),
                )
            )
            return tuple(completions)

    def release_completions(
        self, releases: list[LifecycleAck] | tuple[LifecycleAck, ...]
    ) -> tuple[str, ...]:
        if not releases or len(releases) > LIFECYCLE_CLAIM_LIMIT:
            raise ValueError("from 1 to 20 lifecycle completions can be released at once")
        released: list[str] = []
        table = schema.lifecycle_commands
        with self._engine.begin() as conn:
            _set_local_timeouts(conn)
            for release in releases:
                token = UUID(release.claim_token)
                updated = conn.execute(
                    sa.update(table)
                    .where(
                        table.c.operation_id == release.operation_id,
                        table.c.state == LifecycleCommandState.SUCCEEDED.value,
                        table.c.result_version == release.result_version,
                        table.c.result_digest == release.result_digest,
                        table.c.completion_claim_token == token,
                        table.c.completion_claim_until > sa.func.clock_timestamp(),
                        table.c.acked_at.is_(None),
                    )
                    .values(
                        completion_claim_token=sa.null(),
                        completion_claim_until=sa.null(),
                        available_at=_db_now_plus(1),
                        updated_at=sa.func.clock_timestamp(),
                    )
                )
                if updated.rowcount:
                    released.append(release.operation_id)
        return tuple(released)

    def ack_completions(
        self, acks: list[LifecycleAck] | tuple[LifecycleAck, ...]
    ) -> tuple[str, ...]:
        if len(acks) > LIFECYCLE_CLAIM_LIMIT:
            raise ValueError("at most 20 lifecycle completions can be acknowledged at once")
        acked: list[str] = []
        table = schema.lifecycle_commands
        command_stages.bind()
        with command_stages.phase("completion_commit", operation="ack"), \
                self._engine.begin() as conn:
            _set_local_timeouts(conn)
            # Acquire the whole bounded identity set before the first counter release.
            # Oppositely ordered ACK batches cannot hold the global row while
            # waiting for one another's next command.
            conn.execute(sa.select(table.c.operation_id).where(
                table.c.operation_id.in_(sorted({ack.operation_id for ack in acks}))
            ).order_by(table.c.operation_id).with_for_update()).all()
            for ack in acks:
                token = UUID(ack.claim_token)
                already_acked = conn.execute(
                    sa.select(table.c.operation_id).where(
                        table.c.operation_id == ack.operation_id,
                        table.c.state == LifecycleCommandState.SUCCEEDED.value,
                        table.c.result_version == ack.result_version,
                        table.c.result_digest == ack.result_digest,
                        table.c.completion_claim_token == token,
                        table.c.acked_at.is_not(None),
                    )
                ).scalar_one_or_none()
                if already_acked is not None:
                    acked.append(ack.operation_id)
                    continue
                updated = conn.execute(
                    sa.update(table)
                    .where(
                        table.c.operation_id == ack.operation_id,
                        table.c.state == LifecycleCommandState.SUCCEEDED.value,
                        table.c.result_version == ack.result_version,
                        table.c.result_digest == ack.result_digest,
                        table.c.completion_claim_token == token,
                        table.c.completion_claim_until > sa.func.clock_timestamp(),
                        table.c.acked_at.is_(None),
                    )
                    .values(
                        acked_at=sa.func.clock_timestamp(),
                        result_payload=sa.null(),
                        updated_at=sa.func.clock_timestamp(),
                    )
                )
                if updated.rowcount:
                    acked.append(ack.operation_id)
        return tuple(acked)

    def _claim_work(self, *, limit: int) -> tuple[_WorkClaim, ...]:
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= LIFECYCLE_CLAIM_LIMIT
        ):
            raise ValueError("limit must be an integer from 1 to 20")
        token = uuid4()
        table = schema.lifecycle_commands
        runs = schema.chapter_runs
        active_generation = sa.exists(
            sa.select(1).where(
                schema.generation_jobs.c.run_id == table.c.run_id,
                schema.generation_jobs.c.status.in_(
                    [status.value for status in _ACTIVE_GENERATION_STATUSES]
                ),
            )
        )
        pending_ready = sa.and_(
            table.c.state == LifecycleCommandState.PENDING.value,
            sa.not_(active_generation),
        )
        waiting_ready = sa.and_(
            table.c.state == LifecycleCommandState.WAITING_ASSESSMENT.value,
            table.c.cutoff_turn.is_not(None),
            sa.or_(
                runs.c.status.not_in([ChapterStatus.ACTIVE.value, ChapterStatus.RESOLVING.value]),
                runs.c.assessed_through_turn >= table.c.cutoff_turn,
            ),
        )
        with self._engine.begin() as conn:
            _set_local_timeouts(conn)
            rows = (
                conn.execute(
                    sa.update(table)
                    .where(
                        table.c.operation_id.in_(
                            sa.select(table.c.operation_id)
                            .select_from(table.join(runs, runs.c.id == table.c.run_id))
                            .where(
                                sa.or_(pending_ready, waiting_ready),
                                table.c.available_at <= sa.func.clock_timestamp(),
                                sa.or_(
                                    table.c.claim_until.is_(None),
                                    table.c.claim_until <= sa.func.clock_timestamp(),
                                ),
                            )
                            .order_by(table.c.available_at, table.c.operation_id)
                            .limit(limit)
                            .with_for_update(of=table, skip_locked=True)
                        )
                    )
                    .values(
                        claim_token=token,
                        claim_until=_db_now_plus(LIFECYCLE_COMMAND_LEASE_SECONDS),
                        attempt_count=table.c.attempt_count + 1,
                        updated_at=sa.func.clock_timestamp(),
                    )
                    .returning(
                        table.c.operation_id,
                        table.c.claim_token,
                        table.c.attempt_count,
                        table.c.run_id,
                    )
                )
                .mappings()
                .all()
            )
        return tuple(
            _WorkClaim(
                row["operation_id"],
                row["claim_token"],
                row["attempt_count"],
                run_id=row["run_id"],
            )
            for row in rows
        )

    def _run_claim(self, claim: _WorkClaim, *, waiting_reasons=None) -> LifecycleCommandState:
        with self._engine.connect() as conn:
            row = self._command_by_operation(conn, claim.operation_id, lock=False)
        if row is None:
            return LifecycleCommandState.FAILED
        self._repository.recover_expired_inline_generation_leases(run_id=row["run_id"], batch=1)
        event_row: Mapping[str, Any] | None = None
        # Filled by _set_waiting inside the transaction and published only after
        # that transaction commits, so a readiness record always describes a
        # transition that actually became durable.
        waiting: list[str] = []
        with self._engine.begin() as conn:
            _set_local_timeouts(conn)
            self._lock_aggregate_if_present(conn, row["run_id"])
            self._lock_run(conn, row["run_id"], user_id=row["user_id"])
            locked = self._command_by_operation(conn, claim.operation_id, lock=True)
            if locked is None or locked["claim_token"] != claim.claim_token:
                return LifecycleCommandState.PENDING
            if (
                locked["claim_until"] is None
                or conn.execute(
                    sa.select(locked["claim_until"] <= sa.func.clock_timestamp())
                ).scalar_one()
            ):
                return LifecycleCommandState.PENDING
            if locked["state"] == LifecycleCommandState.SUCCEEDED.value:
                return LifecycleCommandState.SUCCEEDED
            advanced = self._advance_locked(conn, locked, waiting=waiting)
            state = LifecycleCommandState(advanced["state"])
            self._after_advance_locked(conn, row, state, run_status=_run_status_of(advanced))
            if state is LifecycleCommandState.SUCCEEDED:
                event_row = advanced
        for reason in waiting:
            # The wait itself is opened by the caller once this execution's span
            # has closed. Readiness is an instant, not an interval, so it is
            # published here where the transition committed.
            if waiting_reasons is not None:
                waiting_reasons.append(reason)
            command_stages.readiness(
                due_at_source="committed_transition",
                ready_commit_ns=time.monotonic_ns(),
                reason=reason,
            )
        if event_row is not None:
            self._emit_terminal_event(event_row)
        return state

    def _advance_locked(self, conn: sa.Connection, row: Mapping[str, Any], *, waiting=None):
        run_id = row["run_id"]
        if self._has_active_generation(conn, run_id):
            return self._set_waiting(
                conn, row, LifecycleCommandState.PENDING, cutoff=None, waiting=waiting
            )
        header = self._repository._header(conn, run_id, user_id=row["user_id"])
        contract = self._repository._pinned_content(header, conn).chapter.contract
        if (
            LifecycleCommandKind(row["command_kind"])
            is LifecycleCommandKind.CLOSE_WITHOUT_SETTLEMENT
            and contract.gate_table is None
        ):
            return self._close_free_without_loading_snapshot(conn, row, header, contract)
        persisted = self._repository._persisted(conn, header)
        snapshot = persisted.snapshot
        if snapshot.status is ChapterStatus.COMPLETED:
            result = self._result_for_completed(row, snapshot)
            return self._mark_succeeded(conn, row, result, cutoff=snapshot.settlement_cutoff_turn)
        cutoff = None
        try:
            if (
                LifecycleCommandKind(row["command_kind"])
                is LifecycleCommandKind.CLOSE_WITHOUT_SETTLEMENT
            ):
                if snapshot.contract.gate_table is None:
                    after = self._runtime.end_without_settlement(snapshot)
                    if after is not snapshot:
                        self._persist_transition(
                            conn, run_id, persisted.state_version, snapshot, after,
                            header=header,
                        )
                    result = self._closed_result(after)
                    return self._mark_succeeded(
                        conn, row, result, cutoff=after.settlement_cutoff_turn
                    )
                if snapshot.status is ChapterStatus.ABANDONED:
                    return self._mark_succeeded(
                        conn,
                        row,
                        self._closed_result(snapshot),
                        cutoff=snapshot.settlement_cutoff_turn,
                    )
                if snapshot.settlement is not None:
                    completed = self._complete_settled_without_dialogue_locked(
                        conn, run_id, persisted.state_version, snapshot, header=header
                    )
                    return self._mark_succeeded(
                        conn,
                        row,
                        self._settled_result(completed),
                        cutoff=completed.settlement_cutoff_turn,
                    )
                after = self._runtime.abandon_without_settlement(snapshot)
                if after is not snapshot:
                    self._persist_transition(
                        conn, run_id, persisted.state_version, snapshot, after, header=header
                    )
                return self._mark_succeeded(
                    conn, row, self._closed_result(after), cutoff=after.settlement_cutoff_turn
                )
            before = snapshot
            version = persisted.state_version
            resolving = (
                self._runtime.begin_finalization(before)
                if before.status is ChapterStatus.ACTIVE
                else before
            )
            if resolving.status is not ChapterStatus.RESOLVING:
                raise ValueError("finalize requires an active or resolving run")
            cutoff = resolving.settlement_cutoff_turn
            if cutoff is None:
                raise ValueError("resolving run has no cutoff")
            if resolving.assessed_through_turn < cutoff:
                # The run must be RESOLVING with its cutoff on disk while it waits,
                # exactly as before: this is the one transition that is persisted
                # on its own.
                if resolving is not before:
                    self._persist_transition(
                        conn, run_id, version, before, resolving, header=header
                    )
                return self._set_waiting(
                    conn, row, LifecycleCommandState.WAITING_ASSESSMENT, cutoff=cutoff,
                    waiting=waiting,
                )
            try:
                settled = self._runtime.settle(resolving, terminal_action_present=True)
            except SettlementNotReady:
                if resolving is not before:
                    self._persist_transition(
                        conn, run_id, version, before, resolving, header=header
                    )
                raise
            completed = self._runtime.complete_without_dialogue(settled)
            # One CAS, one append, one singleton pass: from the snapshot that was
            # loaded to the one that is final. The intermediate RESOLVING state
            # never needs to exist on disk when settlement follows at once; the
            # append-only rows it would have added are a prefix of these.
            self._persist_transition(conn, run_id, version, before, completed, header=header)
            result = self._settled_result(completed)
            return self._mark_succeeded(conn, row, result, cutoff=cutoff)
        except SettlementNotReady:
            return self._set_waiting(
                conn,
                row,
                LifecycleCommandState.WAITING_ASSESSMENT,
                cutoff=cutoff if cutoff is not None else row["cutoff_turn"],
                waiting=waiting,
            )


    def _close_free_without_loading_snapshot(
        self, conn: sa.Connection, row: Mapping[str, Any], header, contract
    ):
        status = ChapterStatus(header.status)
        if status is ChapterStatus.ACTIVE:
            changed = conn.execute(
                sa.update(schema.chapter_runs)
                .where(
                    schema.chapter_runs.c.id == row["run_id"],
                    schema.chapter_runs.c.state_version == header.state_version,
                )
                .values(
                    status=ChapterStatus.COMPLETED.value,
                    state_version=schema.chapter_runs.c.state_version + 1,
                    completed_at=sa.func.clock_timestamp(),
                )
            )
            if changed.rowcount == 0:
                raise ConcurrentRunUpdate(f"state_version is not {header.state_version}")
            status = ChapterStatus.COMPLETED
        elif status is not ChapterStatus.COMPLETED:
            raise ValueError(f"cannot close a free run that is {status.value}")
        result = {
            "kind": "CLOSED",
            "status": status.value,
            "turnLimit": contract.turn_limit,
            "cutoffTurn": max(int(header.current_turn_no), 0),
            "assessedThroughTurn": max(int(header.assessed_through_turn), 0),
            "settlement": None,
            "axes": None,
        }
        return self._mark_succeeded(conn, row, result, cutoff=None)

    def _complete_settled_without_dialogue_locked(
        self, conn: sa.Connection, run_id: str, version: int, snapshot, *, header
    ):
        if snapshot.status is ChapterStatus.COMPLETED:
            return snapshot
        if snapshot.final_proposal is not None or snapshot.final_character_dialogue is not None:
            raise ValueError("dialogue proposal settlement cannot publish lifecycle completion")
        completed = self._runtime.complete_without_dialogue(snapshot)
        self._persist_transition(conn, run_id, version, snapshot, completed, header=header)
        return completed

    def _persist_transition(
        self, conn: sa.Connection, run_id: str, version: int, before, after, *, header
    ) -> int:
        # `header` is the run header the caller loaded under the same locks moments
        # ago. The assessor version is pinned by the run's release, which no
        # transition changes, so the run is never read again here.
        before_rows = chapter_serde.snapshot_to_rows(before)
        after_rows = chapter_serde.snapshot_to_rows(after)
        new_version = self._repository._cas(conn, run_id, version, after_rows.run_fields)
        self._repository._append(
            conn,
            run_id,
            _added_rows(before_rows, after_rows),
            assessor_version=header.assessor_version,
            client_message_id=None,
        )
        self._repository._insert_singletons(conn, run_id, before=before_rows, after=after_rows)
        return new_version

    def _result_for_completed(self, row: Mapping[str, Any], snapshot) -> Mapping[str, Any]:
        if snapshot.settlement is not None:
            return self._settled_result(snapshot)
        return self._closed_result(snapshot)

    def _settled_result(self, snapshot) -> Mapping[str, Any]:
        settlement = snapshot.settlement
        if settlement is None:
            raise ValueError("settled lifecycle result requires a settlement")
        return {
            "kind": "SETTLED",
            "status": snapshot.status.value,
            "turnLimit": snapshot.contract.turn_limit,
            "cutoffTurn": settlement.metrics.settlement_cutoff_turn,
            "assessedThroughTurn": settlement.metrics.assessed_through_turn,
            # 공략도 점수·목표는 `/finalize` 응답(`run_query`)과 같은 저장된 결정의 사본이다.
            # api-svc 는 PASS 면 점수를 원장에 덮어쓰고 목표를 offset 에 더한다 — 두 경로가
            # 같은 값을 실어야 어느 경로로 정산해도 게이지가 같다. 공략도로 판정하지 않은
            # 계약이면 둘 다 None 이다.
            "settlement": {
                "outcome": settlement.outcome.value,
                "reasonCodes": list(settlement.reason_codes),
                "affinityScore": settlement.metrics.affinity_score,
                "affinityTarget": settlement.metrics.affinity_target,
            },
            # 축은 은퇴했지만 wire에서 키를 빼지는 않는다. api-svc의 `LifecycleResult`가
            # 이 키를 필수로 요구하고(extra="forbid"), 계약 문서도 "nullable axes"로
            # 적고 있다. 값이 없다는 사실은 None이 그대로 말한다.
            "axes": None,
        }

    def _closed_result(self, snapshot) -> Mapping[str, Any]:
        return {
            "kind": "CLOSED",
            "status": snapshot.status.value,
            "turnLimit": snapshot.contract.turn_limit,
            "cutoffTurn": snapshot.settlement_cutoff_turn or len(snapshot.dialogue_turns),
            "assessedThroughTurn": snapshot.assessed_through_turn,
            "settlement": None,
            "axes": None,
        }

    def _mark_succeeded(
        self,
        conn: sa.Connection,
        row: Mapping[str, Any],
        result: Mapping[str, Any],
        *,
        cutoff: int | None,
    ):
        encoded = _canonical_json(result)
        if len(encoded) > LIFECYCLE_MAX_RESULT_BYTES:
            raise RuntimeError("lifecycle result exceeds 16 KiB")
        digest = hashlib.sha256(encoded).hexdigest()
        table = schema.lifecycle_commands
        updated = (
            conn.execute(
                sa.update(table)
                .where(table.c.operation_id == row["operation_id"])
                .values(
                    state=LifecycleCommandState.SUCCEEDED.value,
                    cutoff_turn=cutoff,
                    result_payload=dict(result),
                    result_version=LIFECYCLE_RESULT_VERSION,
                    result_digest=digest,
                    available_at=sa.func.clock_timestamp(),
                    claim_token=sa.null(),
                    claim_until=sa.null(),
                    completed_at=sa.func.clock_timestamp(),
                    updated_at=sa.func.clock_timestamp(),
                )
                .returning(table)
            )
            .mappings()
            .one()
        )
        return updated

    def _set_waiting(
        self,
        conn: sa.Connection,
        row: Mapping[str, Any],
        state: LifecycleCommandState,
        *,
        cutoff: int | None,
        waiting=None,
    ):
        # The caller publishes this after the surrounding transaction commits. A
        # transition that is rolled back must never appear as a committed one.
        if waiting is not None:
            waiting.append(
                "generation" if state is LifecycleCommandState.PENDING else "assessment"
            )
        table = schema.lifecycle_commands
        return (
            conn.execute(
                sa.update(table)
                .where(table.c.operation_id == row["operation_id"])
                .values(
                    state=state.value,
                    cutoff_turn=cutoff,
                    available_at=sa.func.clock_timestamp(),
                    claim_token=sa.null(),
                    claim_until=sa.null(),
                    updated_at=sa.func.clock_timestamp(),
                )
                .returning(table)
            )
            .mappings()
            .one()
        )

    def _emit_terminal_event(self, row: Mapping[str, Any]) -> None:
        result = row.get("result_payload") or {}
        if result.get("kind") == "SETTLED":
            settlement = result.get("settlement") or {}
            emit_operational_event(
                LOGGER,
                "chapter.finalized",
                runId=row["run_id"],
                outcome=settlement.get("outcome"),
                reasonCodes=settlement.get("reasonCodes", ()),
                cutoffTurn=result.get("cutoffTurn"),
            )
            return
        emit_operational_event(
            LOGGER,
            "chapter.ended",
            runId=row["run_id"],
            turnCount=min(int(result.get("cutoffTurn") or 0), MAX_EVENT_TURN_COUNT),
        )

    def _record_retry(self, claim: _WorkClaim, error_code: str) -> None:
        command_stages.bind(
            operation_id=claim.operation_id,
            attempt=claim.attempt_count,
            run_id=claim.run_id,
        )
        table = schema.lifecycle_commands
        with self._engine.begin() as conn:
            _set_local_timeouts(conn)
            updated = conn.execute(
                sa.update(table)
                .where(
                    table.c.operation_id == claim.operation_id,
                    table.c.claim_token == claim.claim_token,
                )
                .values(
                    last_error_code=error_code,
                    failure_count=table.c.failure_count + 1,
                    available_at=sa.func.clock_timestamp(),
                    claim_token=sa.null(),
                    claim_until=sa.null(),
                    updated_at=sa.func.clock_timestamp(),
                )
            )
            matched = updated.rowcount
        # A fenced out retry changed nothing, so it publishes no ready transition.
        # Only a committed update is reported, and only after it committed.
        if matched:
            command_stages.note_ready_wait("retry_due")
            command_stages.readiness(
                due_at_source="committed_transition",
                ready_commit_ns=time.monotonic_ns(),
                reason="retry_due",
            )

    @staticmethod
    def _lock_aggregate_if_present(conn: sa.Connection, run_id: str) -> None:
        conn.execute(
            sa.select(schema.chapter_run_aggregate.c.run_id)
            .where(schema.chapter_run_aggregate.c.run_id == run_id)
            .with_for_update()
        ).one_or_none()

    @staticmethod
    def _lock_run(conn: sa.Connection, run_id: str, *, user_id: str):
        row = (
            conn.execute(
                sa.select(schema.chapter_runs)
                .where(schema.chapter_runs.c.id == run_id, schema.chapter_runs.c.user_id == user_id)
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise UnknownRun(f"unknown run: {run_id}")
        return row

    @staticmethod
    def _command_by_operation(conn: sa.Connection, operation_id: str, *, lock: bool):
        query = sa.select(schema.lifecycle_commands).where(
            schema.lifecycle_commands.c.operation_id == operation_id
        )
        if lock:
            query = query.with_for_update()
        return conn.execute(query).mappings().one_or_none()

    @staticmethod
    def _command_by_run(conn: sa.Connection, run_id: str, *, lock: bool):
        query = sa.select(schema.lifecycle_commands).where(
            schema.lifecycle_commands.c.run_id == run_id
        )
        if lock:
            query = query.with_for_update()
        return conn.execute(query).mappings().one_or_none()

    @staticmethod
    def _pending_count(conn: sa.Connection) -> int:
        return int(conn.scalar(sa.select(schema.capacity_counters.c.used).where(
            schema.capacity_counters.c.scope == "lifecycle"
        )) or 0)

    @staticmethod
    def _has_active_generation(conn: sa.Connection, run_id: str) -> bool:
        return (
            conn.execute(
                sa.select(schema.generation_jobs.c.job_id)
                .where(
                    schema.generation_jobs.c.run_id == run_id,
                    schema.generation_jobs.c.status.in_(
                        [status.value for status in _ACTIVE_GENERATION_STATUSES]
                    ),
                )
                .limit(1)
            ).first()
            is not None
        )

    @staticmethod
    def _status_from_row(row: Mapping[str, Any]) -> LifecycleCommandStatus:
        return LifecycleCommandStatus(
            operation_id=row["operation_id"],
            run_id=row["run_id"],
            command_kind=LifecycleCommandKind(row["command_kind"]),
            state=LifecycleCommandState(row["state"]),
        )


def lifecycle_admission_block_exists(conn: sa.Connection, run_id: str) -> bool:
    table = schema.lifecycle_commands
    return (
        conn.execute(
            sa.select(table.c.operation_id)
            .where(
                table.c.run_id == run_id,
                table.c.state.in_(
                    [
                        LifecycleCommandState.PENDING.value,
                        LifecycleCommandState.WAITING_ASSESSMENT.value,
                    ]
                ),
            )
            .limit(1)
        ).first()
        is not None
    )


def _fingerprint(command: LifecycleCommand) -> str:
    payload = {
        "operationId": command.operation_id,
        "runId": command.run_id,
        "userId": command.user_id,
        "characterUid": str(command.character_uid),
        "chapterUid": str(command.chapter_uid),
        "commandKind": command.command_kind.value,
        "clientActionId": command.client_action_id,
    }
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


def _canonical_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def _run_status_of(command_row: Mapping[str, Any]) -> str | None:
    """The run status a SUCCEEDED result records; None for any other command state."""
    if command_row["state"] != LifecycleCommandState.SUCCEEDED.value:
        return None
    payload = command_row.get("result_payload")
    if not isinstance(payload, Mapping):
        return None
    status = payload.get("status")
    return status if isinstance(status, str) else None


def _completion_from_row(
    row: Mapping[str, Any], *, run_state: Mapping[str, Any] | None = None
) -> LifecycleCompletion:
    result = row["result_payload"]
    if not isinstance(result, Mapping):
        raise RuntimeError(f"lifecycle completion has no result payload: {row['operation_id']}")
    token = row["completion_claim_token"]
    return LifecycleCompletion(
        operation_id=row["operation_id"],
        claim_token=str(token),
        result_version=int(row["result_version"]),
        result_digest=row["result_digest"],
        user_id=row["user_id"],
        run_id=row["run_id"],
        character_uid=row["character_uid"],
        chapter_uid=row["chapter_uid"],
        command_kind=LifecycleCommandKind(row["command_kind"]),
        result=result,
        run_state=run_state,
    )


def _completion_body(completion: LifecycleCompletion) -> dict[str, Any]:
    return {
        "operationId": completion.operation_id,
        "claimToken": completion.claim_token,
        "resultVersion": completion.result_version,
        "resultDigest": completion.result_digest,
        "userId": completion.user_id,
        "runId": completion.run_id,
        "characterUid": str(completion.character_uid),
        "chapterUid": str(completion.chapter_uid),
        "commandKind": completion.command_kind.value,
        "result": completion.result,
        **({"runState": completion.run_state} if completion.run_state is not None else {}),
    }


def _db_now_plus(seconds: int) -> sa.TextClause:
    return sa.text("clock_timestamp() + make_interval(secs => :lifecycle_seconds)").bindparams(
        lifecycle_seconds=int(seconds)
    )
