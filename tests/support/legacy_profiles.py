"""옛 frame 회귀 테스트용 관계 설정.

v35 이하 frame은 고정 공개·애정 한도를 렌더한다. 활성 관계 설정은 v3(지금 마음)라 그
자리가 없으므로, 옛 frame 경로를 재현하는 테스트는 같은 챕터의 마지막 v2 revision을 쓴다.
발행된 run은 자기 revision 묶음을 pin하므로 실서비스에서 두 세대가 섞이지 않는다.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.content.local_registries import (
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from tests.support.paths import REPO_ROOT

_REGISTRY = LocalRelationshipProfileRegistry(REPO_ROOT / "data" / "relationship_profiles")


def last_v2_profile(profile: ChapterRelationshipProfileSpec) -> ChapterRelationshipProfileSpec:
    """고정 한도를 가진 관계 설정이면 그대로, v3이면 같은 챕터의 마지막 v2를 돌려준다."""

    if profile.disclosure_ceiling is not None:
        return profile
    base, number = profile.revision.rsplit("-r", 1)
    for candidate in range(int(number) - 1, 0, -1):
        older = _REGISTRY.resolve(f"{base}-r{candidate}")
        if older.disclosure_ceiling is not None:
            return older
    raise AssertionError(f"no v2 relationship profile before {profile.revision}")
