"""Replay 25 original development cases plus 8 reclassified discovery cases."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import evaluate_natural_dialogue as ev

selection = json.loads((Path(__file__).parent / "hybrid_actor_discovery_case_ids.json").read_text())
assert selection["classification"] == "development-discovery-after-heldout-review"
ids = [c.case_id for c in ev.select_cases(ev.load_corpus(), split="development")]
ids.extend(selection["caseIds"])
assert len(ids) == len(set(ids)) == 33
arguments = ["--split", "all"]
for case_id in ids:
    arguments.extend(("--case-id", case_id))
raise SystemExit(ev.main([*arguments, *sys.argv[1:]]))
