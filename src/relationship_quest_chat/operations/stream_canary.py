"""Bounded parser, metrics, and HTTP runner for the native dialogue stream canary."""

from __future__ import annotations

import codecs
import json
import secrets
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from math import ceil
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from relationship_quest_chat.operations.canary import CanaryError

SCENARIOS = (
    (
        "han-seoyun",
        "FIRST_MEETING_CAFE",
        "오늘 만나서 반가워요. 요즘 가장 관심 있는 일이 뭐예요?",
    ),
    (
        "wang-dagyeong",
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "여기 자주 와요? 오늘 하루는 어땠어요?",
    ),
    (
        "moon-haewon",
        "MOON_FIRST_MEETING_CAFE",
        "처음 뵙네요. 요즘 즐겁게 하는 일이 있어요?",
    ),
)
SAMPLE_COUNT = 30
MAX_P95_FIRST_DRAFT_MS = 2_000
SCHEMA_VERSION = "rqc-stream-canary-result-v1"
REQUEST_TIMEOUT_SECONDS = 120.0
MAX_JSON_BYTES = 256 * 1024
MAX_SSE_FRAME_BYTES = 64 * 1024
MAX_SSE_STREAM_BYTES = 4 * 1024 * 1024
MAX_LATENCY_MS = 86_400_000
_TERMINAL_EVENTS = frozenset({"output_ready", "failed"})
_DURABLE_EVENTS = frozenset(
    {"accepted", "sentence", "audio", "video", "output_ready", "failed"}
)
_EPHEMERAL_EVENTS = frozenset({"draft_delta", "draft_reset"})
_DURABLE_CONTENT_EVENTS = frozenset({"sentence", "audio", "video"})


class StreamCanaryError(CanaryError):
    """A bounded, non-secret parser or transport failure code."""


@dataclass(frozen=True, slots=True)
class StreamSample:
    first_draft_ms: int
    delta_times_ms: tuple[int, ...]
    draft_text: str
    final_text: str
    terminal_event: str


@dataclass(frozen=True, slots=True)
class StreamCanaryResult:
    sample_count: int
    p50_first_draft_ms: int
    p95_first_draft_ms: int
    terminal_failures: int
    reconciliation_mismatches: int
    burst_samples: int
    passed: bool

    @property
    def status(self) -> str:
        return "passed" if self.passed else "failed"

    def as_dict(self) -> dict[str, object]:
        """Return only bounded metrics; generated text and identifiers never escape."""

        return {
            "schemaVersion": SCHEMA_VERSION,
            "status": self.status,
            "sampleCount": self.sample_count,
            "p50FirstDraftMs": self.p50_first_draft_ms,
            "p95FirstDraftMs": self.p95_first_draft_ms,
            "terminalFailures": self.terminal_failures,
            "reconciliationMismatches": self.reconciliation_mismatches,
            "burstSamples": self.burst_samples,
        }


@dataclass(frozen=True, slots=True)
class _SseFrame:
    event: str
    payload: Mapping[str, object]
    event_id: str | None


def _duplicate_key_rejector(pairs: list[tuple[str, object]]) -> dict[str, object]:
    payload: dict[str, object] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError("duplicate JSON key")
        payload[key] = value
    return payload


def _decode_sse_frame(raw: str | bytes) -> _SseFrame | None:
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise StreamCanaryError("SSE_INVALID") from None
    elif isinstance(raw, str):
        text = raw
    else:
        raise StreamCanaryError("SSE_INVALID")
    if len(text.encode("utf-8")) > MAX_SSE_FRAME_BYTES:
        raise StreamCanaryError("SSE_FRAME_TOO_LARGE")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    event: str | None = None
    event_id: str | None = None
    data: list[str] = []
    for line in text.split("\n"):
        if not line or line.startswith(":"):
            continue
        if line.startswith("event:"):
            if event is not None:
                raise StreamCanaryError("SSE_INVALID")
            event = line.partition(":")[2].lstrip()
        elif line.startswith("id:"):
            if event_id is not None:
                raise StreamCanaryError("SSE_INVALID")
            event_id = line.partition(":")[2].lstrip()
        elif line.startswith("data:"):
            data.append(line.partition(":")[2].lstrip())
        elif line.startswith("retry:"):
            continue
        else:
            raise StreamCanaryError("SSE_INVALID")
    if event is None:
        return None
    if event not in _DURABLE_EVENTS and event not in {"draft_delta", "draft_reset"}:
        raise StreamCanaryError("SSE_INVALID")
    if not data:
        raise StreamCanaryError("SSE_INVALID")
    try:
        payload = json.loads("\n".join(data), object_pairs_hook=_duplicate_key_rejector)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        raise StreamCanaryError("SSE_INVALID") from None
    if not isinstance(payload, dict):
        raise StreamCanaryError("SSE_INVALID")
    return _SseFrame(event=event, payload=payload, event_id=event_id)


def _required_text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise StreamCanaryError("SSE_INVALID")
    return value


def _event_identity(
    payload: Mapping[str, object],
    *,
    expected_job_id: str | None,
    expected_run_id: str | None,
    expected_turn_no: int | None,
) -> tuple[str, str, int]:
    job_id = payload.get("generationJobId")
    run_id = payload.get("runId")
    turn_no = payload.get("turnNo")
    if (
        not isinstance(job_id, str)
        or not job_id.strip()
        or not isinstance(run_id, str)
        or not run_id.strip()
        or type(turn_no) is not int
        or turn_no < 1
    ):
        raise StreamCanaryError("SSE_IDENTITY_INVALID")
    if expected_job_id is not None and job_id != expected_job_id:
        raise StreamCanaryError("SSE_JOB_MISMATCH")
    if expected_run_id is not None and run_id != expected_run_id:
        raise StreamCanaryError("SSE_RUN_MISMATCH")
    if expected_turn_no is not None and turn_no != expected_turn_no:
        raise StreamCanaryError("SSE_TURN_MISMATCH")
    return job_id, run_id, turn_no


def _segments_text(payload: Mapping[str, object]) -> str:
    segments = payload.get("segments")
    if not isinstance(segments, list) or not segments:
        raise StreamCanaryError("FINAL_SEGMENTS_INVALID")
    text_values: list[str] = []
    for segment in segments:
        if not isinstance(segment, Mapping):
            raise StreamCanaryError("FINAL_SEGMENTS_INVALID")
        text = segment.get("text")
        if not isinstance(text, str) or not text:
            raise StreamCanaryError("FINAL_SEGMENTS_INVALID")
        text_values.append(text)
    return " ".join(text_values)


def _elapsed_value(elapsed_ms: Callable[[], int]) -> int:
    value = elapsed_ms()
    if type(value) is not int or not 0 <= value <= MAX_LATENCY_MS:
        raise StreamCanaryError("LATENCY_INVALID")
    return value


def _frame_chunks(frames: Iterable[str | bytes]) -> Iterable[str | bytes]:
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    pending_cr = False

    def append_text(text: str) -> None:
        nonlocal buffer, pending_cr
        if pending_cr and text:
            if text.startswith("\n"):
                text = text[1:]
            buffer += "\n"
            pending_cr = False
        if text.endswith("\r"):
            text = text[:-1]
            pending_cr = True
        buffer += text.replace("\r\n", "\n").replace("\r", "\n")
        if len(buffer.encode("utf-8")) > MAX_SSE_FRAME_BYTES:
            raise StreamCanaryError("SSE_FRAME_TOO_LARGE")

    for chunk in frames:
        if isinstance(chunk, bytes):
            try:
                chunk_text = decoder.decode(chunk, final=False)
            except UnicodeDecodeError:
                raise StreamCanaryError("SSE_INVALID") from None
        elif isinstance(chunk, str):
            chunk_text = chunk
        else:
            raise StreamCanaryError("SSE_INVALID")
        append_text(chunk_text)
        boundary = buffer.find("\n\n")
        while boundary >= 0:
            yield buffer[:boundary]
            buffer = buffer[boundary + 2 :]
            boundary = buffer.find("\n\n")
    try:
        tail = decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        raise StreamCanaryError("SSE_INVALID") from None
    append_text(tail)
    if pending_cr:
        buffer += "\n"
        pending_cr = False
        if len(buffer.encode("utf-8")) > MAX_SSE_FRAME_BYTES:
            raise StreamCanaryError("SSE_FRAME_TOO_LARGE")
    boundary = buffer.find("\n\n")
    while boundary >= 0:
        yield buffer[:boundary]
        buffer = buffer[boundary + 2 :]
        boundary = buffer.find("\n\n")
    del buffer


def consume_stream(
    frames: Iterable[str | bytes], *, elapsed_ms: Callable[[], int], run_id: str | None = None
) -> StreamSample:
    """Consume one incremental SSE stream and stop only at a terminal event."""

    accepted = False
    job_id: str | None = None
    draft_id: str | None = None
    next_seq = 0
    draft_parts: list[str] = []
    delta_times: list[int] = []
    first_draft_ms: int | None = None
    durable_event_id: int | None = None
    content_phase = False

    for raw_frame in _frame_chunks(frames):
        frame = _decode_sse_frame(raw_frame)
        if frame is None:
            continue
        observed_ms = _elapsed_value(elapsed_ms)
        event = frame.event
        payload = frame.payload
        if event in _DURABLE_EVENTS:
            event_id = frame.event_id
            if (
                event_id is None
                or not event_id.isascii()
                or not event_id.isdecimal()
            ):
                raise StreamCanaryError("SSE_DURABLE_ID_INVALID")
            parsed_event_id = int(event_id)
            if durable_event_id is not None and parsed_event_id <= durable_event_id:
                raise StreamCanaryError("SSE_DURABLE_ID_INVALID")
            durable_event_id = parsed_event_id
        elif event in _EPHEMERAL_EVENTS and frame.event_id is not None:
            raise StreamCanaryError("SSE_DURABLE_ID_INVALID")
        if not accepted:
            if event != "accepted":
                raise StreamCanaryError("ACCEPTED_EVENT_MISSING")
            job_id, stream_run_id, turn_no = _event_identity(
                payload,
                expected_job_id=None,
                expected_run_id=run_id,
                expected_turn_no=None,
            )
            accepted = True
            continue
        assert job_id is not None
        assert stream_run_id is not None
        assert turn_no is not None
        if event == "accepted":
            raise StreamCanaryError("SSE_INVALID")
        _event_identity(
            payload,
            expected_job_id=job_id,
            expected_run_id=stream_run_id,
            expected_turn_no=turn_no,
        )
        if event == "draft_delta":
            if content_phase:
                raise StreamCanaryError("SSE_PHASE_ORDER_INVALID")
            current_draft_id = _required_text(payload, "draftId")
            seq = payload.get("seq")
            text = payload.get("text")
            if type(seq) is not int or seq < 0 or not isinstance(text, str) or not text:
                raise StreamCanaryError("DRAFT_SEQUENCE_INVALID")
            if draft_id is None:
                if seq != 0:
                    raise StreamCanaryError("DRAFT_SEQUENCE_INVALID")
                draft_id = current_draft_id
                next_seq = 0
            elif current_draft_id != draft_id:
                raise StreamCanaryError("DRAFT_ID_CHANGED")
            if seq != next_seq:
                raise StreamCanaryError("DRAFT_SEQUENCE_INVALID")
            draft_parts.append(text)
            delta_times.append(observed_ms)
            if first_draft_ms is None:
                first_draft_ms = observed_ms
            next_seq += 1
            continue
        if event == "draft_reset":
            if content_phase:
                raise StreamCanaryError("SSE_PHASE_ORDER_INVALID")
            raise StreamCanaryError("DRAFT_RESET_RECEIVED")
        if event in _DURABLE_CONTENT_EVENTS:
            content_phase = True
            continue
        if event == "output_ready":
            return StreamSample(
                first_draft_ms=0 if first_draft_ms is None else first_draft_ms,
                delta_times_ms=tuple(delta_times),
                draft_text="".join(draft_parts),
                final_text=_segments_text(payload),
                terminal_event=event,
            )
        if event == "failed":
            return StreamSample(
                first_draft_ms=0 if first_draft_ms is None else first_draft_ms,
                delta_times_ms=tuple(delta_times),
                draft_text="".join(draft_parts),
                final_text="",
                terminal_event=event,
            )
        raise StreamCanaryError("SSE_INVALID")
    raise StreamCanaryError("SSE_TERMINAL_EVENT_MISSING")


def _nearest_rank(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(1, ceil(percentile * len(ordered)))
    return ordered[rank - 1]


def evaluate_stream_samples(samples: Iterable[StreamSample]) -> StreamCanaryResult:
    """Evaluate exactly the fixed canary gates over all supplied samples."""

    values = tuple(samples)
    latencies = [sample.first_draft_ms for sample in values]
    terminal_failures = sum(sample.terminal_event == "failed" for sample in values)
    reconciliation_mismatches = sum(
        sample.terminal_event == "output_ready" and sample.draft_text != sample.final_text
        for sample in values
    )
    burst_samples = sum(
        len(sample.delta_times_ms) >= 2 and len(set(sample.delta_times_ms)) == 1
        for sample in values
    )
    invalid_terminal = any(sample.terminal_event not in _TERMINAL_EVENTS for sample in values)
    missing_first_draft = any(not sample.delta_times_ms for sample in values)
    p50 = _nearest_rank(latencies, 0.50)
    p95 = _nearest_rank(latencies, 0.95)
    passed = (
        len(values) == SAMPLE_COUNT
        and not invalid_terminal
        and not missing_first_draft
        and terminal_failures == 0
        and reconciliation_mismatches == 0
        and burst_samples == 0
        and p95 <= MAX_P95_FIRST_DRAFT_MS
    )
    return StreamCanaryResult(
        sample_count=len(values),
        p50_first_draft_ms=p50,
        p95_first_draft_ms=p95,
        terminal_failures=terminal_failures,
        reconciliation_mismatches=reconciliation_mismatches,
        burst_samples=burst_samples,
        passed=passed,
    )


def _validate_base_url(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        raise StreamCanaryError("BASE_URL_INVALID")
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise StreamCanaryError("BASE_URL_INVALID")
    return base_url.rstrip("/")


def _validate_token(internal_token: str) -> str:
    if not isinstance(internal_token, str) or not internal_token.strip():
        raise StreamCanaryError("INTERNAL_TOKEN_REQUIRED")
    return internal_token


def _response_status(response: object) -> int | None:
    status = getattr(response, "status", None)
    if type(status) is int:
        return status
    getcode = getattr(response, "getcode", None)
    value = getcode() if callable(getcode) else None
    return value if type(value) is int else None


def _response_header(response: object, name: str) -> str | None:
    getheader = getattr(response, "getheader", None)
    if callable(getheader):
        try:
            value = getheader(name)
        except Exception:  # noqa: BLE001 - malformed transport metadata is bounded below
            value = None
        if isinstance(value, str):
            return value
    headers = getattr(response, "headers", None)
    getter = getattr(headers, "get", None)
    if callable(getter):
        try:
            value = getter(name)
        except Exception:  # noqa: BLE001 - malformed transport metadata is bounded below
            value = None
        if isinstance(value, str):
            return value
    items = getattr(headers, "items", None)
    if callable(items):
        try:
            for key, value in items():
                if isinstance(key, str) and key.lower() == name.lower():
                    return value if isinstance(value, str) else None
        except Exception:  # noqa: BLE001 - malformed transport metadata is bounded below
            return None
    return None


def _require_event_stream_media_type(response: object) -> None:
    content_type = _response_header(response, "Content-Type")
    if content_type is None or content_type.split(";", 1)[0].strip().lower() != "text/event-stream":
        raise StreamCanaryError("SSE_MEDIA_TYPE_INVALID")


def _open(request: Request):
    try:
        return urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS)  # noqa: S310
    except HTTPError as exc:
        try:
            exc.close()
        except Exception:  # noqa: BLE001 - close is best effort after classification
            pass
        raise StreamCanaryError("HTTP_5XX" if exc.code >= 500 else "HTTP_ERROR") from None
    except (URLError, TimeoutError, OSError):
        raise StreamCanaryError("HTTP_UNREACHABLE") from None


def _request(
    base_url: str,
    method: str,
    path: str,
    *,
    internal_token: str,
    user_id: str,
    body: Mapping[str, object] | None = None,
    idempotency_key: str | None = None,
    accept: str = "application/json",
) -> Request:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(f"{base_url}{path}", data=data, method=method)
    request.add_header("Accept", accept)
    request.add_header("X-RQC-Internal-Token", internal_token)
    request.add_header("X-User-Id", user_id)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if idempotency_key is not None:
        request.add_header("Idempotency-Key", idempotency_key)
    return request


def _read_response(response: object, *, max_bytes: int) -> bytes:
    read = getattr(response, "read", None)
    if not callable(read):
        raise StreamCanaryError("RESPONSE_INVALID")
    chunks: list[bytes] = []
    total = 0
    while True:
        try:
            chunk = read(min(4096, max_bytes + 1 - total))
        except Exception:  # noqa: BLE001 - transport details must never escape the canary
            raise StreamCanaryError("RESPONSE_READ_FAILED") from None
        if not isinstance(chunk, bytes):
            raise StreamCanaryError("RESPONSE_INVALID")
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise StreamCanaryError("RESPONSE_TOO_LARGE")


def _open_session(
    base_url: str,
    internal_token: str,
    *,
    character: str,
    chapter: str,
    user_id: str,
    idempotency_key: str,
) -> str:
    path = (
        f"/v1/me/characters/{quote(character, safe='')}/chapters/"
        f"{quote(chapter, safe='')}/session"
    )
    response = _open(
        _request(
            base_url,
            "POST",
            path,
            internal_token=internal_token,
            user_id=user_id,
            body={},
            idempotency_key=idempotency_key,
        )
    )
    try:
        if _response_status(response) != 200:
            raise StreamCanaryError("HTTP_STATUS_UNEXPECTED")
        try:
            body = json.loads(_read_response(response, max_bytes=MAX_JSON_BYTES))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
            raise StreamCanaryError("RESPONSE_JSON_INVALID") from None
        if not isinstance(body, dict):
            raise StreamCanaryError("RESPONSE_SHAPE_INVALID")
        run_id = body.get("runId")
        if not isinstance(run_id, str) or not run_id:
            raise StreamCanaryError("SESSION_RESPONSE_INVALID")
        return run_id
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - close is best effort after sample accounting
                pass


def _stream_sample(
    base_url: str,
    internal_token: str,
    *,
    run_id: str,
    user_id: str,
    client_message_id: str,
    message: str,
    clock: Callable[[], float],
) -> StreamSample:
    path = f"/v1/runs/{quote(run_id, safe='')}/messages:stream"
    request = _request(
        base_url,
        "POST",
        path,
        internal_token=internal_token,
        user_id=user_id,
        body={"userMessage": message, "clientMessageId": client_message_id},
        accept="text/event-stream",
    )
    started = clock()
    response = _open(request)
    try:
        if _response_status(response) != 200:
            raise StreamCanaryError("HTTP_STATUS_UNEXPECTED")
        _require_event_stream_media_type(response)

        def elapsed_ms() -> int:
            elapsed = round((clock() - started) * 1000)
            return max(0, min(MAX_LATENCY_MS, elapsed))

        return consume_stream(_response_chunks(response), elapsed_ms=elapsed_ms, run_id=run_id)
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - close is best effort after sample accounting
                pass


def _response_chunks(response: object) -> Iterable[bytes]:
    # HTTPResponse.read1 performs at most one underlying read, preserving the
    # arrival boundary needed for TTFT and burst timing. Keep read(4096) as a
    # bounded compatibility fallback for response doubles without read1.
    read1 = getattr(response, "read1", None)
    read = read1 if callable(read1) else getattr(response, "read", None)
    if not callable(read):
        raise StreamCanaryError("RESPONSE_INVALID")
    total = 0
    while True:
        try:
            chunk = read(4096)
        except Exception:  # noqa: BLE001 - transport details must never escape the canary
            raise StreamCanaryError("SSE_READ_FAILED") from None
        if not isinstance(chunk, bytes):
            raise StreamCanaryError("SSE_INVALID")
        if not chunk:
            return
        total += len(chunk)
        if total > MAX_SSE_STREAM_BYTES:
            raise StreamCanaryError("SSE_STREAM_TOO_LARGE")
        yield chunk


def run_stream_canary(
    *,
    base_url: str,
    internal_token: str,
    clock: Callable[[], float] = time.monotonic,
) -> StreamCanaryResult:
    """Run ten cycles of the three fixed scenarios and return bounded gate metrics."""

    resolved_base_url = _validate_base_url(base_url)
    resolved_token = _validate_token(internal_token)
    nonce = secrets.token_hex(8)
    samples: list[StreamSample] = []

    def failed_sample() -> StreamSample:
        return StreamSample(
            first_draft_ms=0,
            delta_times_ms=(),
            draft_text="",
            final_text="",
            terminal_event="failed",
        )

    for index in range(SAMPLE_COUNT):
        scenario = SCENARIOS[index % len(SCENARIOS)]
        character, chapter, message = scenario
        user_id = f"stream-canary-{nonce}-user-{index + 1:02d}"
        session_key = f"stream-canary-{nonce}-session-{index + 1:02d}"
        client_message_id = f"stream-canary-{nonce}-message-{index + 1:02d}"
        try:
            run_id = _open_session(
                resolved_base_url,
                resolved_token,
                character=character,
                chapter=chapter,
                user_id=user_id,
                idempotency_key=session_key,
            )
            samples.append(
                _stream_sample(
                    resolved_base_url,
                    resolved_token,
                    run_id=run_id,
                    user_id=user_id,
                    client_message_id=client_message_id,
                    message=message,
                    clock=clock,
                )
            )
        except StreamCanaryError:
            samples.append(failed_sample())
        except Exception:  # noqa: BLE001 - each planned attempt must remain accounted for
            samples.append(failed_sample())
    return evaluate_stream_samples(samples)


__all__ = [
    "MAX_P95_FIRST_DRAFT_MS",
    "SAMPLE_COUNT",
    "SCENARIOS",
    "StreamCanaryError",
    "StreamCanaryResult",
    "StreamSample",
    "consume_stream",
    "evaluate_stream_samples",
    "run_stream_canary",
]
