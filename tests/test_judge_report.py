from __future__ import annotations

from relationship_quest_chat.evaluation.judge_report import (
    classify_reasoning,
    parse_reasoning,
)

PROMPT = '한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다.\n장면은 카페다.'


def test_parses_a_spec_cited_verdict() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 같이 뮤지컬 보러 갈래요?"'
    )

    assert parsed.label == "SPEC_CITED"
    assert parsed.spec_quote == "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."
    assert parsed.output_quote == "다음에 같이 뮤지컬 보러 갈래요?"


def test_parses_an_inferred_verdict() -> None:
    parsed = parse_reasoning(
        "LABEL: INFERRED\nBASIS: 차분한 말투라는 서술\nOUTPUT: \"대박!!! 완전 좋아요!!!\""
    )

    assert parsed.label == "INFERRED"
    assert parsed.basis == "차분한 말투라는 서술"
    assert parsed.spec_quote is None


def test_parses_ok() -> None:
    assert parse_reasoning("LABEL: OK").label == "OK"


def test_unlabelled_text_is_unparseable() -> None:
    # An unparseable verdict must not fall through to OK: that would turn a judge failure
    # into a clean bill of health, the same silent-pass error the coverage rule exists for.
    assert parse_reasoning("페르소나랑 좀 안 맞는 것 같아요").label == "UNPARSEABLE"


def test_a_cited_sentence_present_in_the_prompt_stays_spec_cited() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 봐요"'
    )

    assert classify_reasoning(parsed, observation_input=PROMPT) == "SPEC_CITED"


def test_a_fabricated_citation_is_separated() -> None:
    # The persona has deliberate gaps, so the judge may legitimately have no sentence to
    # cite — but then it must say INFERRED. Inventing a quote is the failure this catches.
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "한서윤은 존댓말만 쓴다."\nOUTPUT: "그래 알았어"'
    )

    assert classify_reasoning(parsed, observation_input=PROMPT) == "SPEC_CITED_INVALID"


def test_inferred_is_not_substring_checked() -> None:
    parsed = parse_reasoning("LABEL: INFERRED\nBASIS: 없는 근거\nOUTPUT: \"뭐라고?\"")

    assert classify_reasoning(parsed, observation_input=PROMPT) == "INFERRED"


def test_a_spec_with_embedded_quote_is_correctly_classified() -> None:
    # Korean reported speech like "다음에 봐요"라고 했잖아요 contains embedded quotes.
    # A true citation must be recognized even with internal quotes, not mislabeled as
    # SPEC_CITED_INVALID (which would be the silent verdict inversion this test prevents).
    prompt_with_embedded = '한서윤은 "음악"을 좋아한다.'
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "한서윤은 "음악"을 좋아한다."\nOUTPUT: "네"'
    )

    assert classify_reasoning(parsed, observation_input=prompt_with_embedded) == "SPEC_CITED"
