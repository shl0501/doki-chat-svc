"""r5 prompt-version names and the lookup that resolves them per compile role."""

from __future__ import annotations

R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION = "first-meeting-dialogue-writer-r5-v1"
R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION = "first-meeting-turn-assessor-r5-v1"
R5_FIRST_MEETING_FINAL_PROMPT_VERSION = "first-meeting-final-dialogue-writer-r5-v1"
R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION = "first-date-dialogue-writer-r5-v1"
R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION = "first-date-turn-assessor-r5-v1"
R5_FIRST_DATE_FINAL_PROMPT_VERSION = "first-date-final-dialogue-writer-r5-v1"
R5_SOME_DATE_DIALOGUE_PROMPT_VERSION = "some-date-dialogue-writer-r5-v1"
R5_SOME_DATE_ASSESSOR_PROMPT_VERSION = "some-date-turn-assessor-r5-v1"
R5_SOME_DATE_FINAL_PROMPT_VERSION = "some-date-final-dialogue-writer-r5-v1"

# 2026-08-10 vocabulary knob (assessor-v3-reason-axis-rebalance design spec): the
# rebalanced r5 assessor body is a different wire, so it mints its own version name —
# the same string can never point at two different bodies. The body itself is the
# published split prompt bundle's `assessment.contract` (naming deliberately does not
# line up with rule-set or legacy prompt-version numbers).
R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2 = "first-meeting-turn-assessor-r5-v2"
R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2 = "first-date-turn-assessor-r5-v2"
R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2 = "some-date-turn-assessor-r5-v2"

# 2026-09-15 어휘 v3(22종)·`turn-assessment-v2` 세대(SDD 09 §4). 번들의 assessor
# contract 본문이 또 한 번 바뀌므로 같은 규칙대로 제 이름을 딴다.
R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V3 = "first-meeting-turn-assessor-r5-v3"
R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3 = "first-date-turn-assessor-r5-v3"
R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V3 = "some-date-turn-assessor-r5-v3"

# 2026-08-11 writer_register knob (writer-spoken-register-username design spec): the
# spoken-register norm (+ optional partner-name block) is a different writer wire, so
# it mints its own version name on the same "one string names exactly one wire" rule
# the assessor vocabulary knob follows. Assessment never reads this knob. See
# `split_writer.r5_author_frame_text` for the full contract.
R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2 = "first-meeting-dialogue-writer-r5-v2"
R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2 = "first-meeting-final-dialogue-writer-r5-v2"
R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2 = "first-date-dialogue-writer-r5-v2"
R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2 = "first-date-final-dialogue-writer-r5-v2"
R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2 = "some-date-dialogue-writer-r5-v2"
R5_SOME_DATE_FINAL_PROMPT_VERSION_V2 = "some-date-final-dialogue-writer-r5-v2"

SESSION_OPENING_COMPILER_VERSION = "session-opening-v1"

_R5_PROMPT_VERSIONS: dict[str, dict[str, str]] = {
    "first-meeting-v1": {
        "dialogue": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
        "assessment": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
        "final": R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    },
    "first-date-v1": {
        "dialogue": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
        "assessment": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        "final": R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    },
    "some-date-v1": {
        "dialogue": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
        "assessment": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
        "final": R5_SOME_DATE_FINAL_PROMPT_VERSION,
    },
}

# `vocabulary="v3"` assessment-only override for `r5_prompt_version_for`. There is no
# dialogue/final counterpart (yet) — those kinds still resolve solely through
# `_R5_PROMPT_VERSIONS` regardless of vocabulary.
_R5_ASSESSOR_PROMPT_VERSIONS_V2: dict[str, str] = {
    "first-meeting-v1": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    "first-date-v1": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    "some-date-v1": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
}

# `vocabulary="v4"` assessment-only override — `_R5_ASSESSOR_PROMPT_VERSIONS_V2`와 같은 축.
_R5_ASSESSOR_PROMPT_VERSIONS_V3: dict[str, str] = {
    "first-meeting-v1": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V3,
    "first-date-v1": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    "some-date-v1": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V3,
}

# `writer_register="v2"` dialogue/final-only override for `r5_prompt_version_for` —
# the writer-lineage mirror of `_R5_ASSESSOR_PROMPT_VERSIONS_V2` above. There is no
# assessment counterpart: assessment never reads `writer_register`.
_R5_WRITER_PROMPT_VERSIONS_V2: dict[str, dict[str, str]] = {
    "first-meeting-v1": {
        "dialogue": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2,
        "final": R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2,
    },
    "first-date-v1": {
        "dialogue": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
        "final": R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
    },
    "some-date-v1": {
        "dialogue": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
        "final": R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
    },
}


def r5_prompt_version_for(
    policy_id: str,
    *,
    kind: str,
    vocabulary: str = "v2",
    writer_register: str = "v1",
) -> str:
    """Look up the r5 prompt-version name for a compile responsibility.

    `vocabulary` only changes anything for `kind="assessment"` — the rebalanced (v3)
    body (the published split prompt bundle's `assessment.contract`) mints its own
    r5-v2 name, and the 22-code (v4) body its own r5-v3 name. `writer_register` only
    changes anything for `kind in {"dialogue", "final"}` — the spoken-register writer
    body (see `split_writer.r5_author_frame_text`) mints its own r5-v2 name. The two
    knobs are independent axes over disjoint `kind` values, so requesting the "wrong"
    one for a given `kind` is rejected rather than silently answered with the
    unrelated v1 name.
    """
    if vocabulary not in {"v2", "v3", "v4"}:
        raise ValueError(f"unsupported assessor vocabulary: {vocabulary}")
    if writer_register not in {"v1", "v2"}:
        raise ValueError(f"unsupported writer register: {writer_register}")
    if vocabulary in {"v3", "v4"}:
        if kind != "assessment":
            raise ValueError(
                "unsupported r5 prompt binding: "
                f"policy_id={policy_id}, kind={kind}, vocabulary={vocabulary}"
            )
        table = (
            _R5_ASSESSOR_PROMPT_VERSIONS_V2
            if vocabulary == "v3"
            else _R5_ASSESSOR_PROMPT_VERSIONS_V3
        )
        try:
            return table[policy_id]
        except KeyError as error:
            raise ValueError(
                f"unsupported r5 prompt binding: policy_id={policy_id}, kind={kind}"
            ) from error
    if writer_register == "v2":
        if kind not in {"dialogue", "final"}:
            raise ValueError(
                "unsupported r5 prompt binding: "
                f"policy_id={policy_id}, kind={kind}, writer_register={writer_register}"
            )
        try:
            return _R5_WRITER_PROMPT_VERSIONS_V2[policy_id][kind]
        except KeyError as error:
            raise ValueError(
                f"unsupported r5 prompt binding: policy_id={policy_id}, kind={kind}"
            ) from error
    try:
        return _R5_PROMPT_VERSIONS[policy_id][kind]
    except KeyError as error:
        raise ValueError(
            f"unsupported r5 prompt binding: policy_id={policy_id}, kind={kind}"
        ) from error


__all__ = [
    "R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION",
    "R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2",
    "R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3",
    "R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION",
    "R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2",
    "R5_FIRST_DATE_FINAL_PROMPT_VERSION",
    "R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2",
    "R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION",
    "R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2",
    "R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V3",
    "R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION",
    "R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2",
    "R5_FIRST_MEETING_FINAL_PROMPT_VERSION",
    "R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2",
    "R5_SOME_DATE_ASSESSOR_PROMPT_VERSION",
    "R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2",
    "R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V3",
    "R5_SOME_DATE_DIALOGUE_PROMPT_VERSION",
    "R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2",
    "R5_SOME_DATE_FINAL_PROMPT_VERSION",
    "R5_SOME_DATE_FINAL_PROMPT_VERSION_V2",
    "SESSION_OPENING_COMPILER_VERSION",
    "r5_prompt_version_for",
]
