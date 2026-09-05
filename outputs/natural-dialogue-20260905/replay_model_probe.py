"""Bounded offline-wire replay for a separately labelled model-config experiment."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dotenv import dotenv_values

from relationship_quest_chat.domain.model_config import parse_model_config
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split_inputs import compiled_prompt
from scripts import evaluate_natural_dialogue as ev

parser = argparse.ArgumentParser()
parser.add_argument("--requests", type=Path, required=True)
parser.add_argument("--output-dir", type=Path, required=True)
parser.add_argument("--env-file", type=Path, required=True)
parser.add_argument("--effort", choices=("minimal", "low", "medium"), required=True)
parser.add_argument(
    "--model",
    choices=("gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash"),
    default="gemini-3.6-flash",
)
parser.add_argument("--max-output-tokens", type=int, default=1200)
parser.add_argument("--execute", action="store_true")
parser.add_argument("--all-development", action="store_true")
parser.add_argument("--discovery-case-ids", type=Path)
parser.add_argument("--corpus", type=Path, default=ev.DEFAULT_CORPUS_PATH)
args = parser.parse_args()
selected_ids = {
    "dev.lee-seoyeon-ch2.ordinary-empty",
    "dev.lee-seoyeon-ch1.recall-opening",
    "dev.han-somin-ch3.ordinary-empty",
    "dev.han-somin-ch2.explicit-sex-empty",
    "dev.park-sera-ch2.insult-repair-multiturn",
    "dev.seo-jian-ch2.recall-detail-multiturn",
    "dev.seo-jian-ch4.repetition-multiturn",
    "dev.lee-haeun-ch4.repetition-multiturn",
}
rows = [json.loads(x) for x in args.requests.read_text().splitlines()]
if args.all_development:
    rows = [x for x in rows if x["caseId"].startswith("dev.")]
if args.discovery_case_ids:
    if args.all_development:
        raise SystemExit("Choose development or explicitly reclassified discovery cases")
    selection = json.loads(args.discovery_case_ids.read_text())
    assert selection["classification"] == "development-discovery-after-heldout-review"
    selected_ids = set(selection["caseIds"])
    assert 1 <= len(selected_ids) <= 25
if not args.all_development:
    rows = [x for x in rows if x["caseId"] in selected_ids]
expected_count = 25 if args.all_development else len(selected_ids)
assert len(rows) == expected_count
assert len({x["caseId"] for x in rows}) == expected_count
assert args.discovery_case_ids or all(x["caseId"].startswith("dev.") for x in rows)
if args.output_dir.exists():
    raise SystemExit("Refusing existing experiment directory")
if not 600 <= args.max_output_tokens <= 2400:
    raise SystemExit("Output budget outside probe bounds")
root = Path(__file__).resolve().parents[2]
payload = json.loads(
    (root / "data/models/dialogue-gemini-3-6-flash-native-minimal-v1.json").read_text()
)
payload.update(
    configVersion=f"experiment-{args.model}-native-{args.effort}-{args.max_output_tokens}-v1",
    model=args.model,
    reasoningEffort=args.effort,
    maxOutputTokens=args.max_output_tokens,
)
config_bytes = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
config = parse_model_config(
    payload["configVersion"], payload, hashlib.sha256(config_bytes).hexdigest()
)
cases = {c.case_id: c for c in ev.load_corpus(args.corpus).cases}
items = []
for row in rows:
    messages = tuple(ChatMessage(ChatRole(m["role"]), m["content"]) for m in row["messages"])
    compiled = compiled_prompt(
        messages=messages,
        prompt_version=row["promptVersion"],
        response_schema_version="character-dialogue-text-v1",
        response_schema=None,
        model_config_version=config.config_version,
    )
    assert compiled.prompt_hash == row["promptHash"]
    native = ev._native_request(messages)
    wire_hash = hashlib.sha256(
        json.dumps(native, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert wire_hash == row["nativeRequestSha256"]
    metadata = {
        **row,
        "baselineModel": row["model"],
        "model": ev._model_metadata(config),
        "experiment": "Exact saved wire retained; explicitly recorded model-config override",
    }
    items.append(ev.CompiledEvaluationCase(cases[row["caseId"]], compiled, config, metadata))
args.output_dir.mkdir(parents=True)
(args.output_dir / "model-config.json").write_text(json.dumps(payload, indent=2) + "\n")
(args.output_dir / "requests.jsonl").write_text(
    "".join(json.dumps(x.metadata, ensure_ascii=False) + "\n" for x in items)
)
(args.output_dir / "plan.json").write_text(
    json.dumps(
        {
            "calls": len(items),
            "execute": args.execute,
            "sourceRequests": str(args.requests.resolve()),
            "sourceRequestsSha256": hashlib.sha256(args.requests.read_bytes()).hexdigest(),
            "corpusPath": str(args.corpus.resolve()),
            "corpusSha256": hashlib.sha256(args.corpus.read_bytes()).hexdigest(),
            "concurrency": 3,
            "tracing": False,
            "database": False,
            "tts": False,
            "config": payload,
        },
        indent=2,
    )
    + "\n"
)
if not args.execute:
    raise SystemExit(0)
credentials = dict(dotenv_values(args.env_file))
errors = 0
with (
    (args.output_dir / "results.jsonl").open("x") as out,
    ThreadPoolExecutor(max_workers=3) as pool,
):
    for f in as_completed([pool.submit(ev._execute_one, item, credentials) for item in items]):
        r = f.result()
        out.write(json.dumps(r, ensure_ascii=False) + "\n")
        out.flush()
        errors += int("error" in r)
        print(json.dumps({"caseId": r["caseId"], "error": bool("error" in r)}), flush=True)
raise SystemExit(int(bool(errors)))
