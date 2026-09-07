"""Select coherent utterances from a draft without regenerating its Korean."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values
from edit_probe import make_cases
from probe import HERE, ROOT, metrics

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import TextAuthorRequest

INSTRUCTION = (
    "캐릭터 대사 초안에서 이번에 실제로 말할 문장을 고른다. "
    "대사를 새로 쓰거나 단어를 바꾸지 않는다. "
    "상대가 방금 한 말에 대한 직접적인 답과 캐릭터의 감정·태도가 드러나는 문장을 우선한다. "
    "기본 2~3문장으로 끝내며, 필수적인 답이나 조건이 빠지는 경우에만 4문장을 고른다. "
    "같은 뜻의 반복, 감정의 의미를 거듭 해설하는 문장, 불필요한 감사·질문·인사는 덜어 낸다. "
    "문장 수가 같다면 실제로 말하는 듯한 짧고 직접적인 표현을 우선한다. 캐릭터의 취향과 "
    "태도, 호감이나 반박의 강도를 드러내는 핵심 문장을 남긴다. 모욕에 반박하는 대사를 "
    "사과나 안내만 남기는 식으로 바꾸지 않는다. 지시어와 접속어가 앞뒤 문장과 이어지도록 "
    "고르며, 부정·조건·시간·원인관계를 바꾸는 생략을 하지 않는다. 초안 순서대로 중복 없이 "
    "선택한 문장의 번호만 sentence_ids 배열에 넣는다."
)


def split_sentences(text):
    boundary = re.compile(r"(?<![.\d])[.!?](?![.\d])[\"\'”’]?(?:\s+|$)|\n+")
    start = 0
    parts = []
    for match in boundary.finditer(text):
        part = text[start : match.end()].strip()
        if part:
            parts.append(part)
        start = match.end()
    part = text[start:].strip()
    if part:
        parts.append(part)
    return parts


class SelectionClient(GeminiNativeTextAuthorClient):
    def __init__(self, *, schema, **kwargs):
        super().__init__(**kwargs)
        self.schema = schema

    def _native_config(self, system_instruction):
        config = super()._native_config(system_instruction)
        config.response_mime_type = "application/json"
        config.response_json_schema = self.schema
        return config


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--execute", action="store_true")
    p.add_argument("--env-file", type=Path)
    args = p.parse_args()
    cases = []
    for row in make_cases(full=True):
        draft = row["draft"]
        parts = split_sentences(draft)
        current = json.loads(row["messages"][-1]["content"])["상대의 말"]
        needed = len(parts) > 3 or len(draft) > 120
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
        messages = [
            {"role": "system", "content": INSTRUCTION},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "상대의 말": current,
                        "대사 후보": [{"id": i, "text": s} for i, s in enumerate(parts, 1)],
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        cases.append(
            {
                **row,
                "messages": messages,
                "parts": parts,
                "selectionRequired": needed,
                "schema": schema,
            }
        )
    raw = json.dumps(cases, ensure_ascii=False, indent=2) + "\n"
    plan = {
        "calls": sum(r["selectionRequired"] for r in cases),
        "cases": len(cases),
        "requestSha256": hashlib.sha256(raw.encode()).hexdigest(),
        "model": "gemini-3.6-flash",
        "reasoningEffort": "minimal",
        "maxOutputTokens": 600,
        "changesWords": False,
        "policy": "Select only when >3 sentences or >120 chars; original-order subset max4",
    }
    if not args.execute:
        (HERE / "selection-requests.json").write_text(raw)
        (HERE / "selection-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(plan)
        return
    assert (HERE / "selection-requests.json").read_text() == raw
    assert args.env_file
    config = LocalModelConfigRegistry(ROOT / "data/models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    key = dotenv_values(args.env_file)[config.api_key_env]

    def run(row):
        if row["selectionRequired"]:
            client = SelectionClient(schema=row["schema"], config=config, api_key=key)
            result = client.complete_text_stream(
                TextAuthorRequest(
                    messages=tuple(
                        ChatMessage(ChatRole(m["role"]), m["content"]) for m in row["messages"]
                    ),
                    model_config_version=config.config_version,
                )
            )
            ids = json.loads(result.text)["sentence_ids"]
            assert ids == sorted(set(ids)) and 1 <= len(ids) <= 4
            assert all(type(i) is int and 1 <= i <= len(row["parts"]) for i in ids)
            text = " ".join(row["parts"][i - 1] for i in ids)
            completion = dataclasses.asdict(result)
        else:
            text = row["draft"]
            ids = None
            completion = None
        return {
            "id": row["id"],
            "cohort": row["cohort"],
            "before": row["draft"],
            "after": text,
            "beforeMetrics": metrics(row["draft"]),
            "afterMetrics": metrics(text),
            "selected": ids,
            "completion": completion,
        }

    with (HERE / "selection-results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for f in as_completed([pool.submit(run, r) for r in cases]):
            r = f.result()
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
            out.flush()
            print(r["id"], r["selected"], r["after"], flush=True)


if __name__ == "__main__":
    main()
