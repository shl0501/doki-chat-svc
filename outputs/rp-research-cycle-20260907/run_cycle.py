"""Reproducible research pilot, not a serving path or automatic promotion tool.

prepare freezes 20 balanced existing DEV cases, three arms and two repetitions.
sync uploads only the frozen research dataset through langfuse-cli.
run executes a named arm on the hosted dataset, once per item, with live deltas.
All operations require explicit commands; prepare has no network side effects.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import evaluate_natural_dialogue as natural  # noqa: E402
from dotenv import dotenv_values  # noqa: E402

from relationship_quest_chat.adapters.content.local_registries import (  # noqa: E402
    LocalModelConfigRegistry,
)
from relationship_quest_chat.adapters.llm.factory import build_author_client  # noqa: E402
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole  # noqa: E402
from relationship_quest_chat.domain.prompting.spoken_dialogue import (  # noqa: E402
    count_spoken_sentences,
)
from relationship_quest_chat.ports.author import TextAuthorRequest  # noqa: E402

MODEL = "dialogue-gemini-3-6-flash-native-minimal-v1"
REPEAT = 2
MAX_CALLS = 120


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_json(path):
    return json.loads(path.read_text())


def prepare():
    if (HERE / "plan.json").exists():
        raise ValueError("frozen plan exists; use a new experiment directory")
    arms = read_json(ROOT / "data/evaluation/spoken-rp-cycle-v1/arms.json")
    frame = read_json(ROOT / "data/prompt_frames/split-frame-r5-v26.json")
    original = frame["writer"]["spokenRegisterNorm"]
    corpus = natural.load_corpus()
    # The first eligible DEV case for every character/chapter cell is selected
    # before any candidate completion is observed. No validation items are used.
    cells = {}
    for case in corpus.cases:
        if case.split == "development" and case.depends_on_case_id is None:
            cells.setdefault((case.character_slug, case.chapter_index), case)
    assert len(cells) == 20
    cases = tuple(cells[key] for key in sorted(cells))
    compiled = natural.compile_cases(ROOT / "data", cases)
    rows = []
    for item in compiled:
        assert item.compiled.prompt_frame_revision == arms["baselineFrame"]
        assert item.compiled.speech_edit_policy is None
        assert item.model_config.config_version == MODEL
        assert item.model_config.max_retries == 0
        messages = [m.as_dict() for m in item.compiled.messages]
        non_system = [m for m in messages if m["role"] != "system"]
        variants = {}
        for arm, replacement in arms["arms"].items():
            copied = json.loads(json.dumps(messages))
            hits = sum(m["content"].count(original) for m in copied if m["role"] == "system")
            assert hits == 1
            for message in copied:
                if message["role"] == "system" and replacement is not None:
                    message["content"] = message["content"].replace(original, replacement)
            assert [m for m in copied if m["role"] != "system"] == non_system
            variants[arm] = copied
        for repetition in range(1, REPEAT + 1):
            rows.append(
                {
                    "caseId": item.case.case_id,
                    "repetition": repetition,
                    "input": {"messagesByArm": variants, "modelConfigVersion": MODEL},
                    "expectedOutput": {"behaviorContract": item.case.expected_behavior},
                    "metadata": {
                        "character": item.case.character_slug,
                        "chapter": item.case.chapter_index,
                        "category": item.case.category,
                        "split": "development",
                        "goldStatus": "DRAFT_NOT_HUMAN_VALIDATED",
                        "historyKind": item.case.history.kind,
                        "sourcePromptHash": item.compiled.prompt_hash,
                        "modelConfigDigest": item.model_config.source_digest,
                        "personaDigest": item.compiled.persona_digest,
                        "profileDigest": item.compiled.relationship_profile_digest,
                    },
                }
            )
    manifest_hash = digest(rows)
    dataset_name = f"spoken-rp-cycle-v1-dev-{manifest_hash[:12]}"
    items = [
        {
            "id": str(uuid5(NAMESPACE_URL, f"{dataset_name}:{r['caseId']}:{r['repetition']}")),
            "datasetName": dataset_name,
            "input": r["input"],
            "expectedOutput": r["expectedOutput"],
            "metadata": dict(
                r["metadata"],
                caseId=r["caseId"],
                repetition=r["repetition"],
                manifestHash=manifest_hash,
            ),
        }
        for r in rows
    ]
    plan = {
        "schemaVersion": "spoken-rp-cycle-plan-v1",
        "datasetName": dataset_name,
        "manifestHash": manifest_hash,
        "datasetItemsHash": digest(items),
        "armsHash": digest(arms),
        "runnerSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "sourceCorpusHash": corpus.source_sha256,
        "gitHead": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "cases": len(cases),
        "repetitions": REPEAT,
        "itemsPerArm": len(items),
        "arms": list(arms["arms"]),
        "maximumActorCalls": len(items) * len(arms["arms"]),
        "maximumActorOutputTokens": len(items) * len(arms["arms"]) * 600,
        "judgeCalls": 0,
        "humanLabels": 0,
        "runtimeDatabase": False,
        "outputPostprocessing": False,
        "promotion": "HOLD_RESEARCH_ONLY",
        "caseCells": [list(cell) for cell in sorted(cells)],
        "categories": dict(Counter(c.category for c in cases)),
        "model": MODEL,
    }
    assert plan["maximumActorCalls"] <= MAX_CALLS
    write_json(HERE / "dataset-items.json", items)
    write_json(HERE / "plan.json", plan)
    print(json.dumps(plan, ensure_ascii=False))


def environment(path):
    values = dotenv_values(path)
    required = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL", "GEMINI_API_KEY")
    if not all(values.get(key) for key in required):
        raise ValueError("selected evaluation environment is incomplete")
    # Only the four needed secrets/settings cross into the research process.
    for key in required:
        os.environ[key] = values[key]
    os.environ["LANGFUSE_HOST"] = values["LANGFUSE_BASE_URL"]
    os.environ["LANGFUSE_TRACING_ENVIRONMENT"] = "evaluation"
    return values


def frozen():
    plan = read_json(HERE / "plan.json")
    items = read_json(HERE / "dataset-items.json")
    assert digest(items) == plan["datasetItemsHash"]
    assert hashlib.sha256(Path(__file__).read_bytes()).hexdigest() == plan["runnerSha256"]
    assert plan["maximumActorCalls"] <= MAX_CALLS
    return plan, items


def cli(resource, action, body):
    path = HERE / "cli-body.json"
    write_json(path, body)
    process = subprocess.run(
        [
            "npx",
            "--yes",
            "langfuse-cli",
            "api",
            resource,
            action,
            "--body-file",
            str(path),
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if process.returncode:
        raise RuntimeError(f"Langfuse {resource}/{action} failed: exit {process.returncode}")
    payload = json.loads(process.stdout)
    if not 200 <= payload["status"] < 300:
        raise RuntimeError(f"Langfuse {resource}/{action} status {payload['status']}")
    return payload["body"]


def sync():
    plan, items = frozen()
    dataset = cli(
        "datasets",
        "create",
        {
            "name": plan["datasetName"],
            "description": (
                "Research DEV only: 20 existing scenarios x 2 repetitions; human labels pending. "
                "Same input across three one-call prompt arms."
            ),
            "metadata": {
                "manifestHash": plan["manifestHash"],
                "sourceOfTruth": "repository",
                "goldStatus": "DRAFT_NOT_HUMAN_VALIDATED",
            },
        },
    )
    for item in items:
        cli("dataset-items", "create", item)
    write_json(
        HERE / "langfuse-dataset.json",
        {"id": dataset["id"], "name": dataset["name"], "items": len(items)},
    )
    print(f"Synced {len(items)} research items to {dataset['name']}")


def run(arm, values):
    from langfuse import Evaluation, Langfuse, propagate_attributes

    plan, items = frozen()
    assert arm in plan["arms"]
    cfg = LocalModelConfigRegistry(ROOT / "data/models").resolve(MODEL)
    assert cfg.model == "gemini-3.6-flash" and cfg.reasoning_effort == "minimal"
    assert cfg.max_retries == 0 and cfg.max_output_tokens == 600
    assert all(r["metadata"]["modelConfigDigest"] == cfg.source_digest for r in items)
    client = Langfuse(environment="evaluation")
    dataset = client.get_dataset(plan["datasetName"])
    expected = {i["id"]: i for i in items}
    assert {i.id for i in dataset.items} == set(expected)
    for item in dataset.items:
        assert digest(item.input) == digest(expected[item.id]["input"])
        assert item.metadata == expected[item.id]["metadata"]
        assert item.expected_output == expected[item.id]["expectedOutput"]
    lock = threading.Lock()
    calls = 0
    written = set()
    output_path = HERE / f"{arm}-results.jsonl"
    with output_path.open("x") as out:

        def task(*, item, **kwargs):
            nonlocal calls
            source = expected[item.id]
            with lock:
                if calls >= plan["itemsPerArm"] or item.id in written:
                    raise RuntimeError("actor call budget or duplicate item")
                calls += 1
                written.add(item.id)
            messages = source["input"]["messagesByArm"][arm]
            started = time.monotonic()
            deltas = []
            first_ms = None

            def delta(text):
                nonlocal first_ms
                if first_ms is None:
                    first_ms = round((time.monotonic() - started) * 1000)
                deltas.append(text)

            actor = build_author_client(
                config=cfg, api_key=values[cfg.api_key_env], langfuse_tracing=False
            )
            try:
                completion = actor.complete_text_stream(
                    TextAuthorRequest(
                        messages=tuple(
                            ChatMessage(ChatRole(m["role"]), m["content"]) for m in messages
                        ),
                        model_config_version=MODEL,
                        operation_name="spoken-rp-cycle-actor",
                    ),
                    on_text_delta=delta,
                )
                record = {
                    "itemId": item.id,
                    "arm": arm,
                    "metadata": source["metadata"],
                    "requestHash": digest(messages),
                    "text": completion.text,
                    "completion": dataclasses.asdict(completion),
                    "sentences": count_spoken_sentences(completion.text),
                    "characters": len(completion.text),
                    "firstDeltaMs": first_ms,
                    "latencyMs": round((time.monotonic() - started) * 1000),
                    "deltaCount": len(deltas),
                    "deltaTextEqualsCompletion": "".join(deltas) == completion.text,
                    "actorCalls": 1,
                    "humanJudgment": None,
                }
            except Exception as exc:
                record = {
                    "itemId": item.id,
                    "arm": arm,
                    "metadata": source["metadata"],
                    "errorType": type(exc).__name__,
                    "actorCalls": 1,
                }
            with lock:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                out.flush()
            # The experiment trace shows only the chosen arm's input, not expected
            # labels. A separately blinded review view is prepared afterwards.
            client.update_current_span(input={"messages": messages}, output=record)
            return record

        def measurements(*, output, **kwargs):
            if "errorType" in output:
                return [Evaluation(name="rp_actor_error_v1", value=1.0)]
            return [
                Evaluation(name="rp_actor_error_v1", value=0.0),
                Evaluation(name="rp_sentence_count_v1", value=output["sentences"]),
                Evaluation(name="rp_over_four_v1", value=float(output["sentences"] > 4)),
                Evaluation(name="rp_character_count_v1", value=output["characters"]),
                Evaluation(
                    name="rp_delta_identity_v1", value=float(output["deltaTextEqualsCompletion"])
                ),
            ]

        with propagate_attributes(
            environment="evaluation", tags=["spoken-rp-cycle-v1", "research", arm]
        ):
            result = dataset.run_experiment(
                name=f"spoken-rp-cycle-v1-{arm}",
                run_name=f"20260907-{arm}-{plan['manifestHash'][:12]}",
                description=(
                    "One actor call per item. Raw output. "
                    "No human-calibrated quality judgment; no promotion."
                ),
                task=task,
                evaluators=[measurements],
                max_concurrency=3,
                metadata={
                    "arm": arm,
                    "manifestHash": plan["manifestHash"],
                    "model": MODEL,
                    "humanLabels": 0,
                    "runnerSha256": plan["runnerSha256"],
                },
            )
        client.flush()
        print(result.format())
    assert calls == len(items) == len(written)
    result_rows = [json.loads(line) for line in output_path.read_text().splitlines()]
    assert {r["itemId"] for r in result_rows} == set(expected)
    assert len(result.item_results) == len(items)
    print(f"Verified {arm}: {calls} actor calls, {len(result_rows)} recorded outcomes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "sync", "run"])
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--arm", choices=["baseline", "situated_plain", "situated_linguistic"])
    args = parser.parse_args()
    if args.command == "prepare":
        prepare()
    else:
        if args.env_file is None:
            parser.error("--env-file is required for external operations")
        settings = environment(args.env_file)
        if args.command == "sync":
            sync()
        else:
            if args.arm is None:
                parser.error("--arm is required")
            run(args.arm, settings)
