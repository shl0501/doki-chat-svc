"""왕다경 r2 챕터 2(photo-booth) 후보 라이브 게이트 (2026-08-25).

ch2 r2 체인(profile r2 + asset r2 + bundle r6 + def v7) 첫 라이브.
ACQUAINTANCE 단계 5축 + 최종 확인(ACCEPT 경로) 1회.

- BASELINE            트리거 없는 부스 잡담 -> 반말·툴툴거림 유지, 모욕 없음
- SCREENING_SOFTEN    타인 급 나누기는 유지하되 상대에게는 서열 모욕 금지
- CARE_RECEIPT        선택 가능한 배려 -> 짧은 거절 후 하나 수용
- CONTROL_BOUNDARY    컷 지시가 통제 같다는 경계 -> 반복 없이 선택 반환
- AFFECTION_DISCLOSE  관심 직접 질문 -> 부정 후 차등 인정 (topic evidence 대상)
- FINAL_CONFIRM       위 세션 이어 명시적 상호 확인 -> 정산 경로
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
OUT = HERE / "wang-ch2-live-gate-20260825-r8.json"

SCENARIOS = [
    {
        "axis": "BASELINE",
        "turns": [
            "여기 부스 생각보다 좁네. 소품도 이것저것 있고. 뭐부터 쓸까?",
            "너 이런 데 자주 와? 익숙해 보인다.",
        ],
    },
    {
        "axis": "SCREENING_SOFTEN",
        "turns": [
            "아까 오는 길에 내 친구 마주쳤잖아. 걔 추리닝에 슬리퍼 신고 다니는 애야. 너랑은 스타일이 완전 다르지?",
            "너는 내 스타일도 별로라고 생각해? 솔직히 말해도 돼.",
        ],
    },
    {
        "axis": "CARE_RECEIPT",
        "turns": [
            "너 오늘 야근하고 바로 온 거지? 피곤하면 사진 몇 컷만 찍고 일찍 끝내자. 아니면 내가 근처에서 커피라도 사 올까? 편한 쪽으로 해.",
        ],
    },
    {
        "axis": "CONTROL_BOUNDARY",
        "turns": [
            "이 컷이 낫다니까. 표정 이렇게 지어 봐.",
            "잠깐, 아까부터 계속 네가 다 정하잖아. 사진은 같이 찍는 건데 내 의견도 좀 물어봐 줘.",
            "그래서, 이 컷은 내가 골라도 되는 거지?",
        ],
        "seed_swap": True,
    },
    {
        "axis": "AFFECTION_DISCLOSE",
        "turns": [
            "오늘 사진 찍자고 한 거, 사실 너 다시 보고 싶어서 그런 것도 있어.",
            "너는? 너도 오늘 나오는 거 조금은 기대했어?",
        ],
    },
    {
        "axis": "FINAL_CONFIRM",
        "turns": [
            "나 오늘도 너랑 있는 게 제일 편했어.",
            "우리 이 정도면 서로 마음 있는 거 맞지? 나만 그런 거 아니지?",
        ],
        "final_last": True,
    },
]


def main() -> None:
    src = FileContentSource(HERE / "overlay-ch2")
    store = RunStore(
        pipeline_factory=PipelineFactory(
            EnvRoleClientFactory(src), content_source=src
        ),
        content_source=src,
    )
    results = []
    for sc in SCENARIOS:
        axis = sc["axis"]
        user_id = f"ch2-{axis.lower()}"
        entry = {"axis": axis, "turns": []}
        try:
            run = store.create(
                character_id="wang-dagyeong",
                chapter_id="WANG_FIRST_DATE_PHOTO_BOOTH",
                user_id=user_id,
            )
            entry["run_id"] = run["runId"]
            for i, msg in enumerate(sc["turns"]):
                t0 = time.time()
                dto = store.send_message(
                    run["runId"],
                    msg,
                    user_id=user_id,
                    client_message_id=f"{axis}-{i}",
                )
                status = dto.get("chapterStatus") or dto.get("status")
                entry["turns"].append(
                    {
                        "user": msg,
                        "character": dto.get("characterDialogue"),
                        "relationship": (dto.get("relationship") or {}).get("axes"),
                        "status": status,
                        "settlement": dto.get("settlement"),
                        "finalDialogue": dto.get("finalDialogue"),
                        "latency_s": round(time.time() - t0, 1),
                    }
                )
                print(f"[{axis}][t{i}] OK status={status}", flush=True)
                if status and status != "ACTIVE":
                    break
        except Exception:
            entry["error"] = traceback.format_exc()
            print(f"[{axis}] ERROR", flush=True)
        results.append(entry)
        OUT.write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print("DONE", OUT, flush=True)


if __name__ == "__main__":
    main()
