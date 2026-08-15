from __future__ import annotations

import hashlib
import inspect
import time
from dataclasses import dataclass, field
from typing import Any

from relationship_quest_chat.application.errors import AssessmentBarrierTimeout
from relationship_quest_chat.application.pipeline import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    PipelineFactory,
)
from relationship_quest_chat.application.split_generation import SplitModelPipeline
from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitChapterSnapshot,
    SplitRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterStatus, MeetingContext
from relationship_quest_chat.domain.chapter.module_registry import (
    CHAPTER_OPENING_LINE,
    UnknownChapterModule,
    chapter_module,
)
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    chapter_assets_for_chapter,
    resolve_chapter_assets,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import _r5_prompt_version_for
from relationship_quest_chat.domain.quest.models import (
    QuestChapterBinding,
    QuestSpec,
    QuestSpecError,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.turn_output import GenerationJob, public_generation_status
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)
from relationship_quest_chat.ports.split_run_repository import (
    PersistedRun,
    SplitRunRepository,
    UnknownRun,
)

# Final-proposal assessment barrier (spec §6). Only enqueue mode ever waits: inline
# mode has already projected every turn by the time a proposal is routed.
DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS: float = 10.0
FINAL_BARRIER_POLL_SECONDS: float = 0.25

# 한 quest session이 동시에 가질 수 있는 열린 run은 하나뿐이다 — 스키마의
# `uq_chapter_runs_open` 부분 유니크 인덱스 술어와 같은 집합.
OPEN_STATUSES = frozenset({ChapterStatus.ACTIVE, ChapterStatus.RESOLVING})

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

# The POC's fixed r5 wire: `PipelineFactory` compiles every prompt with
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


def _pass_archive_of(snapshot: SplitChapterSnapshot, quest_session_id: str):
    # Local import: assessment_input imports history_from_turns from this module.
    from relationship_quest_chat.application.assessment_input import pass_archive_of

    return pass_archive_of(snapshot, quest_session_id)


def history_from_turns(turns: tuple[Any, ...]) -> tuple[ChatMessage, ...]:
    """Committed dialogue turns as an alternating user/character `ChatMessage`
    tuple — the same shape `evaluation/split_chapter_live.py`'s turn loop builds
    for `DialoguePromptInput.history`/`AssessmentPromptInput.history`."""

    messages: list[ChatMessage] = []
    for turn in turns:
        messages.append(ChatMessage(ChatRole.USER, turn.user_message))
        messages.append(ChatMessage(ChatRole.ASSISTANT, turn.character_dialogue))
    return tuple(messages)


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


@dataclass
class AppContext:
    repository: SplitRunRepository
    pipeline_factory: PipelineFactory
    content_source: ContentDefinitionSource
    runtime: SplitChapterRuntime
    runs: dict[str, RunRecord]
    pending_assessments: dict[str, PendingAssessment]
    assessment_mode: str
    final_barrier_timeout_seconds: float
    include_debug: bool
    pipelines: dict[tuple[Any, ...], SplitModelPipeline] = field(default_factory=dict)


class ContextBound:
    """Shared handle access so moved methods keep `self._repository` etc."""

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx

    @property
    def _repository(self) -> SplitRunRepository:
        return self._ctx.repository

    @property
    def _pipeline_factory(self) -> PipelineFactory:
        return self._ctx.pipeline_factory

    @property
    def _content_source(self) -> ContentDefinitionSource:
        return self._ctx.content_source

    @property
    def _runtime(self) -> SplitChapterRuntime:
        return self._ctx.runtime

    @property
    def _runs(self) -> dict[str, RunRecord]:
        return self._ctx.runs

    @property
    def _pending_assessments(self) -> dict[str, PendingAssessment]:
        return self._ctx.pending_assessments

    @property
    def _assessment_mode(self) -> str:
        return self._ctx.assessment_mode

    @property
    def _final_barrier_timeout_seconds(self) -> float:
        return self._ctx.final_barrier_timeout_seconds

    @property
    def _include_debug(self) -> bool:
        return self._ctx.include_debug

    @property
    def _pipelines(self) -> dict[tuple[Any, ...], SplitModelPipeline]:
        return self._ctx.pipelines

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
            rec.pass_archive = _pass_archive_of(persisted.snapshot, rec.quest_session_id)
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
            prior_archives = lineage_chain(predecessor)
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
            prev_axes=axes(persisted.snapshot.state),
            prior_archives=prior_archives,
            pass_archive=_pass_archive_of(persisted.snapshot, persisted.quest_session_id),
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

    @staticmethod
    def _lineage_chain(rec: RunRecord) -> tuple[ChapterDialogueArchive, ...]:
        return lineage_chain(rec)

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
            tuple(archive_digest(a) for a in prior_archives),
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
                raise AssessmentBarrierTimeout(
                    run_id=rec.run_id,
                    cutoff_turn=cutoff,
                    assessed_through_turn=rec.snapshot.assessed_through_turn,
                    waited_seconds=now - started,
                    turn_unchanged=turn_unchanged,
                )
            time.sleep(min(FINAL_BARRIER_POLL_SECONDS, deadline - now))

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


def lineage_chain(rec: RunRecord) -> tuple[ChapterDialogueArchive, ...]:
    """This run's predecessors plus its own PASS archive."""

    if rec.pass_archive is None:
        raise ValueError("carryover run is not a PASS run")
    return (*rec.prior_archives, rec.pass_archive)


def stored_dialogue(snapshot: SplitChapterSnapshot, turn_no: int) -> str | None:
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


def archive_digest(archive: ChapterDialogueArchive) -> str:
    """Identity of one carried-over archive for the pipeline cache key.

    `run_id` alone already identifies the transcript (one run produces one archive);
    the chapter id and message count make a stale key impossible to hide.
    """

    return f"{archive.run_id}:{archive.chapter_id}:{len(archive.messages)}"


def prompt_version_pins(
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


def model_config_pins(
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


def generation_pins(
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


def axes(state: RelationshipState) -> dict[str, int]:
    return {
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
    }


def generation_payload(job: GenerationJob) -> dict[str, str]:
    """Translate worker-internal states to the compact run DTO contract."""

    return {
        "generationJobId": job.job_id,
        "status": public_generation_status(job.status),
    }


def session_run_id(
    *, user_id: str, character_id: str, chapter_id: str, idempotency_key: str
) -> str:
    """Stable opaque aggregate id for a durable session-open command replay."""

    material = "\x1f".join((user_id, character_id, chapter_id, idempotency_key))
    return f"run_{hashlib.sha256(material.encode('utf-8')).hexdigest()[:24]}"


def resolve_meeting_context(chapter_id: str, raw: str | None) -> MeetingContext | None:
    """Only ch1 (`FIRST_MEETING_CAFE`) has a meeting-context prompt fact; ch2/ch3
    pass `None` through. Unspecified ch1 defaults to the old synthetic-era default,
    a chance encounter."""

    if chapter_id != "FIRST_MEETING_CAFE":
        return None
    if raw is None:
        return MeetingContext.CHANCE_ENCOUNTER
    try:
        return MeetingContext(raw)
    except ValueError as exc:
        raise ValueError(f"unknown meetingContext: {raw}") from exc


def reaction(
    prev: dict[str, int],
    state: RelationshipState,
    assessment: TurnAssessment,
) -> dict[str, Any]:
    current = axes(state)
    total = sum(current[k] - prev.get(k, current[k]) for k in current)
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


def poc_response_context(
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


# Underscore aliases so moved method bodies keep the original local names.
_history_from_turns = history_from_turns
_stored_dialogue = stored_dialogue
_archive_digest = archive_digest
_prompt_version_pins = prompt_version_pins
_model_config_pins = model_config_pins
_generation_pins = generation_pins
_axes = axes
_generation_payload = generation_payload
_session_run_id = session_run_id
_resolve_meeting_context = resolve_meeting_context
_reaction = reaction
_poc_response_context = poc_response_context
_lineage_chain = lineage_chain
