"""옛 frame 회귀 테스트용 persona.

v39 이하 frame은 v5 persona 섹션만 렌더하고, 옛 관계 설정은 v5 persona의 반응 고리를
켠다. 활성 ko persona는 v6(일곱 항목 구조)이라 그 자리가 없으므로, 옛 frame 경로를
재현하는 테스트는 같은 인물이 퀘스트에 마지막으로 pin했던 v5 revision을 쓴다. 발행된 run은
자기 revision 묶음을 pin하므로 실서비스에서 두 세대가 섞이지 않는다.
"""

from __future__ import annotations

import json
from functools import cache

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5, R5Persona
from tests.support.paths import REPO_ROOT

_DATA = REPO_ROOT / "data"
_REGISTRY = LocalPersonaRegistry(_DATA / "personas")


@cache
def _quest_pinned_persona_revisions() -> frozenset[str]:
    return frozenset(
        json.loads(path.read_text(encoding="utf-8"))["personaRevision"]
        for path in (_DATA / "quests").glob("*.json")
    )


def last_v5_persona(persona: R5Persona) -> PersonaSpecV5:
    """v5면 그대로, v6이면 퀘스트가 마지막으로 pin했던 같은 인물의 v5 revision을 돌려준다.

    pin된 적 없는 실험 후보 revision은 건너뛴다.
    """

    if isinstance(persona, PersonaSpecV5):
        return persona
    base, number = persona.revision.rsplit("-r", 1)
    pinned = _quest_pinned_persona_revisions()
    for candidate in range(int(number) - 1, 0, -1):
        revision = f"{base}-r{candidate}"
        if revision not in pinned:
            continue
        older = _REGISTRY.resolve(revision)
        if isinstance(older, PersonaSpecV5):
            return older
    raise AssertionError(f"no quest-pinned v5 persona before {persona.revision}")
