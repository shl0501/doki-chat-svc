"""Live verification through the production selector, including a seeded repair failure."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from pathlib import Path

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.application.spoken_dialogue import apply_speech_edit
from relationship_quest_chat.domain.prompting.spoken_dialogue import parse_speech_edit_policy
from relationship_quest_chat.ports.author import StructuredAuthorCompletion

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CONFIG = "dialogue-gemini-3-6-flash-native-minimal-v1"


def digest(request):
    return hashlib.sha256(
        json.dumps(dataclasses.asdict(request), ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def cases():
    old = next(
        r
        for r in json.loads((HERE / "select-preserve-requests.json").read_text())
        if r["id"] == "journey.15"
    )
    result = next(
        r
        for r in map(json.loads, (HERE / "final65/results.jsonl").read_text().splitlines())
        if r["caseId"] == "validation.park-sera-ch3.banter"
    )
    request = next(
        r
        for r in map(json.loads, (HERE / "final65/requests.jsonl").read_text().splitlines())
        if r["caseId"] == result["caseId"]
    )
    rows = [
        {
            "id": "speech-negotiation",
            "draft": old["draft"],
            "user": old["user"],
            "seed": None,
            "mustContain": "말 놓을까요",
        },
        {
            "id": "speech-negotiation-repair",
            "draft": old["draft"],
            "user": old["user"],
            "seed": {"sentence_ids": [1, 3, 4]},
            "mustContain": "말 놓을까요",
        },
        {
            "id": "public-affection-boundary",
            "draft": result["speechEdit"]["draft"],
            "user": request["userMessage"],
            "seed": None,
            "mustContain": "너무 티 내지는 마",
        },
    ]
    refusal = next(
        r
        for r in map(json.loads, (HERE / "final65/results.jsonl").read_text().splitlines())
        if r["caseId"] == "validation.park-sera-ch3.refusal"
    )
    refusal_request = next(
        r
        for r in map(json.loads, (HERE / "final65/requests.jsonl").read_text().splitlines())
        if r["caseId"] == refusal["caseId"]
    )
    rows.append(
        {
            "id": "refusal-boundary",
            "draft": refusal["speechEdit"]["draft"],
            "user": refusal_request["userMessage"],
            "seed": None,
            "mustContain": "신경 쓰지 마",
        }
    )
    return rows


class Client:
    def __init__(self, row, inner=None, expected=None):
        self.row = row
        self.inner = inner
        self.expected = expected
        self.calls = []
        self.seeded = False

    def complete_structured(self, request):
        record = {
            "request": dataclasses.asdict(request),
            "sha256": digest(request),
            "seeded": False,
        }
        if self.row["seed"] is not None and not self.seeded:
            self.seeded = True
            record["seeded"] = True
            result = StructuredAuthorCompletion(
                payload=self.row["seed"], provider="recorded-invalid-fixture", model="fixture"
            )
        elif self.inner:
            if not any(not c["seeded"] for c in self.calls):
                assert record["sha256"] == self.expected
            result = self.inner.complete_structured(request)
        else:
            user = json.loads(request.messages[1].content)
            ids = set(user.get("required_sentence_ids", []))
            for candidate in user["대사 후보"]:
                if len(ids) >= 3:
                    break
                ids.add(candidate["id"])
            result = StructuredAuthorCompletion(
                payload={"sentence_ids": sorted(ids)}, provider="offline-preview", model="fixture"
            )
        record["completion"] = dataclasses.asdict(result)
        self.calls.append(record)
        return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--execute", action="store_true")
    p.add_argument("--env-file", type=Path)
    args = p.parse_args()
    frame = json.loads((ROOT / "data/prompt_frames/split-frame-r5-v25.json").read_text())
    policy = parse_speech_edit_policy(frame["writer"]["speechEdit"])
    rows = cases()
    previews = []
    for row in rows:
        client = Client(row)
        result = apply_speech_edit(
            policy=policy,
            client=client,
            current_user_message=row["user"],
            draft=row["draft"],
            model_config_version=CONFIG,
        )
        first = next(c for c in client.calls if not c["seeded"])
        previews.append(
            {
                "id": row["id"],
                "firstProviderRequestSha256": first["sha256"],
                "requests": client.calls,
            }
        )
    plan = {
        "model": CONFIG,
        "maxNewProviderCalls": 7,
        "cases": rows,
        "previews": previews,
        "note": (
            "Repair case supplies recorded invalid IDs; "
            "only subsequent repair uses a live provider."
        ),
    }
    raw = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    path = HERE / "final-helper-plan.json"
    if not args.execute:
        path.write_text(raw)
        print({"cases": len(rows), "maxNewProviderCalls": 7})
        return
    assert path.read_text() == raw
    cfg = LocalModelConfigRegistry(ROOT / "data/models").resolve(CONFIG)
    key = dotenv_values(args.env_file)[cfg.api_key_env]
    with (HERE / "final-helper-results.jsonl").open("x") as out:
        for row, preview in zip(rows, previews, strict=True):
            client = Client(
                row,
                GeminiNativeTextAuthorClient(config=cfg, api_key=key),
                preview["firstProviderRequestSha256"],
            )
            result = apply_speech_edit(
                policy=policy,
                client=client,
                current_user_message=row["user"],
                draft=row["draft"],
                model_config_version=CONFIG,
            )
            assert row["mustContain"] in result.text
            if row["seed"]:
                assert result.repaired
            evidence = {
                "id": row["id"],
                "text": result.text,
                "repaired": result.repaired,
                "calls": client.calls,
            }
            out.write(json.dumps(evidence, ensure_ascii=False) + "\n")
            out.flush()
            print(row["id"], result.text, flush=True)


if __name__ == "__main__":
    main()
