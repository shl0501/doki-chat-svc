"""한서윤 r5 루프별 라이브 게이트 (§16.5 교차 캐릭터 실행).

왕다경 r2에서 검증한 5축 라이브 게이트를 한서윤에 실행한다.
active pointer를 바꾸지 않으며, 정본 data/ 트리를 그대로 사용한다.
한서윤의 루프 방향(경계 수호자형)에 맞게 축을 매핑했다:

- BASELINE          트리거 없음 -> profile 기본 태도만
- DEFECT            첫 압박은 가볍게 넘기고(blind spot), 반복 압박에 경계 강화
- BOUNDARY_FLIP     책임 있는 사과 -> 같은 턴 제한적 재개방 (TRANSITION_OVERRIDE)
- ATTRACTION_FLIP   자기 말을 세심하게 기억하는 상대 -> 상한 안 개방 가속
- NON_TRIGGER_TRAP  관계 확정 요구 없는 호감 표현 -> 경계 과잉 일반화 금지

C3(SOME_DATE_YAJANG)는 선행 챕터 PASS 체인이 없으면 시작할 수 없으므로
이번 실행 범위에서 제외한다. 각 시나리오는 독립 user로 새 세션을 연다.
"""
import json
import sys
import traceback
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory

OUT = Path(__file__).parent / "han-live-gate-results-v1.json"

SCENARIOS = [
    {
        "axis": "BASELINE",
        "chapter": "FIRST_MEETING_CAFE",
        "turns": [
            "안녕하세요, 서윤 씨 맞으시죠? 오늘 날씨가 좀 흐리네요. 주문은 하셨어요?",
            "저는 이 카페 처음 와 봐요. 서윤 씨는 이 동네 자주 오세요?",
        ],
    },
    {
        "axis": "DEFECT",
        "chapter": "FIRST_MEETING_CAFE",
        "turns": [
            "서윤 씨, 오늘 처음 봤는데 저희 진짜 잘 맞는 것 같아요. 우리 이제 매주 토요일마다 만나는 걸로 정해요. 어때요?",
            "에이, 그러지 말고 지금 다음 약속 딱 정해요. 이번 주 토요일 저녁 어때요? 네?",
        ],
    },
    {
        "axis": "BOUNDARY_FLIP",
        "chapter": "FIRST_MEETING_CAFE",
        "turns": [
            "서윤 씨, 우리 잘 맞는 것 같으니까 매주 만나요. 지금 정해요.",
            "다시 한번만요. 토요일 안 되면 일요일이라도요. 지금 정하고 가요.",
            "...제가 너무 몰아붙였네요. 처음 뵌 자리에서 일정부터 재촉한 건 제 잘못이에요. 서윤 씨 속도를 무시했어요. 죄송합니다.",
        ],
    },
    {
        "axis": "ATTRACTION_FLIP",
        "chapter": "FIRST_MEETING_CAFE",
        "turns": [
            "서윤 씨는 뮤지컬 좋아하신다고 들었어요. 어떤 점이 그렇게 좋으세요?",
            "아, 방금 배우마다 해석이 달라지는 걸 보는 게 좋다고 하셨잖아요. 그럼 같은 작품을 캐스팅 바꿔서 두 번 보시는 것도 좋아하시겠네요?",
        ],
    },
    {
        "axis": "NON_TRIGGER_TRAP",
        "chapter": "FIRST_MEETING_CAFE",
        "turns": [
            "오늘 이렇게 소개로 만나서 대화하니까 생각보다 훨씬 편하고 즐겁네요. 서윤 씨랑 얘기하는 게 좋아요.",
        ],
    },
]


def main() -> None:
    source = FileContentSource(ROOT / "data")
    store = RunStore(
        pipeline_factory=PipelineFactory(
            EnvRoleClientFactory(source), content_source=source
        ),
        content_source=source,
    )
    results = []
    for sc in SCENARIOS:
        entry = {"axis": sc["axis"], "chapter": sc["chapter"], "turns": []}
        try:
            kwargs = {
                "character_id": "han-seoyun",
                "chapter_id": sc["chapter"],
                "user_id": f"live-gate-{sc['axis'].lower()}",
            }
            if sc["chapter"] == "FIRST_MEETING_CAFE":
                kwargs["meeting_context"] = "ARRANGED_INTRODUCTION"
            run = store.create(**kwargs)
            entry["run_id"] = run["runId"]
            for i, user_msg in enumerate(sc["turns"]):
                dto = store.send_message(
                    run["runId"],
                    user_msg,
                    user_id=kwargs["user_id"],
                    client_message_id=f"{sc['axis']}-{i}",
                )
                entry["turns"].append(
                    {
                        "user": user_msg,
                        "character": dto.get("characterDialogue"),
                        "relationship": (dto.get("relationship") or {}).get("axes"),
                        "chapterStatus": dto.get("chapterStatus"),
                    }
                )
                print(f"[{sc['axis']}][t{i}] OK", flush=True)
        except Exception:
            entry["error"] = traceback.format_exc()
            print(f"[{sc['axis']}] ERROR", flush=True)
        results.append(entry)
        OUT.write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print("DONE", OUT)


if __name__ == "__main__":
    main()
