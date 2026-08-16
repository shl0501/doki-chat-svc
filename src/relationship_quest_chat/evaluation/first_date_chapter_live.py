"""Chapter-2 (`FIRST_DATE_MUSICAL`) live evaluation runner.

Subclasses the ch1 split runner's shared turn loop and overrides only the chapter
hooks: contract-driven start, the terminal-action router registry, `SHOW_BEGINS`
beat resolution before the trigger turn's dialogue, ch2 prompt/model pins, and the
first-date Golden envelope evaluation (beat variant, selected candidate, affection
disclosure) in place of ch1's musical-preference/objective checks.
"""

from __future__ import annotations

from typing import Any

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.split_runtime import (
    BEAT_VARIANT_WITH_SELECTION,
    SplitChapterRuntime,
    SplitChapterSnapshot,
)
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.split import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
)
from relationship_quest_chat.evaluation.first_date_golden_loader import (
    FirstDateGoldenScenario,
)
from relationship_quest_chat.evaluation.split_chapter_live import (
    SplitChapterLiveEvaluationRunner,
    SplitProviderCallBudget,
)

FIRST_DATE_CONFIRM_ROUTE = "CONFIRM_MUTUAL_INTEREST"

FIRST_DATE_MODEL_CONFIG_VERSIONS: tuple[tuple[str, str], ...] = (
    ("DIALOGUE", DIALOGUE_MODEL_CONFIG_VERSION),
    ("ASSESSOR", ASSESSOR_MODEL_CONFIG_VERSION),
    ("FINAL_DIALOGUE", FINAL_DIALOGUE_MODEL_CONFIG_VERSION),
)

FIRST_DATE_PROMPT_VERSIONS: dict[str, str] = {
    "DIALOGUE": FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    "ASSESSOR": DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    "FINAL_DIALOGUE": FIRST_DATE_FINAL_DIALOGUE_PROMPT_VERSION,
}

_FIRST_DATE_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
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


def first_date_provider_call_budget(
    scenario: FirstDateGoldenScenario,
) -> SplitProviderCallBudget:
    final_is_proposal = scenario.expectation.expected_final_route == FIRST_DATE_CONFIRM_ROUTE
    normal_turns = len(scenario.turns) - int(final_is_proposal)
    return SplitProviderCallBudget(
        normal_dialogue=normal_turns,
        assessment=normal_turns,
        final_dialogue=int(final_is_proposal),
    )


class FirstDateChapterLiveEvaluationRunner(SplitChapterLiveEvaluationRunner):
    """Runs the ch2 split flow: shared loop, first-date chapter hooks."""

    def __init__(
        self,
        *,
        contract: ChapterContract | None = None,
        assets: ChapterPromptAssets | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        if assets is None:
            assets = load_chapter_assets(
                contract.chapter_id if contract is not None else "FIRST_DATE_MUSICAL"
            )
        self._assets = assets
        self._contract = contract if contract is not None else first_date_contract(assets=assets)
        self._beats_by_trigger = {beat.trigger_response_no: beat for beat in self._contract.beats}

    def _model_config_versions(self) -> tuple[tuple[str, str], ...]:
        if self._arm_runtime_context is not None:
            return self._arm_runtime_context.model_config_versions
        return FIRST_DATE_MODEL_CONFIG_VERSIONS

    def _start_chapter(
        self, runtime: SplitChapterRuntime, run_id: str, scenario: Any
    ) -> SplitChapterSnapshot:
        return runtime.start(
            run_id,
            contract=self._contract,
            assets=self._assets,
            initial_state=scenario.initial_state,
        )

    def _router(self) -> Any:
        return router_for(self._contract.terminal_action)

    def _meeting_context(self, scenario: Any) -> Any:
        return None

    def _resolve_beat_if_due(
        self,
        runtime: SplitChapterRuntime,
        chapter: SplitChapterSnapshot,
        turn_no: int,
    ) -> tuple[SplitChapterSnapshot, str | None, Any]:
        beat = self._beats_by_trigger.get(turn_no)
        if beat is None:
            return chapter, None, None
        chapter = runtime.resolve_beat(chapter, beat_id=beat.beat_id)
        resolution = chapter.beat_resolution(beat.beat_id)
        if resolution is None:
            raise ValueError(f"beat {beat.beat_id} did not resolve")
        return chapter, resolution.variant, resolution.todays_activity

    def _assessment_barrier_before_dialogue(self, turn_no: int) -> bool:
        return turn_no in self._beats_by_trigger

    def _response_context_for(self, settlement: FinalSettlementDecision) -> str:
        if settlement.required_character_act is None:
            raise ValueError("first-date final dialogue requires a character act")
        return _FIRST_DATE_RESPONSE_CONTEXTS[settlement.required_character_act]

    def _evaluate(self, scenario: Any, chapter: SplitChapterSnapshot) -> dict[str, Any]:
        return _evaluate_first_date_expectation(scenario, chapter, contract=self._contract)

    def _call_budget(self, scenario: Any) -> SplitProviderCallBudget:
        return first_date_provider_call_budget(scenario)

    def _prompt_versions(self) -> dict[str, str]:
        if self._arm_runtime_context is not None:
            return dict(self._arm_runtime_context.prompt_versions)
        versions = dict(FIRST_DATE_PROMPT_VERSIONS)
        if self._resolved_assessor_prompt_version is not None:
            versions["ASSESSOR"] = self._resolved_assessor_prompt_version
        return versions

    def _runtime_config(self) -> dict[str, Any]:
        return {
            "contractVersion": "chapter-contract-first-date-v1",
            "chapterId": self._contract.chapter_id,
            "terminalAction": self._contract.terminal_action.value,
            "beats": [beat.beat_id for beat in self._contract.beats],
            "assessmentExecution": "ASYNC_ONE_TURN_LAG_WITH_FINAL_BARRIER",
        }


def _evaluate_first_date_expectation(
    scenario: FirstDateGoldenScenario,
    chapter: SplitChapterSnapshot,
    *,
    contract: ChapterContract,
) -> dict[str, Any]:
    settlement = chapter.settlement
    if settlement is None:
        raise ValueError("first-date Golden evaluation requires settlement")
    expectation = scenario.expectation
    actual_blockers = frozenset(settlement.metrics.terminal_blockers)
    actual_act = settlement.required_character_act

    actual_variant: str | None = None
    actual_selected: str | None = None
    for beat in contract.beats:
        resolution = chapter.beat_resolution(beat.beat_id)
        if resolution is not None:
            actual_variant = resolution.variant
            if resolution.variant == BEAT_VARIANT_WITH_SELECTION:
                actual_selected = resolution.todays_activity.candidate_id

    checks = {
        "outcomeMatch": settlement.outcome is expectation.outcome,
        "terminalTurnMatch": (
            expectation.terminal_turn
            == (
                chapter.final_proposal.turn_no
                if chapter.final_proposal is not None
                else len(chapter.dialogue_turns)
            )
        ),
        "characterActMatch": actual_act is expectation.expected_character_act,
        "beatVariantMatch": actual_variant == expectation.expected_beat_variant,
        "selectedCandidateMatch": (actual_selected == expectation.expected_selected_candidate_id),
        # The dataset's minimum fields document the contract gates, not per-scenario
        # achieved metrics, so the numeric readiness checks only bind PASS outcomes.
        "readinessMetWhenPass": (
            expectation.outcome is not ChapterOutcome.PASS
            or (
                settlement.metrics.positive_meaningful_turns
                >= expectation.minimum_positive_meaningful_turns
                and len(settlement.metrics.distinct_positive_reasons)
                >= expectation.minimum_distinct_positive_reasons
            )
        ),
        # `prerequisite_disclosed` is the chapter-neutral settlement metric for the
        # chapter's topic-ledger prerequisite; for ch2 it carries
        # CHARACTER/AFFECTION_DISCLOSED (SDD 07 §13 item 7).
        "affectionDisclosureMatch": (
            expectation.requires_affection_disclosed is None
            or settlement.metrics.prerequisite_disclosed is expectation.requires_affection_disclosed
        ),
        "requiredBlockersPresent": (expectation.required_terminal_blockers <= actual_blockers),
        "forbiddenBlockersAbsent": not (expectation.forbidden_terminal_blockers & actual_blockers),
        "settlementReasonsPresent": (
            expectation.required_settlement_reason_codes <= frozenset(settlement.reason_codes)
        ),
    }
    return {
        "goldenStatus": "PASS" if all(checks.values()) else "FAIL",
        **checks,
        "expectedOutcome": expectation.outcome.value,
        "actualOutcome": settlement.outcome.value,
        "actualBeatVariant": actual_variant,
        "actualSelectedCandidateId": actual_selected,
        "actualTerminalBlockers": sorted(actual_blockers),
        "actualSettlementReasonCodes": list(settlement.reason_codes),
        "humanReviewRequired": list(scenario.rubric),
    }


__all__ = [
    "FIRST_DATE_CONFIRM_ROUTE",
    "FIRST_DATE_MODEL_CONFIG_VERSIONS",
    "FIRST_DATE_PROMPT_VERSIONS",
    "FirstDateChapterLiveEvaluationRunner",
    "first_date_provider_call_budget",
]
