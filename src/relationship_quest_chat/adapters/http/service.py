"""Chapter runs — HTTP-facing delegation shell over application services.

`RunStore` keeps the public method signatures that `tests/test_poc_*` and
`adapters.http.app` already call. Bodies live in `application` use-case services.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_support import (
    CARRYOVER_LINEAGE_OPEN,
    CHAPTER_LOCKED,
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    DEFAULT_LOCAL_USER_ID,
    FINAL_BARRIER_POLL_SECONDS,
    OPEN_STATUSES,
    RunRecord,
    _model_config_pins,
)
from relationship_quest_chat.application.run_support import (
    history_from_turns as _history_from_turns,
)
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyPolicy,
)
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    GenerationModelConfigSelection,
)
from relationship_quest_chat.domain.turn_output import TtsDispatchMode, TurnOutputEvent
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRunRepository,
    GenerationReference,
)
from relationship_quest_chat.ports.content_repository import ContentRepository
from relationship_quest_chat.ports.turn_output import TtsClient


def default_content_repository() -> ContentRepository:
    """Build the explicitly non-production, database-less aggregate repository."""
    from pathlib import Path

    from relationship_quest_chat.content_cli.compiler import AggregateCompiler
    from relationship_quest_chat.content_cli.loader import load_data_tree

    repo_root = Path(__file__).resolve().parents[4]
    compiled = AggregateCompiler(repo_root / "data").compile(
        load_data_tree(repo_root / "data"), GenerationModelConfigSelection.application_policy()
    )
    return CompiledContentRepository(compiled)


class RunStore:
    """Chapter runs over the `ChapterRunRepository` port.

    Runtime transition → port method (the port docstring's write partition):

    | 전이 | 포트 호출 |
    |---|---|
    | 일반 턴 대사 커밋 (`commit_dialogue`) | `commit_turn` |
    | assessment projection (`submit_assessment`) | `record_assessment` |
    | proposal (`begin_final_proposal`) | `begin_final` |
    | 종단 커맨드 입력 마감 (`begin_finalization`) | `begin_final` |
    | 챕터 중도 이탈 (`abandon_without_settlement`) | `abandon_run` |
    | 정산 (`settle`) — 레거시 proposal 경로·`/finalize` 커맨드 경로 모두 | `record_settlement` |
    | 완료 (`complete` / `complete_without_dialogue`) | `record_completion` |

    `repository=None` builds an `InMemoryChapterRunRepository`, so a store constructed
    the old way behaves exactly as before (state lives only in this process).

    **Assessment** (spec §6): `commit_turn` writes a PENDING outbox job in the same
    transaction as the dialogue and `send_message` returns immediately. The DTO carries
    **no `reaction`** (nothing was assessed in this call) and its `relationship` block
    is as of the last projected turn, which may lag the turn just committed
    (`debug.pendingAssessmentTurns` names the gap). A separate `assessment_worker`
    process drains the jobs; settlement waits for it at the assessment barrier
    (`ChapterClose.await_assessment_barrier`), whether it was reached by `/finalize`
    or by the legacy dialogue proposal.
    """

    def __init__(
        self,
        *,
        pipeline_factory: PipelineFactory | None = None,
        content_repository: ContentRepository | None = None,
        repository: ChapterRunRepository | None = None,
        final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
        include_debug: bool = True,
        assessment_blocked_enabled: bool = False,
        assessment_retry_budget_seconds: float = 300.0,
        tts: TtsClient | None = None,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
    ) -> None:
        if pipeline_factory is None:
            raise RuntimeError(
                "RunStore requires a pipeline_factory — the synthetic dialogue/"
                "assessment path is removed; inject a real PipelineFactory "
                "(or a test double shaped like one)"
            )
        # Tests/local callers get a compiled aggregate repository. Production assembly
        # must inject its database-backed ContentRepository explicitly.
        resolved_content_repository = content_repository or default_content_repository()
        if repository is None:
            repository = InMemoryChapterRunRepository()
        self._app = assemble_application(
            pipeline_factory=pipeline_factory,
            content_repository=resolved_content_repository,
            repository=repository,
            final_barrier_timeout_seconds=final_barrier_timeout_seconds,
            include_debug=include_debug,
            assessment_blocked_enabled=assessment_blocked_enabled,
            assessment_retry_budget_seconds=assessment_retry_budget_seconds,
            tts=tts,
            tts_dispatch_mode=tts_dispatch_mode,
            safety_policy=safety_policy,
        )
        self._ctx = self._app.ctx
        self._handle = self._app.handle
        self._query = self._app.query
        self._abandon = self._app.abandon
        self._close = self._app.close
        self._end = self._app.end
        self._turns = self._app.turns
        self._catalog = self._app.catalog
        self._journey = self._app.journey
        self._locale = self._app.locale

    @property
    def _repository(self) -> ChapterRunRepository:
        return self._ctx.repository

    @property
    def _pipeline_factory(self):
        return self._ctx.pipeline_factory

    @property
    def _content_repository(self) -> ContentRepository:
        return self._ctx.content_repository

    @property
    def _runtime(self) -> ChapterRuntime:
        return self._ctx.runtime

    @property
    def _pipelines(self):
        return self._ctx.pipelines

    def list_characters(
        self, *, limit: int = 20, cursor: str | None = None
    ) -> dict[str, Any]:
        return self._catalog.list_characters(limit=limit, cursor=cursor)

    def character_catalog(self, character_uid: UUID) -> dict[str, Any]:
        return self._catalog.character_catalog(character_uid)

    def create(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        run_id: str | None = None,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        voice_id: str | None = None,
        user_display_name: str | None = None,
        background: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> dict[str, Any]:
        return self._journey.create(
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            run_id=run_id,
            user_id=user_id,
            voice_id=voice_id,
            user_display_name=user_display_name,
            background=background,
            locale=locale,
        )

    def character_journey(
        self,
        character_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        return self._journey.character_journey(character_uid, user_id=user_id)

    def resume_or_create_session(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        idempotency_key: str,
        voice_id: str | None = None,
        user_display_name: str | None = None,
        background: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> dict[str, Any]:
        return self._journey.resume_or_create_session(
            character_uid,
            chapter_uid,
            user_id=user_id,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            idempotency_key=idempotency_key,
            voice_id=voice_id,
            user_display_name=user_display_name,
            background=background,
            locale=locale,
        )

    def carryover_options(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        return self._journey.carryover_options(character_uid, chapter_uid, user_id=user_id)

    def require_owned_run(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> None:
        self._query.require_owned_run(run_id, user_id=user_id)

    def get(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> dict[str, Any]:
        return self._query.get(run_id, user_id=user_id)

    def switch_locale(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        locale: str,
        voice_id: str | None,
    ) -> dict[str, Any]:
        return self._locale.switch(run_id, user_id=user_id, locale=locale, voice_id=voice_id)

    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        return self._turns.accept_message(
            run_id,
            user_message,
            user_id=user_id,
            client_message_id=client_message_id,
            tts_client_id=tts_client_id,
        )

    def accept_opening(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        return self._turns.accept_opening(
            run_id,
            user_id=user_id,
            client_message_id=client_message_id,
            tts_client_id=tts_client_id,
        )

    def generation_events(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        after_event_id: int = 0,
    ) -> tuple[TurnOutputEvent, ...]:
        return self._query.generation_events(run_id, user_id=user_id, after_event_id=after_event_id)

    def latest_generation_job(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ):
        return self._query.latest_generation_job(run_id, user_id=user_id)

    def pending_assessment_count(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> int:
        return self._query.pending_assessment_count(run_id, user_id=user_id)

    def generation_result(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        return self._query.generation_result(
            run_id, client_message_id, user_id=user_id
        )

    def fence_generation(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str,
        target_attempt: int,
        opening: bool,
        user_text_fingerprint: str | None,
    ) -> dict[str, Any]:
        return self._query.fence_generation(
            run_id,
            client_message_id,
            user_id=user_id,
            target_attempt=target_attempt,
            opening=opening,
            user_text_fingerprint=user_text_fingerprint,
        )

    def canonical_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ):
        return self._query.canonical_generation_results(
            references,
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )

    def abandon(
        self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> dict[str, Any]:
        return self._abandon.abandon(run_id, user_id=user_id)

    def finalize(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        return self._close.finalize(
            run_id,
            user_id=user_id,
            client_action_id=client_action_id,
            tts_client_id=tts_client_id,
        )

    def end(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
    ) -> dict[str, Any]:
        return self._end.end(
            run_id,
            user_id=user_id,
            client_action_id=client_action_id,
        )

    def send_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        on_sentence: Callable[[str], None] | None = None,
        allow_terminal_route: bool = True,
    ) -> dict[str, Any]:
        return self._turns.send_message(
            run_id,
            user_message,
            user_id=user_id,
            client_message_id=client_message_id,
            on_sentence=on_sentence,
            allow_terminal_route=allow_terminal_route,
        )

    def _resolve_carryover(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ):
        return self._journey._resolve_carryover(
            character_uid, chapter_uid, from_run_id, user_id=user_id
        )


__all__ = [
    "CARRYOVER_LINEAGE_OPEN",
    "CHAPTER_LOCKED",
    "DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS",
    "DEFAULT_LOCAL_USER_ID",
    "FINAL_BARRIER_POLL_SECONDS",
    "OPEN_STATUSES",
    "RunRecord",
    "RunStore",
    "_history_from_turns",
    "_model_config_pins",
    "default_content_repository",
]
