"""Small two-stage editing probe; fixed model, preserving draft stance and speech level."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import dotenv_values
from probe import HERE, ROOT, ProbeClient, metrics

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import TextAuthorRequest

INSTRUCTION = (
    "한국어 캐릭터 대사를 실제 입으로 말하는 짧은 대사로 다듬는다. 초안의 화자, 상대에게 "
    "하는 말, 사실, 감정, 호감·불쾌함의 강도와 존댓말·반말을 유지한다. 캐릭터가 "
    "날카롭게 받아친 말을 안내문이나 상담 말투로 순화하지 않는다. 잘못된 어휘 활용, "
    "조사, 어미와 어색한 어순은 자연스러운 한국어로 고친다. 같은 뜻의 반복과 "
    "자기 감정의 원리·의미를 설명하는 부분을 덜어 내고, 상대의 말에 답하는 데 필요한 "
    "내용을 남긴다. 새로운 경험·관찰·질문·약속·사과를 만들어 보태지 않는다. "
    "실제 발화에서 자연스러운 축약과 말끝은 그대로 살린다. 기본 2~3문장, 간단하면 "
    "1문장, 필수적인 내용이 남을 때만 4문장으로 끝낸다. 여러 문장을 한 항목에 "
    "몰아넣지 않는다. sentences 배열에 대사 한 문장씩만 담고, 편집 설명이나 지문은 쓰지 않는다."
)


def make_cases(full=False):
    requests = json.loads((HERE / "requests.json").read_text())["cases"]
    generated = {
        r["id"]: r for r in map(json.loads, (HERE / "results.jsonl").read_text().splitlines())
    }
    ids = {
        "validation.lee-haeun-ch3.banter.r01",
        "validation.lee-haeun-ch3.banter.r02",
        "validation.han-somin-ch3.banter.r01",
        "validation.han-somin-ch3.banter.r02",
        "validation.han-somin-ch3.banter.r03",
        "validation.park-sera-ch3.banter.r01",
        "validation.park-sera-ch3.banter.r02",
        "validation.park-sera-ch3.banter.r03",
        "journey.13",
        "journey.19",
        "journey.25",
        "journey.33",
        "journey.41",
        "journey.45",
    }
    output = []
    for r in requests:
        if not full and r["id"] not in ids:
            continue
        draft = r["before"] if full or r["cohort"] == "journey" else generated[r["id"]]["after"]
        system = r["messages"][0]["content"]
        voice = system[system.index("[CURRENT_CHARACTER_VOICE:") :]
        user = r["messages"][-1]["content"]
        output.append(
            {
                "id": r["id"],
                "cohort": r["cohort"],
                "draft": draft,
                "messages": [
                    {"role": "system", "content": INSTRUCTION + "\n\n" + voice},
                    {
                        "role": "user",
                        "content": json.dumps(
                            {"상대의 말": user, "초안": draft}, ensure_ascii=False
                        ),
                    },
                ],
            }
        )
    return output


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--execute", action="store_true")
    p.add_argument("--full", action="store_true")
    p.add_argument("--env-file", type=Path)
    args = p.parse_args()
    stem = "edit-full" if args.full else "edit-probe"
    cases = make_cases(args.full)
    raw = json.dumps(cases, ensure_ascii=False, indent=2) + "\n"
    plan = {
        "calls": len(cases),
        "requestSha256": hashlib.sha256(raw.encode()).hexdigest(),
        "model": "gemini-3.6-flash",
        "reasoningEffort": "minimal",
        "maxOutputTokens": 600,
        "source": "baseline drafts"
        if args.full
        else "8 malformed draft stress cases plus 6 baseline long-history drafts",
        "runtimeCallsPerTurnIfAdopted": 2,
        "productionChanges": False,
    }
    if not args.execute:
        (HERE / f"{stem}-requests.json").write_text(raw)
        (HERE / f"{stem}-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(plan)
        return
    assert (HERE / f"{stem}-requests.json").read_text() == raw
    config = LocalModelConfigRegistry(ROOT / "data/models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    assert args.env_file
    key = dotenv_values(args.env_file)[config.api_key_env]

    def run(r):
        client = ProbeClient(config=config, api_key=key)
        result = client.complete_text_stream(
            TextAuthorRequest(
                messages=tuple(
                    ChatMessage(ChatRole(m["role"]), m["content"]) for m in r["messages"]
                ),
                model_config_version=config.config_version,
            )
        )
        payload = json.loads(result.text)
        parts = payload["sentences"]
        assert 1 <= len(parts) <= 4
        text = " ".join(s.strip() for s in parts)
        return {
            "id": r["id"],
            "cohort": r["cohort"],
            "before": r["draft"],
            "after": text,
            "items": parts,
            "beforeMetrics": metrics(r["draft"]),
            "afterMetrics": metrics(text),
            "completion": dataclasses.asdict(result),
        }

    with (HERE / f"{stem}-results.jsonl").open("x") as out, ThreadPoolExecutor(3) as pool:
        for f in as_completed([pool.submit(run, r) for r in cases]):
            r = f.result()
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
            out.flush()
            print(r["id"], r["after"], flush=True)


if __name__ == "__main__":
    main()
