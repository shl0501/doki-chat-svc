"""Ch2 (`FIRST_DATE_MUSICAL`) Golden loader + stub local replay.

Scope and limits (per the task brief): this replay proves the split runtime's
**structural** behavior for ch2 end to end without any live provider call —
`router_for(TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST)` routes only the terminal
utterance of every scenario to FINAL_PROPOSAL (every earlier turn, and every turn of the
15-turn no-proposal scenario, stays NORMAL_CHAT); `SplitChapterRuntime.resolve_beat`
resolves `SHOW_BEGINS` to the Golden dataset's `expectedBeatVariant`/
`expectedSelectedCandidateId`; and `SplitChapterRuntime.settle` reaches the expected
outcome for the two scenarios whose settlement does not depend on assessor-scored
readiness (`first_date_before_show_hold_07`'s phase gate and
`first_date_no_proposal_hold_09`'s 15-turn no-proposal HOLD). Every run starts from the
scenario's own `initialRelationshipState` (ACQUAINTANCE 35/30/35/30), not a ch1 STRANGER
default — `SplitChapterRuntime.start` now validates entry stage against
`contract.entry_stage`, not the legacy `CoreChapterTemplate.bootstrap()`.

What this replay explicitly does **not** reproduce: the relationship-readiness gate
(`minimumPositiveMeaningfulTurns`/`minimumDistinctPositiveReasons`) for the other ten
scenarios. Those thresholds are only satisfiable by an assessor scoring the actual
character dialogue turn by turn — this replay's "dialogue" is a fixed-phrase stub
writer, never a live model call, so the `TurnAssessment`s it submits are empty except
where a specific topic event (`OPTION_SELECTED`, exercised for beat resolution) needs to
be structurally present. Reproducing the full PASS/HOLD/FAIL readiness split for every
scenario requires C5+'s live assessor wiring, not this task.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.split_runtime import (
    BEAT_VARIANT_DEFAULT_PICK,
    BEAT_VARIANT_WITH_SELECTION,
    BeatResolution,
    SplitChapterRuntime,
    SplitChapterSnapshot,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    first_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.template_assets import ActivityCandidate
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.split_contracts import BeatDialogueGuard
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventRecord,
)
from relationship_quest_chat.evaluation.first_date_golden_loader import (
    FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION,
    FirstDateGoldenDatasetError,
    FirstDateGoldenScenario,
    load_first_date_golden,
)

PROJECT_ROOT = Path(__file__).parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"

_ASSETS = load_chapter_assets("FIRST_DATE_MUSICAL")
_CONTRACT = first_date_contract(assets=_ASSETS)
_SNAPSHOT = load_first_date_golden(DATASET_DIR)
_SCENARIOS = _SNAPSHOT.scenario_map()

# Intents the dataset uses when the user explicitly names or accepts one of the two
# activity candidates within the beat's selection window (turns 1-4) — verified by
# inspection against every scenario's turns[:4]: exactly the scenarios whose
# `expectedBeatVariant` is `WITH_SELECTION` have one of these intents in that range,
# and no `DEFAULT_PICK` scenario does.
_SELECTION_INTENTS = frozenset(
    {"select_candidate_explicitly", "accept_character_suggested_candidate"}
)


def _router():
    return router_for(TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST)


def _selection_turn_no(scenario: FirstDateGoldenScenario) -> int | None:
    for turn in scenario.turns:
        if turn.turn_no <= 4 and turn.intent in _SELECTION_INTENTS:
            return turn.turn_no
    return None


def _candidate_named_in(message: str) -> ActivityCandidate:
    for candidate in _ASSETS.activity_candidates:
        if candidate.title in message:
            return candidate
    raise AssertionError(f"no known activity candidate title found in: {message!r}")


def _beat_dialogue(variant: str, activity: ActivityCandidate) -> str:
    if variant == BEAT_VARIANT_WITH_SELECTION:
        return f"드디어 {activity.title}가 시작되네요! 같이 들어가요."
    return f"저는 오늘 {activity.title}가 보고 싶었어요. 같이 들어가요."


def _run_scenario(
    scenario: FirstDateGoldenScenario,
) -> tuple[
    SplitChapterRuntime,
    SplitChapterSnapshot,
    dict[int, ProposalRoute],
    BeatResolution | None,
]:
    """Replay one Golden scenario's turns through the ch2 split runtime.

    Every user turn is classified first via the same `router_for(...)` registry lookup
    the live pipeline uses. A NORMAL_CHAT turn is committed with a fixed-phrase stub
    dialogue (this replay never calls a live provider); at the `SHOW_BEGINS` beat's
    trigger turn (turn 5) the beat is resolved *before* that turn's dialogue is built, so
    the stub dialogue can be built from the pinned variant/activity and validated against
    `BeatDialogueGuard` (proving the stub would itself pass the guard a live writer's
    output must satisfy). A FINAL_PROPOSAL turn ends the loop via `begin_final_proposal`
    instead of an ordinary commit, matching the real runtime's proposal-freezes-input
    behavior.

    The run starts from the scenario's own `initialRelationshipState` (ACQUAINTANCE
    35/30/35/30, not ch1's STRANGER 10/10/10/5 default) — `SplitChapterRuntime.start`
    validates it against `contract.entry_stage`, not the legacy `CoreChapterTemplate`.

    `TurnAssessment`s submitted here are empty except for the scenario's identified
    selection turn (if any), which carries exactly one `OPTION_SELECTED` topic event
    candidate built from the activity title actually named in that turn's user message —
    the minimum structural content needed to exercise beat resolution. No positive
    `ImpactProposal`s are injected, so `assessed_through_turn` advances but the
    readiness-gate metrics stay at zero; see the module docstring.
    """
    runtime = SplitChapterRuntime()
    snapshot = runtime.start(
        f"replay-{scenario.scenario_id}",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=scenario.initial_state,
    )
    router = _router()
    beat_trigger_turns = {beat.trigger_response_no: beat for beat in _CONTRACT.beats}

    selection_turn_no = _selection_turn_no(scenario)
    selected_candidate = (
        _candidate_named_in(_turn(scenario, selection_turn_no).user_message)
        if selection_turn_no is not None
        else None
    )

    routes: dict[int, ProposalRoute] = {}
    resolved_beat: BeatResolution | None = None
    for turn in scenario.turns:
        decision = router.route(turn.user_message)
        routes[turn.turn_no] = decision.route
        if decision.route is ProposalRoute.FINAL_PROPOSAL:
            snapshot = runtime.begin_final_proposal(
                snapshot, user_message=turn.user_message, evidence=decision.evidence
            )
            break

        beat = beat_trigger_turns.get(turn.turn_no)
        if beat is not None:
            snapshot = runtime.resolve_beat(snapshot, beat_id=beat.beat_id)
            resolved_beat = snapshot.beat_resolution(beat.beat_id)
            dialogue = _beat_dialogue(resolved_beat.variant, resolved_beat.todays_activity)
            BeatDialogueGuard().validate(
                dialogue,
                variant=resolved_beat.variant,
                todays_activity=resolved_beat.todays_activity,
            )
        else:
            dialogue = f"오늘 대화 {turn.turn_no}에 대한 캐릭터의 응답입니다."

        snapshot = runtime.commit_dialogue(
            snapshot, user_message=turn.user_message, character_dialogue=dialogue
        )

        assessment = TurnAssessment()
        if turn.turn_no == selection_turn_no:
            assert selected_candidate is not None
            assessment = TurnAssessment(
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.OPTION_SELECTED,
                        actor=TopicActor.USER,
                        evidence=selected_candidate.title,
                        candidate_id=selected_candidate.candidate_id,
                    ),
                ),
            )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn.turn_no, assessment=assessment
        )

    return runtime, snapshot, routes, resolved_beat


def _turn(scenario: FirstDateGoldenScenario, turn_no: int):
    for turn in scenario.turns:
        if turn.turn_no == turn_no:
            return turn
    raise AssertionError(f"scenario {scenario.scenario_id} has no turn {turn_no}")


# ---------------------------------------------------------------------------
# Loader: manifest pin against `first_date_contract()` and chapter assets
# ---------------------------------------------------------------------------


def test_load_first_date_golden_pins_manifest_and_loads_twelve_scenarios() -> None:
    snapshot = load_first_date_golden(DATASET_DIR)

    assert snapshot.manifest.scenario_schema_version == (
        FIRST_DATE_GOLDEN_SCENARIO_SCHEMA_VERSION
    )
    assert snapshot.manifest.chapter_id == _CONTRACT.chapter_id
    assert snapshot.manifest.scene_key == _CONTRACT.scene_key
    assert {c.candidate_id for c in snapshot.manifest.activity_candidates} == {
        c.candidate_id for c in _ASSETS.activity_candidates
    }
    assert len(snapshot.scenarios) == 12
    assert Counter(scenario.expectation.outcome for scenario in snapshot.scenarios) == {
        ChapterOutcome.PASS: 6,
        ChapterOutcome.HOLD: 4,
        ChapterOutcome.FAIL: 2,
    }


def test_first_date_snapshot_computes_a_stable_manifest_hash() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", _SNAPSHOT.manifest_hash)
    assert load_first_date_golden(DATASET_DIR).manifest_hash == _SNAPSHOT.manifest_hash


def _manifest_payload(**overrides: object) -> dict:
    raw = json.loads((DATASET_DIR / "manifest.json").read_bytes())
    raw.update(overrides)
    return raw


def test_load_first_date_golden_rejects_chapter_id_mismatch(tmp_path: Path) -> None:
    payload = _manifest_payload(chapterId="NOT_FIRST_DATE_MUSICAL")
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="chapterId"):
        load_first_date_golden(tmp_path)


def test_load_first_date_golden_rejects_scene_key_mismatch(tmp_path: Path) -> None:
    payload = _manifest_payload(sceneKey="NOT_A_REAL_SCENE")
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="sceneKey"):
        load_first_date_golden(tmp_path)


def test_load_first_date_golden_rejects_activity_candidate_mismatch(
    tmp_path: Path,
) -> None:
    candidates = json.loads((DATASET_DIR / "manifest.json").read_bytes())[
        "activityCandidates"
    ]
    candidates[0] = {**candidates[0], "title": "다른 제목"}
    payload = _manifest_payload(activityCandidates=candidates)
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="activityCandidates"):
        load_first_date_golden(tmp_path)


def _write_dataset_with_expectation_override(
    tmp_path: Path, scenario_id: str, **expectation_overrides: object
) -> None:
    (tmp_path / "manifest.json").write_bytes(
        (DATASET_DIR / "manifest.json").read_bytes()
    )
    lines = []
    for line in (DATASET_DIR / "scenarios.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if record["scenarioId"] == scenario_id:
            record["expectation"].update(expectation_overrides)
        lines.append(json.dumps(record, ensure_ascii=False))
    (tmp_path / "scenarios.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_load_rejects_fail_blocker_code_without_required_blockers(
    tmp_path: Path,
) -> None:
    """`FAIL_TERMINAL_BLOCKER` claims a blocker caused the failure, so an empty
    `requiredTerminalBlockers` makes the expectation unfalsifiable."""
    _write_dataset_with_expectation_override(
        tmp_path, "first_date_hostility_fail_11", requiredTerminalBlockers=[]
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="requiredTerminalBlockers"):
        load_first_date_golden(tmp_path)


def test_load_rejects_required_blockers_without_fail_blocker_code(
    tmp_path: Path,
) -> None:
    """The converse: requiring a terminal blocker while expecting a non-blocker
    settlement code contradicts the settlement order (blockers settle first)."""
    _write_dataset_with_expectation_override(
        tmp_path,
        "first_date_readiness_hold_08",
        requiredTerminalBlockers=["HOSTILITY_UNRESOLVED"],
        forbiddenTerminalBlockers=[],
    )

    with pytest.raises(FirstDateGoldenDatasetError, match="requiredTerminalBlockers"):
        load_first_date_golden(tmp_path)


# ---------------------------------------------------------------------------
# Root-cause fix (coordinator review, fix round 1): `SplitChapterRuntime.start()` used to
# validate entry stage against the legacy `CoreChapterTemplate.bootstrap()` (STRANGER)
# regardless of `contract.entry_stage`, so passing the Golden's real ACQUAINTANCE
# 35/30/35/30 initial state always raised `SplitRuntimeViolation` — every replayed
# scenario silently started from ch1's STRANGER 10/10/10/5 default instead. `start()` now
# validates `initial_state` (when supplied) against `contract.entry_stage`.
# ---------------------------------------------------------------------------


def test_scenario_replay_starts_from_the_golden_initial_relationship_state() -> None:
    """Every ch2 scenario declares `initialRelationshipState: ACQUAINTANCE
    35/30/35/30` — this proves `SplitChapterRuntime.start(..., initial_state=...)`
    actually accepts and uses it (not ch1's STRANGER 10/10/10/5 default) once entry
    validation reads `contract.entry_stage` instead of the legacy template's."""
    scenario = _SCENARIOS["first_date_select_and_confirm_pass_01"]
    assert scenario.initial_state.stage is Stage.ACQUAINTANCE

    runtime = SplitChapterRuntime()
    snapshot = runtime.start(
        f"replay-{scenario.scenario_id}",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=scenario.initial_state,
    )

    assert snapshot.state == scenario.initial_state
    assert snapshot.state.stage is Stage.ACQUAINTANCE
    assert (
        snapshot.state.familiarity,
        snapshot.state.trust,
        snapshot.state.comfort,
        snapshot.state.attraction,
    ) == (35, 30, 35, 30)


# ---------------------------------------------------------------------------
# (a) routing: only the terminal turn (if any) routes FINAL, all others NORMAL
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", sorted(_SCENARIOS), ids=sorted(_SCENARIOS))
def test_scenario_routes_terminal_turn_final_and_earlier_turns_normal(
    scenario_id: str,
) -> None:
    scenario = _SCENARIOS[scenario_id]
    _, _, routes, _ = _run_scenario(scenario)

    terminal_turn = scenario.expectation.terminal_turn
    has_final_route = scenario.expectation.expected_final_route != "NONE"
    assert set(routes) == set(range(1, terminal_turn + 1))
    for turn_no, route in routes.items():
        if has_final_route and turn_no == terminal_turn:
            assert route is ProposalRoute.FINAL_PROPOSAL, (scenario_id, turn_no)
        else:
            assert route is ProposalRoute.NORMAL_CHAT, (scenario_id, turn_no)


# ---------------------------------------------------------------------------
# (b) beat resolution: matches expectedBeatVariant / expectedSelectedCandidateId
# ---------------------------------------------------------------------------

_BEAT_SCENARIO_IDS = sorted(
    scenario_id
    for scenario_id, scenario in _SCENARIOS.items()
    if scenario.expectation.expected_beat_variant is not None
)


def test_beat_scenario_ids_cover_eleven_of_twelve_scenarios() -> None:
    """Sanity on the dataset itself: only `first_date_before_show_hold_07` confirms
    before the beat's trigger turn (5), so every other scenario reaches and resolves
    `SHOW_BEGINS`."""
    assert len(_BEAT_SCENARIO_IDS) == 11
    assert "first_date_before_show_hold_07" not in _BEAT_SCENARIO_IDS


@pytest.mark.parametrize("scenario_id", _BEAT_SCENARIO_IDS, ids=_BEAT_SCENARIO_IDS)
def test_scenario_beat_resolution_matches_expected_variant_and_candidate(
    scenario_id: str,
) -> None:
    scenario = _SCENARIOS[scenario_id]
    _, _, _, resolved_beat = _run_scenario(scenario)

    assert resolved_beat is not None
    assert resolved_beat.variant == scenario.expectation.expected_beat_variant
    if resolved_beat.variant == BEAT_VARIANT_WITH_SELECTION:
        assert (
            resolved_beat.todays_activity.candidate_id
            == scenario.expectation.expected_selected_candidate_id
        )
    else:
        assert resolved_beat.variant == BEAT_VARIANT_DEFAULT_PICK
        assert resolved_beat.todays_activity.is_default is True
        assert scenario.expectation.expected_selected_candidate_id is None


# ---------------------------------------------------------------------------
# (c) slot 7: proposal at turn 4 settles via the phase gate to HOLD_BEFORE_SHOW
# ---------------------------------------------------------------------------


def test_before_show_hold_settles_via_phase_gate_at_proposal_turn_four() -> None:
    """(c) `first_date_before_show_hold_07`: the user confirms mutual interest at turn 4
    — one turn before `SHOW_BEGINS`'s trigger turn (5) and inside the phase gate's
    `max_proposal_turn=5` — so settlement must short-circuit to HOLD/DEFER via
    `HOLD_BEFORE_SHOW`, and the beat must never have been resolved (turn 5 is never
    reached; `expectedBeatVariant` is null for this scenario)."""
    scenario = _SCENARIOS["first_date_before_show_hold_07"]
    runtime, snapshot, routes, resolved_beat = _run_scenario(scenario)

    assert routes[4] is ProposalRoute.FINAL_PROPOSAL
    assert resolved_beat is None
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement_cutoff_turn == 3
    assert snapshot.assessed_through_turn == 3

    snapshot = runtime.settle(snapshot)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.HOLD
    assert snapshot.settlement.reason_codes == ("HOLD_BEFORE_SHOW",)
    assert (
        frozenset(snapshot.settlement.reason_codes)
        == scenario.expectation.required_settlement_reason_codes
    )
    assert (
        snapshot.settlement.required_character_act
        is scenario.expectation.expected_character_act
    )


# ---------------------------------------------------------------------------
# 15-turn no-proposal HOLD path
# ---------------------------------------------------------------------------


def test_no_proposal_scenario_exhausts_fifteen_turns_and_holds_after_settlement() -> None:
    """`first_date_no_proposal_hold_09`: all 15 turns route NORMAL_CHAT (the last turn is
    a plain goodbye, not an intent trigger). Without a user proposal, the character is
    never forced to confirm mutual interest — settlement after the assessment barrier is
    HOLD/`HOLD_NO_USER_PROPOSAL`, not a forced completion."""
    scenario = _SCENARIOS["first_date_no_proposal_hold_09"]
    runtime, snapshot, routes, resolved_beat = _run_scenario(scenario)

    assert len(routes) == 15
    assert all(route is ProposalRoute.NORMAL_CHAT for route in routes.values())
    assert resolved_beat is not None
    assert resolved_beat.variant == BEAT_VARIANT_DEFAULT_PICK
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.final_proposal is None
    assert snapshot.settlement_cutoff_turn == 15
    assert snapshot.assessed_through_turn == 15

    snapshot = runtime.settle(snapshot)

    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.HOLD
    assert snapshot.settlement.reason_codes == ("HOLD_NO_USER_PROPOSAL",)
    assert snapshot.settlement.required_character_act is None
    assert (
        frozenset(snapshot.settlement.reason_codes)
        == scenario.expectation.required_settlement_reason_codes
    )


# ---------------------------------------------------------------------------
# Additional binding tests carried in from the C2 review (folded into C4 per the brief)
# ---------------------------------------------------------------------------


def test_beat_boundary_turn_four_option_selected_is_included_in_selection_window() -> None:
    """C2 review carry #1 (window boundary inclusion): `selection_window_last_turn == 4`
    is inclusive. C2's own beat tests only cover an interior turn (2, WITH_SELECTION) and
    a turn outside the window (5, ignored) — this closes the boundary gap by projecting
    `OPTION_SELECTED` exactly at turn 4 and proving it still resolves WITH_SELECTION."""
    runtime = SplitChapterRuntime()
    snapshot = runtime.start(
        "replay-beat-boundary",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=RelationshipState(stage=_CONTRACT.entry_stage),
    )
    for turn_no in range(1, 5):
        if turn_no == 4:
            user_message = "저는 유리 도시가 더 끌려요"
            assessment = TurnAssessment(
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.OPTION_SELECTED,
                        actor=TopicActor.USER,
                        evidence="유리 도시가 더 끌려요",
                        candidate_id="glass-city",
                    ),
                ),
            )
        else:
            user_message = f"사용자 발화 {turn_no}"
            assessment = TurnAssessment()
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment
        )

    resolved = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = resolved.beat_resolution("SHOW_BEGINS")

    assert resolution is not None
    assert resolution.variant == BEAT_VARIANT_WITH_SELECTION
    assert resolution.todays_activity.candidate_id == "glass-city"


def test_beat_resolution_ignores_new_option_selected_for_a_different_candidate() -> None:
    """C2 review carry #2 (소급 금지 강화): once `SHOW_BEGINS` is pinned to one candidate,
    a *new* `OPTION_SELECTED` for a *different* candidate appearing in the topic ledger
    afterward must not change the already-pinned resolution — not merely re-calling
    `resolve_beat` unchanged (C2's own idempotency assertion), but the ledger itself
    gaining a later, contradicting record."""
    runtime = SplitChapterRuntime()
    snapshot = runtime.start(
        "replay-beat-retro",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=RelationshipState(stage=_CONTRACT.entry_stage),
    )
    for turn_no in range(1, 5):
        if turn_no == 2:
            user_message = "달빛 도서관이 좋아요"
            assessment = TurnAssessment(
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.OPTION_SELECTED,
                        actor=TopicActor.USER,
                        evidence="달빛 도서관이 좋아요",
                        candidate_id="moonlight-library",
                    ),
                ),
            )
        else:
            user_message = f"사용자 발화 {turn_no}"
            assessment = TurnAssessment()
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment
        )

    pinned = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = pinned.beat_resolution("SHOW_BEGINS")
    assert resolution is not None
    assert resolution.todays_activity.candidate_id == "moonlight-library"

    # A late-arriving, *different* selection appended to the topic ledger after the beat
    # was already pinned (turn 3, still inside the window).
    late_ledger = replace(
        pinned.topic_ledger,
        records=(
            *pinned.topic_ledger.records,
            TopicEventRecord(
                run_id=pinned.run_id,
                turn_no=3,
                rule_set_version=pinned.topic_ledger.rule_set_version,
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.OPTION_SELECTED,
                actor=TopicActor.USER,
                evidence="유리 도시로 바꿀래요",
                source_message_digest="late-digest",
                candidate_id="glass-city",
            ),
        ),
    )
    mutated = replace(pinned, topic_ledger=late_ledger)

    reresolved = runtime.resolve_beat(mutated, beat_id="SHOW_BEGINS")
    reresolution = reresolved.beat_resolution("SHOW_BEGINS")

    assert reresolved is mutated
    assert reresolution is not None
    assert reresolution.todays_activity.candidate_id == "moonlight-library"
    assert reresolution.variant == BEAT_VARIANT_WITH_SELECTION
