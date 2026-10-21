"""Stream normal character dialogue for a generation job.

TTS and media consume the spoken sentences. Assessment is a separate worker and
is not invoked here.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Protocol

from relationship_quest_chat.application.assessment_input import lineage_archives_for
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    DialogueCompleted,
    DialogueDraft,
)
from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.pipeline_cache import LruCache
from relationship_quest_chat.application.run_support import (
    dialogue_mood,
    history_with_opening,
    mood_from_turn_reasons,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.prompting.observation import ObservationItem
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, OpeningPromptInput
from relationship_quest_chat.domain.run_execution import RunExecutionState
from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    TextSegment,
    character_text_segments,
)
from relationship_quest_chat.ports.author import ProviderTextTelemetry
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    ChapterRunRepository,
    PersistedRun,
    validate_run_content_bundle,
)


def _meeting_context(raw: str | None) -> MeetingContext | None:
    if raw is None:
        return None
    try:
        return MeetingContext(raw)
    except ValueError:
        return None


def _spoken(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True, slots=True)
class GeneratedTurnText:
    """Validated spoken text plus the snapshot the repository must receive.

    `persist_before` and `snapshot` are identical here; both names make the repository
    diff boundary explicit to the normal-turn and opening projection methods.

    `draft_reconciliation_required` is true when validation repaired or otherwise
    replaced text that may already have been published as a draft. Callers must then
    reset the draft before exposing the authoritative committed text.
    """

    segments: tuple[TextSegment, ...]
    dialogue: str
    snapshot: ChapterSnapshot | None
    persist_before: ChapterSnapshot | None
    state_version: int
    provider_telemetry: ProviderTextTelemetry | None = None
    draft_reconciliation_required: bool = False
    execution_state: RunExecutionState | None = None


class _AsyncCallRunner(Protocol):
    async def run(self, operation: Callable, *args: object, **kwargs: object) -> object: ...


#: 사용자 발화 없이 카메라에 보인 행동에 캐릭터가 먼저 건네는 한마디(aside)의 사용자 자리 문구.
#: 대화 기록에 남지 않는다 — 이번 생성 프롬프트에만 쓴다.
ASIDE_CUES = {
    "ko": (
        "[사용자는 아무 말도 하지 않았다. 카메라 관찰에 보인 행동을 알아채고, "
        "네가 먼저 아주 짧게 한두 마디로 반응한다. 질문을 길게 이어가지 않는다.]"
    ),
    "en": (
        "[The user said nothing. Notice the action in the camera observation and "
        "react to it first, very briefly, in a line or two. Do not launch into long questions.]"
    ),
    "ja": (
        "[ユーザーは何も言っていない。カメラ観察に見えた行動に気づき、"
        "あなたから先にごく短く一言二言で反応する。長い質問は続けない。]"
    ),
    "hi": (
        "[उपयोगकर्ता ने कुछ नहीं कहा। कैमरा अवलोकन में दिखी हरकत को पहचानो और "
        "पहले खुद बहुत छोटे में एक-दो बात कहकर प्रतिक्रिया दो। लंबे सवाल मत पूछो।]"
    ),
    "es": (
        "[El usuario no dijo nada. Fíjate en la acción que se ve en la observación de cámara y "
        "reacciona tú primero, muy brevemente, en una o dos frases. No sigas con preguntas largas.]"
    ),
}


@dataclass(frozen=True, slots=True)
class GeneratedAside:
    dialogue: str
    segments: tuple[TextSegment, ...]


class PipelineTextGenerator:
    """Adapter: `generate_dialogue(on_sentence=...)` → generation-worker segments."""

    def __init__(
        self,
        repository: ChapterRunRepository,
        pipeline_factory: PipelineFactory,
        call_runner: _AsyncCallRunner | None = None,
    ) -> None:
        self._repository = repository
        self._pipeline_factory = pipeline_factory
        self._call_runner = call_runner
        self._pipelines: LruCache[tuple[object, ...], ChapterModelPipeline] = LruCache()

    async def stream(
        self,
        job: GenerationJob,
        *,
        observation: tuple[ObservationItem, ...] = (),
    ) -> AsyncIterator[str | GeneratedTurnText]:
        """`observation`은 이번 턴 프롬프트에만 들어간다. job·대화 행·평가로 흐르지 않는다."""

        execution_state = None
        if getattr(self._repository, "execution_state_enabled", False):
            if self._call_runner is not None:
                execution_state, pipeline, persona, prompt_input = await self._call_runner.run(
                    self._prepare_execution, job, observation=observation
                )
            else:
                execution_state, pipeline, persona, prompt_input = await asyncio.to_thread(
                    self._prepare_execution, job, observation=observation
                )
            snapshot = None
            state_version = execution_state.state_version
        else:
            persisted, archives, pipeline, persona = await self._prepare_async(job)
            snapshot = persisted.snapshot
            state_version = persisted.state_version
            prompt_input = DialoguePromptInput(
                chapter_key=snapshot.contract.chapter_key,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_with_opening(snapshot),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._user_display_name(persisted),
                mood=dialogue_mood(snapshot),
                observation=observation,
                observation_locale=persisted.locale,
            )
        completed = None
        async with aclosing(
            pipeline.stream_dialogue(persona=persona, prompt_input=prompt_input)
        ) as stream:
            async for event in stream:
                if isinstance(event, DialogueDraft):
                    yield event.text
                elif isinstance(event, DialogueCompleted):
                    completed = event.generated
        if completed is None:
            raise ValueError("dialogue pipeline ended without a completed result")
        dialogue = completed.dialogue.strip()
        yield GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=state_version,
            execution_state=execution_state,
            provider_telemetry=_provider_telemetry(completed.completion),
        )

    async def stream_opening(self, job: GenerationJob) -> AsyncIterator[str | GeneratedTurnText]:
        """Stream a validated turn-zero opening without fabricating a user message."""

        persisted, archives, pipeline, persona = await self._prepare_async(job)
        snapshot = persisted.snapshot
        completed = None
        async with aclosing(
            pipeline.stream_opening(
                persona=persona,
                prompt_input=self._opening_prompt_input(persisted, archives),
            )
        ) as stream:
            async for event in stream:
                if isinstance(event, DialogueDraft):
                    yield event.text
                elif isinstance(event, DialogueCompleted):
                    completed = event.generated
        if completed is None:
            raise ValueError("opening pipeline ended without a completed result")
        dialogue = completed.dialogue.strip()
        yield GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=_provider_telemetry(completed.completion),
            draft_reconciliation_required=bool(getattr(completed, "repaired", False)),
        )

    def _prepare_execution(
        self,
        job: GenerationJob,
        *,
        observation: tuple[ObservationItem, ...] = (),
    ):
        from relationship_quest_chat.ports.chapter_run_repository import StaleGenerationClaim

        state = self._repository.load_execution_for_generation(job)
        if state.used_turns + 1 != job.turn_no:
            raise StaleGenerationClaim("generation prompt boundary changed")
        return self._execution_prompt(state, job.user_text, observation)

    def generate_aside(
        self,
        run_id: str,
        *,
        owner_id: str,
        observation: tuple[ObservationItem, ...],
    ) -> GeneratedAside:
        """사용자 발화 없이 관찰된 행동에 먼저 건네는 한마디. 아무것도 저장하지 않는다.

        턴을 쓰지 않고 대화 기록·평가·정산에 남지 않는다. Platform API 가 결과를 저장해 두었다가
        다음 턴 관찰의 `asides` 로 다시 보내면 그 턴 프롬프트에 '이미 반응했음'으로 들어간다.
        """

        from relationship_quest_chat.application.errors import ChapterNotActive
        from relationship_quest_chat.domain.chapter.models import ChapterStatus

        if getattr(self._repository, "execution_state_enabled", False):
            state = self._repository.load_execution(run_id, owner_id)
            if (
                state.status is not ChapterStatus.ACTIVE
                or state.admission_closed
                or (state.turn_limit is not None and state.used_turns >= state.turn_limit)
            ):
                raise ChapterNotActive("aside needs an active run with turns left")
            cue = ASIDE_CUES.get(state.locale, ASIDE_CUES["ko"])
            _state, pipeline, persona, prompt_input = self._execution_prompt(
                state, cue, observation
            )
        else:
            persisted, archives, pipeline, persona = self._prepare_run(run_id)
            snapshot = persisted.snapshot
            if snapshot.status is not ChapterStatus.ACTIVE:
                raise ChapterNotActive("aside needs an active run")
            locale = getattr(persisted, "locale", None) or "ko"
            prompt_input = DialoguePromptInput(
                chapter_key=snapshot.contract.chapter_key,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_with_opening(snapshot),
                current_user_message=ASIDE_CUES.get(locale, ASIDE_CUES["ko"]),
                prior_chapter_transcripts=archives,
                user_display_name=self._user_display_name(persisted),
                mood=dialogue_mood(snapshot),
                observation=observation,
                observation_locale=locale,
            )
        generated = pipeline.generate_dialogue(persona=persona, prompt_input=prompt_input)
        dialogue = generated.dialogue.strip()
        return GeneratedAside(dialogue=dialogue, segments=character_text_segments(dialogue))

    def _execution_prompt(
        self,
        state: RunExecutionState,
        user_text: str,
        observation: tuple[ObservationItem, ...],
    ):
        from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

        def pinned(selected):
            # run 이 pin 한 ref 그대로 읽는다. 캐릭터·챕터 UID 로 다시 고르면(run_content)
            # 언어를 다시 정해야 하고, 그 기본값(ko)이 en·ja·hi·es run 의 pin 과 어긋나
            # "stored reference 와 다르다"로 매 턴 실패했다. ref 는 언어까지 품은 정본이다.
            content = self._repository.content_repository.pinned_run_content(
                selected.content_ref
            )
            validate_run_content_bundle(
                character_uid=selected.character_uid,
                chapter_uid=selected.chapter_uid,
                content=content,
            )
            if content.ref != selected.content_ref:
                raise ContentReleaseInvalid(
                    "pinned execution content differs from stored reference"
                )
            return content

        content = pinned(state)
        history = []
        if state.opening_dialogue:
            history.append(ChatMessage(ChatRole.ASSISTANT, state.opening_dialogue))
        expected_turn = 1
        for page in self._repository.read_dialogue_pages(
            state.run_id, user_id=state.owner_id, through_turn=state.used_turns
        ):
            for row in page:
                if row.route != "NORMAL" or row.turn_no != expected_turn:
                    raise ChapterRepositoryError("generation prompt dialogue is not contiguous")
                history.extend(
                    (
                        ChatMessage(ChatRole.USER, row.user_message),
                        ChatMessage(ChatRole.ASSISTANT, row.character_dialogue),
                    )
                )
                expected_turn += 1
        if expected_turn - 1 != state.used_turns:
            raise ChapterRepositoryError("generation prompt dialogue is incomplete")
        archives, seen = [], set()
        ancestor_id = state.carryover_from_run_id
        while ancestor_id is not None:
            if ancestor_id in seen:
                raise ValueError(f"carryover lineage has a cycle at {ancestor_id}")
            seen.add(ancestor_id)
            ancestor = self._repository.load_execution(ancestor_id, state.owner_id)
            archives.append(self._repository.read_dialogue_archive(ancestor, pinned(ancestor)))
            ancestor_id = ancestor.carryover_from_run_id
        prompt_input = DialoguePromptInput(
            chapter_key=content.chapter.contract.chapter_key,
            scene_key=content.chapter.contract.scene_key,
            meeting_context=_meeting_context(state.meeting_context),
            history=tuple(history),
            current_user_message=user_text,
            prior_chapter_transcripts=tuple(reversed(archives)),
            user_display_name=state.user_display_name or self._pipeline_factory.user_display_name,
            mood=self._execution_mood(state, content),
            observation=observation,
            observation_locale=state.locale,
        )
        return (
            state,
            self._pipeline_for_content(content, state.background),
            content.character.persona,
            prompt_input,
        )

    def _execution_mood(self, state, content):
        """실행 상태 경로의 지금 마음.

        지금 마음을 쓰지 않는 run(관계 설정 v2를 pin한 옛 run)과 게이트 없는 챕터는 이유
        코드를 읽지 않는다. 쓰이지 않을 값을 위해 매 턴 DB를 한 번 더 읽지 않기 위해서다.
        """
        profile = content.chapter.relationship_profile
        if profile.mood_range is None or not profile.mood_range.complete:
            return None
        contract = content.chapter.contract
        if contract.gate_table is None or contract.gate_table.affinity is None:
            return None
        if contract.gate_table.affinity.rules_version == "affinity-rules-v2":
            turns = self._repository.read_turn_affinity_inputs(
                state.run_id, through_turn=state.assessed_through_turn
            )
        else:
            turns = self._repository.read_turn_reason_codes(
                state.run_id, through_turn=state.assessed_through_turn
            )
        return mood_from_turn_reasons(contract, state.run_id, turns)

    async def _prepare_async(self, job: GenerationJob):
        if self._call_runner is not None:
            return await self._call_runner.run(self._prepare, job)
        return await asyncio.to_thread(self._prepare, job)

    def _prepare(self, job: GenerationJob):
        return self._prepare_run(job.run_id)

    def _prepare_run(self, run_id: str):
        persisted = self._repository.load_run(run_id)
        try:
            validate_run_content_bundle(
                character_uid=persisted.character_uid,
                chapter_uid=persisted.chapter_uid,
                content=persisted.content,
            )
            if (
                persisted.content.chapter.contract.chapter_key
                != persisted.snapshot.contract.chapter_key
            ):
                raise ChapterRepositoryError("run content contract differs from snapshot")
        except ChapterRepositoryError as exc:
            raise ContentReleaseInvalid("pinned run content is invalid") from exc
        archives = self._prior_archives(persisted)
        try:
            pipeline = self._pipeline_for(persisted)
        except (KeyError, TypeError, ValueError) as exc:
            raise ContentReleaseInvalid("pinned run content is invalid") from exc
        persona = persisted.content.character.persona
        return persisted, archives, pipeline, persona

    def _user_display_name(self, persisted) -> str:
        """이 run 에서 캐릭터가 부를 사용자 이름.

        run 생성 요청이 실어 온 값을 쓰고, 없으면 예전 상수로 떨어진다. 상수는 사용자
        프로필 조회가 없던 시절의 대역이라 누가 대화하든 같은 이름이었다 — 값을 보내는
        클라이언트부터 실제 이름으로 불린다.
        """
        return getattr(persisted, "user_display_name", None) or (
            self._pipeline_factory.user_display_name
        )

    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> GeneratedTurnText:
        persisted, archives, pipeline, persona = self._prepare(job)
        snapshot = persisted.snapshot
        segments: list[TextSegment] = []

        def emit(sentence: str) -> None:
            text = sentence.strip()
            if not text:
                return
            segment = TextSegment(f"character-{len(segments)}", text)
            segments.append(segment)
            if on_sentence is not None:
                on_sentence(segment)

        generated = pipeline.generate_dialogue(
            persona=persona,
            prompt_input=DialoguePromptInput(
                chapter_key=snapshot.contract.chapter_key,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_with_opening(snapshot),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._user_display_name(persisted),
                mood=dialogue_mood(snapshot),
            ),
            on_sentence=emit,
            on_text_delta=on_text_delta,
        )
        provider_telemetry = _provider_telemetry(getattr(generated, "completion", None))
        validated = generated.dialogue.strip()
        if not segments:
            for segment in character_text_segments(validated):
                segments.append(segment)
                if on_sentence is not None:
                    on_sentence(segment)
            spoken_segments = tuple(segments)
        elif _spoken(" ".join(segment.text for segment in segments)) == _spoken(validated):
            spoken_segments = tuple(segments)
        else:
            # Inner writer repair discarded the streamed prefix. TTS may already have
            # started on those accepts; the worker reconciles against this return value.
            spoken_segments = character_text_segments(validated)
        return GeneratedTurnText(
            segments=spoken_segments,
            dialogue=validated,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=provider_telemetry,
        )

    def generate_opening(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> GeneratedTurnText:
        """Generate a validated turn-zero opening from chapter context only."""

        persisted, archives, pipeline, persona = self._prepare(job)
        snapshot = persisted.snapshot
        generated = pipeline.generate_opening(
            persona=persona,
            prompt_input=self._opening_prompt_input(persisted, archives),
            on_sentence=(
                None
                if on_sentence is None
                else lambda sentence: on_sentence(TextSegment("character-0", sentence.strip()))
            ),
            on_text_delta=on_text_delta,
        )
        dialogue = generated.dialogue.strip()
        return GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=_provider_telemetry(getattr(generated, "completion", None)),
            draft_reconciliation_required=bool(getattr(generated, "repaired", False)),
        )

    def _opening_prompt_input(
        self,
        persisted: PersistedRun,
        archives: tuple[ChapterDialogueArchive, ...],
    ) -> OpeningPromptInput:
        snapshot = persisted.snapshot
        return OpeningPromptInput(
            chapter_key=snapshot.contract.chapter_key,
            scene_key=snapshot.contract.scene_key,
            meeting_context=_meeting_context(persisted.meeting_context),
            prior_chapter_transcripts=archives,
            user_display_name=self._user_display_name(persisted),
        )

    def _pipeline_for(self, persisted: PersistedRun):
        """콘텐츠 버전 + 배경당 파이프라인 하나.

        키에 계보를 넣지 않는다 — 아카이브 digest는 사용자마다 달라서 키에 들어가면 캐시가
        사용자별로 갈리고, 그 키를 만들려고 매 턴 전사 전체를 해시하게 된다.
        """

        return self._pipeline_for_content(persisted.content, persisted.background)

    def _pipeline_for_content(self, content, background):
        ref = content.ref
        key = (
            ref.character_version_id,
            ref.chapter_version_id,
            ref.generation_profile_version_id,
            background,
        )
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            pipeline = self._pipeline_factory.make(
                content=content,
                background=background,
            )
            self._pipelines[key] = pipeline
        return pipeline

    def _prior_archives(self, persisted: PersistedRun) -> tuple[ChapterDialogueArchive, ...]:
        return lineage_archives_for(self._repository, persisted)


def _provider_telemetry(completion: object) -> ProviderTextTelemetry | None:
    values = (
        getattr(completion, "provider", None),
        getattr(completion, "endpoint", None),
        getattr(completion, "time_to_first_token_ms", None),
        getattr(completion, "provider_latency_ms", None),
        getattr(completion, "chunk_count", None),
    )
    if any(value is None for value in values):
        return None
    return ProviderTextTelemetry(
        provider=values[0],
        endpoint=values[1],
        ttft_ms=values[2],
        latency_ms=values[3],
        chunk_count=values[4],
    )
