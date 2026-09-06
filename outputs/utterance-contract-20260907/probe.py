"""Probe bounded sentence-array generation on exact prior serving requests."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import lzma
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import TextAuthorRequest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sentences"],
    "properties": {
        "sentences": {
            "type": "array",
            "minItems": 1,
            "maxItems": 4,
            "description": "한 번에 말할 짧은 대사. 보통 2~3문장, 필요한 경우만 4문장.",
            "items": {
                "type": "string",
                "description": (
                    "캐릭터가 실제로 말하는 짧은 한국어 한 문장. 다른 문장을 함께 넣지 않는다."
                ),
            },
        }
    },
}
CONTRACT = (
    "[OUTPUT: character-dialogue-sentences-v1]\n"
    "sentences 배열에 지금 네가 할 대사를 문장별로 담는다. 각 항목은 짧은 구어 한 문장이다. "
    "기본 2~3문장으로 말하고, 한 문장으로 충분하면 거기서 끝낸다. 네 번째 문장은 "
    "빠뜨릴 수 없는 답이 남았을 때만 쓴다. 여러 문장을 한 항목에 넣거나 쉼표로 긴 "
    "설명을 이어 붙이지 않는다. 배열을 순서대로 이어 읽으면 한 번의 자연스러운 발화가 "
    "되어야 한다. 대사에 따옴표·화자 라벨·지문·감정 해설을 붙이지 않는다."
)


class ProbeClient(GeminiNativeTextAuthorClient):
    def _native_config(self, system_instruction):
        config = super()._native_config(system_instruction)
        config.response_mime_type = "application/json"
        config.response_json_schema = SCHEMA
        return config


def metrics(text):
    parts = re.split(r"(?<![.\d])[.!?](?![.\d])[\"'”’]?(?:\s+|$)|\n+", text)
    return {"sentences": sum(bool(p.strip()) for p in parts), "chars": len(text)}


def requests():
    prior = ROOT / "outputs/brief-spoken-20260906/repeat-baseline"
    stored = [
        json.loads(s) for s in lzma.open(prior / "requests.jsonl.xz", "rt").read().splitlines()
    ]
    results = {
        r["runId"]: r for r in map(json.loads, (prior / "results.jsonl").read_text().splitlines())
    }
    selected = [
        {
            "id": r["runId"],
            "cohort": "banter",
            "messages": r["messages"],
            "before": results[r["runId"]]["output"]["text"],
        }
        for r in stored
        if "banter" in r["caseId"]
    ]
    journey = json.loads((ROOT / "outputs/journey-live-20260906/provider-calls.json").read_text())
    selected.extend(
        {
            "id": f"journey.{r['call']}",
            "cohort": "journey",
            "messages": r["request"]["messages"],
            "before": r["completion"]["text"],
        }
        for r in journey
        if r["role"] == "dialogue"
    )
    frame = json.loads((ROOT / "data/prompt_frames/split-frame-r5-v15.json").read_text())
    old = frame["writer"]["dialogueOutputContract"].replace(
        "{schema_version}", "character-dialogue-text-v1"
    )
    output = []
    for item in selected:
        original = item["messages"]
        messages = json.loads(json.dumps(original))
        assert messages[0]["content"].count(old) == 1
        messages[0]["content"] = messages[0]["content"].replace(old, CONTRACT)
        assert messages[1:] == original[1:]
        output.append({**item, "messages": messages})
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    items = requests()
    wire = (
        json.dumps(
            {"schema": SCHEMA, "contract": CONTRACT, "cases": items}, ensure_ascii=False, indent=2
        )
        + "\n"
    )
    plan = {
        "purpose": "Bounded sentence-array feasibility, no production changes",
        "calls": len(items),
        "banter": 15,
        "journey": 28,
        "maxOutputTokens": 600,
        "model": "gemini-3.6-flash",
        "reasoningEffort": "minimal",
        "maxRetries": 0,
        "historyAndUserUnchanged": True,
        "requestSha256": hashlib.sha256(wire.encode()).hexdigest(),
    }
    if not args.execute:
        (HERE / "requests.json").write_text(wire)
        (HERE / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(json.dumps(plan))
        return
    assert (HERE / "requests.json").read_text() == wire
    assert json.loads((HERE / "plan.json").read_text()) == plan
    assert args.env_file
    credentials = dotenv_values(args.env_file)
    config = LocalModelConfigRegistry(ROOT / "data/models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    assert config.model == plan["model"] and config.reasoning_effort == plan["reasoningEffort"]
    assert config.max_output_tokens == 600 and config.max_retries == 0

    def run(item):
        client = ProbeClient(config=config, api_key=credentials[config.api_key_env])
        result = client.complete_text_stream(
            TextAuthorRequest(
                messages=tuple(
                    ChatMessage(ChatRole(m["role"]), m["content"]) for m in item["messages"]
                ),
                model_config_version=config.config_version,
            )
        )
        payload = json.loads(result.text)
        sentences = payload["sentences"]
        assert 1 <= len(sentences) <= 4 and all(isinstance(s, str) and s.strip() for s in sentences)
        text = " ".join(s.strip() for s in sentences)
        return {
            "id": item["id"],
            "cohort": item["cohort"],
            "before": item["before"],
            "after": text,
            "items": sentences,
            "beforeMetrics": metrics(item["before"]),
            "afterMetrics": metrics(text),
            "completion": dataclasses.asdict(result),
        }

    with (HERE / "results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for future in as_completed([pool.submit(run, item) for item in items]):
            row = future.result()
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            print(row["id"], row["afterMetrics"], row["after"], flush=True)


if __name__ == "__main__":
    main()
