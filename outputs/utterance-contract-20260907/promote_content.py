"""Create the reviewed frame and immutable dependent revisions; never publish a DB release."""

from __future__ import annotations

import argparse
import ast
import dataclasses
import json
from pathlib import Path

from relationship_quest_chat.content_cli.bump import apply_bump, plan_bump

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
REVISION = "split-frame-r5-v25"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    tree = ast.parse((HERE / "select_preserve.py").read_text())
    instruction = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "INSTRUCTION" for t in node.targets)
    )
    frame = json.loads((ROOT / "data/prompt_frames/split-frame-r5-v15.json").read_text())
    frame["promptFrameRevision"] = REVISION
    frame["writer"]["speechEdit"] = {
        "instruction": instruction,
        "targetSentenceCount": 3,
        "targetCharacters": 120,
        "maxSentenceCount": 4,
        "maxCharacters": 400,
    }
    target = ROOT / "data/prompt_frames" / f"{REVISION}.json"
    raw = json.dumps(frame, ensure_ascii=False, indent=2) + "\n"
    if target.exists():
        assert target.read_text() == raw, "immutable frame collision"
    else:
        target.write_text(raw)
    plan = plan_bump(ROOT / "data", frame=REVISION, keep_prompt_versions=True)
    recorded = json.loads(json.dumps(dataclasses.asdict(plan), default=str))
    path = HERE / "content-bump-plan.json"
    if args.apply:
        assert json.loads(path.read_text()) == recorded, "content plan changed"
        apply_bump(plan, ROOT / "data")
        print("Applied immutable local content bump")
    else:
        path.write_text(json.dumps(recorded, ensure_ascii=False, indent=2) + "\n")
        print(f"Planned {len(plan.writes)} dependent revisions")


if __name__ == "__main__":
    main()
