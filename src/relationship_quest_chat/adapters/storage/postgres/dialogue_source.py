"""Full ordered dialogue pages; no connection survives a yielded page."""

from collections.abc import Iterator
from dataclasses import dataclass

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import DialogueTurn
from relationship_quest_chat.domain.chapter.transcript import (
    build_free_chat_archive,
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.domain.run_execution import StoredDialogue
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun


@dataclass(frozen=True)
class _ArchiveProposal:
    turn_no: int
    user_message: str


@dataclass(frozen=True)
class _ArchiveSettlement:
    outcome: ChapterOutcome
    target_stage: Stage | None


@dataclass(frozen=True)
class _ArchiveSource:
    run_id: str
    status: ChapterStatus
    contract: object
    dialogue_turns: tuple
    final_proposal: object
    settlement: object
    final_character_dialogue: str | None


class DialogueSource:
    def __init__(self, engine: sa.Engine):
        self._engine = engine

    def read_pages(
        self, run_id: str, *, user_id: str, through_turn: int, page_size: int = 100
    ) -> Iterator[tuple[StoredDialogue, ...]]:
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 1000
        ):
            raise ValueError("dialogue page size must be between 1 and 1000")
        if isinstance(through_turn, bool) or not isinstance(through_turn, int) or through_turn < 0:
            raise ValueError("dialogue boundary must be a nonnegative turn")
        runs, dialogue = schema.chapter_runs, schema.dialogue_turns
        with self._engine.connect() as conn:
            exists = conn.execute(
                sa.select(runs.c.id).where(runs.c.id == run_id, runs.c.user_id == user_id)
            ).first()
            if exists is None:
                raise UnknownRun(f"unknown run: {run_id}")
        after = None
        while True:
            statement = (
                sa.select(
                    dialogue.c.turn_no,
                    dialogue.c.route,
                    dialogue.c.user_message,
                    dialogue.c.character_dialogue,
                )
                .select_from(dialogue.join(runs, runs.c.id == dialogue.c.run_id))
                .where(
                    runs.c.id == run_id,
                    runs.c.user_id == user_id,
                    dialogue.c.turn_no <= through_turn,
                )
            )
            if after is not None:
                statement = statement.where(sa.tuple_(dialogue.c.turn_no, dialogue.c.route) > after)
            with self._engine.connect() as conn:
                rows = conn.execute(
                    statement.order_by(dialogue.c.turn_no, dialogue.c.route).limit(page_size)
                ).all()
            if not rows:
                return
            yield tuple(
                StoredDialogue(row.turn_no, row.route, row.user_message, row.character_dialogue)
                for row in rows
            )
            if len(rows) < page_size:
                return
            after = (rows[-1].turn_no, rows[-1].route)

    def read_archive(self, state, content):
        """Rebuild the same canonical archive using only dialogue and terminal facts."""
        if state.status is not ChapterStatus.COMPLETED:
            raise ValueError(f"carryover ancestor has no lineage archive: {state.run_id}")
        rows = tuple(
            row
            for page in self.read_pages(
                state.run_id, user_id=state.owner_id, through_turn=state.used_turns
            )
            for row in page
        )
        normal = tuple(
            DialogueTurn(row.turn_no, row.user_message, row.character_dialogue)
            for row in rows
            if row.route == "NORMAL"
        )
        final = tuple(row for row in rows if row.route == "FINAL")
        if len(final) > 1:
            raise ValueError("multiple terminal dialogue rows")
        proposal = settlement = None
        contract = content.chapter.contract
        if contract.gate_table is not None:
            with self._engine.connect() as conn:
                decision = conn.execute(
                    sa.select(
                        schema.settlements.c.payload["outcome"].astext.label("outcome"),
                        schema.settlements.c.payload["targetStage"].astext.label("target_stage"),
                    ).where(schema.settlements.c.run_id == state.run_id)
                ).one_or_none()
                proposed = conn.execute(
                    sa.select(
                        schema.final_proposals.c.proposal_turn_no,
                        schema.final_proposals.c.user_message,
                    ).where(schema.final_proposals.c.run_id == state.run_id)
                ).one_or_none()
            if decision is None or decision.outcome != "PASS":
                raise ValueError(f"carryover ancestor has no lineage archive: {state.run_id}")
            settlement = _ArchiveSettlement(
                ChapterOutcome(decision.outcome),
                Stage(decision.target_stage) if decision.target_stage is not None else None,
            )
            if proposed is not None:
                proposal = _ArchiveProposal(proposed.proposal_turn_no, proposed.user_message)
        source = _ArchiveSource(
            state.run_id,
            state.status,
            contract,
            normal,
            proposal,
            settlement,
            final[0].character_dialogue if final else None,
        )
        if contract.gate_table is None:
            return build_free_chat_archive(source, chapter_uid=state.chapter_uid)
        return build_successful_chapter_archive(source, chapter_uid=state.chapter_uid)
