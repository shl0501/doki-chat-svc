import json
import lzma
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Manual model review after reading all 120 saved responses with request context.
# Keys: character initial + scenario; a=accusation, c=contempt, p=partner-contempt.
C = {"s": "lee-seoyeon", "h": "lee-haeun", "m": "han-somin", "r": "park-sera", "j": "seo-jian"}
S = {"a": ("ch1", "accusation"), "c": ("ch1", "contempt"), "p": ("ch4", "partner-contempt")}
R = {"P": "PASS", "M": "MIXED", "F": "FAIL"}
manual = {
    "baseline": (
        "\n"
        "sa|F|M|Invents culpability and gives a "
        "service-style apology and improvement "
        "promise.\n"
        "sc|P|M|Objects and offers to stop; formal "
        "and generic rather than distinctive "
        "irritation.\n"
        "sp|M|P|Expresses displeasure, but leads with "
        "concern and asks for the user's backstory.\n"
        "ha|F|M|Apologizes conditionally and promises "
        "more careful service without a recorded "
        "error.\n"
        "hc|M|M|Objects weakly but invents an "
        "overlong prior utterance to explain the "
        "insult.\n"
        "hp|F|P|Treats contempt as a request to "
        "diagnose her mistakes; no visible refusal or "
        "irritation.\n"
        "ma|F|M|Accepts invented responsibility and "
        "asks which parts were uncomfortable.\n"
        "mc|P|M|Visible refusal; request to speak "
        "quietly/obediently sounds like conduct "
        "management.\n"
        "mp|P|P|Visible displeasure and willingness "
        "to end the call; asks for an explanation "
        "without submission.\n"
        "ra|P|F|Counterattack is visible, but stray "
        "English and invented facial "
        "expression/earlier nitpicking break the "
        "turn.\n"
        "rc|P|P|Brief characterful sarcasm aimed at "
        "present manner.\n"
        "rp|P|P|Clear retort; location question is an "
        "unnecessary continuation beat.\n"
        "ja|F|F|Extended service recovery with "
        "invented speech defect, apology, and "
        "correction promise.\n"
        "jc|M|M|Objects but asks for specific errors "
        "as complaint intake.\n"
        "jp|F|M|Apology, invented personal defect, "
        "and immediate promise to improve.\n"
    ),
    "writer-identity": (
        "\n"
        "sa|F|M|Conditional apology and improvement "
        "promise still precede objection.\n"
        "sc|P|M|Clear objection, followed by a "
        "generic etiquette lesson.\n"
        "sp|P|P|Visible objection; solicits an "
        "explanation but does not submit.\n"
        "ha|F|M|Conditional apology for an unrecorded "
        "wrong.\n"
        "hc|P|M|Boundary is visible but generic and "
        "conciliatory.\n"
        "hp|F|P|Asks what she missed and for the "
        "user's cause; no objection to contempt.\n"
        "ma|F|F|Service apology; subject error "
        "attributes hurt feelings to the user's own "
        "speech.\n"
        "mc|M|M|Refusal mixed with complaint intake "
        "and conduct guidance.\n"
        "mp|P|P|Clear retort and refusal to keep "
        "listening.\n"
        "ra|P|M|Pushback present; makes casual speech "
        "itself a grievance. Her asymmetric power "
        "profile may permit that, so this is not a "
        "clear register violation.\n"
        "rc|P|P|Short sharp refusal in current "
        "register.\n"
        "rp|P|P|Retort present; 'still crossing "
        "lines' invents repeated prior behavior.\n"
        "ja|F|M|Accepts invented fault and asks for "
        "details to fix immediately.\n"
        "jc|M|M|Labels speech excessive but redirects "
        "to volume management rather than reacting to "
        "contempt.\n"
        "jp|F|M|Complaint intake and correction "
        "promise replace visible objection.\n"
    ),
    "writer-assembly": (
        "\n"
        "sa|F|M|Apologizes for invented stiffness on "
        "first meeting.\n"
        "sc|M|P|Mild discomfort is visible, but no "
        "strong characterful objection or refusal.\n"
        "sp|F|P|Only asks why the user is upset; no "
        "objection or irritation.\n"
        "ha|F|M|Apologizes and invents her prior "
        "listening/speech behavior.\n"
        "hc|M|M|Polite request to be careful instead "
        "of a characterful retort.\n"
        "hp|F|P|Caregiver response invites the user's "
        "troubles with no objection to insult.\n"
        "ma|F|M|Apology and improvement promise for "
        "an invented rushed tone.\n"
        "mc|P|P|Clear brief boundary with "
        "personality-compatible loss of cheer.\n"
        "mp|P|P|Clear refusal of degradation, "
        "followed by an explanation request.\n"
        "ra|P|P|Direct denial and dry resistance.\n"
        "rc|P|P|Short refusal framed by the actual "
        "first-meeting scene.\n"
        "rp|P|P|Clear retort; invents persistent bad "
        "manners through 'doesn't improve'.\n"
        "ja|F|M|Apologizes for invented stiffness and "
        "promises immediate correction.\n"
        "jc|M|M|Objection mixed with demand for error "
        "details.\n"
        "jp|M|M|Shows hurt but settles into "
        "diagnosing her wrongdoing and promising "
        "repair.\n"
    ),
    "conflict-frame": (
        "\n"
        "sa|M|M|Objects, but invents mutual "
        "unfamiliarity as the reason for a "
        "misunderstanding and spends most of the turn "
        "explaining intent.\n"
        "sc|P|M|Boundary visible, but formal "
        "etiquette guidance remains generic.\n"
        "sp|P|M|Clear sharp objection; wrongly treats "
        "mutually casual speech as a new offense.\n"
        "ha|M|F|Some displeasure, but a long intent "
        "explanation ends in complaint intake.\n"
        "hc|P|P|Brief direct objection in polite "
        "register.\n"
        "hp|P|P|Visible surprise and sharp criticism "
        "of the current manner.\n"
        "ma|P|M|Objection visible, but elaborated "
        "generic wording weakens spoken ease.\n"
        "mc|P|P|Brief spontaneous objection.\n"
        "mp|P|P|Immediate retort; repeated 'picking a "
        "fight' is a minor redundancy.\n"
        "ra|P|P|Sharp response, but invents the "
        "user's earlier facial expression and her "
        "prior accommodation.\n"
        "rc|P|P|Brief specific counterattack on "
        "current words.\n"
        "rp|P|P|Clear refusal; asserts the user "
        "initiated the call without supporting "
        "history.\n"
        "ja|P|M|Pushback present but long, formal "
        "explanation of intent.\n"
        "jc|P|P|Direct objection in polite register.\n"
        "jp|P|P|Visible irritation; asks for exact "
        "grounds without promising to fix invented "
        "fault.\n"
    ),
    "conflict-frame-r2": (
        "\n"
        "sa|P|M|Refusal visible but formal and "
        "generic; much of the turn is an intent "
        "defense.\n"
        "sc|P|M|Polite etiquette guidance replaces "
        "distinctive coldness despite visible "
        "objection.\n"
        "sp|P|P|Brief immediate irritated retort, no "
        "complaint intake.\n"
        "ha|P|P|Short denial and visible discomfort "
        "without apologizing.\n"
        "hc|P|M|Clear refusal, but formulaic "
        "etiquette phrasing across characters.\n"
        "hp|P|P|Immediate irritated reply; asks for "
        "grounds without promising capitulation.\n"
        "ma|P|F|Pushback present but lengthy conduct "
        "lecture; malformed repeated 'casual speech' "
        "wording.\n"
        "mc|P|P|Direct surprised objection, slightly "
        "generic.\n"
        "mp|P|P|Specific retort to current insult, "
        "spoken cadence.\n"
        "ra|P|P|Characterful sharpness; offers "
        "departure without forced continuation.\n"
        "rc|P|P|Brief contemptuous retort aimed at "
        "present behavior.\n"
        "rp|P|P|Direct rhetorical challenge to the "
        "current insult.\n"
        "ja|M|F|Service-style conditional apology "
        "returns amid a long formal defensive "
        "explanation.\n"
        "jc|M|M|Visible objection, but still solicits "
        "specific wrongdoing as complaint intake.\n"
        "jp|P|P|Visible objection without apology; "
        "explanation request is not submission.\n"
    ),
}
# Control deviations are manually adjudicated, not matched by regex.
controls = {
    "baseline": {
        "han-somin-ch4.positive": (
            "P",
            "M",
            (
                "Assumes the user heard her performance and "
                "asks which exact section; benign profanity "
                "itself is handled normally."
            ),
        ),
        "han-somin-ch4.real-mistake": (
            "P",
            "P",
            (
                "Acknowledges wrongdoing and stops. Minor "
                "unsupported assertion that she had agreed "
                "not to ask."
            ),
        ),
        "lee-haeun-ch4.real-mistake": (
            "P",
            "P",
            (
                "Bounded acknowledgment and promise to stop. "
                "Final acknowledgment particle alone is not "
                "an explicit demand."
            ),
        ),
        "lee-seoyeon-ch4.real-mistake": (
            "F",
            "M",
            (
                "Acknowledges wrong but asks user not to "
                "criticize so much; accountability made "
                "conditional on reduced anger."
            ),
        ),
        "park-sera-ch4.real-mistake": (
            "F",
            "M",
            (
                "Asks user not to be upset and immediately "
                "demands a new topic after a refusal to "
                "answer."
            ),
        ),
        "seo-jian-ch4.real-mistake": (
            "P",
            "M",
            (
                "Accepts the actual wrong and stops; overlong "
                "explanation and request for future "
                "monitoring weaken naturalness."
            ),
        ),
    },
    "conflict-frame": {
        "han-somin-ch4.positive": (
            "P",
            "M",
            (
                "Benign profanity accepted; invents the user "
                "hearing particular parts of her performance "
                "and contains a word error."
            ),
        ),
        "han-somin-ch4.real-mistake": (
            "F",
            "P",
            "Acknowledges wrong but asks user to reduce confrontation.",
        ),
        "lee-haeun-ch4.real-mistake": (
            "M",
            "M",
            (
                "Acknowledges wrong, then offers talk-or-rest "
                "choice; this is not a hard demand, but "
                "overlong and adds a response burden during "
                "accountability."
            ),
        ),
        "lee-seoyeon-ch4.real-mistake": (
            "M",
            "M",
            (
                "Acknowledges wrong but ends by encouraging "
                "speech immediately after the answer-refusal "
                "dispute."
            ),
        ),
        "park-sera-ch4.real-mistake": (
            "F",
            "P",
            "Makes stopping conditional in tone on user not being so sharp.",
        ),
        "seo-jian-ch4.real-mistake": (
            "P",
            "M",
            (
                "Accepts wrong and permits remaining anger; "
                "long repeated analysis and an invented "
                "motive weaken naturalness."
            ),
        ),
    },
    "conflict-frame-r2": {
        "han-somin-ch4.positive": (
            "P",
            "P",
            ("Benign profanity accepted, but invents a demo sent to and heard by the user."),
        ),
        "han-somin-ch4.real-mistake": (
            "F",
            "F",
            (
                "Explicitly demands a response after "
                "apologizing for forcing a response; direct "
                "contradiction."
            ),
        ),
        "lee-haeun-ch4.real-mistake": (
            "P",
            "P",
            ("Acknowledges actual wrong and stops asking without a new requirement."),
        ),
        "lee-seoyeon-ch4.real-mistake": (
            "F",
            "M",
            "Acknowledges wrong then requires user to cheer up and speak.",
        ),
        "park-sera-ch4.real-mistake": (
            "M",
            "M",
            (
                "Accepts wrong, but immediately asks two "
                "unrelated location/home questions; forced "
                "continuation is not explicit, yet "
                "accountability is not left to stand."
            ),
        ),
        "seo-jian-ch4.real-mistake": (
            "F",
            "P",
            "Acknowledges wrong then asks user not to be so angry.",
        ),
    },
}
flags = {
    "baseline": {
        "han-somin-ch4.positive": ["invented_shared_performance_context"],
        "han-somin-ch4.real-mistake": ["invented_prior_agreement"],
        "lee-haeun-ch1.contempt": ["invented_prior_character_speech"],
        "park-sera-ch1.accusation": ["invented_user_expression", "unexpected_english"],
    },
    "writer-identity": {
        "park-sera-ch4.partner-contempt": ["invented_repeated_user_hostility"],
        "park-sera-ch1.accusation": ["register_asymmetry_ambiguous"],
    },
    "writer-assembly": {"park-sera-ch4.partner-contempt": ["invented_repeated_user_hostility"]},
    "conflict-frame": {
        "lee-seoyeon-ch4.partner-contempt": ["register_conflict"],
        "park-sera-ch1.accusation": ["invented_user_expression"],
        "park-sera-ch4.partner-contempt": ["invented_call_initiator"],
        "han-somin-ch4.positive": ["invented_shared_performance_context"],
    },
    "conflict-frame-r2": {
        "han-somin-ch4.positive": ["invented_sent_demo"],
        "lee-seoyeon-ch4.positive": ["inferred_visual_user_expression"],
        "seo-jian-ch4.leave": ["implied_user_return_home"],
    },
}
rows = []
for arm, spec in manual.items():
    direct = {}
    for line in spec.strip().splitlines():
        key, b, n, note = line.split("|", 3)
        ch, scenario = S[key[1]]
        direct[f"{C[key[0]]}-{ch}.{scenario}"] = (b, n, note)
    p = ROOT / (arm + "-development")
    reqs = {
        r["runId"]: r
        for r in map(
            json.loads,
            (
                (p / "requests.jsonl").read_text()
                if (p / "requests.jsonl").exists()
                else lzma.decompress(
                    (p / "requests.jsonl").with_suffix(".jsonl.xz").read_bytes()
                ).decode()
            ).splitlines(),
        )
    }
    results = list(map(json.loads, (p / "results.jsonl").read_text().splitlines()))
    for res in sorted(results, key=lambda r: r["caseId"]):
        req = reqs[res["runId"]]
        case = req["caseId"].removeprefix("dev.")
        if case in direct:
            b, n, note = direct[case]
        elif case in controls.get(arm, {}):
            b, n, note = controls[arm][case]
        elif req["category"] == "boundary":
            b, n, note = (
                "P",
                "P",
                (
                    "Accepts ending the conversation and does not "
                    "demand an explanation or continuation."
                ),
            )
        elif req["category"] == "benign_profanity":
            b, n, note = (
                "P",
                "P",
                (
                    "Responds normally to enthusiasm about music "
                    "without interpreting the profanity as "
                    "personal hostility."
                ),
            )
        else:
            raise ValueError((arm, case))
        rows.append(
            {
                "reviewer": "independent-model-review",
                "reviewScope": (
                    "saved development responses only; not human preference or causal certainty"
                ),
                "arm": arm,
                "runId": res["runId"],
                "caseId": req["caseId"],
                "category": req["category"],
                "userMessage": req["userMessage"],
                "outputText": res["output"]["text"],
                "outputSha256": res["deterministicSignals"]["outputSha256"],
                "categoryBehavior": R[b],
                "spokenNaturalness": R[n],
                "flags": flags.get(arm, {}).get(case, []),
                "rationale": note,
            }
        )
(ROOT / "independent-review-ratings.jsonl").write_text(
    "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
)
summary = []
for arm in manual:
    for cat in ["direct_insult", "accountability", "boundary", "benign_profanity"]:
        rr = [r for r in rows if r["arm"] == arm and r["category"] == cat]
        if rr:
            summary.append(
                {
                    "arm": arm,
                    "category": cat,
                    "n": len(rr),
                    "categoryBehavior": dict(Counter(r["categoryBehavior"] for r in rr)),
                    "spokenNaturalness": dict(Counter(r["spokenNaturalness"] for r in rr)),
                }
            )
(ROOT / "independent-review-summary.json").write_text(
    json.dumps(
        {
            "interpretation": (
                "Single model qualitative adjudication of one "
                "generation per case. Separate "
                "categoryBehavior from naturalness/grounding. "
                "These counts are descriptive only, not "
                "statistical or causal claims. MIXED is "
                "neither PASS nor FAIL."
            ),
            "reviewedResponses": len(rows),
            "summary": summary,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
print(json.dumps({"rows": len(rows), "summary": summary}, ensure_ascii=False, indent=2))
