"""Read-only schema, reference, preservation and prompt-section checks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import UUID

from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.prompting.frame import DEFAULT_CHARACTER_CONTEXT_FRAME
from relationship_quest_chat.domain.prompting.modular_frames import (
    render_current_relationship_context,
    render_fixed_persona_v5,
    resolve_character_context,
)
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import parse_quest

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]


def load(path):
    return json.loads(path.read_text())


def digest(body):
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def main():
    baseline = load(OUT / "baseline.json")
    manifest = load(OUT / "candidate-manifest.json")
    rows = []
    previews = []
    for item in manifest["items"]:
        slug = item["slug"]
        old = baseline[slug]
        persona = load(OUT / "personas" / (item["personaRevision"] + ".json"))
        parsed = parse_persona(persona["revision"], persona, digest(persona))
        assert set(persona) == set(old["persona"])
        for field in [
            "schemaVersion",
            "personaId",
            "displayName",
            "identity",
            "canon",
            "qualityScenarioIds",
        ]:
            assert persona[field] == old["persona"][field], (slug, field)
        for field in ["needs", "fears", "values", "nonNegotiables"]:
            assert persona["corePsyche"][field] == old["persona"]["corePsyche"][field], (
                slug,
                field,
            )
        assert [x["id"] for x in persona["expression"]["patterns"]] == [
            x["id"] for x in old["persona"]["expression"]["patterns"]
        ]
        for field in ["responsibilities", "socialTies", "interests"]:
            assert persona["lifeMaterial"][field] == old["persona"]["lifeMaterial"][field]
        for new_loop, old_loop in zip(
            persona["relationshipBehavior"]["loops"],
            old["persona"]["relationshipBehavior"]["loops"],
            strict=True,
        ):
            assert set(new_loop) == set(old_loop)
            for field in [
                "id",
                "activatedNeedRefs",
                "activatedFearRefs",
                "forbiddenShortcut",
                "expressionRefs",
            ]:
                assert new_loop[field] == old_loop[field], (slug, field)
        quest = load(OUT / "quests" / (item["questRevision"] + ".json"))
        parse_quest(quest["questRevision"], quest, digest(quest))
        assert quest["personaRevision"] == persona["revision"]
        fixed = render_fixed_persona_v5(parsed, templates=DEFAULT_CHARACTER_CONTEXT_FRAME)
        for text in persona["expression"]["voice"][-2:]:
            assert text in fixed
        for text in persona["lifeMaterial"]["conversationMaterial"]:
            assert text in fixed
        stages = []
        for index, rev in enumerate(item["profiles"]):
            profile = load(OUT / "relationship_profiles" / (rev + ".json"))
            previous = old["profiles"][index]
            assert set(profile) == set(previous)
            for field in previous:
                if field not in [
                    "revision",
                    "expressionDelta",
                    "initiativePolicy",
                    "entryPosture",
                    "loopModifiers",
                ]:
                    assert profile[field] == previous[field], (slug, field)
            assert len(profile["expressionDelta"]) == 1
            pp = parse_relationship_profile(rev, profile, digest(profile))
            definition = old["definitions"][index]
            assert quest["chapters"][index]["profileRevision"] == rev
            assert quest["chapters"][index]["chapterRevision"] == definition["chapterRevision"]
            definition_parsed = parse_chapter_definition(
                definition["chapterRevision"], definition, digest(definition)
            )
            asset_rev = definition["scene"]["chapterAssetRevision"]
            if "bundle" in old:
                asset_body = next(
                    x["body"]
                    for x in old["bundle"]["documents"]
                    if x["documentType"] == "CHAPTER_ASSET"
                    and x["body"]["chapterAssetId"] == asset_rev
                )
            else:
                asset_body = load(next((ROOT / "data").rglob(asset_rev + ".json")))
            assets = parse_chapter_assets(asset_rev, asset_body, digest(asset_body))
            contract = definition_parsed.to_contract(
                starting_relationship_canon=assets.relationship_canon
            )
            pp.validate_for(persona=parsed, contract=contract)
            context = resolve_character_context(
                persona=parsed,
                relationship_profile=pp,
                contract=contract,
                assets=assets,
                prior_chapter_transcripts=(),
                carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
                chapter_uid=UUID(quest["chapters"][index]["chapterUid"]),
            )
            rendered = (
                fixed
                + "\n\n"
                + render_current_relationship_context(
                    context,
                    past_to_current_rules="",
                    meeting_context=None,
                    templates=DEFAULT_CHARACTER_CONTEXT_FRAME,
                )
            )
            assert profile["expressionDelta"][-1] in rendered
            (OUT / "rendered").mkdir(exist_ok=True)
            (OUT / "rendered" / (slug + "-" + profile["appliesToStage"] + ".txt")).write_text(
                rendered
            )
            stages.append({"stage": profile["appliesToStage"], "revision": rev, "status": "PASS"})
        if "bundle" in old:
            bundle = load(OUT / "bundles" / (slug + "-candidate-bundle.json"))
            for bdoc, cdoc in zip(old["bundle"]["documents"], bundle["documents"], strict=True):
                if bdoc["documentType"] not in ["PERSONA", "RELATIONSHIP_PROFILE", "QUEST"]:
                    assert bdoc == cdoc
            assert (
                next(x["body"] for x in bundle["documents"] if x["documentType"] == "PERSONA")
                == persona
            )
            assert (
                next(x["body"] for x in bundle["documents"] if x["documentType"] == "QUEST")
                == quest
            )
            bundled_profiles = [
                doc["body"]
                for doc in bundle["documents"]
                if doc["documentType"] == "RELATIONSHIP_PROFILE"
            ]
            expected_profiles = [
                load(OUT / "relationship_profiles" / (rev + ".json")) for rev in item["profiles"]
            ]
            assert bundled_profiles == expected_profiles, (slug, "bundle profiles differ")
        rows.append(
            {
                "name": item["name"],
                "persona": "PASS",
                "profiles": stages,
                "preservation": "PASS",
                "renderedSections": "PASS",
            }
        )
        previews.append((item, persona, old))
    changed = [
        s["path"]
        for s in manifest["sources"]
        if hashlib.sha256((OUT / s["path"]).read_bytes()).hexdigest() != s["sha256"]
    ]
    assert not changed, changed
    result = {
        "status": "PASS",
        "personas": len(rows),
        "profiles": sum(len(x["profiles"]) for x in rows),
        "questReferences": len(rows),
        "frozenBaselineUnchanged": True,
        "scope": (
            "Schema and chapter contracts; default persona/relationship rendering only. "
            "No provider request, live dialogue, control-plane check or publication."
        ),
        "rows": rows,
    }
    (OUT / "validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
