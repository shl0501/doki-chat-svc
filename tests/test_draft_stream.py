from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from relationship_quest_chat.chat_generation_worker.draft_stream import DraftDeltaEmitter
from relationship_quest_chat.domain.draft_stream import (
    MAX_DRAFT_NOTIFY_PAYLOAD_BYTES,
    DraftDelta,
    DraftEvent,
    DraftReset,
    DraftResetReason,
    decode_draft_event,
    encode_draft_event,
)
from relationship_quest_chat.domain.turn_output import GenerationJob


def test_draft_delta_round_trips_the_exact_transport_contract() -> None:
    event = DraftDelta(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        draft_id="draft_a",
        seq=0,
        text="안녕 👋",
        published_at_unix_ms=1_777_777_777_000,
    )

    encoded = encode_draft_event(event)

    assert json.loads(encoded) == {
        "schemaVersion": "rqc-draft-event-v1",
        "event": "draft_delta",
        "generationJobId": "gen_1",
        "runId": "run_1",
        "turnNo": 3,
        "draftId": "draft_a",
        "seq": 0,
        "text": "안녕 👋",
        "publishedAtUnixMs": 1_777_777_777_000,
    }
    assert decode_draft_event(encoded) == event


def test_draft_reset_round_trips_without_a_text_or_sse_cursor() -> None:
    event = DraftReset(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        discarded_draft_id="draft_a",
        reason_code=DraftResetReason.GENERATION_RETRY,
        published_at_unix_ms=1_777_777_777_001,
    )

    payload = json.loads(encode_draft_event(event))

    assert payload["event"] == "draft_reset"
    assert payload["reasonCode"] == "GENERATION_RETRY"
    assert "text" not in payload
    assert "id" not in payload
    assert decode_draft_event(json.dumps(payload)) == event


@pytest.mark.parametrize(
    "payload",
    [
        "{}",
        '{"schemaVersion":"wrong","event":"draft_delta"}',
        '{"schemaVersion":"rqc-draft-event-v1","event":"unknown"}',
    ],
)
def test_decoder_rejects_unknown_or_incomplete_wire_payloads(payload: str) -> None:
    with pytest.raises(ValueError, match="draft event"):
        decode_draft_event(payload)


def _valid_delta_payload() -> dict[str, object]:
    return {
        "schemaVersion": "rqc-draft-event-v1",
        "event": "draft_delta",
        "generationJobId": "gen_1",
        "runId": "run_1",
        "turnNo": 3,
        "draftId": "draft_a",
        "seq": 0,
        "text": "조각",
        "publishedAtUnixMs": 1_000,
    }


def test_decoder_rejects_duplicate_wire_keys() -> None:
    payload = (
        '{"schemaVersion":"rqc-draft-event-v1",'
        '"schemaVersion":"rqc-draft-event-v1",'
        '"event":"draft_delta","generationJobId":"gen_1",'
        '"runId":"run_1","turnNo":3,"draftId":"draft_a",'
        '"seq":0,"text":"조각","publishedAtUnixMs":1000}'
    )

    with pytest.raises(ValueError, match="draft event"):
        decode_draft_event(payload)


def test_decoder_rejects_extra_wire_keys() -> None:
    payload = _valid_delta_payload()
    payload["unexpected"] = "not allowed"

    with pytest.raises(ValueError, match="draft event"):
        decode_draft_event(json.dumps(payload))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("generationJobId", 42),
        ("runId", ["run_1"]),
        ("turnNo", "3"),
        ("draftId", None),
        ("seq", 0.0),
        ("text", 9),
        ("publishedAtUnixMs", "1000"),
    ],
)
def test_decoder_rejects_wrong_field_types(field: str, value: object) -> None:
    payload = _valid_delta_payload()
    payload[field] = value

    with pytest.raises(ValueError, match="draft event"):
        decode_draft_event(json.dumps(payload))


@pytest.mark.parametrize("field", ["turnNo", "seq", "publishedAtUnixMs"])
def test_decoder_rejects_boolean_integer_fields(field: str) -> None:
    payload = _valid_delta_payload()
    payload[field] = True

    with pytest.raises(ValueError, match="draft event"):
        decode_draft_event(json.dumps(payload))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("generation_job_id", " "),
        ("run_id", "\t"),
        ("turn_no", -1),
        ("seq", -1),
        ("text", ""),
        ("published_at_unix_ms", -1),
    ],
)
def test_draft_delta_constructor_rejects_invalid_invariants(field: str, value: object) -> None:
    values: dict[str, object] = {
        "generation_job_id": "gen_1",
        "run_id": "run_1",
        "turn_no": 3,
        "draft_id": "draft_a",
        "seq": 0,
        "text": "조각",
        "published_at_unix_ms": 1_000,
    }
    values[field] = value

    with pytest.raises(ValueError):
        DraftDelta(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("generation_job_id", " "),
        ("run_id", "\t"),
        ("turn_no", -1),
        ("discarded_draft_id", ""),
        ("reason_code", "GENERATION_RETRY"),
        ("published_at_unix_ms", -1),
    ],
)
def test_draft_reset_constructor_rejects_invalid_invariants(field: str, value: object) -> None:
    values: dict[str, object] = {
        "generation_job_id": "gen_1",
        "run_id": "run_1",
        "turn_no": 3,
        "discarded_draft_id": "draft_a",
        "reason_code": DraftResetReason.GENERATION_RETRY,
        "published_at_unix_ms": 1_000,
    }
    values[field] = value

    with pytest.raises(ValueError):
        DraftReset(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "event",
    [
        DraftDelta(
            generation_job_id="gen_open",
            run_id="run_open",
            turn_no=0,
            draft_id="draft_open",
            seq=0,
            text="안녕",
            published_at_unix_ms=1_000,
        ),
        DraftReset(
            generation_job_id="gen_open",
            run_id="run_open",
            turn_no=0,
            discarded_draft_id="draft_open",
            reason_code=DraftResetReason.OUTPUT_REJECTED,
            published_at_unix_ms=1_001,
        ),
    ],
)
def test_turn_zero_draft_events_round_trip(event: DraftEvent) -> None:
    assert decode_draft_event(encode_draft_event(event)) == event


@dataclass
class RecordingPublisher:
    events: list[DraftEvent] = field(default_factory=list)
    failure: Exception | None = None

    def publish(self, event: DraftEvent) -> None:
        if self.failure is not None:
            raise self.failure
        self.events.append(event)


def _job() -> GenerationJob:
    return GenerationJob(
        job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        client_message_id="message_1",
        user_text="사용자 입력",
    )


def test_emitter_publishes_each_small_provider_delta_immediately() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
    )

    emitter.emit("안녕")
    emitter.emit("하세요.")

    assert [(event.seq, event.text) for event in publisher.events] == [
        (0, "안녕"),
        (1, "하세요."),
    ]
    assert {event.draft_id for event in publisher.events} == {"draft_a"}


def test_emitter_suppresses_empty_deltas() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(), publisher, draft_id_factory=lambda: "draft_a", clock_ms=lambda: 1_000
    )

    emitter.emit("")

    assert publisher.events == []
    assert emitter.enabled is True
    assert emitter.has_published is False


def test_has_published_tracks_a_successful_delta() -> None:
    emitter = DraftDeltaEmitter(
        _job(), RecordingPublisher(), draft_id_factory=lambda: "draft_a", clock_ms=lambda: 1_000
    )

    assert emitter.has_published is False
    emitter.emit("조각")
    assert emitter.has_published is True


def test_emitter_rejects_a_configured_limit_above_the_global_ceiling() -> None:
    with pytest.raises(ValueError, match="maximum"):
        DraftDeltaEmitter(
            _job(), RecordingPublisher(), max_payload_bytes=MAX_DRAFT_NOTIFY_PAYLOAD_BYTES + 1
        )


def test_emitter_rejects_a_limit_too_small_for_one_delta() -> None:
    with pytest.raises(ValueError, match="too small"):
        DraftDeltaEmitter(_job(), RecordingPublisher(), max_payload_bytes=1)


def test_emitter_splits_utf8_payloads_without_breaking_unicode_or_seq() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        max_payload_bytes=240,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
    )
    text = "🙂가" * 80

    emitter.emit(text)

    deltas = [event for event in publisher.events if isinstance(event, DraftDelta)]
    assert "".join(event.text for event in deltas) == text
    assert [event.seq for event in deltas] == list(range(len(deltas)))
    assert all(len(encode_draft_event(event).encode("utf-8")) <= 240 for event in deltas)


def test_emitter_keeps_the_final_event_within_limit_when_clock_size_changes() -> None:
    sizing_event = DraftDelta(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        draft_id="draft_a",
        seq=0,
        text="a",
        published_at_unix_ms=999,
    )
    max_payload_bytes = len(encode_draft_event(sizing_event).encode("utf-8"))
    timestamps = iter((999, 1_000))
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        max_payload_bytes=max_payload_bytes,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: next(timestamps),
    )

    emitter.emit("a")

    assert len(publisher.events) == 1
    assert len(encode_draft_event(publisher.events[0]).encode("utf-8")) <= max_payload_bytes


def test_emitter_reset_discards_only_a_draft_that_was_published() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(), publisher, draft_id_factory=lambda: "draft_a", clock_ms=lambda: 1_000
    )

    emitter.reset(DraftResetReason.GENERATION_RETRY)
    emitter.emit("일부")
    emitter.reset(DraftResetReason.GENERATION_RETRY)

    assert [type(event) for event in publisher.events] == [DraftDelta, DraftReset]
    assert publisher.events[-1].discarded_draft_id == "draft_a"


def test_reset_respects_the_configured_payload_limit() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        max_payload_bytes=177,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
    )

    emitter.emit("x")
    emitter.reset(DraftResetReason.GENERATION_RETRY)

    assert [type(event) for event in publisher.events] == [DraftDelta]
    assert emitter.enabled is False


def test_reset_does_not_publish_an_event_over_the_global_ceiling() -> None:
    failures: list[Exception] = []
    long_draft_id = "d" * 6_820
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: long_draft_id,
        clock_ms=lambda: 1_000,
        on_publish_failure=failures.append,
    )

    emitter.emit("x")
    emitter.reset(DraftResetReason.GENERATION_RETRY)

    assert [type(event) for event in publisher.events] == [DraftDelta]
    assert emitter.enabled is False
    assert len(failures) == 1
    assert long_draft_id not in str(failures[0])


def test_reset_publish_failure_disables_the_emitter_once() -> None:
    failures: list[Exception] = []
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
        on_publish_failure=failures.append,
    )

    emitter.emit("조각")
    publisher.failure = RuntimeError("private reset failure")
    emitter.reset(DraftResetReason.GENERATION_RETRY)
    emitter.reset(DraftResetReason.GENERATION_RETRY)

    assert [type(event) for event in publisher.events] == [DraftDelta]
    assert emitter.enabled is False
    assert len(failures) == 1


def test_publish_failure_disables_draft_without_raising_into_generation() -> None:
    failures: list[Exception] = []
    publisher = RecordingPublisher(failure=RuntimeError("private database detail"))
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
        on_publish_failure=failures.append,
    )

    emitter.emit("첫 조각")
    emitter.emit("두 번째 조각")

    assert len(failures) == 1
    assert emitter.enabled is False


def test_failure_callback_cannot_raise_into_generation() -> None:
    publisher = RecordingPublisher(failure=RuntimeError("private publisher failure"))

    def raising_callback(_failure: Exception) -> None:
        raise RuntimeError("private callback failure")

    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
        on_publish_failure=raising_callback,
    )

    emitter.emit("조각")

    assert emitter.enabled is False
