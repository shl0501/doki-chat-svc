"""Decide whether a RESOLVING run will never receive its missing assessment (LLD-B 4.1).

`/finalize`는 cutoff까지 연속 반영된 평가를 기다린다. 빠진 턴의 평가가 FAILED로 확정됐거나
재시도 예산이 끝났다면 기다려도 결과가 오지 않는다. api-svc는 이 판정(`GET /v1/runs/{id}`의
`assessment.blocked`)을 보고 정산을 재시도하는 대신 정산 없이 종료한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentGapObservation,
    ChapterRunRepository,
)

# 반영 gap이 이만큼 이어진 뒤에만 blocked로 본다.
ASSESSMENT_BLOCKED_AFTER_SECONDS = 1800.0


@dataclass(frozen=True, slots=True)
class AssessmentBlock:
    blocked: bool
    # 반영이 멈춘 시각(`assessment_projection_jobs.gap_since`). blocked가 아니면 None.
    since: datetime | None


NOT_BLOCKED = AssessmentBlock(blocked=False, since=None)


def decide_assessment_block(
    observation: AssessmentGapObservation,
    *,
    retry_budget_seconds: float,
    blocked_after_seconds: float = ASSESSMENT_BLOCKED_AFTER_SECONDS,
) -> AssessmentBlock:
    gap_since = observation.gap_since
    if gap_since is None:
        return NOT_BLOCKED
    if (observation.observed_at - gap_since).total_seconds() < blocked_after_seconds:
        return NOT_BLOCKED
    status = observation.missing_job_status
    if status == "FAILED":
        return AssessmentBlock(blocked=True, since=gap_since)
    retry_started = observation.missing_job_retry_started_at
    # RUNNING은 워커가 지금 붙잡고 있어 결과가 아직 올 수 있으므로 보지 않는다. 예산이 끝난
    # PENDING은 다음 claim에서 provider 호출 없이 FAILED가 된다.
    if (
        status == "PENDING"
        and retry_started is not None
        and (observation.observed_at - retry_started).total_seconds() >= retry_budget_seconds
    ):
        return AssessmentBlock(blocked=True, since=gap_since)
    return NOT_BLOCKED


def read_assessment_block(
    repository: ChapterRunRepository,
    run_id: str,
    snapshot: ChapterSnapshot,
    *,
    retry_budget_seconds: float,
) -> AssessmentBlock:
    if snapshot.status is not ChapterStatus.RESOLVING:
        return NOT_BLOCKED
    cutoff = snapshot.settlement_cutoff_turn
    if cutoff is None:
        cutoff = len(snapshot.dialogue_turns)
    if snapshot.assessed_through_turn >= cutoff:
        return NOT_BLOCKED
    observation = repository.read_assessment_gap(
        run_id, missing_turn=snapshot.assessed_through_turn + 1
    )
    return decide_assessment_block(observation, retry_budget_seconds=retry_budget_seconds)


__all__ = [
    "ASSESSMENT_BLOCKED_AFTER_SECONDS",
    "AssessmentBlock",
    "decide_assessment_block",
    "read_assessment_block",
]
