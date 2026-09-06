"""Verify the protected source-sentence field on the observed register-negotiation failure."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from pathlib import Path

from dotenv import dotenv_values
from select_preserve import HERE, ROOT, cases

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import StructuredAuthorRequest


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--execute", action="store_true")
    p.add_argument("--env-file", type=Path)
    args = p.parse_args()
    row = next(r for r in cases() if r["id"] == "journey.15")
    req = row["request"]
    user = json.loads(req["messages"][-1]["content"])
    user["required_sentence_ids"] = [5]
    req["messages"][-1]["content"] = json.dumps(user, ensure_ascii=False)
    raw = json.dumps(req, ensure_ascii=False, indent=2) + "\n"
    if not args.execute:
        (HERE / "select-required-request.json").write_text(raw)
        (HERE / "select-required-plan.json").write_text(
            json.dumps(
                {
                    "calls": 3,
                    "model": "gemini-3.6-flash",
                    "reasoningEffort": "minimal",
                    "maxOutputTokens": 600,
                    "requestSha256": hashlib.sha256(raw.encode()).hexdigest(),
                },
                indent=2,
            )
            + "\n"
        )
        return
    assert (HERE / "select-required-request.json").read_text() == raw
    cfg = LocalModelConfigRegistry(ROOT / "data/models").resolve(req["model_config_version"])
    key = dotenv_values(args.env_file)[cfg.api_key_env]
    request = StructuredAuthorRequest(
        **{
            **req,
            "messages": tuple(
                ChatMessage(ChatRole(m["role"]), m["content"]) for m in req["messages"]
            ),
        }
    )
    with (HERE / "select-required-results.jsonl").open("x") as out:
        for i in range(3):
            r = GeminiNativeTextAuthorClient(config=cfg, api_key=key).complete_structured(request)
            ids = r.payload["sentence_ids"]
            text = " ".join(row["parts"][j - 1] for j in ids)
            value = {
                "repeat": i + 1,
                "completion": dataclasses.asdict(r),
                "ids": ids,
                "text": text,
                "preserved": 5 in ids,
            }
            out.write(json.dumps(value, ensure_ascii=False) + "\n")
            out.flush()
            print(value, flush=True)


if __name__ == "__main__":
    main()
