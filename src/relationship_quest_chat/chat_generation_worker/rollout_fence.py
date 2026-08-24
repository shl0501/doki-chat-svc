"""Read-only first-rollout fence for generation jobs from older workers."""

from __future__ import annotations

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.domain.turn_output import GenerationStatus

NONTERMINAL_GENERATION_STATUSES = (
    GenerationStatus.PENDING,
    GenerationStatus.GENERATING_TEXT,
    GenerationStatus.TEXT_COMMITTED,
    GenerationStatus.PREPARING_TURN_OUTPUT,
)


class NonterminalGenerationJobs(RuntimeError):
    """The rollout cannot continue while an older generation job can be reclaimed."""

    def __init__(self, count: int) -> None:
        super().__init__("nonterminal generation jobs remain")
        self.count = count


def count_nonterminal_generation_jobs(connection: sa.Connection) -> int:
    jobs = schema.generation_jobs
    statement = (
        sa.select(sa.func.count())
        .select_from(jobs)
        .where(jobs.c.status.in_(status.value for status in NONTERMINAL_GENERATION_STATUSES))
    )
    return int(connection.execute(statement).scalar_one())


def assert_no_nonterminal_generation_jobs(connection: sa.Connection) -> None:
    count = count_nonterminal_generation_jobs(connection)
    if count:
        raise NonterminalGenerationJobs(count)
