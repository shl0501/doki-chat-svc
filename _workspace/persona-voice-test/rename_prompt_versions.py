import json
from pathlib import Path

DATA = Path("/Users/johnhuh619/projects/relationship-quest-chat/data")
renames = {
    "split_prompt_bundles/moon-first-meeting-cafe-r1.json": ("dialogue", "moon-first-meeting-dialogue-writer-r1"),
    "split_prompt_bundles/moon-some-date-yajang-r1.json": ("dialogue", "moon-some-date-dialogue-writer-r1"),
}
for rel, (role, new_version) in renames.items():
    p = DATA / rel
    d = json.loads(p.read_text(encoding="utf-8"))
    old = d[role]["promptVersion"]
    d[role]["promptVersion"] = new_version
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{rel}: {role} {old} -> {new_version}")
