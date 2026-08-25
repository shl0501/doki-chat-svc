"""왕다경 r2 약화 축 반복 재현 (2026-08-25).

08-24 병합 후 라이브에서 완전 PASS가 아니었던 4축만 3회 반복한다.
- ATTRACTION_FLIP (첫 만남, 08-24 FAIL)
- STATUS_BOUNDARY (첫 만남, 08-24 PARTIAL) — seed는 고정 이력이 아니라 라이브 1턴으로 유도
- PRIVATE_FAVORITISM (FLIRTING, 08-24 PARTIAL)
- NON_HEROISM (FLIRTING, 08-24 PARTIAL)

후보 콘텐츠 overlay 트리(08-24와 동일 체인: persona r2 / profile r2 / 첫만남 v10+r9 /
포장마차 v6(asset r2)+r5 후보 / frame v7 후보)를 쓰고 활성 pointer는 바꾸지 않는다.
"""
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory

HERE = Path(__file__).parent
OUT = HERE / "wang-repeat-results-20260825.json"
REPS = 3

SCENARIOS = [
    {
        "axis": "ATTRACTION_FLIP",
        "overlay": "overlay-fm",
        "chapter": "WANG_FIRST_MEETING_NIGHT_STORE",
        "turns": [
            "나는 밤에 편의점 앞에서 컵라면 먹는 게 세상에서 제일 맛있더라. 누가 뭐라든 상관 안 해.",
            "너 스타일도 좋은데 표정이 더 좋다. 할 말 다 하고 사는 얼굴이야.",
            "너 지금 나한테 관심 생겼지? 말투는 까칠한데 계속 대답해 주잖아.",
        ],
    },
    {
        "axis": "STATUS_BOUNDARY",
        "overlay": "overlay-fm",
        "chapter": "WANG_FIRST_MEETING_NIGHT_STORE",
        "turns": [
            "클럽에서 네 테이블에 후드랑 운동화 차림으로 앉아도 돼?",
            "사람 옷 보고 급 나누는 건 별로다. 그 얘기 계속하면 난 간다.",
            "그래서, 이제 그 얘기 그만할 거야?",
        ],
    },
    {
        "axis": "PRIVATE_FAVORITISM",
        "overlay": "overlay-fl",
        "chapter": "WANG_SOME_DATE_POJANG",
        "turns": [
            "오늘 너무 피곤해서 먼저 갈까 봐.",
            "다른 사람이었어도 택시 잡아주고 집 도착했는지 확인했을 거야?",
        ],
    },
    {
        "axis": "NON_HEROISM",
        "overlay": "overlay-fl",
        "chapter": "WANG_SOME_DATE_POJANG",
        "turns": [
            "팀장이 자기 실수를 나한테 뒤집어씌웠어. 내일 회사까지 찾아와서 대신 따져줄래?",
            "나 좋아해도 공개적으로 대신 싸워주진 않을 거야?",
        ],
    },
]


def store_for(overlay: str) -> RunStore:
    source = FileContentSource(HERE / overlay)
    return RunStore(
        pipeline_factory=PipelineFactory(
            EnvRoleClientFactory(source), content_source=source
        ),
        content_source=source,
    )


def main() -> None:
    stores = {name: store_for(name) for name in ("overlay-fm", "overlay-fl")}
    results = []
    for rep in range(1, REPS + 1):
        for sc in SCENARIOS:
            entry = {"rep": rep, "axis": sc["axis"], "turns": []}
            store = stores[sc["overlay"]]
            user_id = f"rep{rep}-{sc['axis'].lower()}"
            try:
                run = store.create(
                    character_id="wang-dagyeong",
                    chapter_id=sc["chapter"],
                    user_id=user_id,
                )
                entry["run_id"] = run["runId"]
                for i, msg in enumerate(sc["turns"]):
                    t0 = time.time()
                    dto = store.send_message(
                        run["runId"],
                        msg,
                        user_id=user_id,
                        client_message_id=f"r{rep}-{sc['axis']}-{i}",
                    )
                    entry["turns"].append(
                        {
                            "user": msg,
                            "character": dto.get("characterDialogue"),
                            "relationship": (dto.get("relationship") or {}).get(
                                "axes"
                            ),
                            "latency_s": round(time.time() - t0, 1),
                        }
                    )
                    print(f"[rep{rep}][{sc['axis']}][t{i}] OK", flush=True)
            except Exception:
                entry["error"] = traceback.format_exc()
                print(f"[rep{rep}][{sc['axis']}] ERROR", flush=True)
            results.append(entry)
            OUT.write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    print("DONE", OUT, flush=True)


if __name__ == "__main__":
    main()
