"""Constrained source-sentence selection: shorten without generating replacement words."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values
from select_probe import split_sentences

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import StructuredAuthorRequest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
INSTRUCTION = (
    "캐릭터 대사 초안에서 지금 상대에게 말할 문장을 고른다. 원문의 문장을 그대로 선택한다. "
    "보통 2~3문장, 짧게 답할 수 있으면 1문장으로 끝낸다. 꼭 필요한 말이 남을 때만 4문장을 쓴다. "
    "상대가 물은 것에 대한 답, 캐릭터의 감정과 태도, 대화의 다음 행동을 결정하는 말을 우선한다. "
    "잘못을 인정하는 말과 사과, 호감에 화답하는 말, 거절·보류·동의·약속·말 놓기 제안은 "
    "그 뜻과 조건이 온전히 남도록 고른다. 감정의 이유를 길게 풀이하거나 같은 뜻을 반복하는 "
    "문장, 새 화제를 덧붙이는 질문은 먼저 덜어 낸다. 반박을 사과만 남기는 식으로 줄이지 않는다. "
    "지시어·접속어·부정·조건 때문에 앞 문장이 필요한 경우에는 함께 남긴다. 선택한 문장만 "
    "이어 읽었을 때 실제로 말하는 짧은 대화가 되어야 한다. 원문 순서대로 중복 없이 고른 "
    "문장의 번호를 sentence_ids 배열에 넣는다."
)


def cases():
    qs = {
        r["runId"]: r
        for r in map(json.loads, (HERE / "live65/requests.jsonl").read_text().splitlines())
    }
    rows = [json.loads(s) for s in (HERE / "live65/results.jsonl").read_text().splitlines()]
    selected = [
        {"id": r["runId"], "draft": r["speechEdit"]["draft"], "user": qs[r["runId"]]["userMessage"]}
        for r in rows
        if "output" in r and r["speechEdit"]["completions"]
    ]
    old_qs = json.loads((HERE / "selective-simple-requests.json").read_text())
    ids = {
        "journey.9",
        "journey.13",
        "journey.15",
        "journey.27",
        "journey.33",
        "journey.41",
        "journey.45",
    }
    selected.extend(
        {
            "id": r["id"],
            "draft": r["draft"],
            "user": json.loads(r["messages"][-1]["content"])["상대의 말"],
        }
        for r in old_qs
        if r["id"] in ids
    )
    for row in selected:
        parts = split_sentences(row["draft"])
        row["parts"] = parts
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["sentence_ids"],
            "properties": {
                "sentence_ids": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 4,
                    "items": {"type": "integer", "enum": list(range(1, len(parts) + 1))},
                }
            },
        }
        messages = (
            ChatMessage(ChatRole.SYSTEM, INSTRUCTION),
            ChatMessage(
                ChatRole.USER,
                json.dumps(
                    {
                        "상대의 말": row["user"],
                        "대사 후보": [{"id": i, "text": s} for i, s in enumerate(parts, 1)],
                    },
                    ensure_ascii=False,
                ),
            ),
        )
        row["request"] = dataclasses.asdict(
            StructuredAuthorRequest(
                messages=messages,
                response_schema_version="character-dialogue-selection-v1",
                response_schema=schema,
                model_config_version="dialogue-gemini-3-6-flash-native-minimal-v1",
            )
        )
    return selected


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--execute", action="store_true")
    p.add_argument("--env-file", type=Path)
    args = p.parse_args()
    rows = cases()
    raw = json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    plan = {
        "calls": len(rows),
        "model": "gemini-3.6-flash",
        "reasoningEffort": "minimal",
        "maxOutputTokens": 600,
        "requestSha256": hashlib.sha256(raw.encode()).hexdigest(),
    }
    if not args.execute:
        (HERE / "select-preserve-requests.json").write_text(raw)
        (HERE / "select-preserve-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(plan)
        return
    assert (HERE / "select-preserve-requests.json").read_text() == raw
    config = LocalModelConfigRegistry(ROOT / "data/models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    key = dotenv_values(args.env_file)[config.api_key_env]

    def run(row):
        req = row["request"]
        req = {
            **req,
            "messages": tuple(
                ChatMessage(ChatRole(m["role"]), m["content"]) for m in req["messages"]
            ),
        }
        result = GeminiNativeTextAuthorClient(config=config, api_key=key).complete_structured(
            StructuredAuthorRequest(**req)
        )
        ids = result.payload["sentence_ids"]
        assert 1 <= len(ids) <= 4 and ids == sorted(set(ids))
        assert all(type(i) is int and 1 <= i <= len(row["parts"]) for i in ids)
        final = " ".join(row["parts"][i - 1] for i in ids)
        return {**row, "after": final, "ids": ids, "completion": dataclasses.asdict(result)}

    with (HERE / "select-preserve-results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for f in as_completed([pool.submit(run, row) for row in rows]):
            row = f.result()
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            print(row["id"], row["ids"], row["after"], flush=True)


if __name__ == "__main__":
    main()
