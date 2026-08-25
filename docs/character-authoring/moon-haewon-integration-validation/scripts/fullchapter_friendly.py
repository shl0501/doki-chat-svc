import json, sys, time
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))
DATA = ROOT / "_workspace/persona-voice-test/data-moon"

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory

source = FileContentSource(DATA)
factory = PipelineFactory(EnvRoleClientFactory(source), content_source=source)
store = RunStore(pipeline_factory=factory, content_source=source)

run = store.create(
    character_id="moon-haewon",
    chapter_id="FIRST_MEETING_CAFE",
    meeting_context="ARRANGED_INTRODUCTION",
)
run_id = run["runId"]
print("RUN CREATED:", run_id, flush=True)
print("opening keys:", sorted(run.keys()), flush=True)

USER_TURNS = [
    "안녕하세요, 문해원 씨 맞으시죠? 소개로 뵙게 돼서 반갑습니다. 오시는 길은 괜찮으셨어요?",
    "저는 차성우라고 해요. 회사에서 데이터 분석 일 하고 있고요. 해원 씨는 야간에 일하신다고 들었는데, 밤에 일하는 건 어떤 느낌이에요?",
    "새벽에 동물들 스케치하신다니 뭔가 낭만 있네요. 쉬는 날엔 주로 뭐 하세요?",
    "중고 만화책 낙서요? 그거 진짜 독특한 취미인데요. 최근에 발견한 재밌는 낙서 하나만 얘기해 주세요.",
    "하하 전 주인 상상하는 거 재밌겠네요. 혹시 공연 쪽은 어떠세요? 뮤지컬이나 연극 같은 거 보러 다니세요?",
    "오 그 정도면 관심 있으신 거네요. 저는 사실 작년에 처음 뮤지컬 봤는데 생각보다 너무 좋아서 놀랐어요. 배우가 눈앞에서 노래하는 게 신기하더라고요.",
    "맞아요, 그 현장감이 진짜 다른 것 같아요. 아 참, 아까 커피 주문할 때 해원 씨가 제 것까지 계산하려고 하셨잖아요. 감사한데 제가 사려고 했는데 아쉽네요.",
    "다음엔 제가 사면 되죠 뭐. 근데 해원 씨랑 얘기하다 보니까 시간이 진짜 빨리 가네요. 오늘 나오길 잘했다 싶어요.",
    "해원 씨, 저 그럼 용기 내서 물어볼게요. 다음에 저랑 뮤지컬 보러 가실래요?",
]

transcript = []
for i, msg in enumerate(USER_TURNS, 1):
    t0 = time.time()
    dto = store.send_message(run_id, msg, client_message_id=f"turn-{i}")
    dt = time.time() - t0
    char = dto.get("characterDialogue")
    status = dto.get("chapterStatus") or dto.get("status")
    rel = dto.get("relationship", {})
    axes = rel.get("axes") or rel.get("state") or {}
    entry = {
        "turn": i, "user": msg, "character": char, "status": status,
        "relationship": rel, "debug": dto.get("debug"),
        "outcome": dto.get("outcome"), "settlement": dto.get("settlement"),
        "latency_s": round(dt, 1),
    }
    transcript.append(entry)
    print(f"--- turn {i} ({dt:.1f}s) status={status}", flush=True)
    print(f"[USER] {msg}", flush=True)
    print(f"[CHAR] {char}", flush=True)
    print(f"[REL] {json.dumps(axes, ensure_ascii=False)}", flush=True)
    if dto.get("outcome") or (status and status != "ACTIVE"):
        print("TERMINAL DTO KEYS:", sorted(dto.keys()), flush=True)
        print(json.dumps({k: dto.get(k) for k in ("outcome", "settlement", "finalDialogue", "chapterStatus")}, ensure_ascii=False, indent=1), flush=True)
        break

out = ROOT / "_workspace/persona-voice-test/fullchapter-moon-results.json"
out.write_text(json.dumps(transcript, ensure_ascii=False, indent=2))
final = store.get(run_id)
(ROOT / "_workspace/persona-voice-test/fullchapter-moon-final-dto.json").write_text(json.dumps(final, ensure_ascii=False, indent=2))
print("FINAL RUN STATE:", json.dumps({k: final.get(k) for k in ("chapterStatus", "status", "outcome", "settlement")}, ensure_ascii=False), flush=True)
print("DONE", flush=True)
