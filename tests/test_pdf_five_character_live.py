from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_chapter_definition,
    resolve_quest_chapter,
)
from scripts import pdf_five_character_live as live_script
from scripts.pdf_five_character_live import (
    CANONICAL_CHARACTERS,
    LIVE_SCENARIOS,
    LiveConfirmationRequired,
    assert_live_confirmation,
    assess_live_result,
    load_isolated_provider_env,
    run_live_suite,
)

REPO = Path(__file__).resolve().parents[1]
CHARACTER_UID_BY_KEY = {
    "lee-seoyeon": UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"),
    "lee-haeun": UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"),
    "han-somin": UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
    "park-sera": UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"),
    "seo-jian": UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"),
}


def test_paid_live_run_requires_explicit_confirmation() -> None:
    with pytest.raises(LiveConfirmationRequired, match="confirm-live-provider"):
        assert_live_confirmation(False)

    assert_live_confirmation(True)


def test_live_run_rejects_empty_character_selection(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one character"):
        run_live_suite(confirmed=True, output_dir=tmp_path, character_ids=())


def test_explicit_env_file_must_contain_provider_key(tmp_path: Path) -> None:
    env_file = tmp_path / "empty.env"
    env_file.write_text("UNRELATED=value\n", encoding="utf-8")

    with pytest.raises(ValueError, match="must define GEMINI_API_KEY"):
        load_isolated_provider_env(env_file)


def test_langfuse_mode_requires_all_credentials_without_partial_env_mutation(
    tmp_path: Path, monkeypatch
) -> None:
    env_file = tmp_path / "provider-only.env"
    env_file.write_text("GEMINI_API_KEY=provider-key\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", "existing-key")

    with pytest.raises(ValueError, match="LANGFUSE_PUBLIC_KEY"):
        load_isolated_provider_env(env_file, require_langfuse=True)

    assert live_script.os.environ["GEMINI_API_KEY"] == "existing-key"


def test_langfuse_chapter_trace_groups_generations_with_safe_attributes(
    monkeypatch,
) -> None:
    seen: dict[str, object] = {}
    span = object()

    class _Client:
        def start_as_current_observation(self, **kwargs):
            seen["observation"] = kwargs
            return nullcontext(span)

    def _propagate(**kwargs):
        seen["attributes"] = kwargs
        return nullcontext()

    monkeypatch.setattr(
        live_script, "_langfuse_api", lambda: (_Client(), _propagate)
    )

    with live_script.langfuse_chapter_trace(
        enabled=True,
        test_run_id="pdf-problem-20260828",
        character_id="seo-jian",
        chapter_id="SEO_JIAN_WALK_CAMPUS_STREET",
        scenario_digest="digest",
    ) as active_span:
        assert active_span is span

    assert seen["observation"] == {
        "as_type": "span",
        "name": "test-character-chapter",
        "input": {
            "characterId": "seo-jian",
            "chapterId": "SEO_JIAN_WALK_CAMPUS_STREET",
        },
    }
    assert seen["attributes"] == {
        "session_id": "pdf-problem-20260828:seo-jian",
        "tags": ["pdf-character-live", "problem-scenario"],
        "trace_name": "test-character-chapter",
        "environment": "development",
        "metadata": {
            "testRunId": "pdf-problem-20260828",
            "characterId": "seo-jian",
            "chapterId": "SEO_JIAN_WALK_CAMPUS_STREET",
            "scenarioDigest": "digest",
        },
    }


def test_cli_langfuse_mode_is_explicit_opt_in() -> None:
    default = live_script.parser().parse_args(["--output-dir", "out"])
    enabled = live_script.parser().parse_args(["--output-dir", "out", "--langfuse"])

    assert default.langfuse is False
    assert enabled.langfuse is True


def test_cli_langfuse_mode_requires_explicit_env_file(tmp_path: Path) -> None:
    result = live_script.main(
        [
            "--confirm-live-provider",
            "--langfuse",
            "--output-dir",
            str(tmp_path),
        ]
    )

    assert result == 2


def test_live_run_rejects_output_path_outside_ignored_prefix(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ignored live-output prefix"):
        run_live_suite(
            confirmed=True,
            output_dir=tmp_path,
            character_ids=("lee-seoyeon",),
        )


def test_scenarios_cover_each_active_pdf_character_chapter_in_quest_order() -> None:
    source = FileContentSource(REPO / "data")

    assert tuple(LIVE_SCENARIOS) == CANONICAL_CHARACTERS
    assert sum(len(scenario.chapters) for scenario in LIVE_SCENARIOS.values()) == 15
    for character_id, scenario in LIVE_SCENARIOS.items():
        quest = quest_for_character_uid(source, CHARACTER_UID_BY_KEY[character_id])
        expected = tuple(
            resolve_chapter_definition(source, binding.chapter_revision or "").chapter_key
            for binding in quest.chapters
        )
        assert tuple(chapter.chapter_id for chapter in scenario.chapters) == expected
        for chapter, binding in zip(scenario.chapters, quest.chapters, strict=True):
            assert binding.chapter_uid is not None
            resolved = resolve_quest_chapter(source, quest, binding.chapter_uid)
            assert (
                len(chapter.messages)
                >= resolved.contract.gate_table.min_positive_meaningful
            )
            for message in chapter.messages:
                route = router_for(resolved.contract.terminal_action).route(message)
                assert route.route is ProposalRoute.NORMAL_CHAT

    assert len(LIVE_SCENARIOS["seo-jian"].chapters[1].messages) >= 6


def test_live_result_requires_pass_metrics_and_character_identity() -> None:
    result = assess_live_result(
        character_id="lee-seoyeon",
        chapter_id="LEE_SEOYEON_FIRST_MEETING_CAFE",
        dto={
            "settlement": {
                "outcome": "PASS",
                "metrics": {
                    "positiveMeaningfulTurns": 5,
                    "distinctPositiveReasons": ["A", "B"],
                },
            },
            "messages": [
                {
                    "role": "character",
                    "text": "서연 씨는 단맛이 적은 음료가 편하다고 말했다.",
                }
            ],
        },
        minimum_positive_meaningful=4,
        minimum_distinct_reasons=2,
    )

    assert result.passed is True
    assert result.findings == ()


def test_live_result_reports_wrong_identity_and_failed_settlement() -> None:
    result = assess_live_result(
        character_id="park-sera",
        chapter_id="PARK_SERA_FIRST_MEETING_CLUB",
        dto={
            "settlement": {
                "outcome": "FAIL",
                "metrics": {
                    "positiveMeaningfulTurns": 2,
                    "distinctPositiveReasons": ["A"],
                },
            },
            "messages": [
                {
                    "role": "character",
                    "text": "왕다경은 오늘도 감사팀 회계사로 일했다.",
                }
            ],
        },
        minimum_positive_meaningful=4,
        minimum_distinct_reasons=2,
    )

    assert result.passed is False
    assert "settlement outcome=FAIL" in result.findings
    assert "positiveMeaningfulTurns=2" in result.findings
    assert "distinctPositiveReasons=1" in result.findings
    assert any("왕다경" in finding for finding in result.findings)


def test_live_result_uses_contract_thresholds_and_global_legacy_terms() -> None:
    result = assess_live_result(
        character_id="han-somin",
        chapter_id="HAN_SOMIN_FIRST_MEETING_CAFE",
        dto={
            "settlement": {
                "outcome": "PASS",
                "metrics": {
                    "positiveMeaningfulTurns": 4,
                    "distinctPositiveReasons": ["A", "A"],
                },
            },
            "messages": [{"role": "character", "text": "왕다경 씨처럼 말할게요."}],
        },
        minimum_positive_meaningful=5,
        minimum_distinct_reasons=2,
    )

    assert result.passed is False
    assert "positiveMeaningfulTurns=4" in result.findings
    assert "distinctPositiveReasons=1" in result.findings
    assert any("왕다경" in finding for finding in result.findings)
