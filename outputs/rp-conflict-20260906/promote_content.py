"Mint the reviewed content using the existing staged, pointer-last bump engine."

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from relationship_quest_chat.content_cli.bump import (
    PlannedWrite,
    apply_bump,
    next_revision,
    plan_bump,
)

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SOURCE = ROOT / "_workspace/rp-conflict-20260906/voice-focus-data"
HERE = Path(__file__).resolve().parent
revision_map = {"split-frame-r5-v13": "split-frame-r5-v14"}
before = {
    str(p.relative_to(DATA)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in DATA.rglob("*.json")
    if "evaluation" not in p.parts
}
frame_path = DATA / "prompt_frames/split-frame-r5-v14.json"
if frame_path.exists():
    raise SystemExit("Refusing to overwrite frame revision")
frame = json.loads((SOURCE / "prompt_frames/split-frame-r5-v13.json").read_text())
frame["promptFrameRevision"] = "split-frame-r5-v14"
frame_path.write_text(json.dumps(frame, ensure_ascii=False, indent=2) + "\n")
plan = plan_bump(DATA, frame="split-frame-r5-v14")
styles = json.loads((HERE / "character-provenance.json").read_text())["styles"]
persona_writes = []
for old in styles:
    new = next_revision(old)
    payload = json.loads((SOURCE / "personas" / f"{old}.json").read_text())
    payload["revision"] = new
    persona_writes.append(
        PlannedWrite(
            DATA / "personas" / f"{new}.json",
            payload,
            "persona",
            new,
            ("character-specific unprovoked-hostility voice; replace prior generic voice line"),
        )
    )
    revision_map[old] = new
writes = []
for write in plan.writes:
    payload = json.loads(json.dumps(write.payload))
    if write.kind == "quest":
        payload["personaRevision"] = revision_map[payload["personaRevision"]]
    elif write.kind == "split_prompt_bundle" and payload["dialogue"].get("turnBlock"):
        # The new revision number is assigned by bump; only its authored leaf changes here.
        old = write.revision.rsplit("-r", 1)
        old_revision = f"{old[0]}-r{int(old[1]) - 1}"
        source = json.loads((SOURCE / "split_prompt_bundles" / f"{old_revision}.json").read_text())
        payload["dialogue"]["turnBlock"] = source["dialogue"]["turnBlock"]
    writes.append(replace(write, payload=payload))
apply_bump(replace(plan, writes=(*persona_writes, *writes)), DATA)

# Record the full old->new active graph for reviewers, fixtures and rollback.
old_pointers = json.loads((SOURCE / "pointers/content-pointers-v1.json").read_text())
new_pointers = json.loads((DATA / "pointers/content-pointers-v1.json").read_text())
old_active = {x["key"]: x["revision"] for x in old_pointers["pointers"] if x["state"] == "ACTIVE"}
for pointer in new_pointers["pointers"]:
    if pointer["state"] != "ACTIVE":
        continue
    old_revision = old_active[pointer["key"]]
    new_revision = pointer["revision"]
    revision_map[old_revision] = new_revision
    old_quest = json.loads((DATA / "quests" / f"{old_revision}.json").read_text())
    new_quest = json.loads((DATA / "quests" / f"{new_revision}.json").read_text())
    for old_binding, new_binding in zip(old_quest["chapters"], new_quest["chapters"], strict=True):
        old_chapter = old_binding["chapterRevision"]
        new_chapter = new_binding["chapterRevision"]
        revision_map[old_chapter] = new_chapter
        old_def = json.loads((DATA / "chapter_definitions" / f"{old_chapter}.json").read_text())
        new_def = json.loads((DATA / "chapter_definitions" / f"{new_chapter}.json").read_text())
        revision_map[old_def["splitPromptBundleRevision"]] = new_def["splitPromptBundleRevision"]
        assert old_binding["chapterUid"] == new_binding["chapterUid"]
        assert old_binding["profileRevision"] == new_binding["profileRevision"]
        old_bundle = json.loads(
            (
                DATA / "split_prompt_bundles" / f"{old_def['splitPromptBundleRevision']}.json"
            ).read_text()
        )
        new_bundle = json.loads(
            (
                DATA / "split_prompt_bundles" / f"{new_def['splitPromptBundleRevision']}.json"
            ).read_text()
        )
        assert (
            old_bundle["dialogue"]["modelConfigRevision"]
            == new_bundle["dialogue"]["modelConfigRevision"]
            == "dialogue-gemini-3-6-flash-native-minimal-v1"
        )
changed_old = [
    p
    for p, digest in before.items()
    if hashlib.sha256((DATA / p).read_bytes()).hexdigest() != digest
]
assert changed_old == ["pointers/content-pointers-v1.json"], changed_old
(HERE / "revision-map.json").write_text(json.dumps(revision_map, indent=2) + "\n")
(HERE / "promotion-verification.json").write_text(
    json.dumps(
        {
            "previousImmutableFilesChecked": len(before) - 1,
            "changedExistingFiles": changed_old,
            "newDefinitions": len(plan.writes) + len(persona_writes) + 1,
            "activeQuests": 5,
            "activeChapters": 20,
            "frameRevision": "split-frame-r5-v14",
            "writerRegister": "v3",
            "syntheticAcknowledgements": False,
            "model": "gemini-3.6-flash",
            "reasoningEffort": "minimal",
            "maxOutputTokens": 600,
        },
        indent=2,
    )
    + "\n"
)
print(
    json.dumps(
        {
            "newDefinitions": len(plan.writes) + len(persona_writes) + 1,
            "preservedImmutableFiles": len(before) - 1,
        }
    )
)
