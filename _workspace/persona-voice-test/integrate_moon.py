import json
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
DATA = ROOT / "data"
PORT = ROOT / "docs/character-authoring/modern-women-100-v1"

ID_MAP = {
    "FIRST_MEETING_CAFE": "MOON_FIRST_MEETING_CAFE",
    "FIRST_DATE_MUSICAL": "MOON_FIRST_DATE_MUSICAL",
    "SOME_DATE_YAJANG": "MOON_SOME_DATE_YAJANG",
}

def write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote", path.relative_to(ROOT))

# 1) persona (verbatim copy)
persona = json.loads((PORT / "personas/moon-haewon-r2.json").read_text())
write(DATA / "personas/moon-haewon-r2.json", persona)

# 2) relationship profiles: retarget chapterId to MOON_*
for slug in ("first-meeting-cafe", "first-date-musical", "some-date-yajang"):
    p = json.loads((PORT / f"relationship-profiles/moon-haewon-{slug}-r1.json").read_text())
    p["chapterId"] = ID_MAP[p["chapterId"]]
    write(DATA / f"relationship_profiles/moon-haewon-{slug}-r1.json", p)

# 3) chapter assets: clone han assets under MOON ids
ASSET_MAP = {
    "first-meeting-cafe-v2.json": ("moon-first-meeting-cafe-context-v1", "moon-first-meeting-cafe-context-v1.json"),
    "first-date-musical-v1.json": ("moon-first-date-musical-context-v1", "moon-first-date-musical-context-v1.json"),
    "some-date-yajang-v1.json": ("moon-some-date-yajang-context-v1", "moon-some-date-yajang-context-v1.json"),
}
for src, (asset_id, dst) in ASSET_MAP.items():
    a = json.loads((DATA / "chapters" / src).read_text())
    a["chapterAssetId"] = asset_id
    a["chapterId"] = ID_MAP[a["chapterId"]]
    write(DATA / "chapters" / dst, a)

# 4) chapter definitions: clone han v6 defs, retarget chapterId + asset revision
DEF_MAP = {
    "first-meeting-cafe-han-musical-v6.json": ("moon-first-meeting-cafe-v1", "moon-first-meeting-cafe-context-v1"),
    "first-date-musical-v6.json": ("moon-first-date-musical-v1", "moon-first-date-musical-context-v1"),
    "some-date-yajang-v6.json": ("moon-some-date-yajang-v1", "moon-some-date-yajang-context-v1"),
}
for src, (rev, asset_rev) in DEF_MAP.items():
    d = json.loads((DATA / "chapter_definitions" / src).read_text())
    d["chapterRevision"] = rev
    d["chapterId"] = ID_MAP[d["chapterId"]]
    d["scene"]["chapterAssetRevision"] = asset_rev
    write(DATA / "chapter_definitions" / f"{rev}.json", d)

# 5) quest
quest = {
    "schemaVersion": "character-quest-v2",
    "questRevision": "moon-haewon-quest-v1",
    "characterId": "moon-haewon",
    "display": {
        "name": "문해원",
        "tagline": "중고 만화책 낙서를 모으는 동물병원 야간 접수보조",
        "order": 3,
    },
    "personaRevision": "moon-haewon-r2",
    "chapters": [
        {"chapterId": "MOON_FIRST_MEETING_CAFE", "chapterRevision": "moon-first-meeting-cafe-v1", "profileRevision": "moon-haewon-first-meeting-cafe-r1"},
        {"chapterId": "MOON_FIRST_DATE_MUSICAL", "chapterRevision": "moon-first-date-musical-v1", "profileRevision": "moon-haewon-first-date-musical-r1"},
        {"chapterId": "MOON_SOME_DATE_YAJANG", "chapterRevision": "moon-some-date-yajang-v1", "profileRevision": "moon-haewon-some-date-yajang-r1"},
    ],
}
write(DATA / "quests/moon-haewon-quest-v1.json", quest)

# 6) pointer
manifest_path = DATA / "pointers/content-pointers-v1.json"
manifest = json.loads(manifest_path.read_text())
keys = {(p["kind"], p["key"]) for p in manifest["pointers"]}
if ("quest", "moon-haewon") not in keys:
    manifest["pointers"].append({"kind": "quest", "key": "moon-haewon", "state": "ACTIVE", "revision": "moon-haewon-quest-v1"})
write(manifest_path, manifest)
print("done")
