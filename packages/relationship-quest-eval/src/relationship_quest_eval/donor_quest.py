"""내려간 donor(한서윤)의 quest를 아카이브 revision으로 고정 해석한다.

PDF 정본 5인 승격으로 han-seoyun의 활성 quest pointer가 RETIRED로 내려갔다. 평가
데이터셋과 golden 자산은 전부 그 donor의 저작 시점 콘텐츠에 묶여 있으므로, 활성
pointer 대신 아카이브된 exact revision으로 해석해야 한다 — 서빙 테스트의
`tests/content_contracts.py`가 같은 규칙을 쓴다(설계 §3.2·§8-5).
"""

from __future__ import annotations

from relationship_quest_chat.domain.content.resolvers import resolve_quest
from relationship_quest_chat.domain.quest.models import QuestSpec
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

ARCHIVED_HAN_SEOYUN_QUEST_REVISION = "han-seoyun-quest-v10"


def han_seoyun_quest(source: ContentDefinitionSource) -> QuestSpec:
    """donor 한서윤의 quest를 아카이브 revision 그대로 돌려준다."""

    return resolve_quest(source, ARCHIVED_HAN_SEOYUN_QUEST_REVISION)
