"""`SplitChapterSnapshot` ↔ DB 행 dict 무손실 직렬화.

정본: `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`의 "의도적 편차(D0~D6)"와
그 아래 `relationship_events` 컬럼 매핑 문단. 스키마 정본은
`adapters/storage/postgres/schema.py`이며 이 모듈이 만드는 dict의 키는 그 컬럼명
(snake_case)과 글자 그대로 같다. jsonb payload 안쪽 키만 camelCase다 — 컬럼과 payload를
눈으로 구분하기 위한 규약이고 계획서의 D1 envelope 예시가 이 형태다.

**행 dict가 담지 않는 것**: `run_id`(호출자가 이미 안다), `turn_assessments.assessor_version`,
`dialogue_turns.client_message_id`, 모든 timestamp. 전부 adapter가 채운다.

**재수화 요령**: `snapshot_from_rows`는 `chapter_module(chapter_id)`로
`SplitChapterRuntime().start(...)`를 한 번 돌려 빈 스냅샷을 만든 뒤 `dataclasses.replace`로
덮는다. 그래서 `template`/`contract`/`assets`는 저장하지 않고 생성 경로와 같은 값으로
재파생된다. 재수화 필수 입력은 `run_id`와 `chapter_id`뿐이다 — `meeting_context`는 프롬프트
입력이지 런타임 상태가 아니다. `chapter_module`은 `domain/chapter/module_registry.py`의
챕터 카탈로그 정본이다(설계 §9.1). 이전에는 같은 값을 `poc_api.chapters`에서 읽었는데,
그것이 `adapters/storage → poc_api` 역방향 결합이라 §8.4의 방향 규약에 따라 끊었다.
선택 입력으로 `assets`(§9.2의 자산 주입 seam)를 받는다 — 넘기면 그 `ChapterPromptAssets`로
계약과 스냅샷을 만들고, 생략하면 기존 `load_chapter_assets` 파일 폴백을 그대로 탄다. 서빙
경로는 run에 pin된 content revision으로 해석한 자산을 넘기고, 평가·테스트 경로는 생략한다.

**저장하지 않고 파생하는 값**(전부 `snapshot_to_rows`가 스냅샷과 일치하는지 검사하고
어긋나면 `SplitSerdeError`를 던진다 — 조용히 손실되는 필드를 만들지 않기 위해서다):

* `template` — 항상 `CoreChapterTemplate.bootstrap()`(runtime `start()`의 기본값).
* `state.stage`/`state.version` — 각각 챕터 entry stage, `assessed_through_turn`.
  (projector만 version을 올리므로 `version == assessed_through_turn`이 불변이다.)
* `settlement_cutoff_turn` — 정산이 있으면 그 metrics 값, 아니면 proposal 턴-1,
  그것도 없는 비ACTIVE run은 턴 예산 소진이므로 커밋된 턴 수.
* `topic_ledger.processed_turns` — `assessed_through_turn`.
* `objective_ledger.processed_turns` — 같되, `complete()`가 objective engine을 proposal
  턴으로 한 번 더 돌리므로 최종 대사가 있는 COMPLETED run은 proposal 턴.
* `completion_events` — 최종 대사가 있는 COMPLETED run이면 `contract.completion_events`.
* `aggregate.meaningful_count` / `distinct_positive_reasons` — evidence ledger 파생
  (읽기 최적화용 비정규화 컬럼이며 재수화에 쓰지 않는다).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from relationship_quest_chat.application.split_runtime import (
    AssessmentSubmission,
    BeatResolution,
    DialogueTurn,
    FinalProposal,
    SplitChapterRuntime,
    SplitChapterSnapshot,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import BeatDefinition, ChapterContract
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    ChapterStatus,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.chapter.settlement import (
    FinalSettlementDecision,
    FinalSettlementMetrics,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
    load_chapter_assets,
)
from relationship_quest_chat.domain.objective.models import (
    OBJECTIVE_EVENT_RULE_SET_VERSION,
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveEventLedger,
    ObjectiveEventRecord,
)
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    AppliedImpact,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
    Stage,
    TurnEvidenceRecord,
)
from relationship_quest_chat.domain.topic.models import (
    TOPIC_EVENT_RULE_SET_VERSION,
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventLedger,
    TopicEventRecord,
)

ROUTE_NORMAL = "NORMAL"
ROUTE_FINAL = "FINAL"

KIND_TURN = "TURN"
KIND_IMPACT = "IMPACT"
KIND_FLAG = "FLAG"
KIND_BLOCKER = "BLOCKER"

# `settlements.character_act`는 NOT NULL인데 `required_character_act`는 제안 없는 정산에서
# None이다. 컬럼에는 이 문자열로 평탄화하고 재구성은 payload에서 한다(`ObjectiveAct`에
# 같은 이름의 멤버가 없으므로 값 충돌이 생기지 않는다).
NO_ACT = "NO_ACT"


class SplitSerdeError(ValueError):
    """스냅샷이 저장 표현으로 무손실 표현되지 않거나 행이 그 규약을 어길 때."""


@dataclass(frozen=True, slots=True)
class RunRows:
    """테이블 행 모양의 순수 dict 묶음. 키는 DB 컬럼명(snake_case)과 일치."""

    dialogue_turns: tuple[dict, ...]
    turn_assessments: tuple[dict, ...]
    relationship_events: tuple[dict, ...]
    topic_events: tuple[dict, ...]
    objective_events: tuple[dict, ...]
    aggregate: dict
    final_proposal: dict | None
    settlement: dict | None
    run_fields: dict


# ---------------------------------------------------------------------------
# 직렬화
# ---------------------------------------------------------------------------


def snapshot_to_rows(snapshot: SplitChapterSnapshot) -> RunRows:
    _assert_representable(snapshot)
    return RunRows(
        dialogue_turns=_dialogue_turn_rows(snapshot),
        turn_assessments=tuple(
            {
                "turn_no": submission.turn_no,
                "payload": turn_assessment_to_payload(submission.assessment),
            }
            for submission in snapshot.assessment_submissions
        ),
        relationship_events=_relationship_event_rows(snapshot.evidence_ledger),
        topic_events=_topic_event_rows(snapshot.topic_ledger),
        objective_events=_objective_event_rows(snapshot.objective_ledger),
        aggregate=_aggregate_row(snapshot),
        final_proposal=_final_proposal_row(snapshot.final_proposal),
        settlement=_settlement_row(snapshot),
        run_fields={
            "status": snapshot.status.value,
            "current_turn_no": (
                snapshot.final_proposal.turn_no
                if snapshot.final_proposal is not None
                else len(snapshot.dialogue_turns)
            ),
            "assessed_through_turn": snapshot.assessed_through_turn,
            "opening_dialogue": snapshot.opening_dialogue,
        },
    )


def _assert_representable(snapshot: SplitChapterSnapshot) -> None:
    """저장 표현이 되살릴 수 없는 스냅샷을 조용히 통과시키지 않는다."""

    contract = snapshot.contract
    if snapshot.template != CoreChapterTemplate.bootstrap():
        raise SplitSerdeError(
            "chapter template is not persisted; only the runtime default is representable"
        )
    if snapshot.state.stage is not contract.entry_stage:
        raise SplitSerdeError("relationship stage does not match the chapter entry stage")
    if snapshot.state.version != snapshot.assessed_through_turn:
        raise SplitSerdeError("relationship state version must equal assessed_through_turn")
    if snapshot.topic_ledger.processed_turns != snapshot.assessed_through_turn:
        raise SplitSerdeError("topic ledger is not aligned with assessed_through_turn")
    if snapshot.final_character_dialogue is not None and snapshot.final_proposal is None:
        raise SplitSerdeError("final dialogue without a final proposal is not representable")
    if snapshot.objective_ledger.processed_turns != _objective_processed_turns(
        status=snapshot.status,
        assessed_through_turn=snapshot.assessed_through_turn,
        final_proposal=snapshot.final_proposal,
        final_character_dialogue=snapshot.final_character_dialogue,
    ):
        raise SplitSerdeError("objective ledger processed turns are not derivable")
    if snapshot.settlement_cutoff_turn != _settlement_cutoff_turn(
        status=snapshot.status,
        committed_turns=len(snapshot.dialogue_turns),
        final_proposal=snapshot.final_proposal,
        settlement=snapshot.settlement,
    ):
        raise SplitSerdeError("settlement cutoff turn is not derivable")
    if snapshot.completion_events != _completion_events(
        contract=contract,
        status=snapshot.status,
        final_character_dialogue=snapshot.final_character_dialogue,
    ):
        raise SplitSerdeError("completion events are not derivable")


def _beat_by_trigger_turn(contract: ChapterContract) -> dict[int, BeatDefinition]:
    return {beat.trigger_response_no: beat for beat in contract.beats}


def _dialogue_turn_rows(snapshot: SplitChapterSnapshot) -> tuple[dict, ...]:
    beats = _beat_by_trigger_turn(snapshot.contract)
    trigger_by_beat_id = {beat.beat_id: turn_no for turn_no, beat in beats.items()}
    committed = len(snapshot.dialogue_turns)
    resolutions: dict[int, BeatResolution] = {}
    for resolution in snapshot.beat_resolutions:
        trigger = trigger_by_beat_id.get(resolution.beat_id)
        if trigger is None:
            raise SplitSerdeError(f"chapter contract has no beat: {resolution.beat_id}")
        if trigger > committed:
            # beat은 트리거 턴의 대사 행에 실려 저장된다. 그 턴이 아직 커밋되지 않았다면
            # 담을 행이 없다 — 버리지 않고 거부한다.
            raise SplitSerdeError(
                f"beat {resolution.beat_id} was resolved before its trigger turn was committed"
            )
        resolutions[trigger] = resolution

    rows: list[dict] = []
    for turn in snapshot.dialogue_turns:
        resolution = resolutions.get(turn.turn_no)
        rows.append(
            {
                "turn_no": turn.turn_no,
                "route": ROUTE_NORMAL,
                "user_message": turn.user_message,
                "character_dialogue": turn.character_dialogue,
                # character-dialogue-v2 발급 전까지 항상 NULL(계획 Global Constraints).
                "emotion": None,
                "beat_variant": resolution.variant if resolution else None,
                "beat_id": resolution.beat_id if resolution else None,
                "beat_candidate_id": (
                    resolution.todays_activity.candidate_id if resolution else None
                ),
            }
        )
    if snapshot.final_proposal is not None and snapshot.final_character_dialogue is not None:
        rows.append(
            {
                "turn_no": snapshot.final_proposal.turn_no,
                "route": ROUTE_FINAL,
                "user_message": snapshot.final_proposal.user_message,
                "character_dialogue": snapshot.final_character_dialogue,
                "emotion": None,
                "beat_variant": None,
                "beat_id": None,
                "beat_candidate_id": None,
            }
        )
    return tuple(rows)


def _relationship_event_rows(ledger: EvidenceLedger) -> tuple[dict, ...]:
    """D1: 턴마다 seq=0 envelope 행 + seq≥1 IMPACT/FLAG/BLOCKER 행."""

    rows: list[dict] = []
    for record in ledger.records:
        rows.append(
            {
                "turn_no": record.turn_no,
                "seq": 0,
                "kind": KIND_TURN,
                "axis": None,
                "delta": None,
                "reason": None,
                "evidence": None,
                "payload": {
                    "proposalDigest": record.proposal_digest,
                    "ruleSetVersion": record.rule_set_version,
                    "reasonCodes": sorted(record.reason_codes),
                    "meaningful": record.meaningful,
                    "positive": record.positive,
                    "stateVersionBefore": record.state_version_before,
                    "stateVersionAfter": record.state_version_after,
                },
            }
        )
        seq = 1
        for applied in record.applied_impacts:
            rows.append(
                {
                    "turn_no": record.turn_no,
                    "seq": seq,
                    "kind": KIND_IMPACT,
                    "axis": applied.axis.value,
                    # 엔진이 실제 적용한 값(assessor 요청값 아님).
                    "delta": applied.delta,
                    "reason": applied.reason_code,
                    "evidence": applied.evidence,
                    "payload": {
                        "direction": applied.direction.value,
                        "requestedMagnitude": applied.requested_magnitude.value,
                        "appliedMagnitude": applied.applied_magnitude.value,
                        "noveltyBasisPoints": applied.novelty_basis_points,
                    },
                }
            )
            seq += 1
        for kind, names in (
            (KIND_FLAG, sorted(record.flags_added)),
            (KIND_BLOCKER, sorted(record.blockers_added)),
        ):
            for name in names:
                rows.append(
                    {
                        "turn_no": record.turn_no,
                        "seq": seq,
                        "kind": kind,
                        "axis": None,
                        "delta": None,
                        "reason": name,
                        "evidence": None,
                        "payload": {},
                    }
                )
                seq += 1
    return tuple(rows)


def _topic_event_rows(ledger: TopicEventLedger) -> tuple[dict, ...]:
    rows: list[dict] = []
    seq_by_turn: dict[int, int] = {}
    for record in ledger.records:
        seq = seq_by_turn.get(record.turn_no, 0)
        seq_by_turn[record.turn_no] = seq + 1
        rows.append(
            {
                "turn_no": record.turn_no,
                "seq": seq,
                # 예: CHARACTER_PREFERENCE_DISCLOSED:MUSICAL
                "event_type": (f"{record.actor.value}_{record.kind.value}:{record.activity.value}"),
                "evidence": record.evidence,
                # D2: 컬럼만으로는 record가 재구성되지 않는다.
                "payload": {
                    "actor": record.actor.value,
                    "activity": record.activity.value,
                    "kind": record.kind.value,
                    "candidateId": record.candidate_id,
                    "sourceMessageDigest": record.source_message_digest,
                    "ruleSetVersion": record.rule_set_version,
                },
            }
        )
    return tuple(rows)


def _objective_event_rows(ledger: ObjectiveEventLedger) -> tuple[dict, ...]:
    return tuple(
        {
            "seq": seq,
            # D6: completion_events 표기와 같은 포맷.
            "event_type": f"{record.actor.value}/{record.act.value}:{record.activity.value}",
            "payload": {
                "turnNo": record.turn_no,
                "ruleSetVersion": record.rule_set_version,
                "actor": record.actor.value,
                "act": record.act.value,
                "activity": record.activity.value,
                "evidence": record.evidence,
                "sourceMessageDigest": record.source_message_digest,
            },
        }
        for seq, record in enumerate(ledger.records)
    )


def _aggregate_row(snapshot: SplitChapterSnapshot) -> dict:
    state = snapshot.state
    records = snapshot.evidence_ledger.records
    return {
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
        # 관측용 read-model. 엔진이 실제 evidence를 반영한 턴 수(record.meaningful —
        # assessor의 meaningful 필드가 아니다). **정산 readiness 입력이 아니다**:
        # judge는 재수화된 ledger에서 positive 레코드 수를 다시 센다
        # (`ChapterSettlementJudge.decide`의 positive_records). 부정 delta나 blocker
        # 턴은 meaningful=True / positive=False라 두 수가 갈라지므로 정산 판정에 이
        # 컬럼을 읽으면 안 된다.
        "meaningful_count": sum(1 for record in records if record.meaningful),
        # 이쪽은 judge와 같은 정의(positive 레코드의 reason 합집합) — 이름이 다른 이유다.
        "distinct_positive_reasons": sorted(
            {reason for record in records if record.positive for reason in record.reason_codes}
        ),
        "flags": sorted(state.flags),
        "blockers": sorted(state.blockers),
        # D4: novelty decay 입력. 바깥 순서(턴 순)는 그대로, 안쪽 frozenset만 정렬 list.
        "recent_turn_reasons": [sorted(reasons) for reasons in state.recent_turn_reasons],
        "assessed_through_turn": snapshot.assessed_through_turn,
    }


def _final_proposal_row(proposal: FinalProposal | None) -> dict | None:
    if proposal is None:
        return None
    return {
        "proposal_turn_no": proposal.turn_no,
        "user_message": proposal.user_message,
        "router_evidence": proposal.evidence,
    }


def _settlement_row(snapshot: SplitChapterSnapshot) -> dict | None:
    decision = snapshot.settlement
    if decision is None:
        return None
    state = snapshot.state
    return {
        "outcome": decision.outcome.value,
        "character_act": (
            decision.required_character_act.value
            if decision.required_character_act is not None
            else NO_ACT
        ),
        "hold_reason": (
            decision.reason_codes[0]
            if decision.outcome is ChapterOutcome.HOLD and decision.reason_codes
            else None
        ),
        # 정산 시점 4축. 스냅샷은 정산 당시 축을 따로 들고 있지 않으므로 현재 state를 쓴다
        # — barrier가 cutoff까지 기다린 뒤 정산하고 그 뒤로는 project될 assessment가 남지
        # 않는 것이 정상 경로다. 재수화는 이 컬럼이 아니라 aggregate에서 state를 복원한다.
        "axes_snapshot": {
            "familiarity": state.familiarity,
            "trust": state.trust,
            "comfort": state.comfort,
            "attraction": state.attraction,
        },
        "decision_digest": decision.digest,
        "rules_version": decision.rule_set_version,
        "metrics_version": decision.metric_catalog_version,
        # D3: 평탄 컬럼에 없는 metrics 블록·reason_codes·completion_action·target_stage·
        # next_chapter_id까지 전체 직렬형.
        "payload": _settlement_payload(decision),
    }


def _settlement_payload(decision: FinalSettlementDecision) -> dict:
    metrics = decision.metrics
    return {
        "outcome": decision.outcome.value,
        "requiredCharacterAct": (
            decision.required_character_act.value
            if decision.required_character_act is not None
            else None
        ),
        "reasonCodes": list(decision.reason_codes),
        "metrics": {
            "positiveMeaningfulTurns": metrics.positive_meaningful_turns,
            "distinctPositiveReasons": list(metrics.distinct_positive_reasons),
            "prerequisiteDisclosed": metrics.prerequisite_disclosed,
            "terminalBlockers": list(metrics.terminal_blockers),
            "proposalPresent": metrics.proposal_present,
            "assessedThroughTurn": metrics.assessed_through_turn,
            "settlementCutoffTurn": metrics.settlement_cutoff_turn,
            "evidenceLedgerDigest": metrics.evidence_ledger_digest,
            "topicLedgerDigest": metrics.topic_ledger_digest,
        },
        "completionAction": decision.completion_action.value,
        "targetStage": decision.target_stage.value if decision.target_stage else None,
        "nextChapterId": decision.next_chapter_id,
        "ruleSetVersion": decision.rule_set_version,
        "metricCatalogVersion": decision.metric_catalog_version,
        "digest": decision.digest,
    }


def turn_assessment_to_payload(assessment: TurnAssessment) -> dict:
    return {
        "schemaVersion": assessment.schema_version,
        "impacts": [
            {
                "axis": proposal.axis.value,
                "direction": proposal.direction.value,
                "magnitude": proposal.magnitude.value,
                "reasonCode": proposal.reason_code,
                "evidence": proposal.evidence,
            }
            for proposal in assessment.impacts
        ],
        "flagCandidates": sorted(assessment.flag_candidates),
        "blockerCandidates": sorted(assessment.blocker_candidates),
        "topicEventCandidates": [
            {
                "activity": candidate.activity.value,
                "kind": candidate.kind.value,
                "actor": candidate.actor.value,
                "evidence": candidate.evidence,
                "candidateId": candidate.candidate_id,
            }
            for candidate in assessment.topic_event_candidates
        ],
        "meaningful": assessment.meaningful,
    }


# ---------------------------------------------------------------------------
# 역직렬화
# ---------------------------------------------------------------------------


def snapshot_from_rows(
    *,
    run_id: str,
    chapter_id: str,
    rows: RunRows,
    assets: ChapterPromptAssets | None = None,
    contract: ChapterContract | None = None,
    initial_state: RelationshipState | None = None,
) -> SplitChapterSnapshot:
    """저장 행 → 스냅샷.

    `assets`는 §9.2의 자산 주입 seam이다. 서빙 경로는 run에 pin된 chapter_asset
    revision으로 해석한 자산을 넘기고, 평가·테스트 경로는 생략해 기존
    `load_chapter_assets` 폴백을 그대로 탄다. 계약 빌더와 `start()` **양쪽**에
    같은 값을 넘겨야 한다 — ch2·ch3 계약이 `relationship_canon`을 자산에서
    읽으므로, 한쪽만 주입하면 계약과 스냅샷의 자산이 어긋난다.
    """

    module = chapter_module(chapter_id) if contract is None or initial_state is None else None
    resolved_contract = (
        contract if contract is not None else module.contract_factory(assets=assets)  # type: ignore[union-attr]
    )
    resolved_initial_state = (
        initial_state if initial_state is not None else module.initial_state  # type: ignore[union-attr]
    )
    resolved_assets = (
        assets if assets is not None else load_chapter_assets(resolved_contract.chapter_id)
    )
    base = SplitChapterRuntime().start(
        run_id,
        contract=resolved_contract,
        initial_state=resolved_initial_state,
        assets=resolved_assets,
    )
    status = ChapterStatus(rows.run_fields["status"])
    assessed_through_turn = int(rows.run_fields["assessed_through_turn"])
    if int(rows.aggregate["assessed_through_turn"]) != assessed_through_turn:
        raise SplitSerdeError("run and aggregate disagree on assessed_through_turn")

    dialogue_turns, final_character_dialogue, beat_resolutions = _dialogue_from_rows(
        rows.dialogue_turns, contract=base.contract, assets=base.assets
    )
    final_proposal = _final_proposal_from_row(rows.final_proposal)
    if final_character_dialogue is not None and final_proposal is None:
        raise SplitSerdeError("a FINAL dialogue row requires a final proposal row")
    settlement = _settlement_from_row(rows.settlement)

    return replace(
        base,
        status=status,
        dialogue_turns=dialogue_turns,
        assessment_submissions=tuple(
            AssessmentSubmission(
                turn_no=int(row["turn_no"]),
                assessment=turn_assessment_from_payload(row["payload"]),
            )
            for row in sorted(rows.turn_assessments, key=lambda row: row["turn_no"])
        ),
        assessed_through_turn=assessed_through_turn,
        state=_state_from_aggregate(rows.aggregate, stage=resolved_initial_state.stage),
        evidence_ledger=_evidence_ledger_from_rows(run_id, rows.relationship_events),
        topic_ledger=_topic_ledger_from_rows(
            run_id, rows.topic_events, processed_turns=assessed_through_turn
        ),
        objective_ledger=_objective_ledger_from_rows(
            run_id,
            rows.objective_events,
            processed_turns=_objective_processed_turns(
                status=status,
                assessed_through_turn=assessed_through_turn,
                final_proposal=final_proposal,
                final_character_dialogue=final_character_dialogue,
            ),
        ),
        final_proposal=final_proposal,
        settlement_cutoff_turn=_settlement_cutoff_turn(
            status=status,
            committed_turns=len(dialogue_turns),
            final_proposal=final_proposal,
            settlement=settlement,
        ),
        settlement=settlement,
        final_character_dialogue=final_character_dialogue,
        beat_resolutions=beat_resolutions,
        completion_events=_completion_events(
            contract=base.contract,
            status=status,
            final_character_dialogue=final_character_dialogue,
        ),
        opening_dialogue=rows.run_fields.get("opening_dialogue"),
    )


def _dialogue_from_rows(
    rows: tuple[dict, ...],
    *,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
) -> tuple[tuple[DialogueTurn, ...], str | None, tuple[BeatResolution, ...]]:
    candidates = {candidate.candidate_id: candidate for candidate in assets.activity_candidates}
    beats = _beat_by_trigger_turn(contract)
    normal = sorted(
        (row for row in rows if row["route"] == ROUTE_NORMAL),
        key=lambda row: row["turn_no"],
    )
    final_rows = [row for row in rows if row["route"] == ROUTE_FINAL]
    if len(final_rows) > 1:
        raise SplitSerdeError("a run has at most one FINAL dialogue row")

    turns: list[DialogueTurn] = []
    resolutions: list[BeatResolution] = []
    for row in normal:
        turns.append(
            DialogueTurn(
                turn_no=int(row["turn_no"]),
                user_message=row["user_message"],
                character_dialogue=row["character_dialogue"],
            )
        )
        beat_id = row["beat_id"]
        if beat_id is None:
            continue
        beat = beats.get(int(row["turn_no"]))
        if beat is None or beat.beat_id != beat_id:
            raise SplitSerdeError(
                f"beat {beat_id} is not this chapter's beat for turn {row['turn_no']}"
            )
        candidate = _activity_candidate(candidates, row["beat_candidate_id"])
        resolutions.append(
            BeatResolution(
                beat_id=beat_id,
                variant=row["beat_variant"],
                todays_activity=candidate,
            )
        )
    final_dialogue = final_rows[0]["character_dialogue"] if final_rows else None
    return tuple(turns), final_dialogue, tuple(resolutions)


def _activity_candidate(
    candidates: dict[str, ActivityCandidate], candidate_id: str | None
) -> ActivityCandidate:
    try:
        return candidates[candidate_id]
    except KeyError as error:
        raise SplitSerdeError(
            f"chapter assets have no activity candidate: {candidate_id!r}"
        ) from error


def _state_from_aggregate(aggregate: dict, *, stage: Stage) -> RelationshipState:
    return RelationshipState(
        stage=stage,
        familiarity=int(aggregate["familiarity"]),
        trust=int(aggregate["trust"]),
        comfort=int(aggregate["comfort"]),
        attraction=int(aggregate["attraction"]),
        flags=frozenset(aggregate["flags"]),
        blockers=frozenset(aggregate["blockers"]),
        recent_turn_reasons=tuple(
            frozenset(reasons) for reasons in aggregate["recent_turn_reasons"]
        ),
        # projector만 version을 올린다 — 저장된 aggregate 커서가 곧 version이다.
        version=int(aggregate["assessed_through_turn"]),
    )


def _evidence_ledger_from_rows(run_id: str, rows: tuple[dict, ...]) -> EvidenceLedger:
    by_turn: dict[int, list[dict]] = {}
    for row in rows:
        by_turn.setdefault(int(row["turn_no"]), []).append(row)

    ledger = EvidenceLedger(run_id=run_id)
    for turn_no in sorted(by_turn):
        turn_rows = sorted(by_turn[turn_no], key=lambda row: row["seq"])
        envelope = turn_rows[0]
        if envelope["seq"] != 0 or envelope["kind"] != KIND_TURN:
            raise SplitSerdeError(f"turn {turn_no} has no relationship event envelope")
        payload = envelope["payload"]
        impacts: list[AppliedImpact] = []
        flags: list[str] = []
        blockers: list[str] = []
        for row in turn_rows[1:]:
            kind = row["kind"]
            if kind == KIND_IMPACT:
                impacts.append(_applied_impact(row))
            elif kind == KIND_FLAG:
                flags.append(row["reason"])
            elif kind == KIND_BLOCKER:
                blockers.append(row["reason"])
            else:
                raise SplitSerdeError(f"unsupported relationship event kind: {kind}")
        ledger = ledger.append(
            TurnEvidenceRecord(
                run_id=run_id,
                turn_no=turn_no,
                rule_set_version=payload["ruleSetVersion"],
                proposal_digest=payload["proposalDigest"],
                applied_impacts=tuple(impacts),
                reason_codes=frozenset(payload["reasonCodes"]),
                flags_added=frozenset(flags),
                blockers_added=frozenset(blockers),
                meaningful=bool(payload["meaningful"]),
                positive=bool(payload["positive"]),
                state_version_before=int(payload["stateVersionBefore"]),
                state_version_after=int(payload["stateVersionAfter"]),
            )
        )
    return ledger


def _applied_impact(row: dict) -> AppliedImpact:
    payload = row["payload"]
    return AppliedImpact(
        axis=RelationshipAxis(row["axis"]),
        direction=Direction(payload["direction"]),
        requested_magnitude=Magnitude(payload["requestedMagnitude"]),
        applied_magnitude=Magnitude(payload["appliedMagnitude"]),
        reason_code=row["reason"],
        evidence=row["evidence"],
        novelty_basis_points=int(payload["noveltyBasisPoints"]),
        delta=int(row["delta"]),
    )


def _topic_ledger_from_rows(
    run_id: str, rows: tuple[dict, ...], *, processed_turns: int
) -> TopicEventLedger:
    ordered = sorted(rows, key=lambda row: (row["turn_no"], row["seq"]))
    records = tuple(
        TopicEventRecord(
            run_id=run_id,
            turn_no=int(row["turn_no"]),
            rule_set_version=row["payload"]["ruleSetVersion"],
            activity=TopicActivity(row["payload"]["activity"]),
            kind=TopicEventKind(row["payload"]["kind"]),
            actor=TopicActor(row["payload"]["actor"]),
            evidence=row["evidence"],
            source_message_digest=row["payload"]["sourceMessageDigest"],
            candidate_id=row["payload"]["candidateId"],
        )
        for row in ordered
    )
    return TopicEventLedger(
        run_id=run_id,
        processed_turns=processed_turns,
        records=records,
        rule_set_version=(records[0].rule_set_version if records else TOPIC_EVENT_RULE_SET_VERSION),
    )


def _objective_ledger_from_rows(
    run_id: str, rows: tuple[dict, ...], *, processed_turns: int
) -> ObjectiveEventLedger:
    ordered = sorted(rows, key=lambda row: row["seq"])
    records = tuple(
        ObjectiveEventRecord(
            run_id=run_id,
            turn_no=int(row["payload"]["turnNo"]),
            rule_set_version=row["payload"]["ruleSetVersion"],
            activity=ObjectiveActivity(row["payload"]["activity"]),
            act=ObjectiveAct(row["payload"]["act"]),
            actor=ObjectiveActor(row["payload"]["actor"]),
            evidence=row["payload"]["evidence"],
            source_message_digest=row["payload"]["sourceMessageDigest"],
        )
        for row in ordered
    )
    return ObjectiveEventLedger(
        run_id=run_id,
        processed_turns=processed_turns,
        records=records,
        rule_set_version=(
            records[0].rule_set_version if records else OBJECTIVE_EVENT_RULE_SET_VERSION
        ),
    )


def _final_proposal_from_row(row: dict | None) -> FinalProposal | None:
    if row is None:
        return None
    return FinalProposal(
        turn_no=int(row["proposal_turn_no"]),
        user_message=row["user_message"],
        evidence=row["router_evidence"],
    )


def _settlement_from_row(row: dict | None) -> FinalSettlementDecision | None:
    if row is None:
        return None
    payload = row["payload"]
    metrics = payload["metrics"]
    act = payload["requiredCharacterAct"]
    target_stage = payload["targetStage"]
    return FinalSettlementDecision(
        outcome=ChapterOutcome(payload["outcome"]),
        required_character_act=ObjectiveAct(act) if act is not None else None,
        reason_codes=tuple(payload["reasonCodes"]),
        metrics=FinalSettlementMetrics(
            positive_meaningful_turns=int(metrics["positiveMeaningfulTurns"]),
            distinct_positive_reasons=tuple(metrics["distinctPositiveReasons"]),
            prerequisite_disclosed=bool(metrics["prerequisiteDisclosed"]),
            terminal_blockers=tuple(metrics["terminalBlockers"]),
            proposal_present=bool(metrics["proposalPresent"]),
            assessed_through_turn=int(metrics["assessedThroughTurn"]),
            settlement_cutoff_turn=int(metrics["settlementCutoffTurn"]),
            evidence_ledger_digest=metrics["evidenceLedgerDigest"],
            topic_ledger_digest=metrics["topicLedgerDigest"],
        ),
        completion_action=ChapterCompletionAction(payload["completionAction"]),
        target_stage=Stage(target_stage) if target_stage is not None else None,
        next_chapter_id=payload["nextChapterId"],
        rule_set_version=payload["ruleSetVersion"],
        metric_catalog_version=payload["metricCatalogVersion"],
        digest=payload["digest"],
    )


def turn_assessment_from_payload(payload: dict) -> TurnAssessment:
    """저장 payload → `TurnAssessment`.

    `TurnAssessmentValidator`를 재사용하지 않는다 — validator는 근거 대조용 원문 메시지를
    요구하고 그 wire 스키마는 assessor 계약(모델 출력)이 소유한다. 이 payload 포맷은
    저장 계층이 소유하며 dataclass를 직접 만든다.
    """

    return TurnAssessment(
        impacts=tuple(
            ImpactProposal(
                axis=RelationshipAxis(raw["axis"]),
                direction=Direction(raw["direction"]),
                magnitude=Magnitude(raw["magnitude"]),
                reason_code=raw["reasonCode"],
                evidence=raw["evidence"],
            )
            for raw in payload["impacts"]
        ),
        flag_candidates=frozenset(payload["flagCandidates"]),
        blocker_candidates=frozenset(payload["blockerCandidates"]),
        topic_event_candidates=tuple(
            TopicEventCandidate(
                activity=TopicActivity(raw["activity"]),
                kind=TopicEventKind(raw["kind"]),
                actor=TopicActor(raw["actor"]),
                evidence=raw["evidence"],
                candidate_id=raw["candidateId"],
            )
            for raw in payload["topicEventCandidates"]
        ),
        meaningful=bool(payload["meaningful"]),
        schema_version=payload["schemaVersion"],
    )


# ---------------------------------------------------------------------------
# 파생 규칙 (직렬화·역직렬화가 같은 함수를 쓴다)
# ---------------------------------------------------------------------------


def _objective_processed_turns(
    *,
    status: ChapterStatus,
    assessed_through_turn: int,
    final_proposal: FinalProposal | None,
    final_character_dialogue: str | None,
) -> int:
    """`complete()`가 objective engine을 proposal 턴으로 한 번 더 돌린 뒤의 커서.

    `objective_activity`가 없는 챕터(ch2·ch3)도 record 없이 커서만 전진하므로 record
    유무로 판별할 수 없다.
    """

    if (
        status is ChapterStatus.COMPLETED
        and final_proposal is not None
        and final_character_dialogue is not None
    ):
        return final_proposal.turn_no
    return assessed_through_turn


def _settlement_cutoff_turn(
    *,
    status: ChapterStatus,
    committed_turns: int,
    final_proposal: FinalProposal | None,
    settlement: FinalSettlementDecision | None,
) -> int | None:
    if settlement is not None:
        return settlement.metrics.settlement_cutoff_turn
    if final_proposal is not None:
        return final_proposal.turn_no - 1
    if status is ChapterStatus.ACTIVE:
        return None
    # 제안 없이 ACTIVE를 벗어난 유일한 경로는 턴 예산 소진이다.
    return committed_turns


def _completion_events(
    *,
    contract: ChapterContract,
    status: ChapterStatus,
    final_character_dialogue: str | None,
) -> tuple[str, ...]:
    if status is ChapterStatus.COMPLETED and final_character_dialogue is not None:
        return contract.completion_events
    return ()


__all__ = [
    "NO_ACT",
    "ROUTE_FINAL",
    "ROUTE_NORMAL",
    "RunRows",
    "SplitSerdeError",
    "snapshot_from_rows",
    "snapshot_to_rows",
    "turn_assessment_from_payload",
    "turn_assessment_to_payload",
]
