"""chat schema (spec §5 + plan deviations D0~D6)

Revision ID: 0001_chat_schema
Revises:
Create Date: 2026-08-12

DDL 정본은 `relationship_quest_chat.adapters.storage.postgres.schema`다.
여기서 CREATE TABLE을 손으로 옮겨 적지 않는다(이중화 금지).

이 리비전은 **호출 시점의 살아있는 `schema.py`**를 그대로 물질화한다. 그래서 다음 세 가지가
따라온다 — 스키마를 손대기 전에 반드시 읽는다.

1. 이 파일은 초기 스키마 전용이다. `schema.py`를 고쳤다면 **이 리비전을 편집하지 말고**
   `uv run alembic -c alembic.ini revision -m "<설명>"`으로 새 리비전을 만들고 그 안에
   `op.add_column`/`op.create_index` 같은 **명시적 op로 변경분만** 적는다. 이미 head를 지난
   DB에는 0001이 다시 실행되지 않으므로, 0001을 고쳐도 기존 환경에는 아무 일도 일어나지 않는다.
2. `create_all`은 `checkfirst=True`라 **이미 있는 테이블을 건너뛴다**. 즉 head에 도달한 개발
   컨테이너에서 `schema.py`만 고치고 새 리비전을 만들지 않으면 DDL이 조용히 반영되지 않고
   에러도 나지 않는다 — pg 테스트가 낡은 스키마를 검증하면서 초록으로 보고할 수 있다.
3. 그 상태를 되돌리는 방법: `uv run alembic -c alembic.ini downgrade base && ... upgrade head`
   (개발 DB 한정. 데이터가 사라지므로 운영에서는 새 리비전이 유일한 경로다).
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
