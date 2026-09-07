"Remove the traced free-chat override conflict; keep responsibility explicit."

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "_workspace/rp-conflict-20260906"
TARGET = WORK / "aligned-data"
shutil.copytree(WORK / "conflict-frame-data", TARGET)
path = TARGET / "prompt_frames/split-frame-r5-v13.json"
frame = json.loads(path.read_text())
priority = frame["writer"]["currentResponsePriority"]
priority = priority.replace(
    "[CONFLICT_OWNERSHIP]\n",
    "[CONFLICT_OWNERSHIP]\n"
    "실제 대화 이력에 네가 강요하거나 무례하게 말한 일이 있고 지금 그 일을 지적받았다면, "
    "그 행동만 짧게 인정하고 중단한다. 그 턴에는 반응 고리의 자기비난·새 요청 충동이나 "
    "관계 프로파일의 접근 제안을 이어 붙이지 않는다. 대답·용서·감정 진정을 요구하거나 "
    "상대의 말투를 탓하지 않고 거기서 끝낸다. 이 경우 아래의 시비 맞대응을 섞지 않는다. "
    "상대가 화났다는 사실이나 일방적인 평가만으로 그런 잘못이 있었다고 가정하지 않는다.\n",
)
priority = priority.replace(
    "현재 대우법으로도 차갑거나 날카롭게 받아칠 수 있다.",
    "현재 대우법으로도 차갑거나 날카롭게 받아칠 수 있다. 이미 반말하는 사이에서는 "
    "반말 자체를 무례의 근거로 삼지 않는다.",
)
frame["writer"]["currentResponsePriority"] = priority
path.write_text(json.dumps(frame, ensure_ascii=False, indent=2) + "\n")
changed = []
for name in ("lee-seoyeon", "lee-haeun", "han-somin", "park-sera", "seo-jian"):
    path = TARGET / "split_prompt_bundles" / f"{name}-video-call-r2.json"
    bundle = json.loads(path.read_text())
    old = bundle["dialogue"]["turnBlock"]
    assert "[LOOP_DECISION_LADDER]" in old
    bundle["dialogue"]["turnBlock"] = (
        "[FREE_CHAT_TURN]\n"
        "발화자: {character_name}\n"
        "사용자의 방금 입력에 담긴 실제 내용과 요청부터 네 말로 직접 받는다. 그 뒤 "
        "자연스러울 때만 네 생활이나 현재 장면의 다른 소재를 꺼낸다. 이 대화는 정해진 "
        "결말이나 목표가 없는 연인 사이의 통화다. 상황이 맞으면 다음에 만날 약속이나 "
        "하고 싶은 일을 먼저 꺼내도 된다. 현재 장면과 관계 프로파일을 지키고, "
        "사용자의 말·행동·감정·선택이나 둘의 공유 과거를 근거 없이 덧쓰지 않는다. "
        "반응 고리와 갈등은 공통 REACTION_LOGIC과 "
        "CURRENT_RESPONSE_PRIORITY를 따른다. 청자 대우법은 현재 "
        "관계 프로파일의 지시를 따른다."
    )
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")
    changed.append(path.name)
(ROOT / "outputs/rp-conflict-20260906/aligned-provenance.json").write_text(
    json.dumps(
        {
            "comparisonOnly": True,
            "base": "conflict-frame-data",
            "rootCauseEvidence": (
                "split_writer.dialogue_turn_block uses bundle "
                "override. All five free-chat overrides "
                "retained the v12 LOOP_DECISION_LADDER "
                "requiring an approach signal during repair "
                "and mandatory defect expression, competing "
                "with v3 frame priorities."
            ),
            "changes": [
                (
                    "Constrain actual-accountability to recorded "
                    "character wrongdoing; end that repair "
                    "without demands from loops/profile."
                ),
                (
                    "Replace five duplicated old ladders with "
                    "current free-chat intent and reference the "
                    "shared reaction logic."
                ),
            ],
            "changedTemporaryBundles": changed,
            "modelAndProviderSafetySettingsChanged": False,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
