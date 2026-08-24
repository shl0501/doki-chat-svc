import json
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
DATA = ROOT / "data"

# Clone the generic bundles as moon-dedicated revisions (wire-identical, own name),
# so the per-quest bump chain reissues moon independently of han.
BUNDLE_MAP = {
    "first-meeting-generic-r5-v7": "moon-first-meeting-cafe-r1",
    "first-date-musical-r5-v6": "moon-first-date-musical-r1",
    "some-date-yajang-r5-v6": "moon-some-date-yajang-r1",
}
for src, dst in BUNDLE_MAP.items():
    b = json.loads((DATA / "split_prompt_bundles" / f"{src}.json").read_text())
    b["splitPromptBundleRevision"] = dst
    (DATA / "split_prompt_bundles" / f"{dst}.json").write_text(
        json.dumps(b, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote bundle", dst)

# Repoint moon chapter definitions at the dedicated bundles.
DEF_BUNDLE = {
    "moon-first-meeting-cafe-v1": "moon-first-meeting-cafe-r1",
    "moon-first-date-musical-v1": "moon-first-date-musical-r1",
    "moon-some-date-yajang-v1": "moon-some-date-yajang-r1",
}
for rev, bundle in DEF_BUNDLE.items():
    p = DATA / "chapter_definitions" / f"{rev}.json"
    d = json.loads(p.read_text())
    d["splitPromptBundleRevision"] = bundle
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("repointed", rev, "->", bundle)
print("done")
