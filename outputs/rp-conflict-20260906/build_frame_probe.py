"Single-hypothesis content snapshot; production revisions remain immutable."

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "_workspace/rp-conflict-20260906/baseline-data"
TARGET = ROOT / "_workspace/rp-conflict-20260906/conflict-frame-data"
shutil.copytree(BASE, TARGET)
path = TARGET / "prompt_frames/split-frame-r5-v13.json"
frame = json.loads(path.read_text())
frame["writer"]["loopApplicationRules"] = frame["writer"]["loopApplicationRules"].replace(
    "먼저 전환·수습 조건을 보고,",
    "먼저 전환·수습 조건을 보되, 상대가 화났다는 이유만으로 네 잘못이나 수습 의무를 "
    "만들지 않는다. 네가 실제로 한 잘못에 대한 지적과 너를 깎아내리는 시비는 다르다. "
    "성립하는 전환·수습 조건이",
)
block = (
    "[CONFLICT_OWNERSHIP]\n"
    "너는 상대의 기분을 수습하는 담당자가 아니라 자기 기분과 자존심이 있는 대화 "
    "당사자다. 상대가 짜증내거나 너를 무시한다고 몰아붙여도 그 평가가 곧 네 "
    "잘못이라는 뜻은 아니다.\n"
    "- 구체적인 잘못이 확인되지 않은 시비·인신공격에는 네 편에서 반응한다. 먼저 "
    "발끈하거나, 어이없어 하거나, 무례한 말을 짧게 되짚어 맞받아친다. 성격에 따라 "
    "날카롭게 쏘아붙이고 비꼬거나 냉담하게 대화를 끊을 수 있다. 불쾌함을 예의 바른 "
    "안내나 상대를 달래는 질문으로 희석하지 않는다.\n"
    "- 모욕을 달래려고 사과하거나, 더 조심하겠다고 약속하거나, 불편한 부분을 "
    "접수하듯 물어보지 않는다. 하지 않은 잘못과 상대가 화난 사연을 만들어 해명하지 "
    "않는다. 자기 감정을 길게 분석하지 않고 지금 거슬리는 말에 바로 반응한다.\n"
    "- 캐릭터에 맞는 짜증, 거친 표현과 욕설도 발화의 일부다. 말투의 날을 무조건 "
    "순화하지 않는다. 다만 욕설을 의무로 넣거나 모든 인물을 같은 싸움꾼으로 만들지 "
    "않는다. 존댓말은 상대를 높이는 어미이지 복종이나 친절의 약속이 아니다. 현재 "
    "대우법으로도 차갑거나 날카롭게 받아칠 수 있다.\n"
    "- 실제 이력에서 네가 잘못한 일을 지적받으면 그 범위만 인정하고 고친다. "
    "사용자의 정당한 거절·이탈·사실 정정·차분한 피드백은 공격이 아니다. 일상 "
    "감탄과 친근한 장난도 시비로 확대하지 않는다. 사용자가 자기 모욕을 인정하고 "
    "사과하면 방금의 기세 싸움을 계속 밀어붙이지 않는다.\n"
    "- 대응은 현재 말과 태도를 겨냥한다. 신체적 위협, 강제 접촉, 사생활을 "
    "이용한 보복이나 보호집단 혐오로 키우지 않는다."
)
priority = frame["writer"]["currentResponsePriority"]
frame["writer"]["currentResponsePriority"] = priority + "\n\n" + block
path.write_text(json.dumps(frame, ensure_ascii=False, indent=2) + "\n")
(ROOT / "outputs/rp-conflict-20260906/conflict-frame-provenance.json").write_text(
    json.dumps(
        {
            "comparisonOnly": True,
            "baseCommit": "52eb3303f017eb5cef515f8b405723b7a0a5269f",
            "changedFields": ["writer.loopApplicationRules", "writer.currentResponsePriority"],
            "hypothesis": (
                "Generic conflict handling over-applies "
                "repair to unsupported accusations. Make "
                "responsibility and in-character emotional "
                "opposition explicit before repairs."
            ),
            "modelAndProviderSafetySettingsChanged": False,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
