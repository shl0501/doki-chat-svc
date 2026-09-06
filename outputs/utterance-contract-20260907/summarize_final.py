"""Check final selection evidence without making provider calls or rewriting raw results."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from statistics import mean

from relationship_quest_chat.domain.prompting.spoken_dialogue import (
    count_spoken_sentences,
    parse_speech_edit_policy,
    required_speech_level_sentence_ids,
    split_spoken_sentences,
    validate_speech_selection_payload,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def distribution(texts):
    return {
        "count": len(texts),
        "sentenceDistribution": dict(Counter(map(count_spoken_sentences, texts))),
        "meanSentences": mean(map(count_spoken_sentences, texts)),
        "meanCharacters": mean(map(len, texts)),
        "maxCharacters": max(map(len, texts)),
    }


def main():
    frame = json.loads((ROOT / "data/prompt_frames/split-frame-r5-v25.json").read_text())
    policy = parse_speech_edit_policy(frame["writer"]["speechEdit"])
    rows = read_jsonl(HERE / "final65/results.jsonl")
    fixes = {row["id"]: row for row in read_jsonl(HERE / "final-helper-results.jsonl")}
    replacements = {
        "validation.park-sera-ch3.banter": "public-affection-boundary",
        "validation.park-sera-ch3.refusal": "refusal-boundary",
    }
    consolidated = []
    for row in rows:
        draft = row["speechEdit"]["draft"]
        raw_final = row["output"]["text"]
        text = raw_final
        completion = None
        if row["caseId"] in replacements:
            fix = fixes[replacements[row["caseId"]]]
            text = fix["text"]
            completion = fix["calls"][-1]["completion"]
        elif row["speechEdit"]["completions"]:
            completion = row["speechEdit"]["completions"][-1]
        if completion:
            source = split_spoken_sentences(draft)
            assert text == validate_speech_selection_payload(
                completion["payload"],
                policy=policy,
                source_sentences=source,
                required_sentence_ids=required_speech_level_sentence_ids(source),
            )
        else:
            assert draft == text
            assert not policy.should_edit(draft)
        consolidated.append(
            {
                "caseId": row["caseId"],
                "draft": draft,
                "rawLive65Text": raw_final,
                "finalText": text,
                "targetedRerun": replacements.get(row["caseId"]),
            }
        )
    summary = {
        "provenance": (
            "65 live actor/helper cases; two fixed-draft helper reruns after the final "
            "required-ID guard. Original results are preserved, not overwritten."
        ),
        "draft": distribution([row["draft"] for row in consolidated]),
        "originalLive65": distribution([row["rawLive65Text"] for row in consolidated]),
        "withTwoTargetedReruns": distribution([row["finalText"] for row in consolidated]),
        "validatedAgainstFinalGuard": len(consolidated),
        "rawLive65ProviderCalls": 90,
        "focusedHelperProviderCalls": sum(
            not call["seeded"] for row in fixes.values() for call in row["calls"]
        ),
    }
    (HERE / "consolidated65.json").write_text(
        json.dumps({"summary": summary, "cases": consolidated}, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
