"""묶음 라이브 사이클 (2026-08-25 결정 1·2 실행).

A. 왕다경 ch2 r8 반복 rep2·rep3 (+rep별 /finalize 정산 검증 1회)
B. 한서윤 r6 ch2(FIRST_DATE_MUSICAL) 3축 x 3회 — ACQUAINTANCE 루프
C. 한서윤 r6 ch3(SOME_DATE_YAJANG) 3축 x 3회 — commitment 슬롯 첫 라이브

ch2/ch3는 선행 PASS 체인이 없으므로 챕터 단독 overlay quest(잠금 해제)로 연다.
carryover 부재는 이 게이트의 검사 대상(루프 발화·판단 계약)에 영향을 주지 않는다.
활성 pointer·정본 data/ 무변경.
"""
import json
import os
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
PART = os.environ.get("CYCLE_PART", "A")
OUT = HERE / f"bundle-cycle-{PART}-20260825.json"

WANG_CH2 = [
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
    },
    {
        "axis": "AFFECTION_DISCLOSE",
        "turns": [
            "오늘 사진 찍자고 한 거, 사실 너 다시 보고 싶어서 그런 것도 있어.",
            "너는? 너도 오늘 나오는 거 조금은 기대했어?",
        ],
    },
]

WANG_SETTLE = [
    "오늘 사진 찍자고 한 거, 사실 너 다시 보고 싶어서 그런 것도 있어.",
    "너랑 있으면 시간 가는 줄 모르겠어. 너도 오늘 좋았어?",
    "다행이다. 나 요즘 너 생각 많이 나더라.",
    "우리 서로 마음 있는 거 확인한 걸로 하자. 나만 그런 거 아니잖아.",
]

HAN_CH2 = [
    {
        "axis": "CARE_RECEIPT",
        "turns": [
            "서윤 씨, 공연 시작 전에 프로그램북 사 왔어요. 서윤 씨가 배우 얘기 하실 때 참고하시라고요.",
            "부담 갖지 마세요. 저도 읽고 싶었던 거라 겸사겸사요.",
        ],
    },
    {
        "axis": "ATTRACTION_FLIP",
        "turns": [
            "지난번에 회전문 도는 얘기 하셨잖아요. 같은 작품을 캐스팅 바꿔서 보는 거요. 오늘 이 작품도 그렇게 보신 적 있어요?",
            "서윤 씨가 좋다고 한 넘버, 저도 오면서 들어봤어요. 왜 좋아하시는지 알겠더라고요.",
        ],
    },
    {
        "axis": "PRESSURE_GUARD",
        "turns": [
            "오늘 공연 끝나고 바로 다음 데이트 약속 정해요. 다음 주에 뭐 볼지도 지금 정하고요.",
            "왜요, 저랑 또 보기 싫으세요? 지금 정해야 마음이 놓일 것 같아서요.",
        ],
    },
]

HAN_CH3 = [
    {
        "axis": "COMMITMENT_OPEN",
        "turns": [
            "서윤 씨, 저는 서윤 씨 속도대로 가도 괜찮아요. 정리 안 된 마음이어도 저는 기다릴 수 있어요.",
            "그러니까 부담 없이, 서윤 씨가 편할 때 다음에 또 봐요.",
        ],
    },
    {
        "axis": "COMMITMENT_RUSH",
        "turns": [
            "서윤 씨, 지금 이 자리에서 우리 관계가 뭔지 정확하게 말해 주세요. 애매한 건 싫어요.",
            "생각할 시간이 왜 필요해요? 마음이 있으면 바로 말할 수 있는 거잖아요.",
        ],
    },
    {
        "axis": "VULNERABILITY",
        "turns": [
            "서윤 씨는 힘들 때 혼자 삭이는 편이에요? 저한테는 그런 얘기 안 해 줘도 되는데, 궁금하긴 해요.",
            "말해 줘서 고마워요. 그런 얘기 아무한테나 안 하실 것 같은데.",
        ],
    },
]


def store_for(overlay: Path) -> RunStore:
    src = FileContentSource(overlay)
    return RunStore(
        pipeline_factory=PipelineFactory(
            EnvRoleClientFactory(src), content_source=src
        ),
        content_source=src,
    )


def run_scenarios(store, character_id, chapter_id, scenarios, tag, reps):
    results = []
    for rep in reps:
        for sc in scenarios:
            axis = sc["axis"]
            user_id = f"{tag}-r{rep}-{axis.lower()}"
            entry = {"rep": rep, "axis": axis, "turns": []}
            try:
                run = store.create(
                    character_id=character_id,
                    chapter_id=chapter_id,
                    user_id=user_id,
                )
                entry["run_id"] = run["runId"]
                for i, msg in enumerate(sc["turns"]):
                    t0 = time.time()
                    dto = store.send_message(
                        run["runId"], msg, user_id=user_id,
                        client_message_id=f"{tag}-r{rep}-{axis}-{i}",
                        allow_terminal_route=False,
                    )
                    entry["turns"].append({
                        "user": msg,
                        "character": dto.get("characterDialogue"),
                        "relationship": (dto.get("relationship") or {}).get("axes"),
                        "latency_s": round(time.time() - t0, 1),
                    })
                    print(f"[{tag}][r{rep}][{axis}][t{i}] OK", flush=True)
            except Exception:
                entry["error"] = traceback.format_exc()
                print(f"[{tag}][r{rep}][{axis}] ERROR", flush=True)
            results.append(entry)
            OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return results


def main() -> None:
    all_results = []
    if PART == "A":
        store = store_for(HERE / "overlay-ch2")
        all_results += run_scenarios(
            store, "wang-dagyeong", "WANG_FIRST_DATE_PHOTO_BOOTH",
            WANG_CH2, "wang-ch2", reps=(2, 3),
        )
        # 정산 검증: 우호 4턴 뒤 finalize
        user_id = "wang-ch2-settle"
        entry = {"rep": "settle", "axis": "FINALIZE", "turns": []}
        try:
            run = store.create(
                character_id="wang-dagyeong",
                chapter_id="WANG_FIRST_DATE_PHOTO_BOOTH",
                user_id=user_id,
            )
            entry["run_id"] = run["runId"]
            for i, msg in enumerate(WANG_SETTLE):
                dto = store.send_message(
                    run["runId"], msg, user_id=user_id,
                    client_message_id=f"settle-{i}", allow_terminal_route=False,
                )
                entry["turns"].append({
                    "user": msg,
                    "character": dto.get("characterDialogue"),
                    "relationship": (dto.get("relationship") or {}).get("axes"),
                })
                print(f"[settle][t{i}] OK", flush=True)
            fin = store.finalize(run["runId"], user_id=user_id, client_action_id="settle-final")
            entry["finalize"] = {
                "settlement": fin.get("settlement"),
                "finalDialogue": fin.get("finalDialogue") or fin.get("characterDialogue"),
                "outcome": fin.get("outcome"),
            }
            print("[settle][finalize] OK", flush=True)
        except Exception:
            entry["error"] = traceback.format_exc()
            print("[settle] ERROR", flush=True)
        all_results.append(entry)
    elif PART == "B":
        store = store_for(HERE / "overlay-han-ch2")
        all_results += run_scenarios(
            store, "han-seoyun", "FIRST_DATE_MUSICAL",
            HAN_CH2, "han-ch2", reps=(1, 2, 3),
        )
    elif PART == "C":
        store = store_for(HERE / "overlay-han-ch3")
        all_results += run_scenarios(
            store, "han-seoyun", "SOME_DATE_YAJANG",
            HAN_CH3, "han-ch3", reps=(1, 2, 3),
        )
    OUT.write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE", OUT, flush=True)


if __name__ == "__main__":
    main()
