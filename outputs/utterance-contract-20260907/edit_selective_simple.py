"""Selective editing with draft-led fidelity and no relationship-profile reinterpretation."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values
from edit_probe import INSTRUCTION, make_cases
from probe import HERE, ROOT, ProbeClient, metrics

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import TextAuthorRequest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    cases = []
    for row in make_cases(full=True):
        draft = row["draft"]
        current = json.loads(row["messages"][-1]["content"])["상대의 말"]
        required = metrics(draft)["sentences"] > 3 or len(draft) > 120
        messages = [
            {"role": "system", "content": INSTRUCTION},
            {
                "role": "user",
                "content": json.dumps({"상대의 말": current, "초안": draft}, ensure_ascii=False),
            },
        ]
        cases.append({**row, "messages": messages, "editRequired": required})
    raw = json.dumps(cases, ensure_ascii=False, indent=2) + "\n"
    plan = {
        "calls": sum(r["editRequired"] for r in cases),
        "cases": len(cases),
        "skippedShortDrafts": sum(not r["editRequired"] for r in cases),
        "requestSha256": hashlib.sha256(raw.encode()).hexdigest(),
        "model": "gemini-3.6-flash",
        "reasoningEffort": "minimal",
        "maxOutputTokens": 600,
        "policy": "Edit only >3 sentences or >120 chars; no scene/relationship reinterpretation",
    }
    if not args.execute:
        (HERE / "selective-simple-requests.json").write_text(raw)
        (HERE / "selective-simple-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(plan)
        return
    assert (HERE / "selective-simple-requests.json").read_text() == raw
    assert args.env_file
    config = LocalModelConfigRegistry(ROOT / "data/models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    key = dotenv_values(args.env_file)[config.api_key_env]

    def run(row):
        if row["editRequired"]:
            client = ProbeClient(config=config, api_key=key)
            result = client.complete_text_stream(
                TextAuthorRequest(
                    messages=tuple(
                        ChatMessage(ChatRole(m["role"]), m["content"]) for m in row["messages"]
                    ),
                    model_config_version=config.config_version,
                )
            )
            payload = json.loads(result.text)
            parts = payload["sentences"]
            assert 1 <= len(parts) <= 4
            after = " ".join(s.strip() for s in parts)
            completion = dataclasses.asdict(result)
        else:
            after = row["draft"]
            parts = None
            completion = None
        return {
            "id": row["id"],
            "cohort": row["cohort"],
            "before": row["draft"],
            "after": after,
            "beforeMetrics": metrics(row["draft"]),
            "afterMetrics": metrics(after),
            "items": parts,
            "edited": row["editRequired"],
            "completion": completion,
        }

    with (HERE / "selective-simple-results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for future in as_completed([pool.submit(run, r) for r in cases]):
            row = future.result()
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            print(row["id"], row["edited"], row["afterMetrics"], row["after"], flush=True)


if __name__ == "__main__":
    main()
