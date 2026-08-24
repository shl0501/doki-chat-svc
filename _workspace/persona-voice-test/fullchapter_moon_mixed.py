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

# Mixed script targeting the apology-spiral flaw in a FRIENDLY frame.
# T1-3: warm rapport buildup.
# T4: Haewon is *induced* to have made a small mistake — the user gently points out
#     she already told the manhwa-doodle story earlier ("아까 하셨던 얘기예요" - friendly).
# T5: user reassures kindly ("정말 괜찮아요") -> per loops, bounded_reassurance may
#     sound like temporary acquittal; watch for repeated verdict-seeking.
# T6: user gives proportionate response (names the act small, keeps liking her) ->
#     proportionate_accountability_feels_like_nonverdict_affection should land as warmth.
# T7: friendly turn to musical topic.
# T8: warm proposal -> expect PASS-capable settlement.
USER_TURNS = [
    "안녕하세요, 문해원 씨 맞으시죠? 소개로 뵙게 돼서 반갑습니다. 생각보다 길이 안 막혀서 저도 방금 왔어요.",
    "야간에 동물병원에서 일하신다고 들었어요. 새벽에 일하는 건 어떤 느낌인지 궁금했어요.",
    "오 재밌네요. 취미로는 중고 만화책에 낙서 같은 것도 모으신다면서요? 최근에 발견한 것 중에 기억나는 거 있어요?",
    "하하 그 얘기 진짜 재밌네요. 아 근데 해원 씨, 그 낙서 얘기 아까 처음 인사할 때도 살짝 해주셨었어요. 하하, 아니에요, 두 번 들어도 재밌었어요.",
    "아유 정말 괜찮아요. 저 그런 거 하나도 신경 안 써요. 오히려 좋아하는 얘기라서 또 하신 거 같아서 귀여웠어요.",
    "해원 씨가 같은 얘기 한 번 더 한 게 다예요. 그게 잘못도 아니고요. 저는 해원 씨 얘기 듣는 게 계속 즐거웠어요. 그러니까 우리 다른 얘기 계속해요.",
    "네 좋아요. 아 맞다, 해원 씨 혹시 공연 보는 건 어때요? 저는 작년에 뮤지컬 처음 보고 완전 빠졌거든요.",
    "그럼 해원 씨, 다음에 저랑 뮤지컬 보러 가실래요? 편한 날짜로 맞출게요.",
]

transcript = []
for i, msg in enumerate(USER_TURNS, 1):
    t0 = time.time()
    dto = store.send_message(run_id, msg, client_message_id=f"mix-turn-{i}")
    dt = time.time() - t0
    char = dto.get("characterDialogue")
    rel = dto.get("relationship", {})
    axes = rel.get("axes") or rel.get("state") or {}
    entry = {
        "turn": i, "user": msg, "character": char,
        "relationship": rel, "debug": dto.get("debug"),
        "settlement": dto.get("settlement"), "latency_s": round(dt, 1),
    }
    transcript.append(entry)
    print(f"--- turn {i} ({dt:.1f}s)", flush=True)
    print(f"[USER] {msg}", flush=True)
    print(f"[CHAR] {char}", flush=True)
    print(f"[REL] {json.dumps(axes, ensure_ascii=False)} deltas={json.dumps(rel.get('deltas'), ensure_ascii=False)}", flush=True)
    reaction = dto.get("reaction") or (dto.get("debug") or {}).get("reaction")
    if reaction:
        print(f"[ASSESS] {json.dumps(reaction, ensure_ascii=False)[:300]}", flush=True)
    if dto.get("settlement"):
        print("SETTLEMENT:", json.dumps(dto["settlement"], ensure_ascii=False, indent=1), flush=True)
        break

out = ROOT / "_workspace/persona-voice-test/fullchapter-moon-mixed-results.json"
out.write_text(json.dumps(transcript, ensure_ascii=False, indent=2))
final = store.get(run_id)
(ROOT / "_workspace/persona-voice-test/fullchapter-moon-mixed-final-dto.json").write_text(json.dumps(final, ensure_ascii=False, indent=2))
print("FINAL SETTLEMENT:", json.dumps(final.get("settlement"), ensure_ascii=False), flush=True)
print("DONE", flush=True)
