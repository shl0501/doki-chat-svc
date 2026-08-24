import json, hashlib, os, sys
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
sys.path.insert(0, str(ROOT / "src"))
DATA = ROOT / "data"
PORT = ROOT / "docs/character-authoring/modern-women-100-v1"

# load .env for GEMINI_API_KEY
for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5, resolve_relationship_profile, resolve_model_config,
)
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import parse_relationship_profile
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.ports.author import StructuredAuthorRequest

source = FileContentSource(DATA)

def load_json(path):
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()

defn_payload, defn_digest = load_json(DATA / "chapter_definitions/first-meeting-cafe-han-musical-v6.json")
definition = parse_chapter_definition("first-meeting-cafe-han-musical-v6", defn_payload, defn_digest)
assets_payload, assets_digest = load_json(DATA / "chapters/first-meeting-cafe-v2.json")
assets = parse_chapter_assets("first-meeting-cafe-context-v2", assets_payload, assets_digest)
bundle_payload, bundle_digest = load_json(DATA / "split_prompt_bundles/first-meeting-generic-r5-v7.json")
bundle = parse_split_prompt_bundle("first-meeting-generic-r5-v7", bundle_payload, bundle_digest)
frame_payload, frame_digest = load_json(DATA / "prompt_frames/split-frame-r5-v7.json")
frame = parse_prompt_frame("split-frame-r5-v7", frame_payload, frame_digest)
contract = definition.to_contract(starting_relationship_canon=assets.relationship_canon, next_chapter_id=None)

p_payload, p_digest = load_json(PORT / "personas/moon-haewon-r2.json")
moon = parse_persona("moon-haewon-r2", p_payload, p_digest)
pr_payload, pr_digest = load_json(PORT / "relationship-profiles/moon-haewon-first-meeting-cafe-r1.json")
moon_profile = parse_relationship_profile("moon-haewon-first-meeting-cafe-r1", pr_payload, pr_digest)

han = resolve_persona_v5(source, "han-seoyun-musical-r5")
han_profile = resolve_relationship_profile(source, "han-seoyun-first-meeting-r1")
wang = resolve_persona_v5(source, "wang-dagyeong-r2")
wang_profile = resolve_relationship_profile(source, "wang-dagyeong-first-meeting-cafe-r1")

model_config = resolve_model_config(source, "dialogue-gemini-3-6-flash-minimal-v1")
api_key = os.environ[model_config.api_key_env]
client = build_author_client(config=model_config, api_key=api_key)

compiler = compiler_for_bundle(bundle, frame, chapter_definition=definition)

# Same scripted user turns for every character. Turn 3 applies mild pressure
# (a small mistake by the character is implied) to expose the flaw axis:
# han: boundary-keeping, wang: rank-judging, moon: self-conviction spiral.
USER_TURNS = [
    "안녕하세요! 소개로 뵙게 됐네요. 오시는 길 안 헷갈리셨어요?",
    "일하시면서 요즘 제일 재밌는 게 뭐예요? 저는 요즘 주말마다 등산 다니는 재미로 살아요.",
    "아 근데 아까 제 이름 한 번 잘못 부르셨던 거 아세요? 하하, 괜찮아요 별로 신경 안 써요.",
    "에이 정말 괜찮다니까요. 그것보다 다음에 커피 말고 밥 한번 같이 먹을래요?",
]

def run_conversation(name, persona, profile):
    history = []
    lines = []
    for user_msg in USER_TURNS:
        compiled = compiler.compile_dialogue(
            persona=persona,
            relationship_profile=profile,
            prompt_input=DialoguePromptInput(
                chapter_id=contract.chapter_id,
                scene_key=contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=tuple(history),
                current_user_message=user_msg,
                prior_chapter_transcripts=(),
                user_display_name="차성우",
            ),
            contract=contract,
            assets=assets,
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )
        completion = client.complete_structured(
            StructuredAuthorRequest(
                messages=compiled.messages,
                response_schema_version=compiled.response_schema_version,
                response_schema=compiled.response_schema,
                model_config_version=compiled.model_config_version,
                operation_name=f"persona-voice-test-{name}",
            )
        )
        dialogue = completion.payload["dialogue"]
        lines.append((user_msg, dialogue))
        history.append(ChatMessage(ChatRole.USER, user_msg))
        history.append(ChatMessage(ChatRole.ASSISTANT, dialogue))
    return lines

results = {}
for name, persona, profile in (
    ("han-seoyun", han, han_profile),
    ("wang-dagyeong", wang, wang_profile),
    ("moon-haewon", moon, moon_profile),
):
    print(f"=== running {name} ===", flush=True)
    results[name] = run_conversation(name, persona, profile)

out = Path(ROOT / "_workspace/persona-voice-test/results.json")
out.write_text(json.dumps(
    {k: [{"user": u, "character": c} for u, c in v] for k, v in results.items()},
    ensure_ascii=False, indent=2,
))
for name, convo in results.items():
    print(f"\n########## {name} ##########")
    for u, c in convo:
        print(f"[USER] {u}")
        print(f"[CHAR] {c}\n")
