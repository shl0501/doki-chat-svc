import hashlib
import json

import pytest

from tests.support.run_events import payload


def test_event_is_immutable_and_digest_is_canonical_utf8():
    from relationship_quest_chat.domain.run_event import RunEventV1

    source = payload()
    event = RunEventV1.create(source)
    expected = hashlib.sha256(
        json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert event.to_wire()["digest"] == expected
    source["canonicalResultRef"]["ownerId"] = "attacker"
    copy = event.to_wire()
    copy["canonicalResultRef"]["ownerId"] = "attacker"
    assert event.to_wire()["canonicalResultRef"]["ownerId"] == "owner"


@pytest.mark.parametrize(
    "change",
    [
        {"attempt": -1},
        {"schemaVersion": 2},
        {"outcome": "UNKNOWN"},
        {"ownerId": "x" * 129},
        {"segmentCount": True},
        {"canonicalResultRef": None},
        {"committedAt": "2026-09-09T00:00:00"},
        {"text": "secret"},
    ],
)
def test_invalid_receipts_rejected(change):
    from relationship_quest_chat.domain.run_event import RunEventV1

    with pytest.raises(ValueError):
        RunEventV1.create(payload() | change)


def _assessment_payload():
    return dict(
        eventId="assessment:1", eventKind="ASSESSMENT_READY", schemaVersion=1,
        ownerId="owner", runId="run", characterUid="char", chapterUid="chapter",
        stateVersion=3, committedAt="2026-09-18T00:00:00Z",
        jobId="job", attempt=1, turnNo=2,
        affinity=dict(
            score=5, target=50, rulesVersion="affinity-rules-v1",
            categoryTotals={"INTEREST": 10, "CARE": 0, "CHARM": 0, "SINCERITY": 0, "CERTAINTY": 0},
            lastTurn=dict(turnNo=2, turnTotal=-5, topCategory=None, gains=[], penalty=5),
        ),
    )


def test_assessment_receipt_preserves_absolute_score_and_signed_turn_summary():
    from relationship_quest_chat.domain.run_event import RunEventV1

    source = _assessment_payload()
    event = RunEventV1.create(source)
    wire = event.to_wire()
    assert wire["affinity"]["score"] == 5
    assert wire["affinity"]["lastTurn"]["turnTotal"] == -5
    assert "admissionClosed" not in wire
    assert RunEventV1.create(wire).to_wire() == wire
    source["affinity"]["score"] = 90
    wire["affinity"]["categoryTotals"]["INTEREST"] = 90
    assert event.to_wire()["affinity"]["score"] == 5
    assert event.to_wire()["affinity"]["categoryTotals"]["INTEREST"] == 10


@pytest.mark.parametrize("field, value", [
    ("score", True), ("score", "5"), ("score", 1.5), ("score", -1),
    ("target", None), ("rulesVersion", ""), ("categoryTotals", []),
    ("categoryTotals", {"CARE": True}), ("lastTurn", []),
    ("lastTurn", {"turnNo": True}), ("lastTurn", {"turnNo": 1}),
])
def test_invalid_assessment_affinity_is_rejected(field, value):
    from relationship_quest_chat.domain.run_event import RunEventV1

    source = _assessment_payload()
    source["affinity"][field] = value
    with pytest.raises(ValueError):
        RunEventV1.create(source)


@pytest.mark.parametrize("field", ["jobId", "attempt", "turnNo", "affinity"])
def test_assessment_receipt_requires_its_kind_specific_fields(field):
    from relationship_quest_chat.domain.run_event import RunEventV1

    source = _assessment_payload()
    source.pop(field)
    with pytest.raises(ValueError, match="unknown or missing"):
        RunEventV1.create(source)


def test_assessment_receipt_rejects_an_affinity_change_with_the_old_digest():
    from relationship_quest_chat.domain.run_event import RunEventV1

    source = RunEventV1.create(_assessment_payload()).to_wire()
    source["affinity"]["score"] = 6
    with pytest.raises(ValueError, match="digest mismatch"):
        RunEventV1.create(source)
