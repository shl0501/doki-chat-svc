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
