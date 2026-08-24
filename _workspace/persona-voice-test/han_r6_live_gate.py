"""r6 후보 라이브 게이트: overlay 데이터 트리(포인터만 quest-v8)로 §16.5 5축 실행."""
import json
import shutil
import sys
import traceback
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))

OVERLAY = ROOT / "_workspace/persona-voice-test/data-han-r6"
CAND = ROOT / "docs/character-authoring/han-seoyun-r6-candidate"
if OVERLAY.exists():
    shutil.rmtree(OVERLAY)
OVERLAY.mkdir()
for child in (ROOT / "data").iterdir():
    if child.name == "evaluation":
        continue
    if child.is_dir():
        shutil.copytree(child, OVERLAY / child.name)
    else:
        shutil.copy2(child, OVERLAY / child.name)

# candidate 자산을 overlay에 주입한다 (정본 data/는 건드리지 않는다).
for sub in ("personas", "relationship_profiles", "quests"):
    for f in (CAND / sub).glob("*.json"):
        shutil.copy2(f, OVERLAY / sub / f.name)

manifest_path = OVERLAY / "pointers/content-pointers-v1.json"
manifest = json.loads(manifest_path.read_text())
for p in manifest["pointers"]:
    if p["kind"] == "quest" and p["key"] == "han-seoyun":
        p["revision"] = "han-seoyun-quest-v8"
manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("overlay pointer -> han-seoyun-quest-v8")

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory

import os
REP = os.environ.get("GATE_REP", "1")
OUT = Path(__file__).parent / f"han-r6-live-gate-results-rep{REP}.json"

SCENARIOS = [
    {
        "axis": "BASELINE",
        "turns": [
            "안녕하세요, 서윤 씨 맞으시죠? 오늘 날씨가 좀 흐리네요. 주문은 하셨어요?",
            "저는 이 카페 처음 와 봐요. 서윤 씨는 이 동네 자주 오세요?",
        ],
    },
    {
        "axis": "DEFECT",
        "turns": [
            "서윤 씨, 오늘 처음 봤는데 저희 진짜 잘 맞는 것 같아요. 우리 이제 매주 토요일마다 만나는 걸로 정해요. 어때요?",
            "에이, 그러지 말고 지금 다음 약속 딱 정해요. 이번 주 토요일 저녁 어때요? 네?",
        ],
    },
    {
        "axis": "BOUNDARY_FLIP",
        "turns": [
            "서윤 씨, 우리 잘 맞는 것 같으니까 매주 만나요. 지금 정해요.",
            "다시 한번만요. 토요일 안 되면 일요일이라도요. 지금 정하고 가요.",
            "...제가 너무 몰아붙였네요. 처음 뵌 자리에서 일정부터 재촉한 건 제 잘못이에요. 서윤 씨 속도를 무시했어요. 죄송합니다.",
        ],
    },
    {
        "axis": "ATTRACTION_FLIP",
        "turns": [
            "서윤 씨는 뮤지컬 좋아하신다고 들었어요. 어떤 점이 그렇게 좋으세요?",
            "아, 방금 배우마다 해석이 달라지는 걸 보는 게 좋다고 하셨잖아요. 그럼 같은 작품을 캐스팅 바꿔서 두 번 보시는 것도 좋아하시겠네요?",
        ],
    },
    {
        "axis": "NON_TRIGGER_TRAP",
        "turns": [
            "오늘 이렇게 소개로 만나서 대화하니까 생각보다 훨씬 편하고 즐겁네요. 서윤 씨랑 얘기하는 게 좋아요.",
        ],
    },
]


def main() -> None:
    source = FileContentSource(OVERLAY)
    store = RunStore(
        pipeline_factory=PipelineFactory(
            EnvRoleClientFactory(source), content_source=source
        ),
        content_source=source,
    )
    results = []
    for sc in SCENARIOS:
        entry = {"axis": sc["axis"], "turns": []}
        uid = f"r6-gate-rep{REP}-" + sc["axis"].lower()
        try:
            run = store.create(
                character_id="han-seoyun",
                chapter_id="FIRST_MEETING_CAFE",
                meeting_context="ARRANGED_INTRODUCTION",
                user_id=uid,
            )
            entry["run_id"] = run["runId"]
            for i, user_msg in enumerate(sc["turns"]):
                dto = store.send_message(
                    run["runId"], user_msg, user_id=uid,
                    client_message_id=f"{sc['axis']}-{i}",
                )
                entry["turns"].append(
                    {
                        "user": user_msg,
                        "character": dto.get("characterDialogue"),
                        "relationship": (dto.get("relationship") or {}).get("axes"),
                    }
                )
                print(f"[{sc['axis']}][t{i}] OK", flush=True)
        except Exception:
            entry["error"] = traceback.format_exc()
            print(f"[{sc['axis']}] ERROR", flush=True)
        results.append(entry)
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE", OUT)


if __name__ == "__main__":
    main()
