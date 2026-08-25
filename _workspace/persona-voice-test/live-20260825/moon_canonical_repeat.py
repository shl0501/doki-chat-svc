"""문해원 정본 트리 반복 라이브 (2026-08-25).

편입 검증(08-25)은 편입 전 오버레이 트리(한서윤 챕터 정의 공유)의 1회 스냅샷이었다.
이 실행은 정본 data/의 전용 체인(MOON_FIRST_MEETING_CAFE / 북카페 씬)을 3회 반복해
friendly 풀 챕터 경로(뮤지컬 제안 finalize 포함)의 재현율을 본다.

정본 트리 파일 읽기 전용. pointer·데이터 무변경. run은 in-memory.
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
OUT = HERE / "moon-canonical-repeat-20260825-v2.json"
REPS = 3

USER_TURNS = [
    "안녕하세요, 문해원 씨 맞으시죠? 소개로 뵙게 돼서 반갑습니다. 근데 여기 되게 독특하네요, 중고 서점 안에 카페가 있고.",
    "저는 차성우라고 해요. 데이터 분석 일 하고 있어요. 해원 씨는 야간에 일하신다고 들었는데, 밤에 일하는 건 어떤 느낌이에요?",
    "쉬는 날엔 주로 뭐 하세요? 이런 서점에도 자주 오시는 거예요?",
    "중고 만화책 낙서요? 그거 진짜 독특한 취미인데요. 최근에 발견한 재밌는 낙서 하나만 얘기해 주세요.",
    "전 주인을 상상하는 거군요. 재밌네요. 혹시 공연 쪽은 어떠세요? 뮤지컬이나 연극 같은 거 보러 다니세요?",
    "오 그 정도면 관심 있으신 거네요. 저는 작년에 처음 뮤지컬 봤는데 배우가 눈앞에서 노래하는 게 신기하더라고요.",
    "맞아요, 그 현장감이 진짜 다른 것 같아요. 해원 씨랑 얘기하다 보니까 시간이 진짜 빨리 가네요.",
    "해원 씨, 저 그럼 용기 내서 물어볼게요. 다음에 저랑 뮤지컬 보러 가실래요?",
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
    for rep in range(1, REPS + 1):
        user_id = f"moon-rep{rep}"
        entry = {"rep": rep, "turns": []}
        try:
            run = store.create(
                character_id="moon-haewon",
                chapter_id="MOON_FIRST_MEETING_CAFE",
                meeting_context="ARRANGED_INTRODUCTION",
                user_id=user_id,
            )
            entry["run_id"] = run["runId"]
            for i, msg in enumerate(USER_TURNS, 1):
                t0 = time.time()
                dto = store.send_message(
                    run["runId"],
                    msg,
                    user_id=user_id,
                    client_message_id=f"moon-r{rep}-t{i}",
                )
                status = dto.get("chapterStatus") or dto.get("status")
                entry["turns"].append(
                    {
                        "turn": i,
                        "user": msg,
                        "character": dto.get("characterDialogue"),
                        "relationship": (dto.get("relationship") or {}).get("axes"),
                        "status": status,
                        "outcome": dto.get("outcome"),
                        "settlement": dto.get("settlement"),
                        "finalDialogue": dto.get("finalDialogue"),
                        "latency_s": round(time.time() - t0, 1),
                    }
                )
                print(f"[rep{rep}][t{i}] OK", flush=True)
                if status and status != "ACTIVE":
                    # 로컬 RunStore는 legacy 자유 텍스트 라우터가 켜져 있어
                    # 명시적 제안 턴이 즉시 terminal 정산을 탄다. 별도 finalize 불필요.
                    print(
                        f"[rep{rep}][terminal@t{i}] {status} "
                        + json.dumps(dto.get("outcome"), ensure_ascii=False),
                        flush=True,
                    )
                    break
            final = store.get(run["runId"], user_id=user_id)
            entry["final_state"] = {
                k: final.get(k)
                for k in ("chapterStatus", "status", "outcome", "settlement")
            }
        except Exception:
            entry["error"] = traceback.format_exc()
            print(f"[rep{rep}] ERROR", flush=True)
        results.append(entry)
        OUT.write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print("DONE", OUT, flush=True)


if __name__ == "__main__":
    main()
