"""Chapter runs — HTTP-facing delegation shell over application services.

`RunStore` keeps the public method signatures that `tests/test_poc_*` and
`adapters.http.app` already call. Bodies live in `application` use-case services.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_support import (
    ASSESSMENT_MODE_ENQUEUE,
    ASSESSMENT_MODE_INLINE,
    CARRYOVER_LINEAGE_OPEN,
    CHAPTER_LOCKED,
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    DEFAULT_LOCAL_USER_ID,
    FINAL_BARRIER_POLL_SECONDS,
    OPEN_STATUSES,
    PendingAssessment,
    RunRecord,
    _generation_pins,
    _model_config_pins,
    opening_line_for,
)
from relationship_quest_chat.application.run_support import (
    history_from_turns as _history_from_turns,
)
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyPolicy,
)
from relationship_quest_chat.domain.turn_output import TtsDispatchMode, TurnOutputEvent
from relationship_quest_chat.ports.chapter_run_repository import ChapterRunRepository
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource
from relationship_quest_chat.ports.turn_output import TtsClient

# adapters/http/service.py → repo root (one level deeper than the old poc_api/).
_REPO_ROOT = Path(__file__).resolve().parents[4]


def default_content_source() -> ContentDefinitionSource:
    """평가·테스트·로컬 개발의 기본 콘텐츠 source — git `data/` 트리다(D6).

    서빙은 이것을 쓰지 않는다. `app.py`가 `RQC_DATABASE_URL`이 있을 때
    `PostgresContentSource`를 명시 주입하며, 그 경로에서 파일이 열리지 않음을
    `tests/test_poc_quest_wiring.py::test_serving_reads_no_files`가 고정한다.
    """

    return FileContentSource(_REPO_ROOT / "data")


class RunStore:
    """Chapter runs over the `ChapterRunRepository` port.

    Runtime transition → port method (the port docstring's write partition):

    | 전이 | 포트 호출 |
    |---|---|
    | 일반 턴 대사 커밋 (`commit_dialogue`) | `commit_turn` |
    | assessment projection (`submit_assessment`) | `record_assessment` |
    | proposal (`begin_final_proposal`) | `begin_final` |
    | 종단 커맨드 입력 마감 (`begin_finalization`) | `begin_final` |
    | 정산 (`settle`) — 레거시 proposal 경로·`/finalize` 커맨드 경로 모두 | `record_settlement` |
    | 완료 (`complete` / `complete_without_dialogue`) | `record_completion` |

    `repository=None` builds an `InMemoryChapterRunRepository`, so a store constructed
    the old way behaves exactly as before (state lives only in this process).

    **Assessment mode** (`assessment_mode`, spec §6):

    * `"inline"` (default) — the assessor runs inside `send_message`, before it
      returns. The turn's `reaction` and the relationship axes it reports are this
      turn's.
    * `"enqueue"` — `commit_turn` writes a PENDING outbox job in the same transaction
      as the dialogue and `send_message` returns immediately. The DTO then carries **no
      `reaction`** (nothing was assessed in this call) and its `relationship` block is
      as of the last projected turn, which may lag the turn just committed
      (`debug.pendingAssessmentTurns` names the gap). A separate `assessment_worker` process
      drains the jobs; settlement waits for it at the assessment barrier
      (`ChapterClose.await_assessment_barrier`), whether it was reached by `/finalize`
      or by the legacy dialogue proposal.
    """

    def __init__(
        self,
        *,
        pipeline_factory: PipelineFactory | None = None,
        content_source: ContentDefinitionSource | None = None,
        repository: ChapterRunRepository | None = None,
        assessment_mode: str = ASSESSMENT_MODE_INLINE,
        final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
        include_debug: bool = True,
        tts: TtsClient | None = None,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
        generated_session_opening_enabled: bool = False,
    ) -> None:
        if pipeline_factory is None:
            raise RuntimeError(
                "RunStore requires a pipeline_factory — the synthetic dialogue/"
                "assessment path is removed; inject a real PipelineFactory "
                "(or a test double shaped like one)"
            )
        # D6: 기본값은 파일 adapter다. 서빙은 app.py가 pg source를 명시 주입하고,
        # `test_serving_reads_no_files`가 그 경로에서 파일이 안 열리는지 고정한다.
        repository_source = getattr(repository, "content_source", None)
        resolved_source = (
            content_source
            if content_source is not None
            else repository_source or default_content_source()
        )
        if repository is None:
            # 폴백 저장소도 같은 콘텐츠 source로 재수화해야 pin이 무력화되지 않는다.
            repository = InMemoryChapterRunRepository(content_source=resolved_source)
        else:
            bind_content_source = getattr(repository, "bind_content_source", None)
            if callable(bind_content_source):
                bind_content_source(resolved_source)
        self._app = assemble_application(
            pipeline_factory=pipeline_factory,
            content_source=resolved_source,
            repository=repository,
            assessment_mode=assessment_mode,
            final_barrier_timeout_seconds=final_barrier_timeout_seconds,
            include_debug=include_debug,
            tts=tts,
            tts_dispatch_mode=tts_dispatch_mode,
            safety_policy=safety_policy,
            generated_session_opening_enabled=generated_session_opening_enabled,
        )
        self._ctx = self._app.ctx
        self._handle = self._app.handle
        self._query = self._app.query
        self._close = self._app.close
        self._turns = self._app.turns
        self._catalog = self._app.catalog
        self._journey = self._app.journey

    @property
    def _repository(self) -> ChapterRunRepository:
        return self._ctx.repository

    @property
    def _pipeline_factory(self):
        return self._ctx.pipeline_factory

    @property
    def _content_source(self) -> ContentDefinitionSource:
        return self._ctx.content_source

    @_content_source.setter
    def _content_source(self, value: ContentDefinitionSource) -> None:
        self._ctx.content_source = value

    @property
    def _runtime(self) -> ChapterRuntime:
        return self._ctx.runtime

    @property
    def _runs(self):
        return self._ctx.runs

    @property
    def _pending_assessments(self):
        return self._ctx.pending_assessments

    @property
    def _pipelines(self):
        return self._ctx.pipelines

    def list_characters(self) -> list[dict[str, Any]]:
        return self._catalog.list_characters()

    def character_catalog(self, character_id: str) -> dict[str, Any]:
        return self._catalog.character_catalog(character_id)

    def create(
        self,
        *,
        character_id: str,
        chapter_id: str,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        playthrough_id: str | None = None,
        run_id: str | None = None,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        voice_set: str | None = None,
        user_display_name: str | None = None,
        opening_line: str | None = None,
    ) -> dict[str, Any]:
        return self._journey.create(
            character_id=character_id,
            chapter_id=chapter_id,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            playthrough_id=playthrough_id,
            run_id=run_id,
            user_id=user_id,
            voice_set=voice_set,
            user_display_name=user_display_name,
            opening_line=opening_line,
        )

    def character_journey(
        self,
        character_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        return self._journey.character_journey(character_id, user_id=user_id)

    def resume_or_create_session(
        self,
        character_id: str,
        chapter_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        idempotency_key: str,
        voice_set: str | None = None,
        user_display_name: str | None = None,
        opening_line: str | None = None,
    ) -> dict[str, Any]:
        return self._journey.resume_or_create_session(
            character_id,
            chapter_id,
            user_id=user_id,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            idempotency_key=idempotency_key,
            voice_set=voice_set,
            user_display_name=user_display_name,
            opening_line=opening_line,
        )

    def carryover_options(
        self,
        character_id: str,
        chapter_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        return self._journey.carryover_options(
            character_id, chapter_id, user_id=user_id
        )

    def playthrough_history(
        self,
        *,
        user_id: str,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        return self._journey.playthrough_history(
            user_id=user_id, limit=limit, cursor=cursor
        )

    def playthrough_runs(
        self,
        playthrough_id: str,
        *,
        user_id: str,
    ) -> dict[str, Any]:
        return self._journey.playthrough_runs(playthrough_id, user_id=user_id)

    def get(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> dict[str, Any]:
        return self._query.get(run_id, user_id=user_id)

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
        return self._query.generation_events(
            run_id, user_id=user_id, after_event_id=after_event_id
        )

    def latest_generation_job(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ):
        return self._query.latest_generation_job(run_id, user_id=user_id)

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

    def _quest(self, character_id: str):
        return self._handle.quest(character_id)

    def _resolve_carryover(
        self,
        character_id: str,
        chapter_id: str,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ):
        return self._journey._resolve_carryover(
            character_id, chapter_id, from_run_id, user_id=user_id
        )


__all__ = [
    "ASSESSMENT_MODE_ENQUEUE",
    "ASSESSMENT_MODE_INLINE",
    "CARRYOVER_LINEAGE_OPEN",
    "CHAPTER_LOCKED",
    "DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS",
    "DEFAULT_LOCAL_USER_ID",
    "FINAL_BARRIER_POLL_SECONDS",
    "OPEN_STATUSES",
    "PendingAssessment",
    "RunRecord",
    "RunStore",
    "_generation_pins",
    "_history_from_turns",
    "_model_config_pins",
    "default_content_source",
    "opening_line_for",
]
