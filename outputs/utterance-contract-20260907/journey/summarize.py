"""Verify stored live journey evidence against the final selection validator."""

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
ROOT = HERE.parents[2]


def metrics(texts):
    return {
        "n": len(texts),
        "sentenceDistribution": dict(Counter(map(count_spoken_sentences, texts))),
        "meanSentences": mean(map(count_spoken_sentences, texts)),
        "meanCharacters": mean(map(len, texts)),
        "maxCharacters": max(map(len, texts)),
    }


def main():
    steps = json.loads((HERE / "steps.json").read_text())
    calls = json.loads((HERE / "provider-calls.json").read_text())
    frame = json.loads((ROOT / "data/prompt_frames/split-frame-r5-v25.json").read_text())
    policy = parse_speech_edit_policy(frame["writer"]["speechEdit"])
    rows = []
    changed_required_ids = []
    assessor_checks = 0
    for step in steps:
        assert "errorType" not in step, step
        if step["command"]["op"] != "send":
            continue
        span = calls[step["callsBefore"] : step["callsAfter"]]
        actor = next(
            call
            for call in span
            if call["role"] == "dialogue" and call["method"] == "complete_text_stream"
        )
        draft = actor["completion"]["text"]
        final = step["dto"]["messages"][-1]["text"]
        selectors = [
            call
            for call in span
            if call["request"].get("response_schema_version") == "character-dialogue-selection-v1"
        ]
        assert step["snapshot"]["dialogue_turns"][-1]["character_dialogue"] == final
        if selectors:
            source = split_spoken_sentences(draft)
            required = required_speech_level_sentence_ids(source)
            assert final == validate_speech_selection_payload(
                selectors[-1]["completion"]["payload"],
                policy=policy,
                source_sentences=source,
                required_sentence_ids=required,
            )
            recorded = json.loads(selectors[0]["request"]["messages"][1]["content"]).get(
                "required_sentence_ids", []
            )
            if list(required) != recorded:
                changed_required_ids.append(
                    {"step": step["step"], "recorded": recorded, "current": list(required)}
                )
        else:
            assert final == draft and not policy.should_edit(draft)
        for call in span:
            if call["role"] != "assessor":
                continue
            content = call["request"]["messages"][-1]["content"]
            committed = content.split("[CURRENT_COMMITTED_TURN]", 1)[1].lstrip()
            payload, _ = json.JSONDecoder().raw_decode(committed)
            assert payload["characterDialogue"] == final
            assessor_checks += 1
        rows.append(
            {
                "step": step["step"],
                "stage": step["dto"]["relationship"]["stage"],
                "user": step["command"]["message"],
                "draft": draft,
                "final": final,
                "selectorCalls": len(selectors),
                "selectorLatencyMs": sum(call["elapsedMs"] for call in selectors),
            }
        )
    finalizations = [
        step["dto"]["evaluation"] for step in steps if step["command"]["op"] == "finalize"
    ]
    summary = {
        "mode": "real application services/providers/assessor; in-memory store; no HTTP/TTS/DB",
        "progression": finalizations,
        "providerCalls": len(calls),
        "providerCallsByRole": dict(Counter(call["role"] for call in calls)),
        "draft": metrics([row["draft"] for row in rows]),
        "final": metrics([row["final"] for row in rows]),
        "turnsByStage": dict(Counter(row["stage"] for row in rows)),
        "selectionTurns": sum(bool(row["selectorCalls"]) for row in rows),
        "selectorCalls": sum(row["selectorCalls"] for row in rows),
        "meanSelectorLatencyMs": mean(
            row["selectorLatencyMs"] for row in rows if row["selectorCalls"]
        ),
        "assessorFinalTextChecks": assessor_checks,
        "finalGuardValidatedTurns": len(rows),
        "recordedVsFinalRequiredIdDifferences": changed_required_ids,
        "guardTimingNote": (
            "The live process began before the final negative-imperative guard addition. "
            "Every delivered reply is revalidated here using the final guard. "
            "Exact final-helper calls for affected frozen Sera cases are recorded separately."
        ),
    }
    (HERE / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    (HERE / "paired-dialogues.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    )
    transcript = ["# 실제 여정 발화 기록", ""]
    for row in rows:
        transcript += [
            f"## Step {row['step']} · {row['stage']}",
            "",
            f"사용자: {row['user']}",
            "",
            f"캐릭터: {row['final']}",
            "",
            f"원문 {count_spoken_sentences(row['draft'])}문장 → "
            f"전송 {count_spoken_sentences(row['final'])}문장. "
            f"문장 선택 호출은 {row['selectorCalls']}회입니다.",
            "",
        ]
    rendered = "\n".join(line.rstrip() for line in "\n".join(transcript).splitlines()) + "\n"
    (HERE / "transcript.md").write_text(rendered)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
