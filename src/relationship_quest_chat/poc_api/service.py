"""POC chapter runs — real SplitChapterRuntime + real split pipeline, persisted
through the `SplitRunRepository` port.

`PocRunStore` owns no run state of its own anymore: every request loads the run's
`SplitChapterSnapshot` from the repository, and every runtime transition is written
back through the port method that owns it (the table in `PocRunStore`'s docstring).
`RunRecord` survives as a **process-local handle** over that persisted state — it
carries only what must not (or cannot) be stored: the live provider pipeline, the
resolved persona, the reconstructed lineage archives, and the request-scoped axes
baseline. Swap the repository for the PostgreSQL adapter and runs outlive the process.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import inspect
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import (
    InMemorySplitRunRepository,
)
from relationship_quest_chat.application.split_generation import (
    SplitModelPipeline,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitChapterSnapshot,
    SplitRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    ChapterStatus,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.module_registry import (
    CHAPTER_OPENING_LINE,
    UnknownChapterModule,
    chapter_module,
)
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
)
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    chapter_assets_for_chapter,
    list_quests,
    resolve_chapter_assets,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    _r5_prompt_version_for,
)
from relationship_quest_chat.domain.quest.models import (
    QuestChapterBinding,
    QuestSpec,
    QuestSpecError,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    GenerationStatus,
    TurnOutputEvent,
    public_generation_status,
)
from relationship_quest_chat.poc_api.chapters import chapter_spec
from relationship_quest_chat.poc_api.generation import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    PocPipelineFactory,
)
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)
from relationship_quest_chat.ports.split_run_repository import (
    GenerationInProgress,
    NewRun,
    OpenRunExists,
    PersistedRun,
    SplitRepositoryError,
    SplitRunRepository,
    UnknownRun,
)

# 한 quest session이 동시에 가질 수 있는 열린 run은 하나뿐이다 — 스키마의
# `uq_chapter_runs_open` 부분 유니크 인덱스 술어와 같은 집합.
OPEN_STATUSES = frozenset({ChapterStatus.ACTIVE, ChapterStatus.RESOLVING})
_ACTIVE_GENERATION_STATUSES = frozenset(
    {
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
    }
)

# 계보가 이미 열린 run에 점유돼 있을 때의 단일 메시지. 저장소의 `OpenRunExists`는
# RuntimeError라 app.py에서 503(PROVIDER_UNCONFIGURED)으로 잘못 분류되므로, 이 조건은
# 반드시 도메인 오류(ValueError → 400)로 바꿔서 내보낸다.
CARRYOVER_LINEAGE_OPEN = "carryover lineage already has an open run"

# 후속 챕터는 선행 PASS가 있을 때만 연다. carryover를 고르지 않은 「기억 없이
# 시작」도 이 문을 통과해야 한다 — 잠금은 기억 부착이 아니라 선행 클리어다.
CHAPTER_LOCKED = "chapter is locked: required predecessors have not been cleared"

# The owner a request is attributed to when it carries no identity. The POC has no
# gateway to fill `X-User-Id` (spec §2 assumes one), so app.py resolves a missing header
# to this fixed local user and every store entry point defaults its `user_id` to it —
# which is also what keeps every pre-identity call site (tests, scripts) working
# unchanged. Runs created before this task were stored under exactly this id.
DEFAULT_POC_USER_ID = "local-dev-user"

ASSESSMENT_MODE_INLINE = "inline"
ASSESSMENT_MODE_ENQUEUE = "enqueue"

# Final-proposal assessment barrier (spec §6). Only enqueue mode ever waits: inline
# mode has already projected every turn by the time a proposal is routed.
DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS = 10.0
FINAL_BARRIER_POLL_SECONDS = 0.25

# The POC's fixed r5 wire: `PocPipelineFactory` compiles every prompt with
# `SplitPromptCompiler(writer_register="v2")` and the default assessor vocabulary.
# The two knobs are handed to the compiler's own version resolver below rather than
# re-typing the resulting names here — a run's stored pin cannot drift from the wire
# that actually compiled its prompts.
POC_WRITER_REGISTER = "v2"
POC_ASSESSOR_VOCABULARY = "v2"

# quest-v1 compatibility defaults. quest-v2 takes all three revisions from its pinned
# split prompt bundle.
POC_MODEL_CONFIGS: dict[str, str] = {
    "dialogue": DIALOGUE_MODEL_CONFIG_VERSION,
    "assessor": ASSESSOR_MODEL_CONFIG_VERSION,
    "final": FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
}


class PocGenerationFailure(RuntimeError):
    """A split-pipeline call exhausted its one-shot repair and stayed invalid.

    `stage` names which role failed (`"DIALOGUE"` | `"ASSESSMENT"` |
    `"ASSESSMENT_PERSISTENCE"` | `"FINAL_DIALOGUE"`) and `turn_unchanged` tells the
    caller whether anything was committed to the run's transcript before the failure —
    `True` for a dialogue-stage failure (nothing committed), `False` for an
    assessment-stage failure (the dialogue turn is already committed; the store now
    holds a `PendingAssessment` for the run, retried on the next `send_message`).

    `ASSESSMENT_PERSISTENCE` is the storage half of the same window: the provider
    answered but the write failed. It is a `SplitRepositoryError` underneath and would
    otherwise surface as a 400 that claims `turnUnchanged: true` — false, since the turn
    is durable. It carries the same recovery as `ASSESSMENT` (pending marker + retry).
    """

    def __init__(self, *, stage: str, turn_unchanged: bool) -> None:
        self.stage = stage
        self.turn_unchanged = turn_unchanged
        super().__init__(
            f"POC split generation failed at stage={stage} (turn_unchanged={turn_unchanged})"
        )


class PocFinalBarrierTimeout(RuntimeError):
    """An assessment barrier gave up waiting for the outbox worker.

    Spec §6's barrier discipline (and CLAUDE.md §9.4's older pitfall): when the
    assessments a decision depends on have not landed, the decision is **not** made
    from an estimated state.

    `turn_unchanged` says what the client's message did before the wait, and the two
    barriers differ:

    * final proposal (default, `False`) — the proposal is already durable and the run
      stays RESOLVING, so a re-request resumes at the barrier rather than re-consuming
      the proposal;
    * beat resolution (`True`) — nothing was committed and the beat was deliberately
      **not** pinned (pinning is forward-only, so pinning on a lagging projection would
      permanently discard the user's selection). The same message may simply be sent
      again.
    """

    def __init__(
        self,
        *,
        run_id: str,
        cutoff_turn: int,
        assessed_through_turn: int,
        waited_seconds: float,
        turn_unchanged: bool = False,
    ) -> None:
        self.run_id = run_id
        self.cutoff_turn = cutoff_turn
        self.assessed_through_turn = assessed_through_turn
        self.waited_seconds = waited_seconds
        self.turn_unchanged = turn_unchanged
        super().__init__(
            f"assessment barrier timed out for {run_id} after {waited_seconds:.1f}s "
            f"(assessed through {assessed_through_turn}, cutoff {cutoff_turn})"
        )


@dataclass(frozen=True, slots=True)
class PendingAssessment:
    """A committed dialogue turn whose assessment call failed and still needs a
    retry — consumed and cleared on the run's next `send_message`."""

    turn_no: int
    user_message: str
    character_dialogue: str


@dataclass
class RunRecord:
    """A process-local handle over one persisted run.

    Everything here is either rebuilt from `character_id`/`chapter_id` (pipeline,
    persona), reconstructed from the repository (snapshot, lineage archives), or
    deliberately not persisted (`prev_axes`). Losing the whole dict costs nothing but
    a rebuild — `_record` re-creates any entry from `repository.load_run`.
    """

    run_id: str
    character_id: str
    chapter_id: str
    quest_session_id: str
    # Authoritative copy lives in the repository; this field is the value loaded for
    # the current request, advanced in step with each successful port write.
    snapshot: SplitChapterSnapshot
    # Required (no default) so every construction site — app and test — states its
    # pipeline explicitly; carryover-bookkeeping-only fabricated records may pass
    # `pipeline=None` since they never reach `send_message`.
    pipeline: SplitModelPipeline | None
    persona: PersonaSpecV5
    meeting_context: MeetingContext | None
    # The run's owner, as persisted in `chapter_runs.user_id`. Held here so the
    # process-local cache can be filtered by owner too — `_record`'s fallback and
    # `_records_for` both read `_runs` directly, and without this a second user could be
    # handed a cached record the repository would have hidden. Defaulted (rather than
    # required) for the same backward-compatibility reason the store's `user_id`
    # parameters are: a hand-built bookkeeping record belongs to the local user.
    user_id: str = DEFAULT_POC_USER_ID
    prev_axes: dict[str, int] = field(default_factory=dict)
    # Lineage (계보): the PASS archives of chapters this run's quest session already
    # completed, and — once this run itself completes with PASS — its own archive.
    # Neither is stored: both are pure projections of the runs' own transcripts
    # (`build_successful_chapter_archive`), rebuilt when a record is rehydrated.
    prior_archives: tuple[ChapterDialogueArchive, ...] = ()
    pass_archive: ChapterDialogueArchive | None = None
    carryover_from_run_id: str | None = None
    # `chapter_runs.state_version` as of the last load/write — passed back as
    # `expected_state_version` on the next transition (optimistic lock).
    state_version: int = 0
    # Present for quest-v2 runs. It carries only immutable resolved definitions and
    # lets routing/final dialogue use the same pinned activity and prompt bundle.
    chapter_content: ResolvedChapterContent | None = None
    character_display_name: str | None = None

    @property
    def pending_final(self) -> bool:
        """Whether a committed final proposal is still missing its character line.

        Derived, not stored, and covers **both** ways the terminal turn can stop
        halfway, because the proposal must never be resubmitted either way:

        * settlement written, `generate_final_dialogue` failed — the common case;
        * settlement NOT written, because `begin_final` and `record_settlement` are two
          atomic writes and the second one failed. Without this, such a run has a
          proposal but no settlement, is no longer ACTIVE, and every later message
          answers `CHAPTER_NOT_ACTIVE` forever.

        Either way the next `send_message` (with ANY message) resumes through
        `_retry_final`, which settles first when the settlement is the missing piece.
        Because this reads the persisted snapshot, a restarted process resumes too.
        """

        snapshot = self.snapshot
        if snapshot is None:  # carryover-bookkeeping-only record
            return False
        return (
            snapshot.status is ChapterStatus.RESOLVING
            and snapshot.final_proposal is not None
            and snapshot.final_character_dialogue is None
        )

    @property
    def pending_no_proposal_settlement(self) -> bool:
        """Whether an exhausted, proposal-less chapter is still missing its settlement.

        The sibling of `pending_final` for the 15-turn path: `commit_turn` persists the
        turn-limit `ACTIVE → RESOLVING` transition, and `record_settlement` is a second
        write. If that second write fails, the run is RESOLVING with neither a proposal
        nor a settlement — `pending_final` is False (it needs a proposal) and the run is
        no longer ACTIVE, so without this every later message answers
        `CHAPTER_NOT_ACTIVE` forever.

        Recovery is deterministic: the no-proposal `settle` reads only committed state
        (ledgers, cutoff = the exhausted turn budget) and sets COMPLETED directly — no
        final dialogue is involved.
        """

        snapshot = self.snapshot
        if snapshot is None:  # carryover-bookkeeping-only record
            return False
        return (
            snapshot.status is ChapterStatus.RESOLVING
            and snapshot.final_proposal is None
            and snapshot.settlement is None
        )


def opening_line_for(chapter_id: str) -> str:
    """Session-start greeting for a chapter.

    Registered modules own their line; content-only chapterIds (no code module)
    fall back to the shared ``CHAPTER_OPENING_LINE`` so create does not require
    a registry entry.
    """

    try:
        return chapter_module(chapter_id).opening_line
    except UnknownChapterModule:
        return CHAPTER_OPENING_LINE


class PocRunStore:
    """Chapter runs over the `SplitRunRepository` port.

    Runtime transition → port method (the port docstring's write partition):

    | 전이 | 포트 호출 |
    |---|---|
    | 일반 턴 대사 커밋 (`commit_dialogue`) | `commit_turn` |
    | assessment projection (`submit_assessment`) | `record_assessment` |
    | proposal (`begin_final_proposal`) | `begin_final` |
    | 정산 (`settle`) — proposal 경로·15턴 무제안 경로 모두 | `record_settlement` |
    | 완료 (`complete`) | `record_completion` |

    `repository=None` builds an `InMemorySplitRunRepository`, so a store constructed
    the old way behaves exactly as before (state lives only in this process).

    **Assessment mode** (`assessment_mode`, spec §6):

    * `"inline"` (default) — the assessor runs inside `send_message`, before it
      returns. The turn's `reaction` and the relationship axes it reports are this
      turn's.
    * `"enqueue"` — `commit_turn` writes a PENDING outbox job in the same transaction
      as the dialogue and `send_message` returns immediately. The DTO then carries **no
      `reaction`** (nothing was assessed in this call) and its `relationship` block is
      as of the last projected turn, which may lag the turn just committed
      (`debug.pendingAssessmentTurns` names the gap). A separate `chat_worker` process
      drains the jobs; the terminal proposal waits for it at the assessment barrier
      (`_await_assessment_barrier`).
    """

    def __init__(
        self,
        *,
        pipeline_factory: PocPipelineFactory | None = None,
        content_source: ContentDefinitionSource | None = None,
        repository: SplitRunRepository | None = None,
        assessment_mode: str = ASSESSMENT_MODE_INLINE,
        final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
        include_debug: bool = True,
    ) -> None:
        if pipeline_factory is None:
            raise RuntimeError(
                "PocRunStore requires a pipeline_factory — the synthetic dialogue/"
                "assessment path is removed; inject a real PocPipelineFactory "
                "(or a test double shaped like one)"
            )
        if assessment_mode not in {ASSESSMENT_MODE_INLINE, ASSESSMENT_MODE_ENQUEUE}:
            raise ValueError(f"unknown assessment mode: {assessment_mode}")
        self._pipeline_factory = pipeline_factory
        # D6: 기본값은 파일 adapter다. 서빙은 app.py가 pg source를 명시 주입하고,
        # `test_serving_reads_no_files`가 그 경로에서 파일이 안 열리는지 고정한다.
        repository_source = getattr(repository, "content_source", None)
        self._content_source = (
            content_source
            if content_source is not None
            else repository_source or default_content_source()
        )
        self._assessment_mode = assessment_mode
        self._final_barrier_timeout_seconds = final_barrier_timeout_seconds
        self._include_debug = include_debug
        if repository is None:
            # 폴백 저장소도 같은 콘텐츠 source로 재수화해야 pin이 무력화되지 않는다.
            repository = InMemorySplitRunRepository(content_source=self._content_source)
        else:
            bind_content_source = getattr(repository, "bind_content_source", None)
            if callable(bind_content_source):
                bind_content_source(self._content_source)
        self._repository = repository
        self._runtime = SplitChapterRuntime()
        self._ch1_router = FinalProposalRouter()
        # Process-local caches only — see `RunRecord` and `_pending_assessments`.
        self._runs: dict[str, RunRecord] = {}
        # 키에 세 revision이 들어간다(§9.3): pointer 이동 전후에 만들어진 두 run이
        # 같은 파이프라인을 공유하면 run 행의 pin이 무력화된다.
        self._pipelines: dict[tuple[Any, ...], SplitModelPipeline] = {}
        # A committed dialogue turn whose inline assessment call failed, keyed by run.
        # Deliberately NOT persisted (spec §3's "잃어버려도 되는 상태"): a restart drops
        # the retry, and that turn's assessment is then lost for good. **Inline mode
        # only** — that exact defect class is what the durable assessment outbox
        # removes, so in enqueue mode this dict stays empty and the jobs table owns
        # every retry (`AssessmentWorker`'s backoff/attempts).
        self._pending_assessments: dict[str, PendingAssessment] = {}

    def list_characters(self) -> list[dict[str, Any]]:
        """`GET /v1/characters`의 본문 — quest 정의(콘텐츠) × 챕터 모듈 registry(코드).

        소유권이 갈린다. 캐릭터 표시 문구와 **챕터 순서·`number`**는 quest가, 챕터 메타는
        모듈이 소유한다(`number`는 quest `chapters` 배열의 1-기반 인덱스이므로 모듈에
        없다). 정렬은 `list_quests()`가 이미 확정한 것을 그대로 쓴다 — 여기서 다시
        정렬하면 정본이 둘이 된다.

        해석 실패는 삼키지 않는다. quest pointer가 가리키는 정의를 못 읽거나 챕터 모듈이
        없으면 그 캐릭터만 빼는 대신 예외가 그대로 올라가 라우트에서 500이 된다 —
        publish 검증(§6.2)을 통과한 상태에서는 성립할 수 없는 조건이라 조용히 감추면
        "왜 안 보이지"가 어디서도 관측되지 않는다.
        """

        return [self._catalog_entry(quest) for quest in list_quests(self._content_source)]

    def character_catalog(self, character_id: str) -> dict[str, Any]:
        """`GET /v1/characters/{characterId}` — 그 캐릭터 quest pointer와 챕터만 해석한다."""

        quest, _ = self._quest_with_release(character_id)
        return self._catalog_entry(quest)

    def _catalog_entry(self, quest: QuestSpec) -> dict[str, Any]:
        chapters: list[dict[str, Any]] = []
        for number, binding in enumerate(quest.chapters, start=1):
            resolved = (
                resolve_quest_chapter(self._content_source, quest, binding.chapter_id)
                if binding.chapter_revision is not None
                else None
            )
            module = chapter_module(binding.chapter_id) if resolved is None else None
            chapters.append(
                {
                    "chapterId": binding.chapter_id,
                    "number": number,
                    "title": (
                        resolved.definition.display.title
                        if resolved is not None
                        else module.title
                    ),
                    "goal": (
                        resolved.definition.display.goal_summary
                        if resolved is not None
                        else module.goal_summary
                    ),
                    "turnLimit": (
                        resolved.definition.turn_limit
                        if resolved is not None
                        else module.turn_limit
                    ),
                    "entryStage": (
                        resolved.definition.entry_stage.value
                        if resolved is not None
                        else module.entry_stage.value
                    ),
                    "kernelReady": (
                        resolved.definition.display.kernel_ready
                        if resolved is not None
                        else module.kernel_ready
                    ),
                }
            )
        return {
            "characterId": quest.character_id,
            "name": quest.display_name,
            "tagline": quest.tagline,
            "chapters": chapters,
        }

    def create(
        self,
        *,
        character_id: str,
        chapter_id: str,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        playthrough_id: str | None = None,
        run_id: str | None = None,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> dict[str, Any]:
        quest, content_release_id = self._quest_with_release(character_id)
        binding = self._binding(quest, chapter_id)
        chapter_content = (
            resolve_quest_chapter(self._content_source, quest, chapter_id)
            if binding.chapter_revision is not None
            else None
        )
        if chapter_content is not None:
            module = None
            assets = chapter_content.assets
            asset_revision = chapter_content.definition.scene.chapter_asset_revision
            contract = chapter_content.contract
            initial_state = chapter_content.definition.initial_state
        else:
            module = chapter_module(chapter_id)
            assets, asset_revision = chapter_assets_for_chapter(self._content_source, chapter_id)
            contract = module.contract_factory(assets=assets)
            initial_state = module.initial_state
        # §9.3: 해석한 revision 전부를 run 행에 pin 한다. 이후 이 run의 모든 rehydration은
        # pointer가 아니라 이 pin을 읽으므로, publish로 pointer를 옮겨도 진행 중인 run이
        # 도중에 다른 persona·프로필·자산으로 바뀌지 않는다.
        revisions = {
            "quest": quest.quest_revision,
            "persona": quest.persona_revision,
            "relationship_profile": binding.profile_revision,
            "chapter_asset": asset_revision,
        }
        if chapter_content is not None:
            revisions.update(chapter_content.content_revisions)
            model_configs = _model_config_pins(chapter_content)
        else:
            model_configs = _model_config_pins(None)
        uses_v2_pins = chapter_content is not None and content_release_id is not None
        if uses_v2_pins:
            revisions.update(
                {
                    "dialogue_model_config": model_configs["dialogue"],
                    "assessor_model_config": model_configs["assessor"],
                    "final_model_config": model_configs["final"],
                }
            )

        if carryover_from_run_id is not None:
            # Carryover is owner-scoped too: another user's PASS run is not found
            # (existence hiding), so it cannot be used to open a chapter here.
            quest_session_id, prior_archives = self._resolve_carryover(
                character_id, chapter_id, carryover_from_run_id, user_id=user_id
            )
            if playthrough_id is not None and quest_session_id != playthrough_id:
                raise ValueError("carryover run belongs to another playthrough")
            creates_playthrough = False
        elif playthrough_id is not None:
            # A retry stays in the canonical playthrough without pretending that the
            # failed run is a successful memory/carryover source. Previous PASS
            # chapters are reconstructed independently below.
            active = self._repository.find_active_playthrough(
                user_id=user_id, character_id=character_id
            )
            if active is None or active.playthrough_id != playthrough_id:
                raise ValueError("active playthrough not found")
            quest_session_id = playthrough_id
            prior_archives = self._passed_predecessor_archives(
                playthrough_id=playthrough_id,
                user_id=user_id,
                quest=quest,
                chapter_id=chapter_id,
            )
            creates_playthrough = False
        else:
            # Legacy `POST /v1/runs` callers also join the canonical ACTIVE
            # playthrough. The user-scoped session command is preferred, but leaving
            # this path capable of creating a second ACTIVE lineage would defeat the
            # storage invariant and make card projection ambiguous.
            active = self._repository.find_active_playthrough(
                user_id=user_id, character_id=character_id
            )
            if active is not None:
                playthrough_id = active.playthrough_id
                quest_session_id = active.playthrough_id
                prior_archives = self._passed_predecessor_archives(
                    playthrough_id=active.playthrough_id,
                    user_id=user_id,
                    quest=quest,
                    chapter_id=chapter_id,
                )
                creates_playthrough = False
            else:
                # A later chapter cannot begin a fresh journey. Its predecessor PASS
                # must belong to the canonical playthrough it joins.
                if quest.predecessors(chapter_id) and not self._has_eligible_carryover(
                    character_id, chapter_id, user_id=user_id
                ):
                    raise ValueError(CHAPTER_LOCKED)
                quest_session_id = f"quest_{uuid.uuid4().hex[:12]}"
                prior_archives = ()
                creates_playthrough = True

        resolved_meeting_context = _resolve_meeting_context(
            chapter_id,
            meeting_context,
            authored_contexts=(
                chapter_content.definition.scene.meeting_contexts
                if chapter_content is not None
                else None
            ),
        )
        if chapter_content is not None and resolved_meeting_context is not None:
            chapter_content.definition.scene.meeting_context_fact(resolved_meeting_context.value)
        persona = self._pipeline_factory.persona_for(quest.persona_revision)
        pipeline = self._pipeline_for(
            character_id=character_id,
            chapter_id=chapter_id,
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            assets=assets,
            asset_revision=asset_revision,
            prior_archives=prior_archives,
            chapter_content=chapter_content,
        )

        run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        opening = opening_line_for(chapter_id)
        snapshot = self._runtime.start(
            run_id,
            contract=contract,
            initial_state=initial_state,
            assets=assets,
            opening_dialogue=opening,
        )
        new_run = NewRun(
            run_id=run_id,
            user_id=user_id,
            quest_session_id=quest_session_id,
            # A carryover run joins its predecessor's lineage; a fresh run opens one.
            new_quest_session=creates_playthrough,
            character_id=character_id,
            chapter_id=chapter_id,
            meeting_context=(
                resolved_meeting_context.value if resolved_meeting_context is not None else None
            ),
            carryover_from_run_id=carryover_from_run_id,
            persona_revision=quest.persona_revision,
            prompt_versions=_prompt_version_pins(
                snapshot.contract,
                chapter_content.prompt_bundle if chapter_content is not None else None,
            ),
            model_configs=model_configs,
            content_revisions=revisions,
            content_pin_version=2 if uses_v2_pins else 1,
            content_release_id=content_release_id if uses_v2_pins else None,
            generation_pins=_generation_pins(chapter_content) if uses_v2_pins else {},
        )
        try:
            self._repository.create_run(new_run, initial_snapshot=snapshot)
        except OpenRunExists as exc:
            # Defense in depth for the race between `_resolve_carryover`'s check and
            # this insert: the storage error is a RuntimeError, which app.py maps to
            # 503 PROVIDER_UNCONFIGURED. Losing this race must still read as 400.
            raise ValueError(CARRYOVER_LINEAGE_OPEN) from exc
        rec = RunRecord(
            run_id=run_id,
            user_id=user_id,
            character_id=character_id,
            chapter_id=chapter_id,
            quest_session_id=quest_session_id,
            snapshot=snapshot,
            pipeline=pipeline,
            persona=persona,
            meeting_context=resolved_meeting_context,
            prev_axes=_axes(snapshot.state),
            prior_archives=prior_archives,
            carryover_from_run_id=carryover_from_run_id,
            chapter_content=chapter_content,
            character_display_name=quest.display_name,
        )
        self._runs[run_id] = rec
        return self._dto(rec, character_dialogue=None, route=None, reaction=None)

    def character_journey(
        self,
        character_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> dict[str, Any]:
        """Return the server-authoritative card state for one user and character.

        PASS is deliberately sticky: once any run for a chapter in the canonical
        playthrough passed, later history cannot downgrade its card. Free-chat access
        is an earned capability derived from any completed playthrough, not a mutable
        boolean copied into another table.
        """

        quest = self._quest(character_id)
        active = self._repository.find_active_playthrough(
            user_id=user_id, character_id=character_id
        )
        completed = self._repository.find_latest_completed_playthrough(
            user_id=user_id, character_id=character_id
        )
        selected = active or completed
        runs = (
            self._repository.list_playthrough_runs(
                playthrough_id=selected.playthrough_id, user_id=user_id
            )
            if selected is not None
            else ()
        )

        passed: set[str] = {
            run.chapter_id
            for run in runs
            if run.snapshot.settlement is not None
            and run.snapshot.settlement.outcome is ChapterOutcome.PASS
        }
        chapters: list[dict[str, Any]] = []
        for binding in quest.chapters:
            chapter_runs = [run for run in runs if run.chapter_id == binding.chapter_id]
            latest = chapter_runs[-1] if chapter_runs else None
            open_run = next(
                (run for run in reversed(chapter_runs) if run.snapshot.status in OPEN_STATUSES),
                None,
            )
            latest_outcome = (
                latest.snapshot.settlement.outcome.value
                if latest is not None and latest.snapshot.settlement is not None
                else None
            )
            if binding.chapter_id in passed:
                status = "PASSED"
            elif open_run is not None:
                status = "IN_PROGRESS"
            elif latest_outcome in {ChapterOutcome.FAIL.value, ChapterOutcome.HOLD.value}:
                status = "FAILED"
            elif all(
                predecessor in passed
                for predecessor in quest.predecessors(binding.chapter_id)
            ):
                status = "AVAILABLE"
            else:
                status = "LOCKED"
            last_activity_at = None
            if latest is not None:
                last_activity_at = latest.completed_at or latest.started_at
                # An open latest run may have received messages after `started_at`.
                # The playthrough clock follows every run write, so use it for that
                # card while historical terminal cards retain their completion time.
                if selected is not None and latest.run_id == selected.latest_run_id:
                    last_activity_at = selected.last_activity_at
            chapters.append(
                {
                    "chapterId": binding.chapter_id,
                    "status": status,
                    "activeRunId": open_run.run_id if open_run is not None else None,
                    "latestOutcome": latest_outcome,
                    "lastActivityAt": (
                        last_activity_at.isoformat() if last_activity_at is not None else None
                    ),
                }
            )

        if active is not None:
            journey_status = "IN_PROGRESS"
        elif completed is not None:
            journey_status = "COMPLETED"
        else:
            journey_status = "NOT_STARTED"
        return {
            "characterId": character_id,
            "playthroughId": selected.playthrough_id if selected is not None else None,
            "journeyStatus": journey_status,
            "chapters": chapters,
            "capabilities": {
                "freeChat": {
                    "unlocked": completed is not None,
                    "unlockedAt": (
                        completed.completed_at.isoformat()
                        if completed is not None and completed.completed_at is not None
                        else None
                    ),
                }
            },
        }

    def resume_or_create_session(
        self,
        character_id: str,
        chapter_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Resume the canonical open run, or create exactly one available run.

        The idempotency key is validated at the command boundary. Durable
        idempotency is supplied by the stronger storage invariants: one ACTIVE
        playthrough per user/character and one open run per playthrough. A concurrent
        loser re-reads and returns the winner's transcript.
        """

        if not idempotency_key.strip():
            raise ValueError("Idempotency-Key must not be empty")
        quest = self._quest(character_id)
        self._binding(quest, chapter_id)
        requested_run_id = _session_run_id(
            user_id=user_id,
            character_id=character_id,
            chapter_id=chapter_id,
            idempotency_key=idempotency_key.strip(),
        )
        try:
            persisted = self._repository.load_run(requested_run_id, user_id=user_id)
        except UnknownRun:
            pass
        else:
            if persisted.character_id != character_id or persisted.chapter_id != chapter_id:
                raise ValueError("Idempotency-Key was used for another chapter session")
            return self.get(requested_run_id, user_id=user_id)
        journey = self.character_journey(character_id, user_id=user_id)
        card = next(item for item in journey["chapters"] if item["chapterId"] == chapter_id)
        if card["activeRunId"] is not None:
            return self.get(card["activeRunId"], user_id=user_id)
        if card["status"] == "LOCKED":
            raise PermissionError(CHAPTER_LOCKED)
        if card["status"] == "PASSED":
            raise PermissionError("chapter has already been passed")

        playthrough_id = (
            journey["playthroughId"]
            if journey["journeyStatus"] == "IN_PROGRESS"
            else None
        )
        if playthrough_id is not None:
            # A different chapter may own the playthrough's only open slot. It cannot
            # normally be hidden from this journey response, but keep this check
            # defensive against inconsistent historical data.
            open_elsewhere = next(
                (
                    run
                    for run in self._repository.list_playthrough_runs(
                        playthrough_id=playthrough_id, user_id=user_id
                    )
                    if run.snapshot.status in OPEN_STATUSES
                ),
                None,
            )
            if open_elsewhere is not None:
                raise PermissionError("another chapter session is already in progress")

        predecessor_id = carryover_from_run_id
        if playthrough_id is not None and predecessor_id is None:
            predecessor_id = self._latest_passed_predecessor_id(
                playthrough_id=playthrough_id,
                user_id=user_id,
                quest=quest,
                chapter_id=chapter_id,
            )
        try:
            return self.create(
                character_id=character_id,
                chapter_id=chapter_id,
                meeting_context=meeting_context,
                carryover_from_run_id=predecessor_id,
                playthrough_id=playthrough_id,
                run_id=requested_run_id,
                user_id=user_id,
            )
        except (OpenRunExists, SplitRepositoryError, ValueError):
            # Only turn a storage race into success when the exact requested chapter
            # now has an open run. All genuine validation errors retain their meaning.
            refreshed = self.character_journey(character_id, user_id=user_id)
            refreshed_card = next(
                item for item in refreshed["chapters"] if item["chapterId"] == chapter_id
            )
            if refreshed_card["activeRunId"] is not None:
                return self.get(refreshed_card["activeRunId"], user_id=user_id)
            raise

    def _passed_predecessor_archives(
        self,
        *,
        playthrough_id: str,
        user_id: str,
        quest: QuestSpec,
        chapter_id: str,
    ) -> tuple[ChapterDialogueArchive, ...]:
        runs = self._repository.list_playthrough_runs(
            playthrough_id=playthrough_id, user_id=user_id
        )
        archives: list[ChapterDialogueArchive] = []
        for predecessor in quest.predecessors(chapter_id):
            selected = next(
                (
                    run
                    for run in reversed(runs)
                    if run.chapter_id == predecessor
                    and run.snapshot.settlement is not None
                    and run.snapshot.settlement.outcome is ChapterOutcome.PASS
                ),
                None,
            )
            if selected is None:
                raise PermissionError(CHAPTER_LOCKED)
            archive = pass_archive_of(selected.snapshot, playthrough_id)
            if archive is None:
                raise RuntimeError("PASS run could not be archived")
            archives.append(archive)
        return tuple(archives)

    def _latest_passed_predecessor_id(
        self,
        *,
        playthrough_id: str,
        user_id: str,
        quest: QuestSpec,
        chapter_id: str,
    ) -> str | None:
        predecessors = quest.predecessors(chapter_id)
        if not predecessors:
            return None
        runs = self._repository.list_playthrough_runs(
            playthrough_id=playthrough_id, user_id=user_id
        )
        required = predecessors[-1]
        return next(
            (
                run.run_id
                for run in reversed(runs)
                if run.chapter_id == required
                and run.snapshot.settlement is not None
                and run.snapshot.settlement.outcome is ChapterOutcome.PASS
            ),
            None,
        )

    def _quest(self, character_id: str) -> QuestSpec:
        """이 캐릭터의 현재 quest. 없으면 404다(존재하지 않는 캐릭터)."""

        return self._quest_with_release(character_id)[0]

    def _quest_with_release(self, character_id: str) -> tuple[QuestSpec, str | None]:
        """Resolve one mutable pointer once and retain its release provenance."""

        try:
            pointer_with_release = getattr(self._content_source, "pointer_with_release", None)
            if callable(pointer_with_release):
                revision, release_id = pointer_with_release("quest", character_id)
            else:
                revision = self._content_source.pointer("quest", character_id)
                # File-backed and legacy sources have no release table, so they stay
                # on the v1 JSONB contract instead of inventing unverifiable provenance.
                release_id = None
            return resolve_quest(self._content_source, revision), release_id
        except ContentSourceError as exc:
            raise KeyError(
                f"unknown characterId: {character_id} "
                "(has content been published? run relationship-quest-content publish)"
            ) from exc

    @staticmethod
    def _binding(quest: QuestSpec, chapter_id: str) -> QuestChapterBinding:
        try:
            binding = quest.binding_for(chapter_id)
        except QuestSpecError as exc:
            raise ValueError(f"chapter is not in this character's quest: {chapter_id}") from exc
        if binding.chapter_revision is None:
            chapter_module(chapter_id)  # legacy v1 module validation
        return binding

    def _pipeline_for(
        self,
        *,
        character_id: str,
        chapter_id: str,
        persona_revision: str,
        profile_revision: str,
        assets: ChapterPromptAssets,
        asset_revision: str,
        prior_archives: tuple[ChapterDialogueArchive, ...],
        chapter_content: ResolvedChapterContent | None = None,
    ) -> SplitModelPipeline:
        """A `SplitModelPipeline` per (character, chapter, carried-over lineage).

        Live provider clients are not persistable state, they are rebuildable state —
        every rehydrated record reconstructs its pipeline through here instead of
        asking the factory again per request.
        """

        key = (
            character_id,
            chapter_id,
            persona_revision,
            profile_revision,
            asset_revision,
            (
                chapter_content.definition.chapter_revision
                if chapter_content is not None
                else "legacy"
            ),
            (chapter_content.prompt_bundle.revision if chapter_content is not None else "legacy"),
            tuple(_archive_digest(a) for a in prior_archives),
        )
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            make_kwargs: dict[str, Any] = {
                "persona_revision": persona_revision,
                "profile_revision": profile_revision,
                "chapter_id": chapter_id,
                "assets": assets,
                "prior_archives": prior_archives,
            }
            make_signature = inspect.signature(self._pipeline_factory.make)
            supports_v2 = "contract" in make_signature.parameters or any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in make_signature.parameters.values()
            )
            if supports_v2:
                make_kwargs.update(
                    contract=(chapter_content.contract if chapter_content is not None else None),
                    chapter_definition=(
                        chapter_content.definition if chapter_content is not None else None
                    ),
                    prompt_bundle=(
                        chapter_content.prompt_bundle if chapter_content is not None else None
                    ),
                )
            pipeline = self._pipeline_factory.make(
                **make_kwargs,
            )
            self._pipelines[key] = pipeline
        return pipeline

    def _resolve_carryover(
        self,
        character_id: str,
        chapter_id: str,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> tuple[str, tuple[ChapterDialogueArchive, ...]]:
        # §9.4: 선행 목록의 출처는 이 캐릭터의 quest 배열이다. 글로벌
        # `_REQUIRED_PREDECESSOR_CHAPTER_IDS`는 평가·레거시 호출자 전용으로 남기고
        # 서빙에서는 읽지 않는다 — 캐릭터마다 시퀀스가 달라질 수 있기 때문이다.
        quest = self._quest(character_id)
        required = self._binding(quest, chapter_id) and quest.predecessors(chapter_id)
        if not required:
            raise ValueError("this chapter does not accept carryover")
        rec = self._record(from_run_id, user_id=user_id)
        if rec is None:
            raise ValueError("carryover run not found")
        if rec.character_id != character_id:
            raise ValueError("carryover run belongs to a different characterId")
        chain = self._lineage_chain(rec)
        if tuple(a.chapter_id for a in chain) != required:
            raise ValueError(
                "carryover chain does not satisfy required predecessors: "
                f"expected={required}, actual={tuple(a.chapter_id for a in chain)}"
            )
        # Checked last, so a run that fails an earlier rule still reports that rule as
        # its reason. A PASS predecessor whose lineage is already being played (the
        # user re-entered the chapter picker and started the same next chapter twice)
        # is a legitimate 400, not a storage accident — see `CARRYOVER_LINEAGE_OPEN`.
        if self._lineage_has_open_run(rec):
            raise ValueError(CARRYOVER_LINEAGE_OPEN)
        return rec.quest_session_id, chain

    def _has_eligible_carryover(
        self,
        character_id: str,
        chapter_id: str,
        *,
        user_id: str,
    ) -> bool:
        """Whether this owner could attach a legal predecessor chain to `chapter_id`.

        Same eligibility as `carryover_options`'s `options` list — a later chapter
        is unlocked iff at least one of the owner's runs would be accepted as
        carryover. Occupied lineages do not count (an in-progress child already
        holds that chain).
        """

        for run_id in self._records_for(character_id, user_id=user_id):
            try:
                self._resolve_carryover(character_id, chapter_id, run_id, user_id=user_id)
            except ValueError:
                continue
            return True
        return False

    def _lineage_has_open_run(self, rec: RunRecord) -> bool:
        """Whether this run's quest session already holds an ACTIVE/RESOLVING run.

        Scoped to the run's own owner, which is the whole population that can share a
        quest session — `quest_sessions` is keyed by (user, character)."""

        return any(
            run.quest_session_id == rec.quest_session_id and run.snapshot.status in OPEN_STATUSES
            for run in self._repository.list_runs(
                user_id=rec.user_id, character_id=rec.character_id
            )
        )

    @staticmethod
    def _lineage_chain(rec: RunRecord) -> tuple[ChapterDialogueArchive, ...]:
        """This run's predecessors plus its own PASS archive."""

        if rec.pass_archive is None:
            raise ValueError("carryover run is not a PASS run")
        return (*rec.prior_archives, rec.pass_archive)

    def carryover_options(
        self,
        character_id: str,
        chapter_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> dict[str, Any]:
        """List which of ``user_id``'s runs' quest sessions could carry over into
        ``chapter_id``.

        Reuses `_resolve_carryover`'s validation per run rather than duplicating the
        eligibility checks — a run lands in `options` iff that call succeeds. The
        repository returns every status, so which runs are eligible stays this store's
        decision, unchanged. Ownership is applied by `_records_for` (which lists only
        this user's runs) rather than by filtering afterwards: another user's run must
        not surface in `ineligible` either, since that leaks its existence and runId.
        """
        quest = self._quest(character_id)  # 알 수 없는 characterId는 KeyError → 404
        self._binding(quest, chapter_id)  # quest 밖 chapterId는 ValueError → 400
        options: list[dict[str, Any]] = []
        ineligible: list[dict[str, Any]] = []
        for run_id, rec in self._records_for(character_id, user_id=user_id).items():
            if rec.character_id != character_id:
                continue
            try:
                self._resolve_carryover(character_id, chapter_id, run_id, user_id=user_id)
            except ValueError as exc:
                ineligible.append({"runId": run_id, "reason": str(exc)})
                continue
            assert rec.pass_archive is not None
            options.append(
                {
                    "runId": run_id,
                    "questSessionId": rec.quest_session_id,
                    "chapterId": rec.chapter_id,
                    "resultingStage": rec.pass_archive.resulting_stage.value,
                    # user/character 메시지 쌍의 개수 — 일반 turn과 terminal
                    # proposal/final 응답 쌍까지 포함한다(archive.messages 전체 절반).
                    "turnCount": len(rec.pass_archive.messages) // 2,
                    "eligible": True,
                }
            )
        return {"chapterId": chapter_id, "options": options, "ineligible": ineligible}

    def get(self, run_id: str, *, user_id: str = DEFAULT_POC_USER_ID) -> dict[str, Any]:
        rec = self._require(run_id, user_id=user_id)
        body = self._dto(rec, character_dialogue=None, route=None, reaction=None)
        job = self._repository.generation_job_for_run(run_id)
        if job is not None:
            body["generation"] = _generation_payload(job)
        return body

    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist one turn-generation request without waiting for provider output."""

        self._require(run_id, user_id=user_id)
        message = user_message.strip()
        if not message:
            raise ValueError("userMessage must not be empty")
        message_id = client_message_id.strip() if client_message_id is not None else ""
        if not message_id:
            # HTTP missing/blank is rejected by SendMessageBody before this path.
            # Non-HTTP callers must supply a stable key so retries can resume the same job.
            raise ValueError("clientMessageId must not be empty")
        job = self._repository.enqueue_generation(run_id, message_id, message)
        return {
            "runId": run_id,
            "generationJobId": job.job_id,
            "status": public_generation_status(job.status),
        }

    def generation_events(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
        after_event_id: int = 0,
    ) -> tuple[TurnOutputEvent, ...]:
        # Enforce ownership before exposing the durable replay log.
        self._require(run_id, user_id=user_id)
        return self._repository.generation_events_after(run_id, after_event_id=after_event_id)

    def latest_generation_job(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
    ):
        self._require(run_id, user_id=user_id)
        return self._repository.generation_job_for_run(run_id)

    def playthrough_history(
        self,
        *,
        user_id: str,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Return an owner-scoped, stable keyset page of gameplay lineages."""

        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        before = _decode_playthrough_cursor(cursor) if cursor else None
        rows = self._repository.list_playthroughs(
            user_id=user_id,
            limit=limit + 1,
            before=before,
        )
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cursor = None
        if has_more and page:
            tail = page[-1]
            next_cursor = _encode_playthrough_cursor(
                tail.last_activity_at,
                tail.playthrough_id,
            )
        return {
            "items": [
                {
                    "playthroughId": row.playthrough_id,
                    "characterId": row.character_id,
                    "contentReleaseId": row.content_release_id,
                    "status": row.status,
                    "createdAt": row.created_at.isoformat(),
                    "lastActivityAt": row.last_activity_at.isoformat(),
                    "runCount": row.run_count,
                    "latestRunId": row.latest_run_id,
                    "latestChapterId": row.latest_chapter_id,
                }
                for row in page
            ],
            "nextCursor": next_cursor,
        }

    def playthrough_runs(
        self,
        playthrough_id: str,
        *,
        user_id: str,
    ) -> dict[str, Any]:
        """Return a lineage transcript index after enforcing ownership in storage."""

        try:
            runs = self._repository.list_playthrough_runs(
                playthrough_id=playthrough_id,
                user_id=user_id,
            )
        except UnknownRun as exc:
            raise KeyError(playthrough_id) from exc
        return {
            "playthroughId": playthrough_id,
            "runs": [
                {
                    "runId": run.run_id,
                    "chapterId": run.chapter_id,
                    "status": run.snapshot.status.value,
                    "turnCount": len(run.snapshot.dialogue_turns),
                    "carryoverFromRunId": run.carryover_from_run_id,
                }
                for run in runs
            ],
        }

    def finalize(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
        client_action_id: str,
    ) -> dict[str, Any]:
        """Execute the chapter's terminal action as one explicit, idempotent command.

        The model only authors the player's surface utterance. The contract's pinned
        terminal action remains authoritative, and the existing deterministic
        settlement decides the outcome before the final-character writer runs.
        """

        action_id = client_action_id.strip()
        if not action_id:
            raise ValueError("clientActionId must not be empty")
        rec = self._require(run_id, user_id=user_id)
        job = self._repository.generation_job_for_run(run_id)
        if job is not None and job.status in _ACTIVE_GENERATION_STATUSES:
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        replay = self._replay(rec, action_id)
        if replay is not None:
            return replay
        if self._assessment_mode == ASSESSMENT_MODE_INLINE and run_id in self._pending_assessments:
            self._retry_pending_assessment(rec)
        if rec.pending_final:
            return self._retry_final(rec, client_message_id=action_id)
        if rec.pending_no_proposal_settlement:
            return self._resume_no_proposal_settlement(rec)

        snap = rec.snapshot
        if snap.status is not ChapterStatus.ACTIVE:
            raise PermissionError("CHAPTER_NOT_ACTIVE")
        assert rec.pipeline is not None
        activity_display_name = (
            rec.chapter_content.activity.display_name
            if rec.chapter_content is not None and rec.chapter_content.activity is not None
            else None
        )
        try:
            generated = rec.pipeline.generate_user_final_message(
                history=_history_from_turns(snap.dialogue_turns),
                terminal_action=snap.contract.terminal_action,
                character_display_name=rec.character_display_name or "상대",
                activity_display_name=activity_display_name,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            raise PocGenerationFailure(stage="USER_FINAL_MESSAGE", turn_unchanged=True) from exc

        message = generated.message
        prev = _axes(snap.state)
        return self._handle_final(
            rec,
            message,
            message,
            prev,
            client_message_id=action_id,
        )

    def send_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
        client_message_id: str | None = None,
        on_sentence: Callable[[str], None] | None = None,
        allow_terminal_route: bool = True,
    ) -> dict[str, Any]:
        rec = self._require(run_id, user_id=user_id)
        if client_message_id is not None:
            # 스펙 §4.1: 같은 run에서 같은 clientMessageId 재요청은 새 턴을 만들지 않고
            # 저장된 결과를 재반환한다. This check is **first** — ahead of the
            # pending-assessment retry and both derived-recovery branches below —
            # because a duplicate request must consume nothing at all, and each of
            # those branches spends a provider call (and can raise a 502 the client
            # would then see for a turn that already succeeded). A resend is the
            # client telling us it never saw the answer, not new work; whatever the
            # run still owes itself is driven by the *next* distinct message, which
            # re-enters those branches unchanged.
            replay = self._replay(rec, client_message_id)
            if replay is not None:
                return replay
        if self._assessment_mode == ASSESSMENT_MODE_INLINE and run_id in self._pending_assessments:
            # A prior send left a committed-but-unassessed turn. Retry it first — if
            # it fails again, the same failure is re-raised and this call's own
            # `user_message` is never consumed (send it again once the retry works).
            # Enqueue mode never populates this dict (the jobs table owns retries), and
            # the mode check states that rather than leaving it to be inferred.
            self._retry_pending_assessment(rec)
        if rec.pending_final:
            # A prior send already committed the final proposal and settled it, but
            # the final dialogue generation itself failed. Re-sending ANY message
            # (its content is irrelevant) retries only that generation — the chapter
            # is RESOLVING, not ACTIVE, so routing/turn-limit checks below must not
            # run for this call. The retry's own `client_message_id` (if any) is what
            # the completed FINAL row will carry: the failed attempt never reached
            # `record_completion`, so no key was stored and this one is free to land.
            return self._retry_final(rec, client_message_id=client_message_id)
        if rec.pending_no_proposal_settlement:
            # The exhausted-turn-budget sibling of the branch above: the RESOLVING
            # transition landed but its settlement write did not. Both entry points
            # that can strand it (the 15th turn's own settle and the same settle inside
            # `_retry_pending_assessment`) leave the identical persisted state, so this
            # one state-derived branch recovers either. Must stay ahead of the
            # not-ACTIVE guard below, which is what turns the strand permanent.
            return self._resume_no_proposal_settlement(rec)

        snap = rec.snapshot
        if snap.status is not ChapterStatus.ACTIVE:
            raise PermissionError("CHAPTER_NOT_ACTIVE")
        message = user_message.strip()
        if not message:
            raise ValueError("userMessage must not be empty")

        route_decision = self._route(rec, message) if allow_terminal_route else None
        prev = _axes(snap.state)

        if route_decision is not None and route_decision.route is ProposalRoute.FINAL_PROPOSAL:
            # The terminal turn carries the key too, but through a different port
            # method: its `dialogue_turns` row is written by `record_completion`'s diff
            # (`commit_turn` never runs for a proposal), so the key travels down to
            # `_complete_final`.
            return self._handle_final(
                rec,
                message,
                route_decision.evidence or message,
                prev,
                client_message_id=client_message_id,
            )

        # NORMAL — real split pipeline dialogue + assessment, real runtime commit/project
        assert rec.pipeline is not None
        turn_no = len(snap.dialogue_turns) + 1
        # The state the repository currently holds. A beat resolution below advances
        # `snap` before anything is committed, and that intermediate snapshot is never
        # persisted on its own (a beat is stored on its trigger turn's row), so the
        # `commit_turn` diff must be taken from here.
        persisted_before = snap

        # Contract-driven beat resolution (e.g. ch2's `SHOW_BEGINS`): pin the
        # dialogue variant right before generating this turn's dialogue, once, the
        # instant the trigger turn is reached. The pending-assessment retry above
        # already ran unconditionally before this point, so the assessment barrier
        # a beat resolution needs (every turn inside its selection window fully
        # projected) is already satisfied by the time we get here.
        beat_variant: str | None = None
        todays_activity: ActivityCandidate | None = None
        for beat in snap.contract.beats:
            if beat.trigger_response_no == turn_no:
                if self._assessment_mode == ASSESSMENT_MODE_ENQUEUE:
                    # The second barrier, and it is not optional. `resolve_beat` reads
                    # only *projected* OPTION_SELECTED events and pins once,
                    # forward-only — a selection that is still sitting in the outbox
                    # when the trigger turn arrives is discarded permanently, not
                    # applied late. In enqueue mode that is the common case, not a rare
                    # race: ch2's window closes on turn 4 and its trigger is turn 5,
                    # so a user typing faster than the assessor (2-4s) reaches this
                    # point with the window unprojected. The wait happens **before**
                    # anything is committed, so a timeout leaves the turn unconsumed
                    # and the beat unpinned — the client resends the same message.
                    self._await_assessment_barrier(
                        rec,
                        # The window never extends past the committed transcript
                        # (contracts put it strictly before the trigger turn); the min
                        # keeps a mis-authored contract from waiting for a turn that
                        # cannot exist yet.
                        cutoff=min(beat.selection_window_last_turn, len(snap.dialogue_turns)),
                        turn_unchanged=True,
                    )
                    # The barrier reloaded the run: re-read both the working snapshot
                    # (whose topic ledger now carries the selection) and the diff base
                    # `commit_turn` will be given.
                    snap = rec.snapshot
                    persisted_before = snap
                snap = self._runtime.resolve_beat(snap, beat_id=beat.beat_id)
                resolution = snap.beat_resolution(beat.beat_id)
                assert resolution is not None
                beat_variant = resolution.variant
                todays_activity = resolution.todays_activity
                break

        history = _history_from_turns(snap.dialogue_turns)
        dialogue_input = DialoguePromptInput(
            chapter_id=snap.contract.chapter_id,
            scene_key=snap.contract.scene_key,
            meeting_context=rec.meeting_context,
            history=history,
            current_user_message=message,
            prior_chapter_transcripts=rec.prior_archives,
            user_display_name=self._pipeline_factory.user_display_name,
        )
        try:
            generated_dialogue = rec.pipeline.generate_dialogue(
                persona=rec.persona,
                prompt_input=dialogue_input,
                beat_variant=beat_variant,
                todays_activity=todays_activity,
                on_sentence=on_sentence,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            raise PocGenerationFailure(stage="DIALOGUE", turn_unchanged=True) from exc
        dialogue = generated_dialogue.dialogue

        try:
            snap = self._runtime.commit_dialogue(
                snap,
                user_message=message,
                character_dialogue=dialogue,
            )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        # The dialogue turn is committed from here on — an assessment failure below
        # must not roll this back.
        rec.state_version = self._repository.commit_turn(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=persisted_before,
            after=snap,
            # Stored with the turn (partial-unique per run), so the replay lookup at the
            # top of this method can find it — including after a restart.
            client_message_id=client_message_id,
            # Inline mode assesses in this same call, so no outbox row is queued;
            # enqueue mode writes the job in this same transaction instead (spec §6:
            # the job is born with the dialogue, so "committed but never assessed" is
            # not a reachable state).
            enqueue_assessment=self._assessment_mode == ASSESSMENT_MODE_ENQUEUE,
        )
        rec.snapshot = snap
        if self._assessment_mode == ASSESSMENT_MODE_ENQUEUE:
            return self._enqueued_turn_dto(rec, dialogue=dialogue, prev=prev)
        assessed_before = snap

        assessment_input = build_assessment_prompt_input(
            snap,
            turn_no=turn_no,
            meeting_context=rec.meeting_context,
            prior_archives=rec.prior_archives,
        )
        try:
            generated_assessment = rec.pipeline.assess_turn(
                persona=rec.persona,
                prompt_input=assessment_input,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            self._pending_assessments[rec.run_id] = PendingAssessment(
                turn_no=turn_no, user_message=message, character_dialogue=dialogue
            )
            raise PocGenerationFailure(stage="ASSESSMENT", turn_unchanged=False) from exc
        assessment = generated_assessment.assessment

        try:
            snap = self._runtime.submit_assessment(snap, turn_no=turn_no, assessment=assessment)
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        try:
            self._repository.record_assessment(
                rec.run_id, turn_no=turn_no, before=assessed_before, after=snap
            )
        except SplitRepositoryError as exc:
            # The dialogue turn is already durable (`commit_turn` above), so this is not
            # a `turnUnchanged: true` failure — and without a marker the assessment would
            # be lost outright. Same recovery as the provider-failure branch: the next
            # `send_message` re-runs it. `record_assessment` is idempotent on an equal
            # payload, so the retry is safe even if this write half-landed.
            self._pending_assessments[rec.run_id] = PendingAssessment(
                turn_no=turn_no, user_message=message, character_dialogue=dialogue
            )
            raise PocGenerationFailure(
                stage="ASSESSMENT_PERSISTENCE", turn_unchanged=False
            ) from exc
        rec.snapshot = snap

        # Turn limit exhaustion without proposal → settle HOLD path
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            settled_before = snap
            snap = self._runtime.settle(snap)
            # no final dialogue on no-proposal HOLD
            rec.state_version = self._repository.record_settlement(
                rec.run_id,
                expected_state_version=rec.state_version,
                before=settled_before,
                after=snap,
            )
            rec.snapshot = snap
            dto = self._dto(
                rec,
                character_dialogue=dialogue,
                route="NORMAL_CHAT",
                reaction=_reaction(prev, snap.state, assessment),
                prev_axes=prev,
            )
            rec.prev_axes = _axes(snap.state)
            return dto

        rec.snapshot = snap
        dto = self._dto(
            rec,
            character_dialogue=dialogue,
            route="NORMAL_CHAT",
            reaction=_reaction(prev, snap.state, assessment),
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _enqueued_turn_dto(
        self, rec: RunRecord, *, dialogue: str, prev: dict[str, int]
    ) -> dict[str, Any]:
        """The answer to an enqueue-mode normal turn: dialogue now, assessment later.

        `reaction=None` is the whole point — this call assessed nothing, and inventing a
        reaction from the last projected turn would report another turn's movement as
        this one's. `prev` is this call's own baseline (the axes as the call started),
        so deltas read 0 for an ordinary turn; the one case they do not is a beat turn
        whose barrier drained earlier turns while this call waited, and reporting that
        movement is honest — it did become visible during this call.

        The 15-turn exhaustion path still settles here, but only after the barrier: the
        turn budget is spent, so nothing else would ever drive `settle()` for this run,
        and settling before the outbox drains would judge the chapter on a partial
        ledger. `_resume_settlement` is the shared barrier+settle+persist step, so a
        barrier timeout here leaves exactly the state its recovery branch
        (`pending_no_proposal_settlement`) resumes from.
        """

        snap = rec.snapshot
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            self._resume_settlement(rec)
            snap = rec.snapshot
        dto = self._dto(
            rec,
            character_dialogue=dialogue,
            route="NORMAL_CHAT",
            reaction=None,
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _await_assessment_barrier(
        self, rec: RunRecord, *, cutoff: int, turn_unchanged: bool = False
    ) -> None:
        """Block until this run's assessments reach `cutoff`, or raise.

        Inline mode returns immediately: `send_message` assesses each turn before it
        returns, so `assessed_through_turn` is never behind. Enqueue mode polls the
        repository (the worker is another process — there is nothing in-process to
        await) and, on timeout, refuses to decide rather than deciding on an estimate.

        Every iteration re-reads the run **before** deciding, so an already-drained run
        costs one load and no sleep, and the caller's `rec` is left holding the exact
        snapshot the decision will be made from.

        `turn_unchanged` is passed straight to the timeout error — it belongs to the
        caller (which knows whether anything has been committed yet), not to the wait.
        """

        if self._assessment_mode != ASSESSMENT_MODE_ENQUEUE:
            return
        started = time.monotonic()
        deadline = started + self._final_barrier_timeout_seconds
        while True:
            self._sync(self._repository.load_run(rec.run_id, user_id=rec.user_id))
            if rec.snapshot.assessed_through_turn >= cutoff:
                return
            now = time.monotonic()
            if now >= deadline:
                raise PocFinalBarrierTimeout(
                    run_id=rec.run_id,
                    cutoff_turn=cutoff,
                    assessed_through_turn=rec.snapshot.assessed_through_turn,
                    waited_seconds=now - started,
                    turn_unchanged=turn_unchanged,
                )
            time.sleep(min(FINAL_BARRIER_POLL_SECONDS, deadline - now))

    def _replay(self, rec: RunRecord, client_message_id: str) -> dict[str, Any] | None:
        """The stored answer for an already-committed `client_message_id`, or None.

        Consumes nothing: no provider call, no turn, no state transition. The body is
        the run's **current** state plus that turn's stored character line, so a resend
        of a turn that has been assessed (or of a proposal whose chapter has since
        settled) reports what the run looks like now rather than replaying a stale
        snapshot — the client asked "what happened to my message", and this is it.
        `prev_axes` is pinned to the current axes, so every delta reads 0: nothing moved
        in this call.
        """

        turn_no = self._repository.find_client_message_turn(rec.run_id, client_message_id)
        if turn_no is None:
            return None
        dialogue = _stored_dialogue(rec.snapshot, turn_no)
        if dialogue is None:
            # The mapping names a turn the snapshot does not have. Not reachable through
            # this store (the key is written in the same `commit_turn` that appends the
            # turn), so proceeding would be guesswork on inconsistent storage — refuse
            # instead of committing a second turn for the same client message.
            raise RuntimeError(
                f"client_message_id {client_message_id} maps to unknown turn {turn_no}"
            )
        return self._dto(
            rec,
            character_dialogue=dialogue,
            route="IDEMPOTENT_REPLAY",
            reaction=None,
            prev_axes=_axes(rec.snapshot.state),
        )

    def _retry_pending_assessment(self, rec: RunRecord) -> None:
        pending = self._pending_assessments[rec.run_id]
        assert rec.pipeline is not None
        snap = rec.snapshot
        assessed_before = snap
        assessment_input = build_assessment_prompt_input(
            snap,
            turn_no=pending.turn_no,
            meeting_context=rec.meeting_context,
            prior_archives=rec.prior_archives,
        )
        try:
            generated_assessment = rec.pipeline.assess_turn(
                persona=rec.persona,
                prompt_input=assessment_input,
            )
        except SplitOutputInvalidAfterRepair as exc:
            raise PocGenerationFailure(stage="ASSESSMENT", turn_unchanged=False) from exc
        try:
            snap = self._runtime.submit_assessment(
                snap, turn_no=pending.turn_no, assessment=generated_assessment.assessment
            )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        self._repository.record_assessment(
            rec.run_id, turn_no=pending.turn_no, before=assessed_before, after=snap
        )
        rec.snapshot = snap
        # Cleared the moment the assessment is durable, not after the settle below: if
        # that settlement write fails, the retry itself is done and re-running it would
        # spend another provider call on an assessment already stored (and would raise
        # `ConflictingAssessment` if the assessor answered differently). The stranded
        # settlement is `pending_no_proposal_settlement`'s job from here on.
        del self._pending_assessments[rec.run_id]
        # The retried assessment may be the chapter's last turn — if the retry is what
        # catches assessedThroughTurn up to the exhausted turn budget with no proposal,
        # settle right here. Nothing else drives `settle()` afterward: the caller's own
        # message (if any) hits CHAPTER_NOT_ACTIVE once status is no longer ACTIVE, so a
        # RESOLVING chapter left unsettled here would never settle at all.
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            settled_before = snap
            try:
                snap = self._runtime.settle(snap)
            except SplitRuntimeViolation as exc:
                raise RuntimeError(str(exc)) from exc
            rec.state_version = self._repository.record_settlement(
                rec.run_id,
                expected_state_version=rec.state_version,
                before=settled_before,
                after=snap,
            )
            rec.snapshot = snap
        rec.prev_axes = _axes(snap.state)

    def _handle_final(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        if self._assessment_mode == ASSESSMENT_MODE_ENQUEUE:
            return self._handle_final_enqueued(
                rec, message, evidence, prev, client_message_id=client_message_id
            )
        before = rec.snapshot
        try:
            proposed = self._runtime.begin_final_proposal(
                before, user_message=message, evidence=evidence
            )
            # The pending-assessment retry at the top of `send_message` already ran
            # unconditionally before routing, so every turn up to this proposal is
            # already projected — `settle` needs nothing further drained here.
            snap = self._runtime.settle(proposed)
        except SplitRuntimeViolation as exc:
            # Both runtime steps run before either is written, so a violation in
            # `settle` leaves the run exactly as it was — no half-committed proposal.
            raise RuntimeError(str(exc)) from exc
        # Persist the RESOLVING+settled state now: if final dialogue generation
        # below fails, the retry must resume from here (proposal already
        # committed) rather than re-running `begin_final_proposal`.
        rec.state_version = self._repository.begin_final(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=proposed,
        )
        rec.state_version = self._repository.record_settlement(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=proposed,
            after=snap,
        )
        rec.snapshot = snap
        return self._complete_final(rec, prev, client_message_id=client_message_id)

    def _handle_final_enqueued(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        """The proposal turn in enqueue mode: persist RESOLVING, wait, then settle.

        The write order is deliberately the reverse of inline mode's. Inline mode runs
        `begin_final_proposal` **and** `settle` before writing either, so a settlement
        violation leaves the run untouched. Here `settle` cannot run yet — the
        assessments it judges are still in the outbox — and the wait must happen with
        the proposal already durable, for three reasons:

        * the claim query prioritises jobs of RESOLVING runs (spec §6), which is only
          true once the RESOLVING row is written;
        * a barrier timeout must leave a resumable run rather than discard the
          proposal (`turnUnchanged=False`);
        * further input must be frozen while we wait — RESOLVING is what does that.

        From `_resume_settlement` on, this is the same code the recovery branches run,
        so a run stranded here by a timeout, a crash, or a failed settlement write is
        picked up by exactly one path.
        """

        before = rec.snapshot
        try:
            proposed = self._runtime.begin_final_proposal(
                before, user_message=message, evidence=evidence
            )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        rec.state_version = self._repository.begin_final(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=proposed,
        )
        rec.snapshot = proposed
        self._resume_settlement(rec)  # barrier → settle → persist
        return self._complete_final(rec, prev, client_message_id=client_message_id)

    def _retry_final(
        self, rec: RunRecord, *, client_message_id: str | None = None
    ) -> dict[str, Any]:
        prev = _axes(rec.snapshot.state)
        if rec.snapshot.settlement is None:
            # The proposal was committed but its settlement write never landed.
            # Redo it: `settle` reads only pre-proposal state (state, ledgers, cutoff),
            # all of which the proposal froze, so the decision is byte-identical to the
            # one the failed attempt would have produced.
            self._resume_settlement(rec)
        return self._complete_final(rec, prev, client_message_id=client_message_id)

    def _resume_no_proposal_settlement(self, rec: RunRecord) -> dict[str, Any]:
        """Settle an exhausted, proposal-less chapter whose settlement write was lost.

        Returns the same HOLD-shaped body the original 15-turn completion returns, minus
        this call's own dialogue/reaction: no turn was consumed and nothing was
        generated, so inventing either would misreport what happened. The settled
        chapter — status, outcome, reason codes — is what the caller is missing.
        """

        prev = _axes(rec.snapshot.state)
        self._resume_settlement(rec)
        return self._dto(
            rec,
            character_dialogue=None,
            route=None,
            reaction=None,
            prev_axes=prev,
        )

    def _resume_settlement(self, rec: RunRecord) -> None:
        """Settle a RESOLVING run from committed state — after the barrier, if any.

        The barrier belongs here rather than at each caller because every path that
        settles goes through this one method: the proposal turn itself
        (`_handle_final_enqueued`), the 15-turn exhaustion turn, and both derived
        recovery branches (`_retry_final` with a missing settlement,
        `_resume_no_proposal_settlement`). In enqueue mode all four must wait for the
        same cutoff, and a resumed run has no other way to learn it is still waiting —
        `RESOLVING + proposal + settlement is None` is both the stranded-write state
        those branches recover and the ordinary state of a run parked at the barrier.
        In inline mode `_await_assessment_barrier` returns without doing anything, so
        this method behaves exactly as it did before enqueue mode existed.
        """

        cutoff = rec.snapshot.settlement_cutoff_turn
        if cutoff is not None:
            self._await_assessment_barrier(rec, cutoff=cutoff)
        before = rec.snapshot
        try:
            settled = self._runtime.settle(before)
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        rec.state_version = self._repository.record_settlement(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=settled,
        )
        rec.snapshot = settled

    def _complete_final(
        self,
        rec: RunRecord,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate the final chapter dialogue for an already-settled proposal and
        complete the chapter. Shared by the first attempt (`_handle_final`) and any
        later retry (`_retry_final`) so a retried final also builds the PASS
        archive.

        `client_message_id` is stored on the FINAL dialogue row this completion writes,
        which is what lets a resent proposal replay. A retry can reuse the same key
        safely: an attempt that failed here never reached `record_completion`, so no row
        — and no key — was written."""
        snap = rec.snapshot
        completed_before = snap
        assert rec.pipeline is not None
        assert snap.settlement is not None
        assert snap.final_proposal is not None

        if snap.settlement.required_character_act is not None:
            final_input = FinalDialoguePromptInput(
                chapter_id=snap.contract.chapter_id,
                scene_key=snap.contract.scene_key,
                meeting_context=rec.meeting_context,
                history=_history_from_turns(snap.dialogue_turns),
                user_proposal=snap.final_proposal.user_message,
                outcome=snap.settlement.outcome,
                required_character_act=snap.settlement.required_character_act,
                response_context=_poc_response_context(
                    snap.contract.chapter_id,
                    snap.settlement,
                    rec.chapter_content,
                ),
                prior_chapter_transcripts=rec.prior_archives,
                user_display_name=self._pipeline_factory.user_display_name,
            )
            try:
                generated_final = rec.pipeline.generate_final_dialogue(
                    persona=rec.persona,
                    prompt_input=final_input,
                )
            except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
                # No flag to raise: the persisted RESOLVING+settled+no-final-line
                # state IS the retry marker (`RunRecord.pending_final`).
                raise PocGenerationFailure(stage="FINAL_DIALOGUE", turn_unchanged=False) from exc
            try:
                snap = self._runtime.complete(
                    snap, final_character_dialogue=generated_final.dialogue
                )
            except SplitRuntimeViolation as exc:
                raise RuntimeError(str(exc)) from exc
        else:
            # HOLD without a character act (no proposal was ever present) — this
            # path is only reached via a proposal, so the settlement judge always
            # pins an act here today; kept for contract-driven chapters that could
            # settle a proposal-present HOLD with no act. No final dialogue line.
            snap = replace(snap, status=ChapterStatus.COMPLETED)

        quest = self._quest(rec.character_id)
        completing_playthrough = (
            snap.settlement.outcome is ChapterOutcome.PASS
            and quest.chapters[-1].chapter_id == rec.chapter_id
            and all(
                predecessor in {archive.chapter_id for archive in rec.prior_archives}
                for predecessor in quest.predecessors(rec.chapter_id)
            )
        )
        rec.state_version = self._repository.record_completion(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=completed_before,
            after=snap,
            # Only when this completion actually writes a FINAL dialogue row: the
            # no-act branch above adds no row, and a key without a row has nothing to
            # attach to (the adapters reject that pairing rather than drop the key).
            client_message_id=(
                client_message_id if snap.final_character_dialogue is not None else None
            ),
            complete_playthrough=completing_playthrough,
        )
        rec.pass_archive = pass_archive_of(snap, rec.quest_session_id)
        rec.snapshot = snap
        dto = self._dto(
            rec,
            character_dialogue=snap.final_character_dialogue,
            route="FINAL_PROPOSAL",
            reaction={
                "polarity": "POSITIVE" if snap.settlement.outcome.value == "PASS" else "NEUTRAL",
                "label": "정산이 완료되었습니다.",
                "reasonCodes": list(snap.settlement.reason_codes),
            },
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _route(self, rec: RunRecord, message: str):
        snap = rec.snapshot
        if rec.chapter_content is not None:
            display_name = rec.character_display_name or getattr(rec.persona, "display_name", None)
            router = router_for(
                snap.contract.terminal_action,
                activity=rec.chapter_content.activity,
                character_display_name=display_name,
            )
            expected = rec.chapter_content.definition.terminal.router_version
            if router.version != expected:
                raise RuntimeError(
                    f"router version differs from chapter pin: {router.version} != {expected}"
                )
            return router.route(message)
        try:
            router = router_for(snap.contract.terminal_action)
            return router.route(message)
        except Exception:
            return self._ch1_router.route(message)

    def _require(self, run_id: str, *, user_id: str = DEFAULT_POC_USER_ID) -> RunRecord:
        rec = self._record(run_id, user_id=user_id)
        if rec is None:
            raise KeyError(run_id)
        return rec

    def _record(self, run_id: str, *, user_id: str = DEFAULT_POC_USER_ID) -> RunRecord | None:
        """This run's process-local handle, refreshed from the repository.

        Every request re-reads the run, so a store that never saw it (a restart, a
        second process) is indistinguishable from the one that created it. A run that
        the repository does not know is only ever a lineage-bookkeeping record placed
        directly into `_runs`; it is returned as is.

        `load_run` raises `UnknownRun` for both "no such run" and "not this user's run",
        so the `_runs` fallback must re-apply the owner check itself — otherwise a run
        this process happens to have cached would be visible to everyone, which is
        exactly what the repository refused. The caller sees the same `None` either way
        (→ `KeyError` → 404): ownership is existence hiding, not a 403.
        """

        try:
            persisted = self._repository.load_run(run_id, user_id=user_id)
        except UnknownRun:
            cached = self._runs.get(run_id)
            return cached if cached is not None and cached.user_id == user_id else None
        return self._sync(persisted)

    def _sync(self, persisted: PersistedRun) -> RunRecord:
        rec = self._runs.get(persisted.run_id)
        if rec is None:
            rec = self._rehydrate(persisted)
            self._runs[persisted.run_id] = rec
            return rec
        rec.snapshot = persisted.snapshot
        rec.state_version = persisted.state_version
        if rec.pass_archive is None:
            rec.pass_archive = pass_archive_of(persisted.snapshot, rec.quest_session_id)
        return rec

    def _rehydrate(self, persisted: PersistedRun) -> RunRecord:
        """Rebuild a run's handle from its persisted row + snapshot.

        Nothing here is read from a cache of the previous process: the pipeline and
        persona come from `character_id`, the chapter facts from `chapter_id`, and the
        lineage from walking `carryover_from_run_id` and re-projecting each ancestor's
        PASS archive out of its own transcript.
        """

        prior_archives: tuple[ChapterDialogueArchive, ...] = ()
        if persisted.carryover_from_run_id is not None:
            # The predecessor is read as this run's own owner, not as the caller: a run
            # is rehydrated by whoever it belongs to, and its lineage is theirs.
            predecessor = self._record(persisted.carryover_from_run_id, user_id=persisted.user_id)
            if predecessor is None:
                raise ValueError("carryover run not found")
            prior_archives = self._lineage_chain(predecessor)
        character_id = persisted.character_id
        pins = dict(persisted.content_revisions)
        # pin이 권위다. 비어 있는 행(0002 이전)만 현행 quest/pointer로 폴백한다.
        pinned_quest_revision = pins.get("quest")
        quest = (
            resolve_quest(self._content_source, pinned_quest_revision)
            if pinned_quest_revision
            else self._quest(character_id)
        )
        persona_revision = pins.get("persona") or quest.persona_revision
        if persona_revision != quest.persona_revision:
            raise ValueError("run persona pin differs from its quest definition")
        profile_revision = (
            pins.get("relationship_profile")
            or quest.binding_for(persisted.chapter_id).profile_revision
        )
        binding = quest.binding_for(persisted.chapter_id)
        chapter_content = (
            resolve_quest_chapter(self._content_source, quest, persisted.chapter_id)
            if binding.chapter_revision is not None
            else None
        )
        if chapter_content is not None:
            for kind, revision in chapter_content.content_revisions.items():
                pinned = pins.get(kind)
                if pinned is not None and pinned != revision:
                    raise ValueError(f"run {kind} pin differs from its chapter definition")
            assets = chapter_content.assets
            asset_revision = chapter_content.definition.scene.chapter_asset_revision
        else:
            asset_revision = pins.get("chapter_asset")
            if asset_revision:
                assets = resolve_chapter_assets(self._content_source, asset_revision)
            else:
                assets, asset_revision = chapter_assets_for_chapter(
                    self._content_source, persisted.chapter_id
                )
        return RunRecord(
            run_id=persisted.run_id,
            user_id=persisted.user_id,
            character_id=character_id,
            chapter_id=persisted.chapter_id,
            quest_session_id=persisted.quest_session_id,
            snapshot=persisted.snapshot,
            pipeline=self._pipeline_for(
                character_id=character_id,
                chapter_id=persisted.chapter_id,
                persona_revision=persona_revision,
                profile_revision=profile_revision,
                assets=assets,
                asset_revision=asset_revision,
                prior_archives=prior_archives,
                chapter_content=chapter_content,
            ),
            persona=self._pipeline_factory.persona_for(persona_revision),
            meeting_context=(
                MeetingContext(persisted.meeting_context)
                if persisted.meeting_context is not None
                else None
            ),
            # Request-scoped baseline: the axes as of this load. A turn's own deltas are
            # still exact (`send_message` captures `prev` before generating), but the
            # first `get` after a restart reports zeroes — the same thing a live store's
            # `get` reports between turns.
            prev_axes=_axes(persisted.snapshot.state),
            prior_archives=prior_archives,
            pass_archive=pass_archive_of(persisted.snapshot, persisted.quest_session_id),
            carryover_from_run_id=persisted.carryover_from_run_id,
            state_version=persisted.state_version,
            chapter_content=chapter_content,
            character_display_name=quest.display_name,
        )

    def _records_for(
        self, character_id: str, *, user_id: str = DEFAULT_POC_USER_ID
    ) -> dict[str, RunRecord]:
        """Every known run of one character **owned by `user_id`**, repository first.

        `list_runs` returns all statuses; eligibility filtering stays in
        `carryover_options`/`_resolve_carryover`. The returned dict is still the
        process-local cache (not just the listing) so lineage-bookkeeping-only records —
        the ones the repository does not know — keep taking part, but it is filtered by
        owner: the cache holds every run this process has touched, including other
        users', and handing those back would undo the filter `list_runs` just applied.
        """

        for persisted in self._repository.list_runs(user_id=user_id, character_id=character_id):
            self._sync(persisted)
        return {run_id: rec for run_id, rec in self._runs.items() if rec.user_id == user_id}

    def _dto(
        self,
        rec: RunRecord,
        *,
        character_dialogue: str | None,
        route: str | None,
        reaction: dict[str, Any] | None,
        prev_axes: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        snap = rec.snapshot
        used = len(snap.dialogue_turns)
        maximum = snap.contract.turn_limit
        remaining = max(0, maximum - used)
        axes = _axes(snap.state)
        baseline = prev_axes if prev_axes is not None else rec.prev_axes
        deltas = {k: axes[k] - baseline.get(k, axes[k]) for k in axes}
        spec = (
            rec.chapter_content.definition.display
            if rec.chapter_content is not None
            else chapter_spec(rec.chapter_id)
        )
        settlement = None
        evaluation: dict[str, Any]
        unlocked = None
        if snap.settlement is not None:
            s = snap.settlement
            settlement = {
                "outcome": s.outcome.value,
                "requiredCharacterAct": (
                    s.required_character_act.value if s.required_character_act else None
                ),
                "reasonCodes": list(s.reason_codes),
                "targetStage": s.target_stage.value if s.target_stage else None,
                "nextChapterId": s.next_chapter_id,
                "metrics": {
                    "positiveMeaningfulTurns": s.metrics.positive_meaningful_turns,
                    "distinctPositiveReasons": list(s.metrics.distinct_positive_reasons),
                    "prerequisiteSatisfied": s.metrics.prerequisite_disclosed,
                    "terminalBlockers": list(s.metrics.terminal_blockers),
                },
                "digest": s.digest,
            }
            evaluation = {
                "phase": "TERMINAL",
                "outcome": s.outcome.value,
                "completionAction": s.completion_action.value,
                "summary": "; ".join(s.reason_codes),
            }
            if s.outcome.value == "PASS":
                unlocked = s.next_chapter_id
        else:
            evaluation = {
                "phase": "IN_PROGRESS",
                "outcome": None,
                "completionAction": None,
                "summary": "관계 evidence 누적 중.",
            }

        messages = []
        if snap.opening_dialogue:
            messages.append(
                {"turnNo": 0, "role": "character", "text": snap.opening_dialogue}
            )
        for t in snap.dialogue_turns:
            messages.append({"turnNo": t.turn_no, "role": "user", "text": t.user_message})
            messages.append(
                {"turnNo": t.turn_no, "role": "character", "text": t.character_dialogue}
            )
        if snap.final_character_dialogue and snap.final_proposal:
            messages.append(
                {
                    "turnNo": snap.final_proposal.turn_no,
                    "role": "user",
                    "text": snap.final_proposal.user_message,
                }
            )
            messages.append(
                {
                    "turnNo": snap.final_proposal.turn_no,
                    "role": "character",
                    "text": snap.final_character_dialogue,
                }
            )

        body: dict[str, Any] = {
            "runId": rec.run_id,
            "characterId": rec.character_id,
            "chapterId": rec.chapter_id,
            "chapter": {
                "status": snap.status.value,
                "title": spec.title,
                "goalSummary": spec.goal_summary,
                "entryStage": snap.contract.entry_stage.value,
                "turnLimit": maximum,
            },
            "turn": {"used": used, "remaining": remaining, "maximum": maximum},
            "relationship": {
                "stage": snap.state.stage.value,
                "axes": axes,
                "deltas": deltas,
                "blockers": sorted(snap.state.blockers),
            },
            "messages": messages,
            "evaluation": evaluation,
            "settlement": settlement,
            "unlockedChapterId": unlocked,
        }
        if character_dialogue is not None:
            body["characterDialogue"] = character_dialogue
        if snap.final_proposal is not None:
            body["userFinalMessage"] = snap.final_proposal.user_message
        if reaction is not None:
            body["reaction"] = reaction
        carryover_debug = None
        if rec.carryover_from_run_id is not None:
            carryover_debug = {
                "fromRunId": rec.carryover_from_run_id,
                "priorChapterIds": [archive.chapter_id for archive in rec.prior_archives],
            }
        if self._include_debug:
            body["debug"] = {
                "route": route,
                "assessedThroughTurn": snap.assessed_through_turn,
                "pendingAssessmentTurns": list(snap.pending_assessment_turns),
                "contractChapterId": snap.contract.chapter_id,
                "questSessionId": rec.quest_session_id,
                "carryover": carryover_debug,
            }
        return body


def build_assessment_prompt_input(
    snapshot: SplitChapterSnapshot,
    *,
    turn_no: int,
    meeting_context: MeetingContext | None,
    prior_archives: tuple[ChapterDialogueArchive, ...] = (),
) -> AssessmentPromptInput:
    """The assessor input for one **already committed** turn of `snapshot`.

    Reads everything from the persisted transcript rather than from whatever the
    caller happens to hold: the turn's own user message and character line come from
    the committed `DialogueTurn`, and `history` is every turn before it. That is what
    lets the same builder serve both callers — `PocRunStore.send_message`, which has
    just committed the turn inline, and the outbox worker, which only ever sees the
    run as the repository stored it (spec §6: the assessor call happens outside the
    transaction that committed the dialogue, possibly in another process).
    """

    turn = next((turn for turn in snapshot.dialogue_turns if turn.turn_no == turn_no), None)
    if turn is None:
        raise ValueError(f"run {snapshot.run_id} has no committed dialogue turn {turn_no}")
    return AssessmentPromptInput(
        chapter_id=snapshot.contract.chapter_id,
        scene_key=snapshot.contract.scene_key,
        meeting_context=meeting_context,
        history=_history_from_turns(
            tuple(earlier for earlier in snapshot.dialogue_turns if earlier.turn_no < turn_no)
        ),
        current_user_message=turn.user_message,
        character_dialogue=turn.character_dialogue,
        prior_chapter_transcripts=prior_archives,
    )


def pass_archive_of(
    snapshot: SplitChapterSnapshot, quest_session_id: str
) -> ChapterDialogueArchive | None:
    """This run's own PASS archive, or None if it did not complete with PASS.

    A pure projection of the run's transcript, so it is rebuilt on rehydration rather
    than stored — the archive can never disagree with the dialogue rows it comes from.
    """

    if snapshot.status is not ChapterStatus.COMPLETED:
        return None
    if snapshot.settlement is None or snapshot.settlement.outcome is not ChapterOutcome.PASS:
        return None
    return build_successful_chapter_archive(snapshot, quest_session_id)


def _stored_dialogue(snapshot: SplitChapterSnapshot, turn_no: int) -> str | None:
    """The character line committed for `turn_no`, normal turn or terminal turn.

    The terminal turn is not in the snapshot's `dialogue_turns` — it is the proposal
    plus the final line — so it is matched separately here. Its key is written by
    `record_completion` rather than `commit_turn`, but the lookup is the same one.
    """

    for turn in snapshot.dialogue_turns:
        if turn.turn_no == turn_no:
            return turn.character_dialogue
    if (
        snapshot.final_proposal is not None
        and snapshot.final_proposal.turn_no == turn_no
        and snapshot.final_character_dialogue is not None
    ):
        return snapshot.final_character_dialogue
    return None


def _archive_digest(archive: ChapterDialogueArchive) -> str:
    """Identity of one carried-over archive for the pipeline cache key.

    `run_id` alone already identifies the transcript (one run produces one archive);
    the chapter id and message count make a stale key impossible to hide.
    """

    return f"{archive.run_id}:{archive.chapter_id}:{len(archive.messages)}"


def _prompt_version_pins(
    contract: ChapterContract, bundle: SplitPromptBundle | None = None
) -> dict[str, dict[str, str]]:
    """The three prompt versions this run's generation will actually compile with.

    Resolved through the compiler's own version resolver from the chapter's dialogue
    policy id plus the POC's two fixed knobs, so the stored pin cannot name a wire the
    POC does not run. The `hash` key the port allows is deliberately absent: compile-time
    prompt hashes are observability work this task does not do.
    """

    if bundle is not None:
        return {
            "dialogue": {"version": bundle.dialogue.prompt_version},
            "assessor": {"version": bundle.assessment.prompt_version},
            "final": {"version": bundle.final_dialogue.prompt_version},
        }
    policy_id = contract.dialogue_policy_id
    return {
        "dialogue": {
            "version": _r5_prompt_version_for(
                policy_id, kind="dialogue", writer_register=POC_WRITER_REGISTER
            )
        },
        "assessor": {
            "version": _r5_prompt_version_for(
                policy_id, kind="assessment", vocabulary=POC_ASSESSOR_VOCABULARY
            )
        },
        "final": {
            "version": _r5_prompt_version_for(
                policy_id, kind="final", writer_register=POC_WRITER_REGISTER
            )
        },
    }


def _model_config_pins(
    chapter_content: ResolvedChapterContent | None,
) -> dict[str, str]:
    if chapter_content is None:
        return dict(POC_MODEL_CONFIGS)
    bundle = chapter_content.prompt_bundle
    return {
        "dialogue": bundle.dialogue.model_config_revision,
        "assessor": bundle.assessment.model_config_revision,
        "final": bundle.final_dialogue.model_config_revision,
    }


def _generation_pins(
    chapter_content: ResolvedChapterContent | None,
) -> dict[str, dict[str, str | None]]:
    if chapter_content is None:
        return {}
    bundle = chapter_content.prompt_bundle
    return {
        "dialogue": {
            "prompt_version": bundle.dialogue.prompt_version,
            "response_schema_version": bundle.dialogue.response_schema_version,
            "validator_rule_set_version": None,
            "model_config_slot": "dialogue_model_config",
        },
        "assessor": {
            "prompt_version": bundle.assessment.prompt_version,
            "response_schema_version": bundle.assessment.response_schema_version,
            "validator_rule_set_version": bundle.assessment.relationship_rule_set_version,
            "model_config_slot": "assessor_model_config",
        },
        "final": {
            "prompt_version": bundle.final_dialogue.prompt_version,
            "response_schema_version": bundle.final_dialogue.response_schema_version,
            "validator_rule_set_version": None,
            "model_config_slot": "final_model_config",
        },
    }


_REPO_ROOT = Path(__file__).resolve().parents[3]


def default_content_source() -> ContentDefinitionSource:
    """평가·테스트·로컬 개발의 기본 콘텐츠 source — git `data/` 트리다(D6).

    서빙은 이것을 쓰지 않는다. `app.py`가 `RQC_DATABASE_URL`이 있을 때
    `PostgresContentSource`를 명시 주입하며, 그 경로에서 파일이 열리지 않음을
    `tests/test_poc_quest_wiring.py::test_serving_reads_no_files`가 고정한다.
    """

    return FileContentSource(_REPO_ROOT / "data")


def _axes(state: RelationshipState) -> dict[str, int]:
    return {
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
    }


def _generation_payload(job: GenerationJob) -> dict[str, str]:
    """Translate worker-internal states to the compact run DTO contract."""

    return {
        "generationJobId": job.job_id,
        "status": public_generation_status(job.status),
    }


def _history_from_turns(turns: tuple[Any, ...]) -> tuple[ChatMessage, ...]:
    """Committed dialogue turns as an alternating user/character `ChatMessage`
    tuple — the same shape `evaluation/split_chapter_live.py`'s turn loop builds
    for `DialoguePromptInput.history`/`AssessmentPromptInput.history`."""

    messages: list[ChatMessage] = []
    for turn in turns:
        messages.append(ChatMessage(ChatRole.USER, turn.user_message))
        messages.append(ChatMessage(ChatRole.ASSISTANT, turn.character_dialogue))
    return tuple(messages)


def _session_run_id(
    *, user_id: str, character_id: str, chapter_id: str, idempotency_key: str
) -> str:
    """Stable opaque aggregate id for a durable session-open command replay."""

    material = "\x1f".join((user_id, character_id, chapter_id, idempotency_key))
    return f"run_{hashlib.sha256(material.encode('utf-8')).hexdigest()[:24]}"


def _encode_playthrough_cursor(last_activity_at: datetime, playthrough_id: str) -> str:
    payload = json.dumps(
        [last_activity_at.isoformat(), playthrough_id],
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_playthrough_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        value = json.loads(base64.urlsafe_b64decode(padded).decode())
        timestamp = datetime.fromisoformat(value[0])
        playthrough_id = value[1]
        if timestamp.tzinfo is None or not isinstance(playthrough_id, str) or not playthrough_id:
            raise ValueError
        return timestamp, playthrough_id
    except (binascii.Error, IndexError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError("invalid playthrough cursor") from error


def _resolve_meeting_context(
    chapter_id: str,
    raw: str | None,
    *,
    authored_contexts: tuple[tuple[str, str], ...] | None = None,
) -> MeetingContext | None:
    """Keep a meeting-context fact only when this chapter authored one.

    Authored `meetingContexts` (any first-meeting definition, including Wang) win.
    The `FIRST_MEETING_CAFE` id is the legacy module-path fallback. Unspecified
    first-meeting runs default to a chance encounter. Chapters with an empty
    map (ch2/ch3) pass `None` through.
    """

    if authored_contexts is not None:
        if not authored_contexts:
            return None
        if raw is None:
            return MeetingContext.CHANCE_ENCOUNTER
        if raw not in dict(authored_contexts):
            raise ValueError(f"unknown meetingContext: {raw}")
        return MeetingContext(raw)
    if chapter_id != "FIRST_MEETING_CAFE":
        return None
    if raw is None:
        return MeetingContext.CHANCE_ENCOUNTER
    try:
        return MeetingContext(raw)
    except ValueError as exc:
        raise ValueError(f"unknown meetingContext: {raw}") from exc


def _reaction(
    prev: dict[str, int],
    state: RelationshipState,
    assessment: TurnAssessment,
) -> dict[str, Any]:
    axes = _axes(state)
    total = sum(axes[k] - prev.get(k, axes[k]) for k in axes)
    if total > 0:
        polarity = "POSITIVE"
    elif total < 0:
        polarity = "NEGATIVE"
    else:
        polarity = "NEUTRAL"
    reasons = [i.reason_code for i in assessment.impacts]
    return {
        "polarity": polarity,
        "label": f"이번 턴 변화 합 {total:+d}",
        "reasonCodes": reasons,
    }


# quest-v1 compatibility copies of each chapter's evaluation response context.
# quest-v2 reads these strings from its pinned split prompt bundle.
#
# Byte-verbatim copies of each chapter's own evaluation-runner response-context
# source. `poc_api` runtime code must not import `relationship_quest_chat.evaluation.*`,
# so these are duplicates, not re-exports — `tests/test_poc_live_generation.py`'s
# `test_response_context_matches_evaluation_source_ch{1,2,3}` import each evaluation
# original (in a test only) and assert byte-identical output, so the three cannot
# silently drift.
#
# The three dicts are genuinely different, not one shared source split three ways:
# ch1's `pass_act` is ACCEPT_WITH_CONDITION (no ACCEPT entry), while ch2 and ch3 both
# use ACCEPT — but ch2 and ch3 still carry their own distinct wording, confirmed by
# reading both evaluation modules directly (they are not the same dict reused).
#
# ch1 source: `evaluation.split_chapter_live._response_context`'s inline dict
# (split_chapter_live.py:1065-1074).
_CH1_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT_WITH_CONDITION: (
        "제안은 반갑게 받아들이되 작품과 구체적인 일정은 함께 정하도록 선택권을 남긴다."
    ),
    ObjectiveAct.DEFER: (
        "제안을 비난하지 않되 아직 이르다는 뜻을 분명히 하고 약속을 확정하지 않는다."
    ),
    ObjectiveAct.DECLINE: ("불편한 이유를 장황하게 설교하지 않고 이번 제안을 분명히 거절한다."),
}

# ch2 source: `evaluation.first_date_chapter_live._FIRST_DATE_RESPONSE_CONTEXTS`
# (first_date_chapter_live.py:61-73).
_CH2_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT: (
        "서로의 마음이 같다는 것을 분명하고 따뜻하게 받아들이고, 과장된 선언 없이 더 "
        "자주 보고 싶다는 뜻을 전한다."
    ),
    ObjectiveAct.DEFER: (
        "확인 발화를 비난하지 않되 아직 서로를 더 알아가야 한다는 뜻을 분명히 하고 "
        "관계를 확정하지 않는다."
    ),
    ObjectiveAct.DECLINE: (
        "정중하지만 분명하게 마음이 같지 않다는 뜻을 전하고 관계 진전을 거절한다."
    ),
}

# ch3 source: `evaluation.some_date_chapter_live._SOME_DATE_RESPONSE_CONTEXTS`
# (some_date_chapter_live.py:53-65).
_CH3_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT: (
        "고백을 분명하고 따뜻하게 받아들이고, 술기운이나 분위기 탓으로 돌리지 않은 채 "
        "서로 연인이 되자는 뜻을 전한다."
    ),
    ObjectiveAct.DEFER: (
        "고백을 비난하지 않되 지금 바로 관계를 확정하지 않고 더 천천히 확인하자는 뜻을 "
        "분명히 전한다."
    ),
    ObjectiveAct.DECLINE: (
        "정중하지만 분명하게 같은 마음이 아니라는 뜻을 전하고 연인 관계 진전을 거절한다."
    ),
}

_RESPONSE_CONTEXTS_BY_CHAPTER: dict[str, dict[ObjectiveAct, str]] = {
    "FIRST_MEETING_CAFE": _CH1_RESPONSE_CONTEXTS,
    "FIRST_DATE_MUSICAL": _CH2_RESPONSE_CONTEXTS,
    "SOME_DATE_YAJANG": _CH3_RESPONSE_CONTEXTS,
}


def _poc_response_context(
    chapter_id: str,
    settlement: FinalSettlementDecision,
    chapter_content: ResolvedChapterContent | None = None,
) -> str:
    """Chapter-aware response-context resolver — dispatches to the chapter's own
    verbatim-copied dict by `chapter_id`. A single ch1-only dict cannot serve every
    chapter: ch2/ch3's `pass_act` is `ACCEPT`, which does not exist in ch1's
    ACCEPT_WITH_CONDITION/DEFER/DECLINE dict and would `KeyError`."""
    if chapter_content is not None:
        assert settlement.required_character_act is not None
        return chapter_content.prompt_bundle.final_dialogue.response_context_for(
            settlement.required_character_act.value
        )
    return _RESPONSE_CONTEXTS_BY_CHAPTER[chapter_id][settlement.required_character_act]
