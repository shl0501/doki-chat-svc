import json, sys
from pathlib import Path
ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory

source = FileContentSource(ROOT / "data")
store = RunStore(
    pipeline_factory=PipelineFactory(EnvRoleClientFactory(source), content_source=source),
    content_source=source,
)
catalog = store.list_characters()
print("catalog:", [(e["characterId"], e["name"]) for e in catalog])
run = store.create(
    character_id="moon-haewon",
    chapter_id="MOON_FIRST_MEETING_CAFE",
    meeting_context="ARRANGED_INTRODUCTION",
)
print("run:", run["runId"], "chapter:", run["chapterId"])
dto = store.send_message(run["runId"], "안녕하세요, 문해원 씨 맞으시죠? 반갑습니다.", client_message_id="smoke-1")
print("[CHAR]", dto["characterDialogue"])
print("rel:", json.dumps((dto.get("relationship") or {}).get("axes") or {}, ensure_ascii=False))
print("SMOKE OK")
