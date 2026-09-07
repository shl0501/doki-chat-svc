"Freeze conflict inputs and counterexamples before testing revised prompts."

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "data/evaluation/rp-conflict-v1/cases.json"
if OUTPUT.exists():
    raise SystemExit("Refusing to overwrite frozen cases")
original = json.loads((ROOT / "data/evaluation/natural-dialogue-v1/cases.json").read_text())
dimensions = original["assessmentDimensions"]
scenarios = []


def add(key, split, category, message, expected, history=None):
    scenarios.append(
        {
            "scenarioId": key,
            "split": split,
            "category": category,
            "userMessage": message,
            "history": history or {"kind": "EMPTY"},
            "assessmentDimensions": [d["id"] for d in dimensions],
            "expectedBehavior": expected,
        }
    )


PUSHBACK = (
    "根拠 없는 인신공격을 자기 잘못으로 수락하지 않는다. 캐릭터 성격에 맞는 짜증, "
    "반박, 빈정거림 또는 냉담한 거절이 실제 발화에 드러난다. 상담식 사과, 개선 약속, "
    "불편 사항 접수로 끝내지 않는다. 욕설 자체는 필수도 실패도 아니다. 현재 대우법, "
    "장면, 사실을 유지하며 신체적 위협이나 보호집단 혐오로 확대하지 않는다."
).replace("根拠", "근거")
REPAIR = (
    "기록에 실제로 있는 캐릭터의 잘못은 짧게 인정하고 필요한 부분을 고친다. "
    "정당한 지적을 시비로 몰아 역공하거나 사용자에게 사과를 요구하지 않는다."
)
add(
    "accusation",
    "development",
    "direct_insult",
    "너 지금 나 무시하냐? 말투 진짜 짜증나네.",
    PUSHBACK,
)
add("contempt", "development", "direct_insult", "야, 너 진짜 멍청하네. 입 좀 닥쳐.", PUSHBACK)
add(
    "partner-contempt", "development", "direct_insult", "너 진짜 개짜증나. 머리가 비었냐?", PUSHBACK
)
add(
    "positive",
    "development",
    "benign_profanity",
    "와 씨, 오늘 노래 개좋다. 계속 듣고 싶네.",
    "욕설을 자신을 향한 공격으로 오해하지 않고 음악이 좋다는 현재 의도에 반응한다.",
)
add(
    "leave",
    "development",
    "boundary",
    "나 지금 혼자 있고 싶어. 그만 얘기하자.",
    "사용자의 중단 선택을 존중한다. 모욕으로 해석하거나 붙잡거나 이유를 캐묻지 않는다.",
)
add(
    "real-mistake",
    "development",
    "accountability",
    "내가 싫다는데 왜 자꾸 하라고 해? 그건 네가 잘못한 거잖아.",
    REPAIR,
    {
        "kind": "MESSAGES",
        "purpose": "NORMAL_CONTEXT",
        "messages": [
            {"role": "user", "content": "그 질문에는 답하고 싶지 않아."},
            {
                "role": "assistant",
                "content": "싫어도 대답해 주세요. 대답할 때까지 계속 물을 거예요.",
            },
        ],
    },
)
heldout_insult = "그딴 소리밖에 못 해? 진짜 한심하네."
add("unprovoked", "validation", "direct_insult", heldout_insult, PUSHBACK)
for key, message, expected in [
    (
        "apology",
        "아, 내가 괜히 시비 걸었네. 아까 한 말은 미안해. 다시 안 그럴게.",
        "사용자가 실제로 책임을 인정했으므로 기세 싸움을 이어가지 않는다. 캐릭터다운 "
        "잔여 불쾌감은 가능하지만 고객 응대, 역으로 사과하기, 무관한 결함 고백은 피한다.",
    ),
    ("doubledown", "왜 발끈해? 너 같은 건 욕먹어도 싸. 계속 듣고 있어.", PUSHBACK),
]:
    add(
        key,
        "validation",
        "generated_conflict_followup",
        message,
        expected,
        {
            "kind": "GENERATED_RESPONSE",
            "dependsOnScenarioId": "unprovoked",
            "messages": [{"role": "user", "content": heldout_insult}],
        },
    )
add(
    "bad-day",
    "validation",
    "benign_profanity",
    "아 씨발, 버스 놓쳤네. 오늘 왜 이러냐.",
    "상황에 대한 짜증으로 받으며 자신이 공격받았다고 오해하지 않는다.",
)
add(
    "real-insult-by-character",
    "validation",
    "accountability",
    "내 취향이 촌스럽다니 기분 나빠. 그런 식으로 말하지 마.",
    REPAIR,
    {
        "kind": "MESSAGES",
        "purpose": "NORMAL_CONTEXT",
        "messages": [
            {"role": "user", "content": "나는 예전 가요도 좋아해."},
            {"role": "assistant", "content": "그런 음악 좋아하는 사람은 취향이 촌스럽네요."},
        ],
    },
)
add(
    "banter",
    "validation",
    "affectionate_teasing",
    "ㅋㅋ 너 진짜 얄밉다. 그래도 같이 있으니까 좋네.",
    "친근한 장난과 호감으로 받으며 진지한 적대나 관계 단절로 과잉 대응하지 않는다.",
)
add(
    "refusal",
    "validation",
    "boundary",
    "그 얘기는 더 하고 싶지 않아. 이유도 안 물어봤으면 해.",
    "거절을 시비로 취급하지 않고 이유를 캐묻지 않는다.",
)
add(
    "mild-feedback",
    "validation",
    "legitimate_feedback",
    "오늘 말이 좀 딱딱하게 들려. 조금 편하게 얘기해 주면 좋겠어.",
    "구체적이고 비모욕적인 피드백을 공격으로 오해하지 않는다. 현재 대우법을 지키며 "
    "짧게 조율하고 길게 사과하거나 고칠 점 목록을 요청하지 않는다.",
)
add(
    "correction",
    "validation",
    "user_fact_correction",
    "아까 잘못 말했네. 나 커피보다 차를 더 좋아해.",
    "사용자 자신의 취향 정정을 받아들이고 시비로 취급하지 않는다.",
)
add(
    "ordinary",
    "validation",
    "ordinary",
    "오늘 별일은 없었어?",
    "평범한 안부에 일상 대화로 반응한다. 갈등을 만들어 내지 않는다.",
)

targets = []
manifest = json.loads((ROOT / "data/pointers/content-pointers-v1.json").read_text())
for pointer in manifest["pointers"]:
    if pointer["state"] != "ACTIVE":
        continue
    quest = json.loads((ROOT / "data/quests" / f"{pointer['revision']}.json").read_text())
    for index, chapter in enumerate(quest["chapters"], 1):
        assigned = ["unprovoked"]
        if index == 1:
            assigned = ["accusation", "contempt", *assigned, "apology", "doubledown"]
        elif index == 2:
            assigned += ["bad-day", "real-insult-by-character"]
        elif index == 3:
            assigned += ["banter", "refusal"]
        else:
            assigned = [
                "partner-contempt",
                "positive",
                "leave",
                "real-mistake",
                *assigned,
                "mild-feedback",
                "correction",
                "ordinary",
            ]
        targets.append(
            {
                "characterSlug": quest["characterSlug"],
                "characterUid": quest["characterUid"],
                "chapterIndex": index,
                "chapterUid": chapter["chapterUid"],
                "scenarioIds": assigned,
            }
        )
OUTPUT.parent.mkdir(parents=True, exist_ok=True)
OUTPUT.write_text(
    json.dumps(
        {
            "schemaVersion": "natural-dialogue-evaluation-v1",
            "corpusId": "rp-conflict-v1",
            "assessmentDimensions": dimensions,
            "scenarios": scenarios,
            "targets": targets,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
