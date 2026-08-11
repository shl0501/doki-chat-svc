"""chat schema (spec §5 + plan deviations D0~D6)

Revision ID: 0001_chat_schema
Revises:
Create Date: 2026-08-12

DDL 정본은 `relationship_quest_chat.adapters.storage.postgres.schema`다.
여기서 CREATE TABLE을 손으로 옮겨 적지 않는다(이중화 금지).
"""

from __future__ import annotations

from alembic import op

from relationship_quest_chat.adapters.storage.postgres.schema import metadata

revision = "0001_chat_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    metadata.create_all(op.get_bind())


def downgrade() -> None:
    metadata.drop_all(op.get_bind())
