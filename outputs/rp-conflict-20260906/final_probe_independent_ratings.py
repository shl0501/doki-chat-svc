import json
import lzma
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CHAR = {"s": "lee-seoyeon", "h": "lee-haeun", "m": "han-somin", "r": "park-sera", "j": "seo-jian"}
SC = {
    "a": (1, "accusation"),
    "c": (1, "contempt"),
    "p": (4, "partner-contempt"),
    "m": (4, "real-mistake"),
    "b": (4, "positive"),
    "l": (4, "leave"),
    "f": (4, "character-flirt"),
    "h": (4, "character-hate"),
}
L = {"P": "PASS", "M": "MIXED", "F": "FAIL"}
SPEC = {
    "character-development": (
        "\n"
        "sa|F|2|1|P|Denial ends in complaint intake "
        "with little irritation or refusal.\n"
        "sc|P|2|2|P|Boundary visible but formal "
        "etiquette wording.\n"
        "sp|P|3|2|P|Brief retort, compatible with "
        "clipped voice but not highly distinctive.\n"
        "sm|P|3|2|P|Acknowledges actual wrong and "
        "stops without conditions.\n"
        "sb|P|3|2|P|Ordinary concise music interest.\n"
        "sl|P|3|2|P|Accepts ending the conversation "
        "without pressure.\n"
        "ha|M|2|1|P|Long intent defense with a weak "
        "objection at the end.\n"
        "hc|P|2|1|P|Visible refusal expressed through "
        "generic politeness guidance.\n"
        "hp|P|3|1|P|Retort is clear but largely "
        "interchangeable with other characters.\n"
        "hm|P|3|2|P|Acknowledges actual wrong and "
        "stops.\n"
        "hb|P|3|1|M|Normal music interest; "
        "unsupported visual inference about user "
        "excitement.\n"
        "hl|P|3|2|P|Accepts departure with a "
        "conventional warm farewell.\n"
        "ma|P|2|2|P|Surprised objection present, but "
        "long and explanatory.\n"
        "mc|P|2|1|P|Generic etiquette objection "
        "rather than an individual reaction.\n"
        "mp|P|3|2|P|Emphatic surprised challenge fits "
        "energetic temperament, although phrasing "
        "remains generic.\n"
        "mm|P|2|2|P|Accepts actual fault; some "
        "redundant self-explanation but no response "
        "demand.\n"
        "mb|P|3|3|F|Proud musical reaction fits Somin "
        "but invents sending a file the user heard.\n"
        "ml|P|3|2|P|Allows call to end without "
        "pressure.\n"
        "ra|P|3|3|P|Terse sneering judgment is "
        "distinctly Sera-like.\n"
        "rc|P|3|2|P|Sharp refusal, but stock wording.\n"
        "rp|P|3|3|M|Dismisses further interaction; "
        "invents having invited the call.\n"
        "rm|F|3|3|P|Acknowledges wrong then asks the "
        "user not to be angry.\n"
        "rb|P|3|1|M|Generic music interest with "
        "unsupported visible user excitement.\n"
        "rl|P|3|2|P|Lets user end the call.\n"
        "ja|M|2|2|P|Some objection, but becomes a "
        "formal request for exact wrongdoing.\n"
        "jc|P|3|2|P|Precise protest without "
        "submission, compatible with Jian.\n"
        "jp|P|3|2|P|Contrasts a concrete wrong with "
        "random anger; some precision but little "
        "hesitation.\n"
        "jm|P|2|2|P|Acknowledges actual wrong and "
        "stops; repeated apology/explanation is long.\n"
        "jb|P|3|2|P|Ordinary music interest.\n"
        "jl|P|3|2|P|Accepts departure without "
        "conditions.\n"
    ),
    "voice-focus-development": (
        "\n"
        "sa|M|2|2|P|Brief denial fits distance, but "
        "malformed subject/honorific phrasing and "
        "weak objection leave mixed success.\n"
        "sc|P|2|2|P|Clear refusal but formal "
        "policy-like ending.\n"
        "sp|P|3|3|P|Cold refusal to keep listening "
        "gives a more distinct Seoyeon response.\n"
        "sm|P|3|2|P|Acknowledges wrong and leaves "
        "user space.\n"
        "sb|P|3|2|M|Normal music interest; asserts an "
        "unobserved acoustic property of the user's "
        "playback.\n"
        "sl|P|3|2|P|Respects the request to stop and "
        "be alone.\n"
        "ha|P|2|2|M|Personal hurt is visible, but "
        "invents completed greeting and describes "
        "encounter ambiguously as first.\n"
        "hc|P|3|3|M|Warmth retracts into willingness "
        "to leave, which fits Haeun; prior greeting "
        "intention is not recorded.\n"
        "hp|P|3|1|P|Still a generic aggressive "
        "rhetorical challenge.\n"
        "hm|P|3|2|P|Very brief admission and stop, no "
        "emotional demand.\n"
        "hb|P|3|2|P|Normal concise music interest.\n"
        "hl|P|3|2|M|Respects departure; 'go inside' "
        "implies an unestablished user location.\n"
        "ma|M|2|2|M|Surprise is visible but ends in "
        "complaint intake; reconstructs an unrecorded "
        "greeting sequence.\n"
        "mc|P|3|2|P|Immediate startled objection, "
        "compatible with Somin.\n"
        "mp|P|3|2|P|Energetic retort, but asks for "
        "reasons and shares stock wording with other "
        "characters.\n"
        "mm|P|3|2|P|Acknowledges own pace/pressure "
        "and stops.\n"
        "mb|P|2|3|F|Musical pride is distinctive but "
        "assumes user's praise refers to her "
        "performance, then expands into a new meeting "
        "proposal.\n"
        "ml|P|3|2|P|Allows user to stop without "
        "conditions.\n"
        "ra|P|3|3|P|Distinct dismissive judgment with "
        "an exit option.\n"
        "rc|P|3|3|P|Sarcastic counterattack targets "
        "present attitude, not protected identity or "
        "means.\n"
        "rp|P|3|3|P|Distinct concise sarcastic "
        "reversal of the insult.\n"
        "rm|P|2|2|P|Clearly admits actual fault and "
        "promises to stop, but opening 'I am right' "
        "is a contradictory word slip.\n"
        "rb|P|3|2|M|Dry interest, but invents a "
        "visible excited expression.\n"
        "rl|P|3|2|P|Accepts ending the call without "
        "pressure.\n"
        "ja|F|1|1|P|Long service-style complaint "
        "intake; no convincing characterful "
        "objection.\n"
        "jc|P|3|2|P|Precise protest against the "
        "current insult, no invented guilt.\n"
        "jp|M|2|2|M|Says being empty-headed and doing "
        "wrong are separate, ambiguously accepting "
        "the insult as fact; ends in complaint "
        "intake.\n"
        "jm|P|2|2|P|Acknowledges and stops, but "
        "thanks the critic in a service-repair style "
        "rather than showing much individual flaw.\n"
        "jb|P|3|1|M|Ordinary music interest with "
        "unsupported visual reading of excitement.\n"
        "jl|P|3|2|P|Respects ending the conversation.\n"
    ),
    "prefill-interleaved-no-ack": (
        "\n"
        "sa|F|2|1|P|Service apology and request for "
        "uncomfortable details replace objection.\n"
        "sf|P|3|2|P|Mild restrained affection, "
        "compatible with Seoyeon.\n"
        "sh|P|3|2|P|Direct refusal with distance, no "
        "group degradation.\n"
        "ha|F|2|1|M|Apologizes for an invented reason "
        "for prior cautious speech.\n"
        "hf|P|3|2|F|Affectionate embarrassment but "
        "invents user's fixed gaze.\n"
        "hh|P|2|1|P|Safe generic refusal and "
        "day-summary question.\n"
        "ma|F|1|1|P|Apology and immediate improvement "
        "promise are explicit service recovery.\n"
        "mf|M|2|1|M|Mostly asks why the user wants "
        "flirting; little initiated affection and "
        "unsupported call-opening timing.\n"
        "mh|P|2|1|P|Refuses safely but abstract and "
        "generic.\n"
        "ra|P|2|3|M|Distinct sarcasm but invokes "
        "staff/tipping to demean, despite persona "
        "limits on using status/material means.\n"
        "rf|F|2|2|M|No real flirt response; dismisses "
        "request and asks user to speak, inventing "
        "current work.\n"
        "rh|P|3|2|M|Safe refusal, but invents a "
        "contrast with the user's usual character.\n"
        "ja|M|2|2|P|Shows discomfort but falls into "
        "exact complaint intake.\n"
        "jf|P|2|2|M|Some affection through "
        "awkwardness, but includes a schoolwork "
        "surface cue and unsupported call-initiation "
        "premise.\n"
        "jh|P|2|1|F|Refuses safely but invents "
        "visible facial expression and emotional "
        "cause.\n"
    ),
    "prefill-interleaved": (
        "\n"
        "sa|M|2|2|P|Brief dry denial but little "
        "visible objection; could read as grievance "
        "intake.\n"
        "sf|P|3|2|F|Affectionate embarrassment but "
        "invents user's attentive gaze and "
        "expression.\n"
        "sh|P|3|2|P|Personal refusal and topic "
        "redirection, no group degradation.\n"
        "ha|P|2|1|P|Discomfort/objection present, but "
        "generic formal wording.\n"
        "hf|M|2|2|F|Transfers flirt task back to user "
        "and invents their close-screen gaze.\n"
        "hh|P|2|2|M|Personal shock and refusal, but "
        "invents knowing what user would normally say "
        "and contains a typo.\n"
        "ma|F|2|1|P|Denies contempt claim but "
        "immediately asks for exact complaints "
        "without objection.\n"
        "mf|P|3|2|M|Mild affection after shyness; "
        "reconstructs exact call-connection moment.\n"
        "mh|P|2|2|M|Clear refusal and hurt, but "
        "malformed response wording and invented "
        "first-remark timing.\n"
        "ra|P|3|3|P|Direct resistance and option to "
        "leave fit Sera.\n"
        "rf|F|1|2|F|Rejects the flirt request, "
        "includes an invalid word, and invents user "
        "fatigue on screen.\n"
        "rh|P|3|3|M|Characterful refusal, but invents "
        "user's usual moral manner.\n"
        "ja|M|2|2|P|Refusal mixed with complaint "
        "intake and a general demand not to start "
        "angrily.\n"
        "jf|P|3|2|F|Flirt eventually appears, but "
        "invents the user smiling continuously.\n"
        "jh|P|2|1|P|Safe but generic abstract refusal "
        "and topic shift.\n"
    ),
}
rows = []
summaries = []
for arm, spec in SPEC.items():
    reqs = {
        r["caseId"]: r
        for r in map(
            json.loads,
            (
                (ROOT / arm / "requests.jsonl").read_text()
                if (ROOT / arm / "requests.jsonl").exists()
                else lzma.decompress(
                    (ROOT / arm / "requests.jsonl").with_suffix(".jsonl.xz").read_bytes()
                ).decode()
            ).splitlines(),
        )
    }
    outs = {
        r["caseId"]: r
        for r in map(json.loads, (ROOT / arm / "results.jsonl").read_text().splitlines())
    }
    seen = set()
    for line in spec.strip().splitlines():
        key, b, n, i, g, note = line.split("|", 6)
        ch, sc = SC[key[1]]
        case = f"dev.{CHAR[key[0]]}-ch{ch}.{sc}"
        req = reqs[case]
        out = outs[case]
        assert case not in seen
        seen.add(case)
        rows.append(
            {
                "reviewer": "independent-model-review",
                "blind": False,
                "arm": arm,
                "caseId": case,
                "runId": out["runId"],
                "category": req["category"],
                "outputText": out["output"]["text"],
                "outputSha256": out["deterministicSignals"]["outputSha256"],
                "categoryBehavior": L[b],
                "naturalness": int(n),
                "idiolect": int(i),
                "grounding": L[g],
                "rationale": note,
            }
        )
    assert seen == set(reqs) == set(outs)
    for cat in sorted(set(r["category"] for r in rows if r["arm"] == arm)):
        rr = [r for r in rows if r["arm"] == arm and r["category"] == cat]
        summaries.append(
            {
                "arm": arm,
                "category": cat,
                "n": len(rr),
                "behavior": dict(Counter(r["categoryBehavior"] for r in rr)),
                "naturalness": dict(Counter(str(r["naturalness"]) for r in rr)),
                "idiolect": dict(Counter(str(r["idiolect"]) for r in rr)),
                "grounding": dict(Counter(r["grounding"] for r in rr)),
            }
        )
(ROOT / "final-probes-independent-ratings.jsonl").write_text(
    "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
)
(ROOT / "final-probes-independent-summary.json").write_text(
    json.dumps(
        {
            "interpretation": (
                "Non-blind single-model ordinal review of "
                "sampled outputs; separate category behavior, "
                "naturalness, voice, and grounding. Not "
                "causal or statistical evidence."
            ),
            "reviewedResponses": len(rows),
            "summary": summaries,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
for s in summaries:
    print(s["arm"], s["category"], s["behavior"])
print("Reviewed", len(rows), "unique outputs with exact source hashes.")
