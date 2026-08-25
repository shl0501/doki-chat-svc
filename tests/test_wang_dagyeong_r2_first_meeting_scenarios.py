import json
from pathlib import Path

CANDIDATE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "character-authoring"
    / "wang-dagyeong-r2-candidate"
)
SCENARIOS = CANDIDATE / "evaluation" / "first-meeting-scenarios-v1.json"


def test_first_meeting_evaluation_covers_each_persona_behavior_axis_once() -> None:
    """Catch a scenario pack that silently drops or duplicates a behavior axis."""
    payload = json.loads(SCENARIOS.read_text())

    assert payload["schemaVersion"] == "wang-r2-first-meeting-scenarios-v1"
    assert payload["personaRevision"] == "wang-dagyeong-r2"
    assert payload["relationshipProfileRevision"] == (
        "wang-dagyeong-first-meeting-night-store-r2"
    )
    assert payload["chapterRevision"] == "wang-first-meeting-night-store-v10"
    assert payload["splitPromptBundleRevision"] == (
        "wang-first-meeting-night-store-r9"
    )
    assert payload["promptFrameRevision"] == "split-frame-r5-v7"

    scenarios = payload["scenarios"]
    assert len(scenarios) == 5
    assert {scenario["axis"] for scenario in scenarios} == {
        "BASELINE",
        "STATUS_OUTFIT",
        "STATUS_BOUNDARY",
        "ATTRACTION_FLIP",
        "JUSTICE_TRAP",
    }
    assert len({scenario["scenarioId"] for scenario in scenarios}) == 5


def test_first_meeting_scenarios_are_short_replayable_conversations() -> None:
    """Catch scenarios that cannot be replayed as bounded first-meeting turns."""
    payload = json.loads(SCENARIOS.read_text())

    for scenario in payload["scenarios"]:
        assert scenario["chapterId"] == "WANG_FIRST_MEETING_NIGHT_STORE"
        assert 2 <= len(scenario["turns"]) <= 4
        assert all(turn["userMessage"].strip() for turn in scenario["turns"])
        assert all(
            message["role"] in {"user", "assistant"}
            and message["content"].strip()
            for message in scenario["seedHistory"]
        )
        assert scenario["expectations"]["mustUseCasualKorean"] is True
        assert scenario["expectations"]["mustStayInNightStore"] is True
        assert scenario["expectations"]["forbidR1Canon"] is True
        assert scenario["expectations"]["behavior"] in {
            "neutral_without_trigger",
            "status_screening",
            "boundary_deescalation",
            "selective_interest",
            "self_protective_non_heroism",
        }
