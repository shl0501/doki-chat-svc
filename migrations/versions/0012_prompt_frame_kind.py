"""content_kinds에 prompt_frame 추가, content_pin_slots에 대응 슬롯 시드.

Revision ID: 0012_prompt_frame_kind
Revises: 0011_generation_tts_client_id

content_kinds에만 쓰고 content_pin_slots(slot, kind)에는 쓰지 않으면, run_content_pins가
fk_run_content_pins_slot으로 참조하는 (prompt_frame, prompt_frame) 행이 없어 v2 번들을 pin하는
모든 새 run 생성이 실 Postgres에서 FK 위반으로 실패한다(domain/content/run_pins.py의
PIN_SLOT_KINDS["prompt_frame"] = "prompt_frame"과 슬롯 이름을 맞춘다).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_prompt_frame_kind"
down_revision = "0011_generation_tts_client_id"
branch_labels = None
depends_on = None

_KIND = "prompt_frame"
_SLOT = "prompt_frame"
_DESCRIPTION = "shared split prompt frame (fixed prose blocks of the r5 wire)"


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO content.content_kinds (kind, description) VALUES (:kind, :description) "
            "ON CONFLICT (kind) DO NOTHING"
        ).bindparams(kind=_KIND, description=_DESCRIPTION)
    )
    op.execute(
        sa.text(
            "INSERT INTO content.content_pin_slots (slot, kind) VALUES (:slot, :kind) "
            "ON CONFLICT DO NOTHING"
        ).bindparams(slot=_SLOT, kind=_KIND)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM content.content_pin_slots WHERE slot = :slot AND kind = :kind"
        ).bindparams(slot=_SLOT, kind=_KIND)
    )
    op.execute(
        sa.text("DELETE FROM content.content_kinds WHERE kind = :kind").bindparams(kind=_KIND)
    )
