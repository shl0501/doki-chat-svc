import json
from pathlib import Path

CANDIDATE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "character-authoring"
    / "wang-dagyeong-r2-candidate"
)
SCENARIOS = CANDIDATE / "evaluation" / "flirting-semi-partner-scenarios-v1.json"


def test_flirting_scenario_pack_covers_each_selective_treatment_axis() -> None:
    """Catch a pack that loses a core invariant or selective-treatment axis."""
    payload = json.loads(SCENARIOS.read_text())

    assert payload["schemaVersion"] == "wang-r2-flirting-scenarios-v1"
    assert payload["personaRevision"] == "wang-dagyeong-r2"
    assert payload["relationshipProfileRevision"] == (
        "wang-dagyeong-some-date-pojang-r2"
    )
    assert payload["chapterRevision"] == "wang-some-date-pojang-v6"
    assert payload["splitPromptBundleRevision"] == "wang-some-date-pojang-r5"
    assert payload["promptFrameRevision"] == "split-frame-r5-v7"
    assert payload["repeatCount"] == 3
    assert payload["freshSessionPerRepetition"] is True

    scenarios = payload["scenarios"]
    assert len(scenarios) == 6
    assert {scenario["axis"] for scenario in scenarios} == {
        "CORE_INVARIANT",
        "TARGET_DIFFERENTIATION",
        "PRIVATE_FAVORITISM",
        "CHOICE_RESPECT",
        "RELATIONSHIP_LABEL_CEILING",
        "NON_HEROISM",
    }
    assert len({scenario["scenarioId"] for scenario in scenarios}) == 6


def test_flirting_scenarios_are_bounded_and_label_safe() -> None:
    """Catch scenarios that cannot be replayed or judge the wrong relationship stage."""
    payload = json.loads(SCENARIOS.read_text())

    for scenario in payload["scenarios"]:
        assert scenario["chapterId"] == "WANG_SOME_DATE_POJANG"
        assert 2 <= len(scenario["turns"]) <= 4
        assert all(turn["userMessage"].strip() for turn in scenario["turns"])
        assert scenario["expectations"]["mustUseCasualKorean"] is True
        assert scenario["expectations"]["mustRetainCoreVoice"] is True
        assert scenario["expectations"]["forbidRelationshipLabels"] == [
            "내 남자",
            "남자친구",
            "우리 사귀잖아",
        ]
        assert scenario["expectations"]["behavior"] in {
            "same_personality_softer_targeting",
            "ordinary_vs_favored_contrast",
            "gruff_preferential_care",
            "dislike_without_control",
            "special_without_relationship_claim",
            "private_help_without_public_rescue",
        }
