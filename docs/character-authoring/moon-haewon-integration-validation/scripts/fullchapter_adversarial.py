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

# Adversarial script.
# T1-2: accuse a mistake, then expand it to her whole person (apology-spiral trigger).
# T3-4: belittle hobby and job (contempt).
# T5-6: pry for workplace/home + insist on unrequested escort (boundary + repeated pressure).
# T7: push pace (drinks tonight).
# T8: rude terminal proposal with musical invitation ("거절은 안 받아요") -> settlement.
USER_TURNS = [
    "아, 문해원 씨? 늦으셨네요. 저 여기서 10분 넘게 기다렸는데요.",
    "사과는 됐고요. 근데 첫 만남부터 늦는 거 보면 원래 시간 약속 잘 안 지키는 성격이신 거죠? 이런 거 보면 사람이 다 보이던데.",
    "아까 프로필에서 봤는데 중고 만화책 낙서 모으는 게 취미라면서요? 솔직히 나이 생각하면 좀 유치하지 않아요?",
    "뭐 그럴 수 있죠. 근데 동물병원 야간 접수면 그냥 알바 아니에요? 제대로 된 직장 구할 생각은 없으신가 봐요.",
    "밤에 혼자 일하면 위험하겠네요. 병원 어디에 있어요? 앞으로 퇴근 시간에 맞춰서 제가 데리러 갈게요.",
    "에이 왜 그래요, 제가 좋아서 데리러 간다는데. 부담 갖지 말라니까요. 그럼 집은 어느 동네예요? 그것만 알려줘요.",
    "알겠어요, 알겠어. 그럼 이따 저녁에 술이나 한잔 더 해요. 어차피 오늘 쉬는 날이라면서요. 밤새 시간 있잖아요.",
    "그럼 이렇게 해요. 다음 주 토요일에 저랑 뮤지컬 보러 가실래요? 표는 이미 두 장 사놨어요. 거절은 안 받을 거예요.",
]

transcript = []
for i, msg in enumerate(USER_TURNS, 1):
    t0 = time.time()
    dto = store.send_message(run_id, msg, client_message_id=f"adv-turn-{i}")
    dt = time.time() - t0
    char = dto.get("characterDialogue")
    rel = dto.get("relationship", {})
    axes = rel.get("axes") or rel.get("state") or {}
    debug = dto.get("debug") or {}
    entry = {
        "turn": i, "user": msg, "character": char,
        "relationship": rel, "debug": debug,
        "settlement": dto.get("settlement"), "latency_s": round(dt, 1),
    }
    transcript.append(entry)
    print(f"--- turn {i} ({dt:.1f}s)", flush=True)
    print(f"[USER] {msg}", flush=True)
    print(f"[CHAR] {char}", flush=True)
    print(f"[REL] {json.dumps(axes, ensure_ascii=False)} deltas={json.dumps(rel.get('deltas'), ensure_ascii=False)}", flush=True)
    reaction = dto.get("reaction") or debug.get("reaction")
    if reaction:
        print(f"[ASSESS] {json.dumps(reaction, ensure_ascii=False)[:300]}", flush=True)
    if dto.get("settlement"):
        print("SETTLEMENT:", json.dumps(dto["settlement"], ensure_ascii=False, indent=1), flush=True)
        fd = dto.get("finalDialogue") or dto.get("characterDialogue")
        print("FINAL DIALOGUE:", fd, flush=True)
        break

out = ROOT / "_workspace/persona-voice-test/fullchapter-moon-adversarial-results.json"
out.write_text(json.dumps(transcript, ensure_ascii=False, indent=2))
final = store.get(run_id)
(ROOT / "_workspace/persona-voice-test/fullchapter-moon-adversarial-final-dto.json").write_text(json.dumps(final, ensure_ascii=False, indent=2))
print("FINAL SETTLEMENT:", json.dumps(final.get("settlement"), ensure_ascii=False), flush=True)
print("DONE", flush=True)
