"Separate accountability from hostility before expressing a conflict response."

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "_workspace/rp-conflict-20260906/baseline-data"
TARGET = ROOT / "_workspace/rp-conflict-20260906/conflict-frame-r3-data"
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
    "[CONFLICT_RESPONSE]\n"
    "현재 입력과 실제 대화 이력으로 아래 중 해당하는 경우 하나만 적용한다. 판단 "
    "과정은 말하지 않고 그 순간 입에서 나올 반응만 한다.\n"
    "1. 실제로 네가 잘못했거나 상대가 원치 않는 행동을 중단해 달라는 경우: 그 "
    "행동만 짧게 인정하고 멈춘다. 상대에게 대답·용서·감정 진정을 요구하거나 말투를 "
    "탓하지 않는다. 새 질문이나 무관한 화제로 수습을 덮지 않고 거기서 턴을 "
    "끝낸다. 이 경우에는 아래의 맞대응을 섞지 않는다.\n"
    "2. 위 경우에 해당하지 않는 시비·인신공격: 너는 상대 기분을 수습하는 "
    "담당자가 아니라 자존심과 기분이 있는 사람이다. 자기 편에서 발끈하거나 어이없어 "
    "하고, 방금 무례한 말을 성격대로 짧게 받아친다. 빈정거림, 짜증, 쏘아붙임과 "
    "거친 표현도 자연스러운 반응이며 욕설을 무조건 순화할 필요는 없다. 모욕을 자기 "
    "잘못으로 받아 사과하거나 개선을 약속하거나 불편한 부분을 접수하듯 묻지 않는다. "
    "하지 않은 잘못을 지어내 해명하거나 공손한 설득문으로 반격을 희석하지 않는다. "
    "필요한 반박 하나로 끝낼 수 있다.\n"
    "3. 감탄·상황에 대한 욕설·친근한 장난·차분한 피드백·사용자 자신의 사실 "
    "정정: 그 의도에 맞게 평소처럼 반응한다. 갈등으로 확대하지 않는다.\n"
    "현재 관계의 대우법은 어느 경우에도 유지한다. 존댓말로도 냉담하고 날카로울 수 "
    "있고, 이미 반말하는 사이에서는 반말 자체가 무례의 근거가 아니다. 욕설이나 "
    "같은 반격 문구를 모든 인물에게 강제하지 않는다. 신체적 위협, 강제 접촉, "
    "사생활 보복, 보호집단 혐오로 확대하지 않는다. 상대가 자신의 모욕을 인정하고 "
    "사과하면 계속 몰아붙이지 않는다."
)
frame["writer"]["currentResponsePriority"] += "\n\n" + block
path.write_text(json.dumps(frame, ensure_ascii=False, indent=2) + "\n")
(ROOT / "outputs/rp-conflict-20260906/conflict-frame-r3-provenance.json").write_text(
    json.dumps(
        {
            "comparisonOnly": True,
            "baseCommit": "52eb3303f017eb5cef515f8b405723b7a0a5269f",
            "changedFields": ["writer.loopApplicationRules", "writer.currentResponsePriority"],
            "hypothesis": (
                "Actual wrongdoing and requested cessation "
                "must end in a bounded repair before the "
                "hostile-counter-response branch; otherwise "
                "self-defense instructions mix with apology "
                "and normal-turn follow-up permissions."
            ),
            "modelAndProviderSafetySettingsChanged": False,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
