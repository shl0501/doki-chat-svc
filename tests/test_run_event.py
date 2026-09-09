import hashlib
import json

import pytest


def payload():
    return dict(
        eventId="generation:1",
        eventKind="GENERATION_TERMINAL",
        schemaVersion=1,
        ownerId="owner",
        runId="run",
        characterUid="char",
        chapterUid="chapter",
        stateVersion=1,
        committedAt="2026-09-09T00:00:00Z",
        jobId="job",
        attempt=1,
        turnNo=1,
        terminalEventId="1",
        outcome="READY",
        canonicalResultRef=dict(
            ownerId="owner", runId="run", jobId="job", attempt=1, terminalEventId="1"
        ),
        segmentCount=2,
    )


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
