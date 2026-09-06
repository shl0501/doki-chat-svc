"""Selective editing with draft-led fidelity and no relationship-profile reinterpretation."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values
from edit_probe import make_cases
from probe import HERE, ROOT, ProbeClient, metrics

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import TextAuthorRequest

INSTRUCTION = (
    "주어진 한국어 대사를 짧고 자연스러운 구어로 윤문한다. 새 답변을 창작하는 작업이 아니다. "
    "초안에서 상대에게 전달하려는 말과 태도를 유지하면서 군더더기와 반복을 덜어 낸다. "
    "초안의 청자 대우법과 종결어미에 맞춰 존댓말·반말을 그대로 유지한다. "
    "화행(질문·요구·거절·사과), "
    "긍정·부정, 확신·추측, 행동의 주체, 시점, 장소, 인과관계를 바꾸지 않는다. "
    "호감·불쾌함과 맞받아치는 강도를 유지하며, 사과·감사·질문·약속·애정 표현을 새로 보태지 않는다. "
    "문법적으로 틀린 어휘 활용·조사·어미와 부자연스러운 어순은 고치되, 이미 자연스러운 표현은 "
    "그대로 살린다. 감정을 드러내는 말 뒤에 붙은 긴 의미 설명이나 같은 뜻의 말을 줄인다. "
    "상대가 묻는 데 대한 답과 조건·이유 중 꼭 필요한 것은 남긴다. 기본 2~3문장, 필수적인 답이 "
    "남을 때만 4문장으로 쓴다. 한 문장에 여러 설명을 몰아넣지 않는다. sentences 배열에 한 문장씩 "
    "담으며, 배열을 이어 읽으면 한 번의 자연스러운 발화가 되어야 한다. "
    "편집 설명이나 지문은 쓰지 않는다."
)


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
        (HERE / "selective-requests.json").write_text(raw)
        (HERE / "selective-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(plan)
        return
    assert (HERE / "selective-requests.json").read_text() == raw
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

    with (HERE / "selective-results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for future in as_completed([pool.submit(run, r) for r in cases]):
            row = future.result()
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            print(row["id"], row["edited"], row["afterMetrics"], row["after"], flush=True)


if __name__ == "__main__":
    main()
