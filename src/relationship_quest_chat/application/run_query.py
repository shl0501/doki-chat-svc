from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from relationship_quest_chat.application.assessment_block import read_assessment_block
from relationship_quest_chat.application.canonical_generation_read import (
    CanonicalGenerationRead,
    generation_point_result_body,
)
from relationship_quest_chat.application.errors import RunNotFound, RuntimeUseCaseError
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    RunRecord,
    _generation_payload,
    affinity_payload,
)
from relationship_quest_chat.domain.turn_output import TurnOutputEvent
from relationship_quest_chat.ports.chapter_run_repository import GenerationReference, UnknownRun


class RunQuery:
    def __init__(self, handle: RunHandle) -> None:
        self._handle = handle

    def read_run_control(self, run_id: str, user_id: str):
        """Internal scalar read; does not hydrate a RunRecord or change public DTOs."""
        try:
            return self._handle._repository.read_run_control(run_id, user_id)
        except UnknownRun as exc:
            raise RunNotFound(run_id) from exc

    def require_owned_run(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> None:
        try:
            self._handle._repository.require_run_owner(run_id, user_id=user_id)
        except UnknownRun as exc:
            raise RunNotFound(run_id) from exc

    def get(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> dict[str, Any]:
        rec = self._handle.require(run_id, user_id=user_id)
        body = self._dto(rec, character_dialogue=None, route=None, reaction=None)
        job = self._handle._repository.generation_job_for_run(run_id)
        if job is not None:
            body["generation"] = _generation_payload(job)
        if self._handle._assessment_blocked_enabled:
            block = read_assessment_block(
                self._handle._repository,
                run_id,
                rec.snapshot,
                retry_budget_seconds=self._handle._assessment_retry_budget_seconds,
            )
            body["assessment"] = {
                "blocked": block.blocked,
                "blockedSince": None if block.since is None else block.since.isoformat(),
            }
        return body
    def generation_events(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        after_event_id: int = 0,
    ) -> tuple[TurnOutputEvent, ...]:
        # Enforce ownership before exposing the durable replay log.
        self._handle.require(run_id, user_id=user_id)
        return self._handle._repository.generation_events_after(
            run_id, after_event_id=after_event_id
        )

    def latest_generation_job(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ):
        self._handle.require(run_id, user_id=user_id)
        return self._handle._repository.generation_job_for_run(run_id)

    def pending_assessment_count(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> int:
        """아직 원장에 반영되지 않은 이 run의 평가 잡 수.

        SSE가 종단 뒤에 칩을 더 기다릴지 말지를 이 값 하나로 정한다.
        """

        self.require_owned_run(run_id, user_id=user_id)
        return self._handle._repository.pending_assessment_count(run_id)
    def generation_result(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        result = self._handle._repository.generation_result_for_message(
            run_id, client_message_id, user_id=user_id
        )
        if result is None:
            raise RunNotFound(f"{run_id}/{client_message_id}")
        return generation_point_result_body(result)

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
        """Settle that `target_attempt` of this message ends unadmitted, then read it back.

        The body is the `generation_result` body, so the caller reads both with one
        parser. A missing or foreign run, or a closed run without a job, is 404 like
        that read.
        """

        result = self._handle._repository.fence_generation_attempt(
            run_id,
            client_message_id,
            user_id=user_id,
            target_attempt=target_attempt,
            opening=opening,
            user_text_fingerprint=user_text_fingerprint,
        )
        if result is None:
            raise RunNotFound(f"{run_id}/{client_message_id}")
        return generation_point_result_body(result)

    def canonical_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ) -> tuple[Mapping[str, object], ...]:
        return CanonicalGenerationRead(self._handle._repository).read(
            references,
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )

    def _dto(
        self,
        rec: RunRecord,
        *,
        character_dialogue: str | None,
        route: str | None,
        reaction: dict[str, Any] | None,
    ) -> dict[str, Any]:
        snap = rec.snapshot
        used = len(snap.dialogue_turns)
        maximum = snap.contract.turn_limit
        remaining = None if maximum is None else max(0, maximum - used)
        if rec.chapter_content is None:
            raise RuntimeUseCaseError(
                f"run {rec.run_id} is missing chapter definition content for display"
            )
        display = rec.chapter_content.definition.display
        settlement = None
        evaluation: dict[str, Any]
        unlocked = None
        if snap.settlement is not None:
            s = snap.settlement
            category_totals = dict(s.metrics.affinity_category_totals)
            settlement = {
                "outcome": s.outcome.value,
                "requiredCharacterAct": (
                    s.required_character_act.value if s.required_character_act else None
                ),
                "reasonCodes": list(s.reason_codes),
                "targetStage": s.target_stage.value if s.target_stage else None,
                "nextChapterUid": (
                    str(s.next_chapter_uid) if s.next_chapter_uid is not None else None
                ),
                "metrics": {
                    "positiveMeaningfulTurns": s.metrics.positive_meaningful_turns,
                    "distinctPositiveReasons": list(s.metrics.distinct_positive_reasons),
                    "prerequisiteSatisfied": s.metrics.prerequisite_disclosed,
                    "terminalBlockers": list(s.metrics.terminal_blockers),
                },
                # 정산이 실제로 판정한 값(SDD 09 §7). 읽을 때 다시 계산하는 body["affinity"]와
                # 달리 이 셋은 저장된 결정의 사본이다 — 공략도로 판정하지 않은 계약(아카이브)과
                # 그 이전에 정산된 run은 셋 다 null이다.
                "affinityScore": s.metrics.affinity_score,
                "affinityTarget": s.metrics.affinity_target,
                "affinityCategoryTotals": category_totals or None,
                "digest": s.digest,
            }
            evaluation = {
                "phase": "TERMINAL",
                "outcome": s.outcome.value,
                "completionAction": s.completion_action.value,
                "summary": "; ".join(s.reason_codes),
            }
            if s.outcome.value == "PASS":
                unlocked = s.next_chapter_uid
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
            "characterUid": str(rec.character_uid),
            "characterSlug": rec.character_slug,
            "chapterUid": str(rec.chapter_uid),
            "chapterSlug": rec.chapter_slug,
            "locale": rec.locale,
            "chapter": {
                "status": snap.status.value,
                "title": display.title,
                "goalSummary": display.goal_summary,
                "entryStage": snap.contract.entry_stage.value,
                "turnLimit": maximum,
            },
            "turn": {"used": used, "remaining": remaining, "maximum": maximum},
            "relationship": {
                "stage": snap.state.stage.value,
                "blockers": sorted(snap.state.blockers),
            },
            "affinity": affinity_payload(snap),
            "messages": messages,
            "evaluation": evaluation,
            "settlement": settlement,
            "unlockedChapterUid": str(unlocked) if unlocked is not None else None,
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
                "priorChapterUids": [
                    str(archive.chapter_uid) for archive in rec.prior_archives
                ],
            }
        if self._handle._include_debug:
            body["debug"] = {
                "route": route,
                "assessedThroughTurn": snap.assessed_through_turn,
                "pendingAssessmentTurns": list(snap.pending_assessment_turns),
                "contractChapterKey": snap.contract.chapter_key,
                "carryover": carryover_debug,
            }
        return body
