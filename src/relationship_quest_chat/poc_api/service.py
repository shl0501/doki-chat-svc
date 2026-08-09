"""In-memory chapter runs for POC — real SplitChapterRuntime + synthetic assessments."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitChapterSnapshot,
    SplitRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    build_successful_chapter_archive,
    required_predecessor_chapter_ids,
)
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from relationship_quest_chat.poc_api.chapters import chapter_spec

CHAPTER_META: dict[str, dict[str, str]] = {
    "FIRST_MEETING_CAFE": {
        "title": "카페 첫 만남",
        "goalSummary": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    },
    "FIRST_DATE_MUSICAL": {
        "title": "뮤지컬 첫 데이트",
        "goalSummary": "상호 호감을 확인하고 썸 단계로 진입한다",
    },
    "SOME_DATE_YAJANG": {
        "title": "야장 술자리",
        "goalSummary": "고백으로 연인 관계를 확정한다 (POC 미배선)",
    },
}

_STUB_REPLIES = (
    "아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요.",
    "음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?",
    "저는 보통 그런 식으로 쉬는 편이에요. 당신 얘기도 궁금해요.",
    "그 말, 의외로 마음에 남네요. 계속해 주실래요?",
    "뮤지컬 이야기 나오면 저도 모르게 말이 길어져요.",
)


@dataclass
class RunRecord:
    run_id: str
    character_id: str
    chapter_id: str
    quest_session_id: str
    snapshot: SplitChapterSnapshot
    prev_axes: dict[str, int] = field(default_factory=dict)
    # Lineage (계보): the PASS archives of chapters this run's quest session already
    # completed, and — once this run itself completes with PASS — its own archive.
    prior_archives: tuple[ChapterDialogueArchive, ...] = ()
    pass_archive: ChapterDialogueArchive | None = None
    carryover_from_run_id: str | None = None


class PocRunStore:
    def __init__(self) -> None:
        self._runtime = SplitChapterRuntime()
        self._ch1_router = FinalProposalRouter()
        self._runs: dict[str, RunRecord] = {}

    def create(
        self,
        *,
        character_id: str,
        chapter_id: str,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
    ) -> dict[str, Any]:
        if character_id != "han-seoyun":
            raise ValueError("unknown characterId")
        spec = chapter_spec(chapter_id)

        if carryover_from_run_id is not None:
            quest_session_id, prior_archives = self._resolve_carryover(
                chapter_id, carryover_from_run_id
            )
        else:
            quest_session_id = f"quest_{uuid.uuid4().hex[:12]}"
            prior_archives = ()

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        snapshot = self._runtime.start(
            run_id,
            contract=spec.contract_factory(),
            initial_state=spec.initial_state,
        )
        # meeting_context reserved for prompt path; runtime start uses contract assets
        _ = meeting_context
        rec = RunRecord(
            run_id=run_id,
            character_id=character_id,
            chapter_id=chapter_id,
            quest_session_id=quest_session_id,
            snapshot=snapshot,
            prev_axes=_axes(snapshot.state),
            prior_archives=prior_archives,
            carryover_from_run_id=carryover_from_run_id,
        )
        self._runs[run_id] = rec
        return self._dto(rec, character_dialogue=None, route=None, reaction=None)

    def _resolve_carryover(
        self, chapter_id: str, from_run_id: str
    ) -> tuple[str, tuple[ChapterDialogueArchive, ...]]:
        required = required_predecessor_chapter_ids(chapter_id)
        if not required:
            raise ValueError("this chapter does not accept carryover")
        rec = self._runs.get(from_run_id)
        if rec is None:
            raise ValueError("carryover run not found")
        if rec.pass_archive is None:
            raise ValueError("carryover run is not a PASS run")
        chain = (*rec.prior_archives, rec.pass_archive)
        if tuple(a.chapter_id for a in chain) != required:
            raise ValueError(
                "carryover chain does not satisfy required predecessors: "
                f"expected={required}, actual={tuple(a.chapter_id for a in chain)}"
            )
        return rec.quest_session_id, chain

    def carryover_options(self, chapter_id: str) -> dict[str, Any]:
        """List which existing runs' quest sessions could carry over into ``chapter_id``.

        Reuses `_resolve_carryover`'s validation per run rather than duplicating the
        eligibility checks — a run lands in `options` iff that call succeeds.
        """
        options: list[dict[str, Any]] = []
        ineligible: list[dict[str, Any]] = []
        for run_id, rec in self._runs.items():
            try:
                self._resolve_carryover(chapter_id, run_id)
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

    def get(self, run_id: str) -> dict[str, Any]:
        rec = self._require(run_id)
        return self._dto(rec, character_dialogue=None, route=None, reaction=None)

    def send_message(self, run_id: str, user_message: str) -> dict[str, Any]:
        rec = self._require(run_id)
        snap = rec.snapshot
        if snap.status is not ChapterStatus.ACTIVE:
            raise PermissionError("CHAPTER_NOT_ACTIVE")
        message = user_message.strip()
        if not message:
            raise ValueError("userMessage must not be empty")

        route_decision = self._route(snap, message)
        prev = _axes(snap.state)

        if route_decision.route is ProposalRoute.FINAL_PROPOSAL:
            return self._handle_final(rec, message, route_decision.evidence or message, prev)

        # NORMAL — synthetic dialogue + assessment, real runtime commit/project
        turn_no = len(snap.dialogue_turns) + 1
        chapter_id = snap.contract.chapter_id
        dialogue = self._stub_dialogue(turn_no, message, chapter_id)
        force_disclose = "뮤지컬" in message or turn_no >= 3
        assessment = self._synthetic_assessment(
            turn_no=turn_no,
            user_message=message,
            character_dialogue=dialogue,
            chapter_id=chapter_id,
            force_musical_disclose=force_disclose and chapter_id == "FIRST_MEETING_CAFE",
            force_affection=turn_no >= 4 and chapter_id == "FIRST_DATE_MUSICAL",
        )
        try:
            snap = self._runtime.commit_dialogue(
                snap,
                user_message=message,
                character_dialogue=dialogue,
            )
            snap = self._runtime.submit_assessment(
                snap, turn_no=turn_no, assessment=assessment
            )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc

        # Turn limit exhaustion without proposal → settle HOLD path
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            snap = self._runtime.settle(snap)
            # no final dialogue on no-proposal HOLD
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

    def _handle_final(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
    ) -> dict[str, Any]:
        snap = rec.snapshot
        try:
            snap = self._runtime.begin_final_proposal(
                snap, user_message=message, evidence=evidence
            )
            # drain: nothing pending if we always assess sync
            snap = self._runtime.settle(snap)
            assert snap.settlement is not None
            act = snap.settlement.required_character_act
            final_line = _final_line(act.value if act else "NO_ACT", snap.settlement.outcome.value)
            if snap.settlement.required_character_act is not None:
                snap = self._runtime.complete(
                    snap, final_character_dialogue=final_line
                )
            else:
                # HOLD no act
                from dataclasses import replace

                snap = replace(
                    snap,
                    status=ChapterStatus.COMPLETED,
                    final_character_dialogue=final_line,
                )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc

        if (
            snap.status is ChapterStatus.COMPLETED
            and snap.settlement is not None
            and snap.settlement.outcome is ChapterOutcome.PASS
        ):
            rec.pass_archive = build_successful_chapter_archive(snap, rec.quest_session_id)

        rec.snapshot = snap
        dto = self._dto(
            rec,
            character_dialogue=snap.final_character_dialogue or final_line,
            route="FINAL_PROPOSAL",
            reaction={
                "polarity": "POSITIVE"
                if snap.settlement and snap.settlement.outcome.value == "PASS"
                else "NEUTRAL",
                "label": "정산이 완료되었습니다.",
                "reasonCodes": list(snap.settlement.reason_codes) if snap.settlement else [],
            },
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _route(self, snap: SplitChapterSnapshot, message: str):
        try:
            router = router_for(snap.contract.terminal_action)
            return router.route(message)
        except Exception:
            return self._ch1_router.route(message)

    def _require(self, run_id: str) -> RunRecord:
        rec = self._runs.get(run_id)
        if rec is None:
            raise KeyError(run_id)
        return rec

    def _stub_dialogue(self, turn_no: int, user_message: str, chapter_id: str) -> str:
        if chapter_id == "FIRST_MEETING_CAFE" and (
            "뮤지컬" in user_message or turn_no >= 3
        ):
            return (
                "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."
            )
        if chapter_id == "FIRST_DATE_MUSICAL" and turn_no >= 4:
            return "오늘 같이 있어서 좋았어요. 이런 시간, 더 있었으면 하겠어요."
        return _STUB_REPLIES[(turn_no - 1) % len(_STUB_REPLIES)]

    def _synthetic_assessment(
        self,
        *,
        turn_no: int,
        user_message: str,
        character_dialogue: str,
        chapter_id: str,
        force_musical_disclose: bool,
        force_affection: bool,
    ) -> TurnAssessment:
        # evidence must be substring of user message for impacts
        evidence = user_message[: min(40, len(user_message))] or user_message
        if turn_no % 2:
            reason, axis = "RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY
        else:
            reason, axis = "THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST
        if re.search(r"좋|재미|웃", user_message):
            reason, axis = "PLAYFUL_BANTER", RelationshipAxis.COMFORT

        topics: tuple[TopicEventCandidate, ...] = ()
        if force_musical_disclose and "뮤지컬" in character_dialogue:
            # topic evidence must be substring of character dialogue
            snippet = "뮤지컬을 자주 보러 가요"
            if snippet in character_dialogue:
                topics = (
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.PREFERENCE_DISCLOSED,
                        actor=TopicActor.CHARACTER,
                        evidence=snippet,
                    ),
                )
        if force_affection:
            aff = "같이 있어서 좋았어요"
            if aff in character_dialogue:
                topics = (
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.AFFECTION_DISCLOSED,
                        actor=TopicActor.CHARACTER,
                        evidence=aff,
                    ),
                )

        return TurnAssessment(
            impacts=(
                ImpactProposal(
                    axis=axis,
                    direction=Direction.UP,
                    magnitude=Magnitude.SMALL,
                    reason_code=reason,
                    evidence=evidence,
                ),
            ),
            topic_event_candidates=topics,
            meaningful=False,
        )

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
        maximum = snap.template.turn_limit
        remaining = max(0, maximum - used)
        axes = _axes(snap.state)
        baseline = prev_axes if prev_axes is not None else rec.prev_axes
        deltas = {k: axes[k] - baseline.get(k, axes[k]) for k in axes}
        meta = CHAPTER_META.get(rec.chapter_id, {})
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
                "title": meta.get("title", rec.chapter_id),
                "goalSummary": meta.get("goalSummary", ""),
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
        if reaction is not None:
            body["reaction"] = reaction
        carryover_debug = None
        if rec.carryover_from_run_id is not None:
            carryover_debug = {
                "fromRunId": rec.carryover_from_run_id,
                "priorChapterIds": [archive.chapter_id for archive in rec.prior_archives],
            }
        body["debug"] = {
            "route": route,
            "assessedThroughTurn": snap.assessed_through_turn,
            "pendingAssessmentTurns": list(snap.pending_assessment_turns),
            "contractChapterId": snap.contract.chapter_id,
            "questSessionId": rec.quest_session_id,
            "carryover": carryover_debug,
        }
        return body


def _axes(state: RelationshipState) -> dict[str, int]:
    return {
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
    }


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


def _final_line(act: str, outcome: str) -> str:
    if act == "ACCEPT_WITH_CONDITION":
        return "좋아요. 작품이랑 일정은 맞춰 봐요."
    if act == "ACCEPT":
        return "저도 그렇게 느꼈어요. 앞으로도 자주 봐요."
    if act == "DEFER":
        return "아직은 잘 모르겠어요. 조금만 더 이야기해 봐요."
    if act == "DECLINE":
        return "그건 조금 어려울 것 같아요."
    if outcome == "HOLD":
        return "오늘은 여기까지 해요. 다음에 다시 이야기해요."
    return "…"
