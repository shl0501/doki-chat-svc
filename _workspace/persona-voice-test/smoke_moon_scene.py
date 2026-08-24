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
run = store.create(
    character_id="moon-haewon",
    chapter_id="MOON_FIRST_MEETING_CAFE",
    meeting_context="ARRANGED_INTRODUCTION",
)
print("run:", run["runId"])
turns = [
    "안녕하세요, 문해원 씨 맞으시죠? 소개로 뵙게 됐네요. 근데 여기 되게 독특한 곳이네요, 서점 안에 카페가 있고.",
    "오 뭔가 들고 오셨네요? 그 책들은 뭐예요?",
]
for i, msg in enumerate(turns, 1):
    dto = store.send_message(run["runId"], msg, client_message_id=f"scene-{i}")
    print(f"[USER] {msg}")
    print(f"[CHAR] {dto['characterDialogue']}")
    print()
print("SCENE SMOKE DONE")
