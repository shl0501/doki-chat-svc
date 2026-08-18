"""content_kinds에 prompt_frame 추가.

Revision ID: 0012_prompt_frame_kind
Revises: 0011_generation_tts_client_id
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_prompt_frame_kind"
down_revision = "0011_generation_tts_client_id"
branch_labels = None
depends_on = None

_KIND = "prompt_frame"
_DESCRIPTION = "shared split prompt frame (fixed prose blocks of the r5 wire)"


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO content.content_kinds (kind, description) VALUES (:kind, :description) "
            "ON CONFLICT (kind) DO NOTHING"
        ).bindparams(kind=_KIND, description=_DESCRIPTION)
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM content.content_kinds WHERE kind = :kind").bindparams(kind=_KIND)
    )
