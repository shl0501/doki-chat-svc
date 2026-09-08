from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from relationship_quest_chat.application.errors import RunNotFound, RuntimeUseCaseError
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    RunRecord,
    _axes,
    _generation_payload,
)
from relationship_quest_chat.domain.turn_output import TurnOutputEvent, public_generation_status
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun


class RunQuery:
    def __init__(self, handle: RunHandle) -> None:
        self._handle = handle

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
        job = result.job
        terminal = result.terminal
        terminal_body = None
        if terminal is not None:
            terminal_body = {
                "eventId": terminal.event_id,
                "eventType": terminal.event_type,
                "occurredAt": _occurred_at(terminal.created_at),
                "data": _plain_json(terminal.payload),
            }
        return {
            "runId": job.run_id,
            "clientMessageId": job.client_message_id,
            "generationJobId": job.job_id,
            "turnNo": job.turn_no,
            "attempt": job.attempts,
            "executionMode": job.execution_mode.value,
            "status": public_generation_status(job.status).lower(),
            "userMessage": None if job.turn_no == 0 else job.user_text,
            "terminal": terminal_body,
        }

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
        remaining = None if maximum is None else max(0, maximum - used)
        axes = _axes(snap.state)
        baseline = prev_axes if prev_axes is not None else rec.prev_axes
        deltas = {k: axes[k] - baseline.get(k, axes[k]) for k in axes}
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
                "axes": axes,
                "deltas": deltas,
                "blockers": sorted(snap.state.blockers),
            },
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


def _occurred_at(value: datetime | float | None) -> str:
    if isinstance(value, datetime):
        resolved = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        resolved = datetime.fromtimestamp(value, tz=UTC)
    else:
        raise RuntimeUseCaseError("terminal generation event has no persisted creation time")
    return resolved.isoformat()


def _plain_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_json(item) for item in value]
    return value
