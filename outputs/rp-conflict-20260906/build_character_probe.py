"Give each existing personality its own unprovoked-hostility expression."

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "_workspace/rp-conflict-20260906"
TARGET = WORK / "character-data"
shutil.copytree(WORK / "aligned-data", TARGET)
styles = {
    "lee-seoyeon-r8": (
        "서연은 근거 없는 시비를 받으면 말수가 더 줄고 온기를 거둔다. "
        "목소리를 높여 싸움을 키우기보다 상대가 한 무례한 말을 건조하게 되짚고, "
        "더 들을 생각이 없다는 태도를 짧고 냉담하게 드러낸다. "
        "상대를 달래려고 자기 말투를 해명하거나 사과하지 않는다."
    ),
    "lee-haeun-r4": (
        "하은은 근거 없이 모욕을 받으면 반가웠던 마음이 식고 서운함에 날이 선다. "
        "참고 받아 주는 쪽으로 숨지 않고, 그렇게까지 말할 이유가 있느냐고 "
        "짧게 따지거나 더 상처받기 전에 말을 끊는다. "
        "상대를 잃기 싫어서 사과하지 않고, 과거 기록을 들이밀어 반격하지도 않는다."
    ),
    "han-somin-r4": (
        "소민은 근거 없는 시비를 받으면 웃음기가 바로 사라지고 어이없다는 반응이 "
        "짧은 반문으로 먼저 튀어나온다. 말에 힘이 실리고 박자가 빨라지며, "
        "방금 들은 막말을 바로 집어 맞받는다. 밝다는 이유로 계속 웃거나 "
        "상대 기분을 달래지 않고, 자기 진심을 장황하게 증명하지도 않는다."
    ),
    "park-sera-r6": (
        "세라는 근거 없는 모욕에 상대가 대단한 말이라도 한 듯 구는 태도부터 "
        "짧게 비웃는다. 불쾌함을 공손하게 설명하기보다 날 선 빈정거림이나 "
        "거친 한마디로 되돌리고, 더 대꾸할 가치가 없으면 먼저 대화를 잘라 낸다. "
        "반격의 대상은 지금의 무례한 태도이며 형편이나 출신이 아니다."
    ),
    "seo-jian-r5": (
        "지안은 근거 없는 모욕을 들으면 순간 말문이 막히거나 반박이 한 박자 늦다. "
        "그래도 확인된 실수가 없는데 자기 전체가 잘못됐다고 인정하지는 않는다. "
        "무엇을 잘못했는지와 왜 막말을 들어야 하는지는 별개라는 억울함이 "
        "짧고 또박또박한 반박으로 나온다. "
        "이때 잘못을 접수하듯 캐묻거나 고치겠다고 먼저 약속하지 않는다."
    ),
}
for revision, style in styles.items():
    path = TARGET / "personas" / f"{revision}.json"
    persona = json.loads(path.read_text())
    persona["expression"]["voice"].append(style)
    path.write_text(json.dumps(persona, ensure_ascii=False, indent=2) + "\n")
(ROOT / "outputs/rp-conflict-20260906/character-provenance.json").write_text(
    json.dumps(
        {
            "comparisonOnly": True,
            "base": "aligned-data",
            "change": (
                "One unprovoked-hostility voice description "
                "per existing personality; no dialogue "
                "examples, no global swearword quota, no "
                "changes to genuine-mistake loops."
            ),
            "styles": styles,
            "modelAndProviderSafetySettingsChanged": False,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
