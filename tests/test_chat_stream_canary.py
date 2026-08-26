from __future__ import annotations

import json
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import pytest

from relationship_quest_chat.operations import stream_canary as stream_canary_module
from relationship_quest_chat.operations.stream_canary import (
    SAMPLE_COUNT,
    SCENARIOS,
    StreamCanaryError,
    StreamSample,
    consume_stream,
    evaluate_stream_samples,
    run_stream_canary,
)
from scripts import chat_stream_canary


def _frame(event: str, payload: dict[str, object], *, event_id: str | None = None) -> str:
    prefix = f"id: {event_id}\n" if event_id is not None else ""
    return f'{prefix}event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


def _sample(first_draft_ms: int, *, terminal_event: str = "output_ready") -> StreamSample:
    return StreamSample(
        first_draft_ms=first_draft_ms,
        delta_times_ms=(first_draft_ms,),
        draft_text="반가워요.",
        final_text="반가워요.",
        terminal_event=terminal_event,
    )


def test_stream_sample_requires_sequential_draft_and_matching_final() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반"}),
        _frame("draft_delta", {"draftId": "d1", "seq": 1, "text": "가워요."}),
        _frame("output_ready", {"segments": [{"text": "반가워요."}]}, event_id="2"),
    ]

    sample = consume_stream(frames, elapsed_ms=iter((100, 900, 1030, 1200)).__next__)

    assert sample.first_draft_ms == 900
    assert sample.delta_times_ms == (900, 1030)
    assert sample.draft_text == sample.final_text == "반가워요."


def test_stream_sample_rejects_a_missing_draft_sequence() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반"}),
        _frame("draft_delta", {"draftId": "d1", "seq": 2, "text": "가워요."}),
        _frame("output_ready", {"segments": [{"text": "반가워요."}]}, event_id="2"),
    ]

    with pytest.raises(StreamCanaryError, match="DRAFT_SEQUENCE_INVALID"):
        consume_stream(frames, elapsed_ms=iter((100, 900, 1030, 1200)).__next__)


def test_stream_sample_rejects_a_draft_reset() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반"}),
        _frame(
            "draft_reset",
            {"discardedDraftId": "d1", "reasonCode": "STREAM_GAP"},
        ),
        _frame("output_ready", {"segments": [{"text": "반가워요."}]}, event_id="2"),
    ]

    with pytest.raises(StreamCanaryError, match="DRAFT_RESET_RECEIVED"):
        consume_stream(frames, elapsed_ms=iter((100, 900, 1000, 1200)).__next__)


def test_stream_sample_discards_an_incomplete_eof_frame() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반가워요."}),
        _frame("output_ready", {"segments": [{"text": "반가워요."}]}, event_id="2").rstrip(),
    ]

    with pytest.raises(StreamCanaryError, match="SSE_TERMINAL_EVENT_MISSING"):
        consume_stream(frames, elapsed_ms=iter((100, 900, 1200)).__next__)


def test_failed_terminal_is_recorded_as_a_failed_sample() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반"}),
        _frame(
            "failed",
            {
                "errorCode": "TEXT_GENERATION_FAILED",
                "retryable": False,
                "message": "safe failure message",
            },
            event_id="2",
        ),
    ]

    sample = consume_stream(frames, elapsed_ms=iter((100, 900, 1200)).__next__)

    assert sample.terminal_event == "failed"
    assert sample.first_draft_ms == 900
    assert evaluate_stream_samples((sample,)).terminal_failures == 1


def test_final_reconciliation_mismatch_fails_the_gate() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반가워요."}),
        _frame("output_ready", {"segments": [{"text": "다시 만나요."}]}, event_id="2"),
    ]

    sample = consume_stream(frames, elapsed_ms=iter((100, 900, 1200)).__next__)
    result = evaluate_stream_samples((sample,))

    assert result.reconciliation_mismatches == 1
    assert result.passed is False


def test_output_ready_reconciliation_uses_exact_single_space_segment_join() -> None:
    frames = [
        _frame("accepted", {"generationJobId": "g1"}, event_id="1"),
        _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반가워요. 오늘도"}),
        _frame("draft_delta", {"draftId": "d1", "seq": 1, "text": "좋은 하루예요."}),
        _frame(
            "output_ready",
            {"segments": [{"text": "반가워요. 오늘도"}, {"text": "좋은 하루예요."}]},
            event_id="2",
        ),
    ]

    sample = consume_stream(frames, elapsed_ms=iter((100, 900, 1030, 1200)).__next__)

    assert sample.draft_text == "반가워요. 오늘도좋은 하루예요."
    assert sample.final_text == "반가워요. 오늘도 좋은 하루예요."
    assert evaluate_stream_samples((sample,)).reconciliation_mismatches == 1


def test_canary_gate_uses_all_thirty_samples_for_p95() -> None:
    samples = tuple(_sample(ms) for ms in [900] * 28 + [1500, 1999])

    result = evaluate_stream_samples(samples)

    assert result.sample_count == 30
    assert result.p95_first_draft_ms == 1500
    assert result.passed is True


def test_canary_gate_rejects_fewer_than_thirty_samples() -> None:
    result = evaluate_stream_samples(tuple(_sample(900) for _ in range(SAMPLE_COUNT - 1)))

    assert result.sample_count == 29
    assert result.passed is False


def test_canary_gate_rejects_p95_above_two_seconds() -> None:
    samples = tuple(_sample(ms) for ms in [900] * 28 + [2001, 2200])

    result = evaluate_stream_samples(samples)

    assert result.p95_first_draft_ms == 2001
    assert result.passed is False


def test_canary_gate_rejects_a_same_timestamp_multi_delta_burst() -> None:
    samples = tuple(_sample(900) for _ in range(29)) + (
        StreamSample(
            first_draft_ms=900,
            delta_times_ms=(900, 900),
            draft_text="반가워요.",
            final_text="반가워요.",
            terminal_event="output_ready",
        ),
    )

    result = evaluate_stream_samples(samples)

    assert result.burst_samples == 1
    assert result.passed is False


def test_stream_result_has_only_the_bounded_result_fields() -> None:
    result = evaluate_stream_samples(tuple(_sample(900) for _ in range(SAMPLE_COUNT)))

    assert set(result.as_dict()) == {
        "schemaVersion",
        "status",
        "sampleCount",
        "p50FirstDraftMs",
        "p95FirstDraftMs",
        "terminalFailures",
        "reconciliationMismatches",
        "burstSamples",
    }
    assert "반가워요." not in json.dumps(result.as_dict(), ensure_ascii=False)


def test_fixed_scenarios_are_repeated_ten_times() -> None:
    assert len(SCENARIOS) == 3
    assert all(isinstance(item, tuple) and len(item) == 3 for item in SCENARIOS)


def test_cli_refuses_without_canary_environment(capsys) -> None:
    exit_code = chat_stream_canary.main(["--confirm-live-provider"], environ={})

    assert exit_code == 2
    assert json.loads(capsys.readouterr().err)["errorCode"] == "CANARY_ENVIRONMENT_REQUIRED"


def test_cli_refuses_without_explicit_provider_confirmation(capsys) -> None:
    exit_code = chat_stream_canary.main([], environ={"RQC_DEPLOY_ENV": "canary"})

    assert exit_code == 2
    assert json.loads(capsys.readouterr().err)["errorCode"] == "LIVE_PROVIDER_OPT_IN_REQUIRED"


def test_cli_refusal_does_not_emit_generated_text(capsys) -> None:
    chat_stream_canary.main([], environ={"RQC_DEPLOY_ENV": "canary"})

    output = capsys.readouterr()
    assert "generated" not in output.out + output.err


class _Response:
    def __init__(self, body: bytes, *, chunk_size: int = 7) -> None:
        self.status = 200
        self._body = body
        self._chunk_size = chunk_size
        self._offset = 0
        self.closed = False

    def read(self, _size: int = -1) -> bytes:
        if self._offset >= len(self._body):
            return b""
        end = min(len(self._body), self._offset + self._chunk_size)
        chunk = self._body[self._offset : end]
        self._offset = end
        return chunk

    def close(self) -> None:
        self.closed = True


def _header(request: object, name: str) -> str | None:
    return next(
        (value for key, value in request.header_items() if key.lower() == name.lower()),  # type: ignore[attr-defined]
        None,
    )


def test_run_stream_canary_uses_thirty_fresh_scenarios_and_incremental_sse(
    monkeypatch,
) -> None:
    requests: list[object] = []

    def fake_urlopen(request: object, *, timeout: float) -> _Response:
        del timeout
        requests.append(request)
        path = PurePosixPath(urlsplit(request.full_url).path)  # type: ignore[attr-defined]
        if path.name == "session":
            body = json.loads(request.data.decode("utf-8"))  # type: ignore[attr-defined]
            assert body == {}
            run_id = f"run-{len([item for item in requests if item.full_url.endswith('/session')])}"  # type: ignore[attr-defined]
            return _Response(json.dumps({"runId": run_id}).encode("utf-8"))
        assert path.name == "messages:stream"
        body = json.loads(request.data.decode("utf-8"))  # type: ignore[attr-defined]
        assert set(body) == {"userMessage", "clientMessageId"}
        job_id = body["clientMessageId"]
        stream = "".join(
            (
                _frame("accepted", {"generationJobId": job_id}, event_id="1"),
                _frame("draft_delta", {"draftId": "d1", "seq": 0, "text": "반가워요."}),
                _frame(
                    "output_ready",
                    {"segments": [{"text": "반가워요."}]},
                    event_id="2",
                ),
            )
        )
        return _Response(stream.encode("utf-8"))

    monkeypatch.setattr(stream_canary_module, "urlopen", fake_urlopen)

    result = run_stream_canary(
        base_url="http://canary.example",
        internal_token="internal-token",
    )

    assert result.passed is True
    assert result.sample_count == 30
    assert result.p95_first_draft_ms >= 0
    sessions = [item for item in requests if item.full_url.endswith("/session")]  # type: ignore[attr-defined]
    streams = [item for item in requests if item.full_url.endswith("messages:stream")]  # type: ignore[attr-defined]
    assert len(sessions) == len(streams) == SAMPLE_COUNT
    assert len({_header(item, "X-User-Id") for item in sessions}) == SAMPLE_COUNT
    assert len({_header(item, "Idempotency-Key") for item in sessions}) == SAMPLE_COUNT
    assert len(
        {
            json.loads(item.data.decode("utf-8"))["clientMessageId"]  # type: ignore[attr-defined]
            for item in streams
        }
    ) == SAMPLE_COUNT
    assert [
        json.loads(item.data.decode("utf-8"))["userMessage"]  # type: ignore[attr-defined]
        for item in streams
    ] == [SCENARIOS[index % len(SCENARIOS)][2] for index in range(SAMPLE_COUNT)]
    assert "반가워요." not in json.dumps(result.as_dict(), ensure_ascii=False)
