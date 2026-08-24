import json, hashlib, os, sys
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))
DATA = ROOT / "data"
PORT = ROOT / "docs/character-authoring/modern-women-100-v1"

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5, resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import parse_relationship_profile
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

source = FileContentSource(DATA)

def load_json(path):
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()

# shared chapter content: cafe first meeting (han quest v7 pins these)
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame

defn_payload, defn_digest = load_json(DATA / "chapter_definitions/first-meeting-cafe-han-musical-v6.json")
definition = parse_chapter_definition("first-meeting-cafe-han-musical-v6", defn_payload, defn_digest)
assets_payload, assets_digest = load_json(DATA / "chapters/first-meeting-cafe-v2.json")
assets = parse_chapter_assets("first-meeting-cafe-context-v2", assets_payload, assets_digest)
bundle_payload, bundle_digest = load_json(DATA / "split_prompt_bundles/first-meeting-generic-r5-v7.json")
bundle = parse_split_prompt_bundle("first-meeting-generic-r5-v7", bundle_payload, bundle_digest)
frame_payload, frame_digest = load_json(DATA / "prompt_frames/split-frame-r5-v7.json")
frame = parse_prompt_frame("split-frame-r5-v7", frame_payload, frame_digest)
contract = definition.to_contract(starting_relationship_canon=assets.relationship_canon, next_chapter_id=None)

# three personas + matching cafe first-meeting profiles
p_payload, p_digest = load_json(PORT / "personas/moon-haewon-r2.json")
moon = parse_persona("moon-haewon-r2", p_payload, p_digest)
pr_payload, pr_digest = load_json(PORT / "relationship-profiles/moon-haewon-first-meeting-cafe-r1.json")
moon_profile = parse_relationship_profile("moon-haewon-first-meeting-cafe-r1", pr_payload, pr_digest)

han = resolve_persona_v5(source, "han-seoyun-musical-r5")
han_profile = resolve_relationship_profile(source, "han-seoyun-first-meeting-r1")

wang_profile = resolve_relationship_profile(source, "wang-dagyeong-first-meeting-cafe-r1")
wang = None
for rev in ("wang-dagyeong-r2", "wang-dagyeong-r1"):
    cand = resolve_persona_v5(source, rev)
    try:
        wang_profile.validate_for(persona=cand, contract=contract)
        wang = cand
        break
    except ValueError as e:
        print(f"[skip] {rev}: {e}")
assert wang is not None

for name, persona, profile in (("moon", moon, moon_profile), ("han", han, han_profile), ("wang", wang, wang_profile)):
    profile.validate_for(persona=persona, contract=contract)
    print(f"OK {name}: persona={persona.revision} profile={profile.revision} speech={profile.speech_level}")

compiler = compiler_for_bundle(bundle, frame, chapter_definition=definition)
compiled = compiler.compile_dialogue(
    persona=moon,
    relationship_profile=moon_profile,
    prompt_input=DialoguePromptInput(
        chapter_id=contract.chapter_id,
        scene_key=contract.scene_key,
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=(),
        current_user_message="안녕하세요, 해원 씨 맞으시죠?",
        prior_chapter_transcripts=(),
        user_display_name="차성우",
    ),
    contract=contract,
    assets=assets,
    carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
)
text = "\n".join(m.content for m in compiled.messages)
print("persona_revision:", compiled.persona_revision)
print("prompt has haewon voice section:", "낙서" in text)
print("prompt frame:", compiled.prompt_frame_revision, "| schema:", compiled.response_schema_version)
print("total prompt chars:", len(text))
