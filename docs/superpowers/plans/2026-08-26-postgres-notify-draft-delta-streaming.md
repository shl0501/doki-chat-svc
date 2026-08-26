# PostgreSQL NOTIFY Draft Delta Streaming Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** provider의 plain-text delta를 PostgreSQL `LISTEN/NOTIFY`를 거쳐 신규 POST SSE에 즉시 전달하면서, 기존 durable generation event와 GET 재접속 계약을 유지한다.

**Architecture:** generation worker는 transport-neutral `DraftEventPublisher` port에 ephemeral draft event를 발행하고, PostgreSQL adapter가 고정 channel에 `pg_notify()`를 실행한다. API 인스턴스마다 하나인 async LISTEN 연결이 event를 인메모리 subscriber hub로 fan-out하며, 신규 `POST /messages:stream`은 live draft queue와 기존 durable event polling을 합쳐 SSE를 반환한다. 연결이 끊기거나 live transport가 유실되면 draft를 폐기하고 기존 `GET /events`가 최종 결과를 복구한다.

**Tech Stack:** Python 3.12, FastAPI/Starlette `StreamingResponse`, psycopg 3 async notifications, SQLAlchemy 2 sync engine, pytest, PostgreSQL SSE transport

**Spec:** `docs/superpowers/specs/2026-08-26-postgres-notify-draft-delta-streaming-design.md`

## Global Constraints

- Python 버전은 `>=3.12,<3.13`을 유지하고 신규 dependency를 추가하지 않는다.
- PostgreSQL channel은 고정 문자열 `rqc_draft_events_v1`을 사용한다.
- transport payload schema는 `rqc-draft-event-v1`을 사용한다.
- 직렬화된 UTF-8 NOTIFY payload는 7,000 bytes 이하로 제한한다.
- API 인스턴스마다 LISTEN 전용 연결을 정확히 하나만 유지한다.
- SSE 연결당 subscriber queue 크기는 128개 event로 고정한다.
- `draft_delta`와 `draft_reset`은 DB에 INSERT하지 않으며 SSE `id`도 부여하지 않는다.
- `accepted`, `sentence`, `audio`, `video`, `output_ready`, `failed`만 기존 generation event table에 저장하고 숫자형 SSE `id`를 유지한다.
- 신규 최초 연결은 `POST /v1/runs/{run_id}/messages:stream`의 200 `text/event-stream` 응답을 사용한다.
- 재접속은 기존 `GET /v1/runs/{run_id}/events`와 숫자형 `Last-Event-ID`를 사용한다.
- 기존 `POST /messages` 202 JSON과 `GET /events` durable SSE의 동작을 변경하지 않는다.
- 현재 0.25초 durable polling 주기를 0.05초로 낮추지 않는다.
- live stream disconnect나 NOTIFY 실패가 generation job을 취소하거나 실패시키지 않는다.
- `output_ready` 또는 `failed` 뒤에는 같은 job의 draft event를 전달하지 않는다.
- raw user text, generated delta, PostgreSQL DSN을 로그와 error response에 기록하지 않는다.
- plain-text writer 경로에서만 user-visible delta를 발행한다. legacy structured JSON writer 경로는 raw JSON을 발행하지 않고 durable final만 제공한다.
- 이 PR에는 Redis adapter, generation cancel API, output safety classifier 변경, TTS/VOD 계약 변경, DB migration을 포함하지 않는다.

## File Structure

| File | Responsibility |
|---|---|
| `src/relationship_quest_chat/domain/draft_stream.py` | draft event의 transport-neutral immutable model과 JSON wire codec를 소유한다. |
| `src/relationship_quest_chat/ports/draft_events.py` | worker가 사용하는 `DraftEventPublisher` protocol을 소유한다. |
| `src/relationship_quest_chat/chat_generation_worker/draft_stream.py` | draft ID, seq, 7,000-byte 분할, publish 실패 격리를 소유한다. |
| `src/relationship_quest_chat/adapters/draft_stream/postgres.py` | PostgreSQL publisher와 async LISTEN/reconnect adapter를 소유한다. |
| `src/relationship_quest_chat/adapters/http/draft_stream.py` | API-local subscriber registry, bounded queue, gap 전환을 소유한다. |
| `src/relationship_quest_chat/adapters/http/generation_sse.py` | durable SSE encoding과 live/durable stream 병합을 소유한다. |
| `src/relationship_quest_chat/application/chapter_generation.py` | plain-text provider delta callback을 application 경계 밖으로 노출한다. |
| `src/relationship_quest_chat/chat_generation_worker/dialogue.py` | pipeline의 delta callback을 worker로 전달한다. |
| `src/relationship_quest_chat/chat_generation_worker/loop.py` | generation 시도별 emitter와 retry/output-rejected reset을 조정한다. |
| `src/relationship_quest_chat/chat_generation_worker/__main__.py` | PostgreSQL publisher를 production worker에 주입한다. |
| `src/relationship_quest_chat/adapters/http/app.py` | listener lifespan, 신규 POST route, 기존 GET route assembly를 소유한다. |
| `src/relationship_quest_chat/operations/events.py` | draft streaming용 bounded operational event를 허용한다. |
| `src/relationship_quest_chat/operations/snapshot.py` | PostgreSQL notification queue usage를 internal snapshot에 추가한다. |
| `tests/test_draft_stream.py` | event codec, emitter 분할·seq·실패 격리를 검증한다. |
| `tests/test_postgres_draft_stream.py` | PostgreSQL publisher/listener unit 및 live PostgreSQL integration을 검증한다. |
| `tests/test_draft_stream_hub.py` | listener 단일성, fan-out, overflow, disconnect를 검증한다. |
| `tests/test_async_turn_output_api.py` | POST SSE와 기존 GET recovery의 HTTP 계약을 검증한다. |
| `docs/deployment/chat-svc-draft-streaming-client-qa.md` | 클라이언트 개발자가 사용할 Q&A와 상태 전이 예제를 제공한다. |

---

### Task 1: Draft Event Contract and Delta Emitter

**Files:**
- Create: `src/relationship_quest_chat/domain/draft_stream.py`
- Create: `src/relationship_quest_chat/ports/draft_events.py`
- Create: `src/relationship_quest_chat/chat_generation_worker/draft_stream.py`
- Create: `tests/test_draft_stream.py`

**Interfaces:**
- Consumes: 표준 라이브러리 `dataclasses`, `enum.StrEnum`, `json`, `time`, `uuid`만 사용한다.
- Produces: `DraftDelta`, `DraftReset`, `DraftResetReason`, `DraftEvent`, `encode_draft_event(event) -> str`, `decode_draft_event(raw) -> DraftEvent`, `DraftEventPublisher.publish(event) -> None`, `DraftDeltaEmitter.emit(text) -> None`, `DraftDeltaEmitter.reset(reason) -> None`, `DraftDeltaEmitter.has_published`를 이후 task에 제공한다.

- [ ] **Step 1: Write failing event codec tests**

`tests/test_draft_stream.py`에 exact wire shape, strict validation, Unicode round-trip을 먼저 고정한다.

```python
from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.draft_stream import (
    DraftDelta,
    DraftReset,
    DraftResetReason,
    decode_draft_event,
    encode_draft_event,
)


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
```

- [ ] **Step 2: Run the codec tests and confirm the missing module failure**

Run:

```bash
uv run pytest -q tests/test_draft_stream.py
```

Expected: collection fails with `ModuleNotFoundError: relationship_quest_chat.domain.draft_stream`.

- [ ] **Step 3: Implement immutable event models and a strict codec**

`src/relationship_quest_chat/domain/draft_stream.py`에 다음 public contract를 구현한다. Decoder는 JSON object와 exact schema/event token을 검사하고, bool을 int로 허용하지 않으며, error에는 raw payload를 넣지 않는다.

```python
from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias

DRAFT_EVENT_SCHEMA_VERSION = "rqc-draft-event-v1"
DRAFT_NOTIFY_CHANNEL = "rqc_draft_events_v1"
MAX_DRAFT_NOTIFY_PAYLOAD_BYTES = 7_000


class DraftResetReason(StrEnum):
    GENERATION_RETRY = "GENERATION_RETRY"
    WORKER_RECLAIMED = "WORKER_RECLAIMED"
    STREAM_GAP = "STREAM_GAP"
    OUTPUT_REJECTED = "OUTPUT_REJECTED"


@dataclass(frozen=True, slots=True)
class DraftDelta:
    generation_job_id: str
    run_id: str
    turn_no: int
    draft_id: str
    seq: int
    text: str
    published_at_unix_ms: int


@dataclass(frozen=True, slots=True)
class DraftReset:
    generation_job_id: str
    run_id: str
    turn_no: int
    discarded_draft_id: str
    reason_code: DraftResetReason
    published_at_unix_ms: int


DraftEvent: TypeAlias = DraftDelta | DraftReset
```

각 dataclass의 `__post_init__()`은 ID의 strip 결과가 비어 있지 않은지, `turn_no >= 1`, `seq >= 0`, delta text가 비어 있지 않은지, timestamp가 음수가 아닌지 검사한다. `encode_draft_event()`는 `ensure_ascii=False`, `separators=(",", ":")`를 사용한다. `decode_draft_event()`는 exception chain과 raw JSON을 노출하지 않고 `ValueError("invalid draft event payload") from None`으로 정규화한다.

- [ ] **Step 4: Add the publisher port**

`src/relationship_quest_chat/ports/draft_events.py`를 다음처럼 작성한다.

```python
from __future__ import annotations

from typing import Protocol

from relationship_quest_chat.domain.draft_stream import DraftEvent


class DraftEventPublisher(Protocol):
    def publish(self, event: DraftEvent) -> None: ...
```

- [ ] **Step 5: Write failing emitter tests for immediate publish, byte splitting, seq, reset, and failure isolation**

`tests/test_draft_stream.py`에 다음 test double과 assertions를 추가한다.

```python
from dataclasses import dataclass, field

from relationship_quest_chat.chat_generation_worker.draft_stream import DraftDeltaEmitter
from relationship_quest_chat.domain.draft_stream import DraftEvent
from relationship_quest_chat.domain.turn_output import GenerationJob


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
```

- [ ] **Step 6: Run emitter tests and confirm the missing class failure**

Run:

```bash
uv run pytest -q tests/test_draft_stream.py
```

Expected: codec tests pass and emitter tests fail because `DraftDeltaEmitter` is not defined.

- [ ] **Step 7: Implement `DraftDeltaEmitter` with byte-bounded Unicode splitting**

`src/relationship_quest_chat/chat_generation_worker/draft_stream.py`에 emitter를 작성한다. `emit()`은 빈 delta를 무시하고, 다음 event가 byte limit 안에 들어올 때까지 Unicode code point 기준 binary search로 가장 긴 prefix를 찾는다. 한 문자도 limit에 들어오지 않으면 configuration error로 publish를 disable한다.

```python
class DraftDeltaEmitter:
    def __init__(
        self,
        job: GenerationJob,
        publisher: DraftEventPublisher,
        *,
        max_payload_bytes: int = MAX_DRAFT_NOTIFY_PAYLOAD_BYTES,
        draft_id_factory: Callable[[], str] = lambda: f"draft_{uuid4().hex}",
        clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        on_publish_failure: Callable[[Exception], None] | None = None,
    ) -> None:
        self.draft_id = draft_id_factory()
        self.enabled = True
        self._job = job
        self._publisher = publisher
        self._max_payload_bytes = max_payload_bytes
        self._clock_ms = clock_ms
        self._on_publish_failure = on_publish_failure
        self._next_seq = 0
        self._published = False

    @property
    def has_published(self) -> bool:
        return self._published

    def emit(self, text: str) -> None:
        remaining = text
        while self.enabled and remaining:
            prefix = self._largest_fitting_prefix(remaining)
            if not prefix:
                self._disable(ValueError("draft payload limit is too small"))
                return
            event = self._delta(prefix)
            if not self._publish(event):
                return
            self._published = True
            self._next_seq += 1
            remaining = remaining[len(prefix):]

    def reset(self, reason: DraftResetReason) -> None:
        if not self.enabled or not self._published:
            return
        self._publish(
            DraftReset(
                generation_job_id=self._job.job_id,
                run_id=self._job.run_id,
                turn_no=self._job.turn_no,
                discarded_draft_id=self.draft_id,
                reason_code=reason,
                published_at_unix_ms=self._clock_ms(),
            )
        )
```

`_largest_fitting_prefix()`는 candidate `DraftDelta`를 `encode_draft_event()`로 직렬화하여 실제 UTF-8 bytes를 측정한다. `_publish()`는 모든 `Exception`을 잡고 `_disable()`을 한 번만 호출하며 exception message를 자체적으로 로그하지 않는다.

- [ ] **Step 8: Run the unit tests**

Run:

```bash
uv run pytest -q tests/test_draft_stream.py
uv run ruff check src/relationship_quest_chat/domain/draft_stream.py \
  src/relationship_quest_chat/ports/draft_events.py \
  src/relationship_quest_chat/chat_generation_worker/draft_stream.py \
  tests/test_draft_stream.py
```

Expected: all tests and lint checks pass.

- [ ] **Step 9: Commit the event contract**

```bash
git add src/relationship_quest_chat/domain/draft_stream.py \
  src/relationship_quest_chat/ports/draft_events.py \
  src/relationship_quest_chat/chat_generation_worker/draft_stream.py \
  tests/test_draft_stream.py
git commit -m "feat: define ephemeral draft stream events"
```

### Task 2: PostgreSQL NOTIFY Publisher

**Files:**
- Create: `src/relationship_quest_chat/adapters/draft_stream/__init__.py`
- Create: `src/relationship_quest_chat/adapters/draft_stream/postgres.py`
- Create: `tests/test_postgres_draft_stream.py`

**Interfaces:**
- Consumes: Task 1의 `DraftEvent`, `encode_draft_event()`, `DRAFT_NOTIFY_CHANNEL`, `MAX_DRAFT_NOTIFY_PAYLOAD_BYTES`를 사용한다.
- Produces: `PostgresDraftEventPublisher(engine: sa.Engine).publish(event: DraftEvent) -> None`를 worker assembly에 제공한다.

- [ ] **Step 1: Write a failing publisher unit test**

`tests/test_postgres_draft_stream.py`에 SQL, autocommit, bound parameters를 고정한다.

```python
from unittest.mock import MagicMock

import sqlalchemy as sa

from relationship_quest_chat.adapters.draft_stream.postgres import (
    PostgresDraftEventPublisher,
)
from relationship_quest_chat.domain.draft_stream import DraftDelta


def _delta() -> DraftDelta:
    return DraftDelta(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=1,
        draft_id="draft_a",
        seq=0,
        text="안녕",
        published_at_unix_ms=1_000,
    )


def test_publisher_executes_bound_pg_notify_in_autocommit() -> None:
    connection = MagicMock()
    configured = MagicMock()
    configured.__enter__.return_value = configured
    configured.__exit__.return_value = None
    connection.execution_options.return_value = configured
    checkout = MagicMock()
    checkout.__enter__.return_value = connection
    checkout.__exit__.return_value = None
    engine = MagicMock(spec=sa.Engine)
    engine.connect.return_value = checkout

    PostgresDraftEventPublisher(engine).publish(_delta())

    connection.execution_options.assert_called_once_with(isolation_level="AUTOCOMMIT")
    statement, parameters = configured.execute.call_args.args
    assert str(statement) == "SELECT pg_notify(:channel, :payload)"
    assert parameters["channel"] == "rqc_draft_events_v1"
    assert '"event":"draft_delta"' in parameters["payload"]
```

- [ ] **Step 2: Run the publisher test and confirm it fails**

Run:

```bash
uv run pytest -q tests/test_postgres_draft_stream.py::test_publisher_executes_bound_pg_notify_in_autocommit
```

Expected: import fails because the PostgreSQL draft adapter does not exist.

- [ ] **Step 3: Implement the publisher**

`src/relationship_quest_chat/adapters/draft_stream/postgres.py`에 다음 publisher를 구현한다.

```python
class PostgresDraftEventPublisher:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine

    def publish(self, event: DraftEvent) -> None:
        payload = encode_draft_event(event)
        if len(payload.encode("utf-8")) > MAX_DRAFT_NOTIFY_PAYLOAD_BYTES:
            raise ValueError("draft event exceeds PostgreSQL NOTIFY payload limit")
        with self._engine.connect() as checked_out:
            with checked_out.execution_options(isolation_level="AUTOCOMMIT") as connection:
                connection.execute(
                    sa.text("SELECT pg_notify(:channel, :payload)"),
                    {"channel": DRAFT_NOTIFY_CHANNEL, "payload": payload},
                )
```

SQL text에는 payload나 channel을 보간하지 않는다. publisher는 exception을 변환하지 않으며, Task 1 emitter가 generation 경계에서 실패를 격리한다.

- [ ] **Step 4: Add a live PostgreSQL publisher integration test**

같은 test file에 `pg_clean` engine URL로 별도 psycopg LISTEN connection을 열고 publisher가 실제 notification을 보내는지 검증한다. timeout은 2초로 제한한다.

```python
import psycopg
from psycopg import sql

from relationship_quest_chat.domain.draft_stream import decode_draft_event


@pytest.mark.pg
def test_postgres_publisher_delivers_without_inserting_a_generation_event(pg_clean) -> None:
    dsn = pg_clean.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute(sql.SQL("LISTEN {};").format(sql.Identifier("rqc_draft_events_v1")))

        PostgresDraftEventPublisher(pg_clean).publish(_delta())

        received = next(listener.notifies(timeout=2.0, stop_after=1))
    assert decode_draft_event(received.payload) == _delta()
```

이 test는 migration이나 table INSERT를 사용하지 않는다. test 이름은 transport가 durable event repository를 사용하지 않는다는 결정을 명시한다.

- [ ] **Step 5: Run unit and PostgreSQL integration tests**

Run:

```bash
uv run pytest -q tests/test_postgres_draft_stream.py
```

Expected: PostgreSQL fixture가 있으면 unit과 integration이 모두 pass하고, DB URL이 없으면 unit은 pass하며 `pg` test만 skip한다.

- [ ] **Step 6: Commit the publisher**

```bash
git add src/relationship_quest_chat/adapters/draft_stream tests/test_postgres_draft_stream.py
git commit -m "feat: publish draft deltas with postgres notify"
```

### Task 3: Plain-Text Delta Plumbing and Worker Retry Semantics

**Files:**
- Modify: `src/relationship_quest_chat/ports/turn_output.py:73-80`
- Modify: `src/relationship_quest_chat/application/chapter_generation.py:310-430`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py:65-115`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py:80-560`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py:82-125`
- Modify: `tests/test_split_generation.py`
- Modify: `tests/test_chat_generation_worker.py`
- Modify: `tests/test_chat_generation_worker_main.py`

**Interfaces:**
- Consumes: Task 1의 `DraftDeltaEmitter`, `DraftEventPublisher`, `DraftResetReason`와 Task 2의 `PostgresDraftEventPublisher`를 사용한다.
- Produces: `TextGenerator.generate(job, *, on_sentence=None, on_text_delta=None)`, `PipelineTextGenerator.generate(..., on_text_delta=None)`, `GenerationWorker(..., draft_publisher=None)`를 제공한다.

- [ ] **Step 1: Write a failing application-level delta forwarding test**

`tests/test_split_generation.py`의 plain-text writer test 근처에 provider chunks가 문장 stream과 별도로 그대로 전달되는지 검증한다.

```python
def test_plain_text_dialogue_forwards_each_provider_delta_before_final_validation() -> None:
    text = "안녕하세요. 반가워요."
    client = StubTextAuthorClient([text], delta_chunks=3)
    pipeline = _text_bundle_pipeline(dialogue_client=client)
    deltas: list[str] = []

    generated = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=_first_meeting_dialogue_input(),
        on_text_delta=deltas.append,
    )

    step = max(1, len(text) // 3)
    assert deltas == [text[start : start + step] for start in range(0, len(text), step)]
    assert generated.dialogue == text
```

- [ ] **Step 2: Run the application test and confirm the unexpected keyword failure**

Run:

```bash
uv run pytest -q tests/test_split_generation.py -k plain_text_dialogue_forwards_each_provider_delta
```

Expected: `generate_dialogue()`가 `on_text_delta`를 받지 않아 fail한다.

- [ ] **Step 3: Expose only plain-text provider deltas**

`ChapterModelPipeline.generate_dialogue()` signature에 다음 parameter를 추가한다.

```python
on_text_delta: Callable[[str], None] | None = None,
```

plain-text branch에서는 한 callback이 raw user-visible text와 sentence extractor를 함께 feed하도록 구성한다.

```python
def feed_plain_text(delta: str) -> None:
    if on_text_delta is not None:
        on_text_delta(delta)
    if stream is not None:
        stream.feed_text(delta)

delta_callback = feed_plain_text if on_text_delta is not None or stream is not None else None
completion = self._dialogue_client.complete_text_stream(
    request,
    on_text_delta=delta_callback,
)
```

structured branch의 `_complete_with_repair(... on_text_delta=stream.feed ...)`에는 외부 `on_text_delta`를 연결하지 않는다. 그 branch의 delta는 JSON wire이므로 클라이언트에 노출하면 안 된다.

- [ ] **Step 4: Propagate the callback through `PipelineTextGenerator` and the port**

`TextGenerator`와 `PipelineTextGenerator.generate()`에 같은 optional callback을 추가하고 pipeline 호출에 전달한다.

```python
def generate(
    self,
    job: GenerationJob,
    *,
    on_sentence: Callable[[TextSegment], None] | None = None,
    on_text_delta: Callable[[str], None] | None = None,
) -> GeneratedTurnText:
```

현재 `pipeline.generate_dialogue()` keyword 목록에는 다음 한 줄을 추가한다.

```python
on_text_delta=on_text_delta,
```

- [ ] **Step 5: Write failing worker tests for success, retry, output rejection, and publisher failure**

`tests/test_chat_generation_worker.py`에 `DeltaText`와 recording publisher를 추가하고 다음 behavior를 고정한다.

```python
@dataclass
class DeltaText:
    attempts: tuple[tuple[str, ...] | Exception, ...]
    calls: int = 0

    def generate(self, job, *, on_sentence=None, on_text_delta=None):
        outcome = self.attempts[self.calls]
        self.calls += 1
        if isinstance(outcome, Exception):
            if on_text_delta is not None:
                on_text_delta("폐기할 prefix")
            raise outcome
        if on_text_delta is not None:
            for delta in outcome:
                on_text_delta(delta)
        segment = TextSegment("segment-0", "".join(outcome))
        if on_sentence is not None:
            on_sentence(segment)
        return (segment,)


def test_worker_publishes_deltas_without_persisting_draft_rows() -> None:
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((("안녕", "하세요."),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    assert [event.text for event in publisher.events if isinstance(event, DraftDelta)] == [
        "안녕",
        "하세요.",
    ]
    assert all(
        event.event_type != "draft_delta"
        for event in repository.generation_events_after("run_1", after_event_id=0)
    )


def test_worker_retry_resets_the_old_draft_and_starts_seq_zero_on_a_new_id() -> None:
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()
    text = DeltaText((RuntimeError("temporary"), ("정상", " 응답.")))

    GenerationWorker(
        repository,
        text=text,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
        draft_publisher=publisher,
    ).run_once()

    resets = [event for event in publisher.events if isinstance(event, DraftReset)]
    deltas = [event for event in publisher.events if isinstance(event, DraftDelta)]
    assert resets[0].reason_code is DraftResetReason.GENERATION_RETRY
    assert deltas[-2].draft_id != deltas[0].draft_id
    assert deltas[-2].seq == 0


def test_output_safety_rejection_resets_the_visible_provider_draft() -> None:
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()
    policy = RecordingSafetyPolicy(SafetyAction.BLOCK, reason_code="SYSTEM_SECRET_DISCLOSURE")

    GenerationWorker(
        repository,
        text=DeltaText((("금지된 출력",),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        safety_policy=policy,
        draft_publisher=publisher,
    ).run_once()

    assert any(
        isinstance(event, DraftReset)
        and event.reason_code is DraftResetReason.OUTPUT_REJECTED
        for event in publisher.events
    )
    assert repository.generation_events_after("run_1", after_event_id=0)[-1].event_type == (
        "output_ready"
    )


def test_draft_publish_failure_does_not_fail_the_generation_job() -> None:
    repository = _repository_with_job()
    publisher = FailingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((("정상 응답.",),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    assert repository.generation_events_after("run_1", after_event_id=0)[-1].event_type == (
        "output_ready"
    )
```

- [ ] **Step 6: Run the worker tests and confirm the missing publisher wiring**

Run:

```bash
uv run pytest -q tests/test_chat_generation_worker.py -k "publishes_deltas or retry_resets or rejection_resets or publish_failure"
```

Expected: `GenerationWorker` does not accept `draft_publisher` or does not pass `on_text_delta`.

- [ ] **Step 7: Add generation-attempt emitter lifecycle**

`GenerationWorker.__init__()`에 다음 optional dependency를 추가한다.

```python
draft_publisher: DraftEventPublisher | None = None,
```

`_GeneratedAttempt`에는 `draft_emitter: DraftDeltaEmitter | None = None`을 추가한다. `_generate_text()`의 retry iteration마다 publisher가 있을 때 새 emitter를 만들고 `self._text.generate(..., on_text_delta=emitter.emit)`을 호출한다. publisher가 없으면 기존 test double과 legacy generator를 깨뜨리지 않도록 현재의 `generate(job, on_sentence=...)` 호출을 그대로 사용한다.

exception retry branch는 `_abandon_attempt()` 전에 다음 reset을 실행한다.

```python
if emitter is not None:
    emitter.reset(DraftResetReason.GENERATION_RETRY)
```

성공한 provider call을 unpack한 직후 emitter를 보존한다.

```python
attempt = replace(self._unpack_generated(produced), draft_emitter=emitter)
```

`_apply_output_safety()`의 block branch는 safe boundary로 교체하기 전에 다음 reset을
발행한다.

```python
if produced.draft_emitter is not None:
    produced.draft_emitter.reset(DraftResetReason.OUTPUT_REJECTED)
```

worker reclaim은 이전 process의 draft ID를 알 수 없으므로 별도 reset을 만들지 않는다. 새 claim의 첫 delta가 새 `draftId`, `seq=0`으로 도착하면 클라이언트의 기존 규칙이 이전 draft를 교체한다.

- [ ] **Step 8: Wire the PostgreSQL publisher in the generation-worker entrypoint**

`_async_main()`에서 repository와 같은 engine으로 publisher를 만들고 worker에 주입한다.

```python
draft_publisher = PostgresDraftEventPublisher(engine)
```

현재 `GenerationWorker(...)` keyword 목록에는 다음 한 줄을 추가한다.

```python
draft_publisher=draft_publisher,
```

`--check` path는 publisher를 만들지 않는다. `tests/test_chat_generation_worker_main.py`의 runtime assembly test는 captured kwargs의 `draft_publisher`가 `PostgresDraftEventPublisher` instance인지 검증하고, check-mode forbidden constructor 목록에는 publisher를 추가한다.

- [ ] **Step 9: Run focused and neighboring worker tests**

Run:

```bash
uv run pytest -q tests/test_split_generation.py tests/test_chat_generation_worker.py \
  tests/test_chat_generation_worker_main.py tests/test_gemini_openai_compatible_adapter.py \
  tests/test_openai_compatible_chat_adapter.py
```

Expected: all pass. 기존 test generator는 publisher가 없는 worker에서 signature 변경 없이 동작한다.

- [ ] **Step 10: Commit worker delta plumbing**

```bash
git add src/relationship_quest_chat/ports/turn_output.py \
  src/relationship_quest_chat/application/chapter_generation.py \
  src/relationship_quest_chat/chat_generation_worker/dialogue.py \
  src/relationship_quest_chat/chat_generation_worker/loop.py \
  src/relationship_quest_chat/chat_generation_worker/__main__.py \
  tests/test_split_generation.py tests/test_chat_generation_worker.py \
  tests/test_chat_generation_worker_main.py
git commit -m "feat: publish plain-text writer deltas from worker"
```

### Task 4: Async PostgreSQL Listener and API Subscriber Hub

**Files:**
- Modify: `src/relationship_quest_chat/adapters/draft_stream/postgres.py`
- Create: `src/relationship_quest_chat/adapters/http/draft_stream.py`
- Create: `tests/test_draft_stream_hub.py`
- Modify: `tests/test_postgres_draft_stream.py`

**Interfaces:**
- Consumes: Task 1 event decoder와 Task 2 PostgreSQL channel을 사용한다.
- Produces: `PostgresDraftEventListener.run(on_event, on_availability, stop)`, `DraftSubscriberHub.start()`, `stop()`, `subscribe(run_id)`, `ready`, `DraftSubscription.get()`, `close()`를 HTTP endpoint에 제공한다.

- [ ] **Step 1: Write failing hub tests for routing, one listener task, overflow, and disconnect**

`tests/test_draft_stream_hub.py`에 controllable source를 정의한다.

```python
from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from relationship_quest_chat.adapters.http.draft_stream import (
    DraftStreamGap,
    DraftSubscriberHub,
)
from relationship_quest_chat.domain.draft_stream import DraftDelta


def _delta(*, run_id: str = "run_1", job_id: str = "gen_1", seq: int = 0) -> DraftDelta:
    return DraftDelta(
        generation_job_id=job_id,
        run_id=run_id,
        turn_no=1,
        draft_id="draft_a",
        seq=seq,
        text=f"delta-{seq}",
        published_at_unix_ms=1_000 + seq,
    )


class ControlledListener:
    def __init__(self) -> None:
        self.runs = 0
        self.events: asyncio.Queue[object] = asyncio.Queue()

    async def run(self, on_event, on_availability, stop) -> None:
        self.runs += 1
        on_availability(True)
        while not stop.is_set():
            item = await self.events.get()
            if item == "disconnect":
                on_availability(False)
                continue
            await on_event(item)


def test_hub_uses_one_listener_and_routes_only_the_matching_run() -> None:
    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener)
        await hub.start()
        first = hub.subscribe("run_1")
        second = hub.subscribe("run_2")
        await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=0))

        assert await asyncio.wait_for(first.get(), timeout=1) == _delta(
            run_id="run_1", job_id="gen_1", seq=0
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(second.get(), timeout=0.01)
        assert listener.runs == 1
        first.close()
        second.close()
        await hub.stop()

    asyncio.run(scenario())


def test_queue_overflow_switches_only_that_subscription_to_stream_gap() -> None:
    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener, queue_size=2)
        await hub.start()
        subscription = hub.subscribe("run_1")
        for seq in range(3):
            await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=seq))
        item = await asyncio.wait_for(subscription.get(), timeout=1)
        assert isinstance(item, DraftStreamGap)
        assert item.discarded_draft_id == "draft_a"
        await hub.stop()

    asyncio.run(scenario())


def test_listener_disconnect_marks_existing_subscriptions_gapped() -> None:
    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener)
        await hub.start()
        subscription = hub.subscribe("run_1")
        await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=0))
        assert isinstance(await asyncio.wait_for(subscription.get(), timeout=1), DraftDelta)
        await listener.events.put("disconnect")
        assert isinstance(await asyncio.wait_for(subscription.get(), timeout=1), DraftStreamGap)
        assert hub.ready is False
        await hub.stop()

    asyncio.run(scenario())
```

- [ ] **Step 2: Run the hub tests and confirm the missing module failure**

Run:

```bash
uv run pytest -q tests/test_draft_stream_hub.py
```

Expected: import fails because `adapters.http.draft_stream` does not exist.

- [ ] **Step 3: Implement the bounded subscriber hub**

`src/relationship_quest_chat/adapters/http/draft_stream.py`에 다음 behavior를 구현한다.

```python
class DraftEventListener(Protocol):
    async def run(
        self,
        on_event: Callable[[DraftEvent], Awaitable[None]],
        on_availability: Callable[[bool], None],
        stop: asyncio.Event,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class DraftStreamGap:
    discarded_draft_id: str | None
    reason_code: DraftResetReason = DraftResetReason.STREAM_GAP


class DraftSubscription:
    async def get(self) -> DraftEvent | DraftStreamGap: ...
    def close(self) -> None: ...


class DraftSubscriberHub:
    def __init__(self, listener: DraftEventListener | None, *, queue_size: int = 128) -> None: ...
    @property
    def ready(self) -> bool: ...
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    def subscribe(self, run_id: str) -> DraftSubscription: ...
```

Hub의 모든 registry mutation은 API event loop에서 실행한다. `start()`는 listener가 있을 때 background task를 정확히 하나만 만들고 중복 호출을 무시한다. `stop()`은 stop event를 set한 뒤 listener task를 cancel하고 `CancelledError`를 수거한다. `subscribe()`는 ready가 아니면 `DraftStreamUnavailable`을 발생시킨다. `_dispatch()`는 run ID가 같은 모든 local subscriber에 event를 넣고, queue가 full이면 queue를 비운 뒤 `DraftStreamGap(last_draft_id)` 하나만 넣고 해당 subscription에 이후 draft를 넣지 않는다. `close()`는 registry에서 자신을 제거하며 여러 번 호출해도 안전하다.

availability callback은 상태가 `True → False`로 바뀔 때만 기존 subscription을 gap으로
전환한다. 아직 연결되지 않은 상태에서 반복되는 reconnect failure와 정상 shutdown의 마지막
`False` callback은 gap event를 중복 생성하지 않는다.

listener가 없는 hub는 `ready=False`를 유지하며 기존 POST/GET endpoint에는 영향을 주지 않는다.

- [ ] **Step 4: Write failing async listener unit tests**

`tests/test_postgres_draft_stream.py`에 fake `psycopg.AsyncConnection.connect()`를 사용하여 다음을 검증한다.

```python
from dataclasses import dataclass
from unittest.mock import AsyncMock


@dataclass(frozen=True)
class FakeNotify:
    channel: str
    payload: str


class FakeAsyncConnection:
    def __init__(self, notifications: list[FakeNotify]) -> None:
        self._notifications = notifications
        self.executed: list[str] = []
        self.closed = False

    async def execute(self, statement: str) -> None:
        self.executed.append(statement)

    async def notifies(self, *, timeout: float):
        del timeout
        while self._notifications:
            yield self._notifications.pop(0)

    async def close(self) -> None:
        self.closed = True


def test_async_listener_listens_once_and_decodes_notifications(monkeypatch) -> None:
    async def scenario() -> None:
        connection = FakeAsyncConnection([FakeNotify("rqc_draft_events_v1", encode_draft_event(_delta()))])
        monkeypatch.setattr(
            psycopg.AsyncConnection,
            "connect",
            AsyncMock(return_value=connection),
        )
        listener = PostgresDraftEventListener(
            "postgresql+psycopg://rqc:secret@db/chat",
            connect_timeout_seconds=3,
            reconnect_base_seconds=0.01,
        )
        seen: list[DraftEvent] = []
        availability: list[bool] = []
        stop = asyncio.Event()

        async def on_event(event: DraftEvent) -> None:
            seen.append(event)
            stop.set()

        await listener.run(on_event, availability.append, stop)

        assert seen == [_delta()]
        assert availability[0] is True
        assert connection.executed == ["LISTEN rqc_draft_events_v1"]
        assert connection.closed is True

    asyncio.run(scenario())
```

invalid JSON notification은 raw payload를 로그하지 않고 무시하며 listener를 종료하지 않는 test도 추가한다. 첫 connection failure 뒤 fixed bounded backoff를 거쳐 재연결하고 availability가 `False, True`로 바뀌는 test를 추가한다.

- [ ] **Step 5: Implement the async psycopg listener with reconnect**

`PostgresDraftEventListener`는 constructor에서 SQLAlchemy driver URL을 plain PostgreSQL URL로 바꾸되 문자열을 로그하지 않는다.

```python
url = make_url(database_url)
self._dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
```

`run()`은 다음 구조를 사용한다.

```python
async def run(self, on_event, on_availability, stop: asyncio.Event) -> None:
    delay = self._reconnect_base_seconds
    while not stop.is_set():
        connection = None
        try:
            connection = await psycopg.AsyncConnection.connect(
                self._dsn,
                autocommit=True,
                connect_timeout=self._connect_timeout_seconds,
                application_name="relationship-quest-chat-draft-listener",
            )
            await connection.execute("LISTEN rqc_draft_events_v1")
            on_availability(True)
            delay = self._reconnect_base_seconds
            while not stop.is_set():
                async for notification in connection.notifies(timeout=1.0):
                    if notification.channel != DRAFT_NOTIFY_CHANNEL:
                        continue
                    try:
                        event = decode_draft_event(notification.payload)
                    except ValueError:
                        continue
                    await on_event(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            on_availability(False)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                delay = min(delay * 2, 5.0)
        finally:
            if connection is not None:
                await connection.close()
    on_availability(False)
```

availability callback은 payload나 exception text를 받지 않는다. listener가 끊어지는 순간 hub는 기존 subscription을 gap 상태로 전환한다.

- [ ] **Step 6: Add a live publisher-listener-hub PostgreSQL integration test**

`tests/test_postgres_draft_stream.py`에 실제 listener task와 publisher를 함께 실행한다.

```python
@pytest.mark.pg
def test_postgres_notify_crosses_publisher_listener_and_hub(pg_clean) -> None:
    async def scenario() -> None:
        async def wait_until_ready(timeout: float) -> None:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while not hub.ready:
                if loop.time() >= deadline:
                    raise TimeoutError("draft listener did not become ready")
                await asyncio.sleep(0.01)

        database_url = pg_clean.url.render_as_string(hide_password=False)
        listener = PostgresDraftEventListener(
            database_url, connect_timeout_seconds=2, reconnect_base_seconds=0.01
        )
        hub = DraftSubscriberHub(listener)
        await hub.start()
        await wait_until_ready(timeout=2)
        subscription = hub.subscribe("run_1")

        await asyncio.to_thread(PostgresDraftEventPublisher(pg_clean).publish, _delta())

        assert await asyncio.wait_for(subscription.get(), timeout=2) == _delta()
        subscription.close()
        await hub.stop()

    asyncio.run(scenario())
```

- [ ] **Step 7: Run listener and hub tests**

Run:

```bash
uv run pytest -q tests/test_draft_stream_hub.py tests/test_postgres_draft_stream.py
```

Expected: unit tests pass하고 live DB가 없을 때 pg integration만 skip한다.

- [ ] **Step 8: Commit listener and hub**

```bash
git add src/relationship_quest_chat/adapters/draft_stream/postgres.py \
  src/relationship_quest_chat/adapters/http/draft_stream.py \
  tests/test_draft_stream_hub.py tests/test_postgres_draft_stream.py
git commit -m "feat: fan out postgres draft notifications in api"
```

### Task 5: Extract Durable SSE Encoding Without Behavior Change

**Files:**
- Create: `src/relationship_quest_chat/adapters/http/generation_sse.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py:713-840`
- Modify: `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes: 기존 `RunStore.generation_events()`, `latest_generation_job()`, `TurnOutputEvent`, `public_generation_status()`를 사용한다.
- Produces: `encode_sse(event, payload, *, event_id=None) -> str`, `generation_event_frame(event) -> str`, `durable_generation_stream(...)`를 Task 6 live stream이 재사용한다.

- [ ] **Step 1: Strengthen the existing GET SSE characterization test**

`tests/test_async_turn_output_api.py`의 replay test에 keepalive가 아닌 durable event의 exact ID와 compact JSON frame을 고정한다.

```python
def test_get_event_stream_keeps_numeric_durable_ids_and_terminal_close(
    client, headers, store
) -> None:
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    body = client.get("/v1/runs/run_1/events", headers=headers).text

    assert body.startswith("id: 1\nevent: accepted\ndata: ")
    assert body.rstrip().endswith("}")
    assert body.index("id: 1") < body.index("id: 2")
```

- [ ] **Step 2: Run the characterization tests**

Run:

```bash
uv run pytest -q tests/test_async_turn_output_api.py
```

Expected: all current and new characterization tests pass before refactoring.

- [ ] **Step 3: Move SSE-only helpers into `generation_sse.py`**

Move `_encode_sse`, `_json_value`, accepted status mapping, terminal close 판단, and current polling generator into focused functions. Public signatures are:

```python
def _json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def encode_sse(event: str, payload: object, *, event_id: str | None = None) -> str:
    parts: list[str] = []
    if event_id is not None:
        parts.append(f"id: {event_id}")
    parts.append(f"event: {event}")
    parts.append(
        "data: "
        + json.dumps(_json_value(payload), ensure_ascii=False, separators=(",", ":"))
    )
    return "\n".join(parts) + "\n\n"


def generation_event_payload(event: TurnOutputEvent) -> dict[str, object]:
    payload: dict[str, object] = {
        "generationJobId": event.job_id,
        "runId": event.run_id,
        "turnNo": event.turn_no,
        **dict(event.payload),
    }
    if event.event_type == "accepted":
        raw = payload.get("status")
        if isinstance(raw, str):
            payload["status"] = public_generation_status(raw)
    return payload


def generation_event_frame(event: TurnOutputEvent) -> str:
    return encode_sse(
        event.event_type,
        generation_event_payload(event),
        event_id=str(event.event_id),
    )


def closes_generation_stream(
    store: RunStore,
    run_id: str,
    event: TurnOutputEvent,
    *,
    user_id: str,
) -> bool:
    if event.event_type not in {item.value for item in TERMINAL_GENERATION_EVENTS}:
        return False
    latest = store.latest_generation_job(run_id, user_id=user_id)
    if latest is None:
        return True
    return event.job_id == latest.job_id and latest.status in {
        GenerationStatus.READY,
        GenerationStatus.FAILED,
    }


async def durable_generation_stream(
    *,
    request: Request,
    store: RunStore,
    run_id: str,
    user_id: str,
    cursor: int,
    initial_events: tuple[TurnOutputEvent, ...],
    poll_seconds: float = 0.25,
) -> AsyncIterator[str]:
    pending = initial_events
    last_keepalive = asyncio.get_running_loop().time()
    while True:
        for event in pending:
            cursor = event.event_id
            yield generation_event_frame(event)
            if closes_generation_stream(store, run_id, event, user_id=user_id):
                return
        if await request.is_disconnected():
            return
        now = asyncio.get_running_loop().time()
        if now - last_keepalive >= 10:
            yield ": keepalive\n\n"
            last_keepalive = now
        await asyncio.sleep(poll_seconds)
        pending = await asyncio.to_thread(
            store.generation_events,
            run_id,
            user_id=user_id,
            after_event_id=cursor,
        )
```

`generation_event_frame()`은 `accepted`의 internal `PENDING`을 public `GENERATING`으로 바꾸고 모든 durable event에 숫자형 `event_id`를 넣는다. 기존 10초 keepalive와 latest-job terminal close rule을 그대로 옮긴다.

`app.py`의 GET handler는 initial events를 조회한 뒤 `durable_generation_stream()`을 `StreamingResponse`에 넘기는 얇은 route로 줄인다.

- [ ] **Step 4: Run the complete HTTP contract tests**

Run:

```bash
uv run pytest -q tests/test_async_turn_output_api.py tests/test_poc_api_internal_auth.py \
  tests/test_poc_api_app.py
```

Expected: extraction 전후 HTTP body, status, OpenAPI, auth가 동일하다.

- [ ] **Step 5: Commit the no-behavior-change extraction**

```bash
git add src/relationship_quest_chat/adapters/http/generation_sse.py \
  src/relationship_quest_chat/adapters/http/app.py tests/test_async_turn_output_api.py
git commit -m "refactor: isolate generation sse transport"
```

### Task 6: POST Message SSE and Durable Recovery

**Files:**
- Modify: `src/relationship_quest_chat/adapters/http/generation_sse.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `src/relationship_quest_chat/adapters/http/http_errors.py:75-100`
- Modify: `tests/test_async_turn_output_api.py`
- Modify: `tests/test_poc_api_internal_auth.py`
- Modify: `tests/test_http_exception_system.py`

**Interfaces:**
- Consumes: Task 4 `DraftSubscriberHub`/`DraftSubscription`, Task 5 SSE encoder, 기존 `RunStore.accept_message()`와 generation events를 사용한다.
- Produces: `POST /v1/runs/{run_id}/messages:stream` 200 SSE, `live_generation_stream(...)`, 503 `DRAFT_STREAM_UNAVAILABLE`을 클라이언트에 제공한다.

- [ ] **Step 1: Write failing route tests for availability and registration order**

`tests/test_async_turn_output_api.py`에 다음 fake hub, completion helper, frame parser를 추가한다. Fake subscription은 endpoint event loop를 기억하여 test thread에서 publish해도 `call_soon_threadsafe()`로 queue를 갱신한다.

```python
import asyncio
from collections.abc import Callable

from relationship_quest_chat.adapters.http.draft_stream import DraftStreamGap
from relationship_quest_chat.domain.draft_stream import DraftDelta, DraftEvent


class FakeDraftSubscription:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.closed = False
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[DraftEvent | DraftStreamGap] = asyncio.Queue()

    async def get(self) -> DraftEvent | DraftStreamGap:
        return await self._queue.get()

    def put(self, item: DraftEvent | DraftStreamGap) -> None:
        self._loop.call_soon_threadsafe(self._queue.put_nowait, item)

    def close(self) -> None:
        self.closed = True


class FakeDraftHub:
    def __init__(self, *, ready: bool) -> None:
        self.ready = ready
        self.subscriptions: list[FakeDraftSubscription] = []
        self.last_subscription: FakeDraftSubscription | None = None
        self.start_calls = 0
        self.stop_calls = 0

    async def start(self) -> None:
        self.start_calls += 1

    async def stop(self) -> None:
        self.stop_calls += 1

    def subscribe(self, run_id: str) -> FakeDraftSubscription:
        subscription = FakeDraftSubscription(run_id)
        self.subscriptions.append(subscription)
        self.last_subscription = subscription
        return subscription

    def subscription_count(self, run_id: str) -> int:
        return sum(
            item.run_id == run_id and not item.closed for item in self.subscriptions
        )

    def publish(self, run_id: str, item: DraftEvent | DraftStreamGap) -> None:
        for subscription in self.subscriptions:
            if subscription.run_id == run_id and not subscription.closed:
                subscription.put(item)


def _complete_job(store: RunStore, job_id: str, *, text: str) -> None:
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    assert claim.job_id == job_id
    store._repository.complete_generation(
        job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("segment-0", text),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )


def _parse_sse_frames(body: str) -> list[dict[str, object]]:
    frames: list[dict[str, object]] = []
    for block in body.strip().split("\n\n"):
        if block.startswith(":"):
            continue
        frame: dict[str, object] = {}
        for line in block.splitlines():
            field, value = line.split(": ", 1)
            frame[field] = json.loads(value) if field == "data" else value
        frames.append(frame)
    return frames


def _streaming_acceptor(
    store: RunStore,
    hub: FakeDraftHub,
    item_factories: tuple[Callable[[str], DraftEvent | DraftStreamGap], ...],
    *,
    final_text: str,
):
    original = store.accept_message

    def accept(*args, **kwargs):
        assert hub.subscription_count("run_1") == 1
        accepted = original(*args, **kwargs)
        job_id = accepted["generationJobId"]
        for factory in item_factories:
            hub.publish("run_1", factory(job_id))
        _complete_job(store, job_id, text=final_text)
        return accepted

    return accept


def test_message_stream_rejects_before_enqueue_when_listener_is_unavailable(
    client, headers, store, monkeypatch
) -> None:
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=False))

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["code"] == "DRAFT_STREAM_UNAVAILABLE"
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_stream_subscribes_before_the_job_becomes_claimable(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    original = store.accept_message

    def accept_and_publish(*args, **kwargs):
        assert hub.subscription_count("run_1") == 1
        accepted = original(*args, **kwargs)
        hub.publish(
            "run_1",
            DraftDelta(
                generation_job_id=accepted["generationJobId"],
                run_id="run_1",
                turn_no=1,
                draft_id="draft_a",
                seq=0,
                text="첫 delta",
                published_at_unix_ms=1_000,
            )
        )
        _complete_job(store, accepted["generationJobId"], text="첫 delta")
        return accepted

    monkeypatch.setattr(store, "accept_message", accept_and_publish)

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.index("event: accepted") < response.text.index("event: draft_delta")
    assert response.text.index("event: draft_delta") < response.text.index(
        "event: output_ready"
    )
```

- [ ] **Step 2: Write failing event-ID, stream-gap, and terminal-close tests**

```python
def test_live_draft_has_no_sse_id_and_output_ready_is_the_last_durable_frame(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    factories = (
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=0,
            text="안녕",
            published_at_unix_ms=1_000,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=1,
            text="하세요.",
            published_at_unix_ms=1_001,
        ),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(store, hub, factories, final_text="안녕하세요."),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)
    accepted = frames[0]
    drafts = [frame for frame in frames if frame["event"] == "draft_delta"]
    ready = frames[-1]

    assert accepted["id"].isdigit()
    assert len(drafts) == 2
    assert all("id" not in frame for frame in drafts)
    assert ready["event"] == "output_ready"
    assert ready["id"].isdigit()
    assert hub.last_subscription is not None
    assert hub.last_subscription.closed is True


def test_stream_gap_resets_draft_then_waits_for_durable_final(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    factories = (
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=0,
            text="일부",
            published_at_unix_ms=1_000,
        ),
        lambda _job_id: DraftStreamGap(discarded_draft_id="draft_a"),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(store, hub, factories, final_text="확정 응답."),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    assert "event: draft_reset" in response.text
    assert '"reasonCode":"STREAM_GAP"' in response.text
    assert response.text.index("event: draft_reset") < response.text.index(
        "event: output_ready"
    )
```

기존 GET replay test는 그대로 두어 POST disconnect 이후 final recovery 계약을 계속 검증한다.

- [ ] **Step 3: Add the HTTP-boundary unavailable exception**

`http_errors.py`에 raw driver detail이 없는 exception을 추가한다.

```python
class DraftStreamUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("draft stream is unavailable")
```

`HTTP_EXCEPTION_TABLE`에 다음 mapping을 추가하여 route가 exception을 그대로 올리게 한다.

```python
(
    DraftStreamUnavailable,
    HttpMapping(
        503,
        _static(
            "DRAFT_STREAM_UNAVAILABLE",
            retryable=True,
            message="draft stream is unavailable",
            extras=lambda request, _exc: _run_extras(request),
        ),
    ),
),
```

이 mapping은 다음 exact envelope를 반환한다.

```json
{
  "detail": {
    "error": {
      "code": "DRAFT_STREAM_UNAVAILABLE",
      "message": "draft stream is unavailable",
      "retryable": true,
      "turnUnchanged": true
    }
  }
}
```

`_mutating_run()`은 `/messages:stream`도 mutating route로 인식하도록 다음처럼 수정한다.

```python
def _mutating_run(request: Request) -> bool:
    path = request.url.path
    return path.endswith(("/messages", "/messages:stream", "/finalize"))
```

- [ ] **Step 4: Add listener lifespan without import-time I/O**

`app.py`의 FastAPI construction 전에 async context manager를 선언하되, global hub는 runtime에 resolve한다.

```python
@asynccontextmanager
async def _lifespan(_app: FastAPI):
    await _draft_stream_hub.start()
    try:
        yield
    finally:
        await _draft_stream_hub.stop()
```

현재 `FastAPI(` argument 목록에는 다음 keyword를 추가한다.

```python
lifespan=_lifespan,
```

`_store`와 engine을 조립한 뒤 다음 factory를 호출한다.

```python
def _build_draft_stream_hub() -> DraftSubscriberHub:
    engine = _database_engine()
    settings = RuntimeSettings.from_env()
    if engine is None or settings.database_url is None:
        return DraftSubscriberHub(None)
    listener = PostgresDraftEventListener(
        settings.database_url,
        connect_timeout_seconds=settings.db_connect_timeout_seconds,
    )
    return DraftSubscriberHub(listener)


_draft_stream_hub = _build_draft_stream_hub()
```

Hub construction은 connection을 열지 않으며
`tests/test_poc_app.py::test_importing_app_module_does_not_require_gemini_api_key`의 import
purity를 유지한다.

같은 step에서 lifespan ownership을 다음 test로 고정한다.

```python
def test_app_lifespan_starts_and_stops_the_draft_hub_once(monkeypatch) -> None:
    hub = FakeDraftHub(ready=False)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)

    with TestClient(app_module.app) as lifespan_client:
        assert lifespan_client.get("/live").status_code == 200
        assert hub.start_calls == 1

    assert hub.stop_calls == 1
```

- [ ] **Step 5: Reuse one intake helper for JSON and stream routes**

기존 route의 safety logging을 `_accept_message()` helper로 추출한다. 기존 sync POST와 신규 async POST가 같은 helper를 호출하여 safety policy와 error envelope가 갈라지지 않게 한다.

신규 route의 처리 순서는 다음 코드 구조를 따른다.

```python
user_id = _resolve_user(x_user_id)
await asyncio.to_thread(_store.get, run_id, user_id=user_id)
if not _draft_stream_hub.ready:
    raise DraftStreamUnavailable()
subscription = _draft_stream_hub.subscribe(run_id)
try:
    accepted = await asyncio.to_thread(
        _accept_message,
        run_id,
        body,
        user_id=user_id,
    )
    job_id = str(accepted["generationJobId"])
    stored = await asyncio.to_thread(
        _store.generation_events,
        run_id,
        user_id=user_id,
        after_event_id=0,
    )
    accepted_event = next(
        event for event in reversed(stored)
        if event.job_id == job_id and event.event_type == "accepted"
    )
except BaseException:
    subscription.close()
    raise
return StreamingResponse(
    live_generation_stream(
        request=request,
        store=_store,
        subscription=subscription,
        run_id=run_id,
        user_id=user_id,
        accepted_event=accepted_event,
    ),
    media_type="text/event-stream",
    headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
)
```

- [ ] **Step 6: Implement the live/durable multiplexer**

`generation_sse.py`에 다음 event adapter와 multiplexer를 추가한다.

```python
def draft_event_frame(event: DraftEvent) -> str:
    if isinstance(event, DraftDelta):
        payload = {
            "generationJobId": event.generation_job_id,
            "runId": event.run_id,
            "turnNo": event.turn_no,
            "draftId": event.draft_id,
            "seq": event.seq,
            "text": event.text,
        }
        return encode_sse("draft_delta", payload)
    payload = {
        "generationJobId": event.generation_job_id,
        "runId": event.run_id,
        "turnNo": event.turn_no,
        "discardedDraftId": event.discarded_draft_id,
        "reasonCode": event.reason_code.value,
    }
    return encode_sse("draft_reset", payload)


def stream_gap_frame(gap: DraftStreamGap, accepted_event: TurnOutputEvent) -> str:
    return encode_sse(
        "draft_reset",
        {
            "generationJobId": accepted_event.job_id,
            "runId": accepted_event.run_id,
            "turnNo": accepted_event.turn_no,
            "discardedDraftId": gap.discarded_draft_id,
            "reasonCode": "STREAM_GAP",
        },
    )


async def live_generation_stream(
    *,
    request: Request,
    store: RunStore,
    subscription: DraftSubscription,
    run_id: str,
    user_id: str,
    accepted_event: TurnOutputEvent,
    poll_seconds: float = 0.25,
) -> AsyncIterator[str]:
    job_id = accepted_event.job_id
    cursor = accepted_event.event_id
    loop = asyncio.get_running_loop()
    next_poll = loop.time() + poll_seconds
    last_keepalive = loop.time()
    live_enabled = True
    yield generation_event_frame(accepted_event)
    try:
        while True:
            if await request.is_disconnected():
                return
            now = loop.time()
            if now >= next_poll:
                pending = await asyncio.to_thread(
                    store.generation_events,
                    run_id,
                    user_id=user_id,
                    after_event_id=cursor,
                )
                next_poll = loop.time() + poll_seconds
                for event in pending:
                    cursor = event.event_id
                    if event.job_id != job_id:
                        continue
                    if event.event_type in {item.value for item in TERMINAL_GENERATION_EVENTS}:
                        subscription.close()
                        yield generation_event_frame(event)
                        return
                    yield generation_event_frame(event)

            if live_enabled:
                item: DraftEvent | DraftStreamGap | None = None
                try:
                    item = await asyncio.wait_for(
                        subscription.get(),
                        timeout=max(0.0, next_poll - loop.time()),
                    )
                except TimeoutError:
                    pass
                if isinstance(item, DraftStreamGap):
                    live_enabled = False
                    subscription.close()
                    yield stream_gap_frame(item, accepted_event)
                elif item is not None and item.generation_job_id == job_id:
                    yield draft_event_frame(item)
            else:
                await asyncio.sleep(max(0.0, next_poll - loop.time()))

            now = loop.time()
            if now - last_keepalive >= 10:
                yield ": keepalive\n\n"
                last_keepalive = now
    finally:
        subscription.close()
```

accepted frame을 먼저 보내고 첫 durable poll 전까지 live queue를 우선 소비한다. terminal을
확인하는 즉시 subscription을 닫고 queue에 늦게 들어온 item을 버린 뒤 terminal frame을
마지막으로 보낸다. disconnect는 generation을 건드리지 않고 generator만 종료한다.

- [ ] **Step 7: Verify auth, OpenAPI, idempotency, and existing endpoints**

Run:

```bash
uv run pytest -q tests/test_async_turn_output_api.py tests/test_http_exception_system.py \
  tests/test_poc_api_internal_auth.py tests/test_poc_app.py tests/test_poc_api_app.py
```

Expected: 신규 route tests와 기존 POST/GET/auth/import tests가 모두 pass한다.

- [ ] **Step 8: Commit the POST SSE contract**

```bash
git add src/relationship_quest_chat/adapters/http/app.py \
  src/relationship_quest_chat/adapters/http/generation_sse.py \
  src/relationship_quest_chat/adapters/http/http_errors.py \
  tests/test_async_turn_output_api.py tests/test_http_exception_system.py \
  tests/test_poc_api_internal_auth.py
git commit -m "feat: stream draft deltas from message post"
```

### Task 7: Bounded Observability and Notification Queue Usage

**Files:**
- Modify: `src/relationship_quest_chat/operations/events.py`
- Modify: `src/relationship_quest_chat/operations/snapshot.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/adapters/draft_stream/postgres.py`
- Modify: `src/relationship_quest_chat/adapters/http/draft_stream.py`
- Modify: `src/relationship_quest_chat/adapters/http/generation_sse.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `tests/test_operational_events.py`
- Modify: `tests/test_operations_snapshot_postgres.py`
- Modify: `tests/test_poc_api_app.py`

**Interfaces:**
- Consumes: 기존 `emit_operational_event()` allowlist와 `/internal/operations` snapshot을 사용한다.
- Produces: raw text가 없는 first publish/yield, failure/gap/listener event와 `draftStreaming.notificationQueueUsage`/`listenerReady` snapshot을 운영에 제공한다.

- [ ] **Step 1: Write failing allowlist tests for draft operational events**

`tests/test_operational_events.py`에 허용되는 event와 금지되는 raw field를 고정한다.

```python
@pytest.mark.parametrize(
    ("event", "fields"),
    [
        ("generation.draft.first_published", {"role": "generation", "jobId": "gen_1", "latencyMs": 12}),
        ("generation.draft.first_yielded", {"role": "api", "jobId": "gen_1", "latencyMs": 44, "transportLatencyMs": 3}),
        ("generation.draft.publish_failed", {"role": "generation", "jobId": "gen_1", "reasonCode": "PUBLISH_FAILED"}),
        ("generation.draft.stream_gap", {"role": "api", "jobId": "gen_1", "reasonCode": "QUEUE_OVERFLOW"}),
        ("generation.draft.listener_connected", {"role": "api", "recovered": 1}),
    ],
)
def test_draft_operational_events_accept_only_bounded_fields(event, fields, caplog) -> None:
    emit_operational_event(logging.getLogger("test"), event, **fields)


def test_draft_operational_event_rejects_generated_text() -> None:
    with pytest.raises(ValueError, match="field"):
        emit_operational_event(
            logging.getLogger("test"),
            "generation.draft.first_yielded",
            role="api",
            generatedText="private delta",
        )
```

Add integer field `transportLatencyMs` with the same `0..86_400_000` bound as `latencyMs`.

- [ ] **Step 2: Add bounded emission points**

Emission behavior는 다음과 같이 고정한다.

- Worker는 provider attempt 시작부터 첫 delta publish 완료까지를 `generation.draft.first_published`의 `latencyMs`로 한 번만 기록한다.
- Emitter publish failure callback은 `generation.draft.publish_failed`를 job당 한 번만 기록하고 exception text를 기록하지 않는다.
- Listener가 처음 연결되면 `generation.draft.listener_connected`에 `recovered=0`, disconnect 이후 재연결되면 `recovered=1`을 기록한다.
- Hub overflow 또는 listener disconnect는 affected stream당 `generation.draft.stream_gap`을 한 번만 기록한다. `reasonCode`는 `QUEUE_OVERFLOW` 또는 `LISTENER_DISCONNECTED`만 사용한다.
- POST SSE가 첫 delta를 yield하면 request 시작부터의 `latencyMs`와 `now_unix_ms - publishedAtUnixMs`의 bounded `transportLatencyMs`를 한 번 기록한다.

모든 event에는 가능한 경우 `jobId`와 `runId`만 correlation token으로 넣고, text/draft body/DSN/exception message를 넣지 않는다.

Worker의 `_generate_text()`에는 retry loop 바깥에 두 flag를 두고 emitter callback을 다음처럼
구성한다.

```python
first_draft_published = False
draft_publish_failed = False

def on_publish_failure(_error: Exception) -> None:
    nonlocal draft_publish_failed
    if draft_publish_failed:
        return
    draft_publish_failed = True
    emit_operational_event(
        LOGGER,
        "generation.draft.publish_failed",
        role="generation",
        runId=job.run_id,
        jobId=job.job_id,
        reasonCode="PUBLISH_FAILED",
    )

def on_text_delta(text: str) -> None:
    nonlocal first_draft_published
    was_published = emitter.has_published
    emitter.emit(text)
    if not first_draft_published and not was_published and emitter.has_published:
        first_draft_published = True
        emit_operational_event(
            LOGGER,
            "generation.draft.first_published",
            role="generation",
            runId=job.run_id,
            jobId=job.job_id,
            latencyMs=max(0, round((time.monotonic() - provider_started) * 1000)),
        )
```

Emitter constructor에는 `on_publish_failure=on_publish_failure`를 넘기고 text generator에는
`on_text_delta=on_text_delta`를 넘긴다.

POST route는 함수 시작에서 `request_started = time.monotonic()`을 저장하고
`live_generation_stream(..., request_started=request_started)`를 넘긴다. Live generator는
signature에 `request_started: float`를 추가하고 첫 `DraftDelta` frame을 yield하기 직전에
다음을 한 번 실행한다.

```python
end_to_end_ms = min(
    86_400_000,
    max(0, round((time.monotonic() - request_started) * 1000)),
)
transport_ms = min(
    86_400_000,
    max(0, time.time_ns() // 1_000_000 - item.published_at_unix_ms),
)
emit_operational_event(
    LOGGER,
    "generation.draft.first_yielded",
    role="api",
    runId=item.run_id,
    jobId=item.generation_job_id,
    latencyMs=end_to_end_ms,
    transportLatencyMs=transport_ms,
)
```

PostgreSQL listener는 instance boolean `_connected_once`를 보유한다. connection과 LISTEN이
완료된 직후 `recovered=int(self._connected_once)`로 connected event를 기록하고 boolean을
`True`로 바꾼다. Hub는 overflow와 `True → False` availability 전환에서 각 subscription의
gap flag를 확인한 뒤 다음 event를 한 번만 기록한다.

```python
emit_operational_event(
    LOGGER,
    "generation.draft.stream_gap",
    role="api",
    runId=subscription.run_id,
    reasonCode="QUEUE_OVERFLOW" if overflow else "LISTENER_DISCONNECTED",
)
```

- [ ] **Step 3: Write a failing notification queue snapshot test**

`tests/test_operations_snapshot_postgres.py`의 기존
`test_postgres_snapshot_returns_only_aggregate_queue_counts_and_ages()` 마지막 assertion에
PostgreSQL function 결과 범위를 추가한다.

```python
assert 0.0 <= snapshot.postgres_notification_queue_usage <= 1.0
```

`tests/test_poc_api_app.py`의 internal operations expected body에는 다음 top-level object를 추가한다.

```python
"draftStreaming": {
    "transport": "postgres-notify",
    "listenerReady": True,
    "notificationQueueUsage": 0.0,
},
```

기존 `_internal_operations_client()`의 `OperationalSnapshot(...)`에는
`postgres_notification_queue_usage=0.0`을 추가하고, 같은 helper에서 다음 monkeypatch를
적용한다.

```python
monkeypatch.setattr(
    app_module,
    "_draft_stream_hub",
    SimpleNamespace(ready=True),
)
```

- [ ] **Step 4: Extend the fixed-size operations snapshot**

`OperationalSnapshot`에 `postgres_notification_queue_usage: float`를 추가하고 같은 connection에서 다음 scalar query를 실행한다.

```python
raw_usage = connection.execute(
    sa.select(sa.func.pg_notification_queue_usage())
).scalar_one()
notification_usage = min(1.0, max(0.0, float(raw_usage)))
```

`/internal/operations`는 snapshot usage와 `_draft_stream_hub.ready`를 `draftStreaming` object로 serialize한다. In-memory 개발 mode에서 internal operations는 현재처럼 unavailable이다. schema version은 additive internal field이므로 `rqc-operations-v1`을 유지한다.

- [ ] **Step 5: Run observability tests**

Run:

```bash
uv run pytest -q tests/test_operational_events.py tests/test_operations_snapshot_postgres.py \
  tests/test_poc_api_app.py tests/test_draft_stream_hub.py \
  tests/test_chat_generation_worker.py tests/test_async_turn_output_api.py
```

Expected: raw data rejection과 bounded snapshot contract가 모두 pass한다.

- [ ] **Step 6: Commit observability**

```bash
git add src/relationship_quest_chat/operations/events.py \
  src/relationship_quest_chat/operations/snapshot.py \
  src/relationship_quest_chat/chat_generation_worker/loop.py \
  src/relationship_quest_chat/adapters/draft_stream/postgres.py \
  src/relationship_quest_chat/adapters/http/draft_stream.py \
  src/relationship_quest_chat/adapters/http/generation_sse.py \
  src/relationship_quest_chat/adapters/http/app.py \
  tests/test_operational_events.py tests/test_operations_snapshot_postgres.py \
  tests/test_poc_api_app.py tests/test_draft_stream_hub.py \
  tests/test_chat_generation_worker.py tests/test_async_turn_output_api.py
git commit -m "feat: observe postgres draft streaming health"
```

### Task 8: Client Q&A, Proxy Contract, and Rollout Runbook

**Files:**
- Create: `docs/deployment/chat-svc-draft-streaming-client-qa.md`
- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Modify: `docs/deployment/chat-svc-docker.md`
- Modify: `docs/runbooks/chat-svc-alerts.md`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Modify: `tests/test_chat_svc_compose_contract.py`

**Interfaces:**
- Consumes: Task 6의 exact HTTP/SSE contract와 Task 7 operations snapshot을 문서화한다.
- Produces: Platform/API proxy와 web/mobile client가 구현할 Q&A, fetch parsing, reconnect, rollout 절차를 제공한다.

- [ ] **Step 1: Write failing documentation contract tests**

`tests/test_chat_svc_contract_docs.py`에 새 route와 핵심 의미론이 모든 정본 문서에 존재하는지 검증한다.

```python
def test_draft_streaming_contract_documents_post_sse_and_get_recovery() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    platform = _read("platform-api-chat-contract.md")
    internal = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")

    for text in (qa, platform, internal, html):
        assert "/v1/runs/{runId}/messages:stream" in text
        assert "draft_delta" in text
        assert "draft_reset" in text
        assert "output_ready" in text
        assert "Last-Event-ID" in text
    assert "fetch" in qa
    assert "EventSource" in qa
    assert "SSE id" in qa
    assert "Redis Pub/Sub" in qa
    assert "delta마다 INSERT" in qa


def test_draft_streaming_docs_keep_notify_out_of_the_client_contract() -> None:
    qa = _read("chat-svc-draft-streaming-client-qa.md")
    assert "클라이언트가 PostgreSQL에 연결" not in qa
    assert "LISTEN/NOTIFY는 서버 내부 구현" in qa
```

`tests/test_chat_svc_compose_contract.py`에는 compose가 API와 generation worker 모두에게 같은 `RQC_DATABASE_URL`을 전달하며 Redis service를 추가하지 않았음을 고정한다.

- [ ] **Step 2: Run doc tests and confirm the missing document failure**

Run:

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_chat_svc_compose_contract.py
```

Expected: 새 Q&A file과 route 문구가 없어 fail한다.

- [ ] **Step 3: Write the client-facing Q&A document**

`chat-svc-draft-streaming-client-qa.md`는 최소한 다음 질문에 완전한 답을 제공한다.

1. 기존 `POST /messages`와 무엇이 다른가?
2. SSE 자체를 포기한 것인가?
3. 왜 native `EventSource`가 아니라 `fetch`를 사용하는가?
4. 한 network read와 한 delta는 같은가?
5. `draft_delta`의 `draftId`, `seq`, `text`를 어떻게 처리하는가?
6. 왜 draft event에는 SSE `id`가 없는가?
7. `draft_reset`을 받으면 어떤 UI state를 버리는가?
8. `sentence`와 `draft_delta`를 모두 append해야 하는가?
9. `output_ready`와 draft가 다르면 무엇이 정답인가?
10. `failed`가 오면 이미 표시한 draft를 어떻게 처리하는가?
11. 연결이 끊기면 POST를 재시도하는가, GET으로 복구하는가?
12. TTS/audio/video가 늦어도 text를 계속 표시하는가?
13. proxy에서 buffering/compression을 어떻게 꺼야 하는가?
14. PostgreSQL NOTIFY와 Redis는 클라이언트가 알아야 하는가?
15. delta마다 DB INSERT하지 않는 이유와 replay tradeoff는 무엇인가?

문서에는 다음 상태 reducer를 TypeScript 예제로 포함한다.

```typescript
type DraftState = {
  draftId: string | null;
  nextSeq: number;
  text: string;
  waitingForFinal: boolean;
};

function applyDraftDelta(state: DraftState, event: DraftDelta): DraftState {
  if (state.waitingForFinal) return state;
  if (state.draftId !== event.draftId) {
    if (event.seq !== 0) return { ...state, text: "", waitingForFinal: true };
    return { draftId: event.draftId, nextSeq: 1, text: event.text, waitingForFinal: false };
  }
  if (event.seq !== state.nextSeq) {
    return { ...state, text: "", waitingForFinal: true };
  }
  return { ...state, nextSeq: state.nextSeq + 1, text: state.text + event.text };
}
```

`output_ready` handler는 `segments.map(segment => segment.text).join(" ")`로 draft를 무조건 교체한다. `sentence`는 draft-aware client가 text에 중복 append하지 않는다.

- [ ] **Step 4: Rewrite the Platform proxy call sequence**

`platform-api-chat-contract.md`의 호출 순서를 다음처럼 바꾼다.

```text
신규 client:
POST /v1/runs/{runId}/messages:stream → 200 SSE
  accepted → draft_delta* → sentence/audio/video → output_ready|failed

disconnect recovery / 구버전 client:
POST /v1/runs/{runId}/messages → 202
GET  /v1/runs/{runId}/events + Last-Event-ID
```

Platform proxy는 upstream POST request body를 전달한 뒤 response buffering, compression, body aggregation을 끄고 각 SSE frame을 즉시 flush한다. POST stream timeout은 provider timeout뿐 아니라 TTS/VOD presentation 완료까지 포함하도록 기존 GET SSE timeout과 같은 장기 streaming 정책을 사용한다.

- [ ] **Step 5: Update internal API Markdown and HTML**

두 문서에 exact request body, 200 media type, ephemeral/durable ID 차이, event payload 예시, 503 envelope, GET recovery를 같은 내용으로 반영한다. HTML은 Markdown의 내용을 수동으로 축약하지 않고 동일한 field와 event 순서를 포함한다.

- [ ] **Step 6: Document capacity and rollout**

`chat-svc-docker.md`에 다음 운영 사실을 추가한다.

- chat-api replica마다 SQLAlchemy pool 외에 LISTEN 전용 PostgreSQL connection 하나를 추가로 사용한다.
- generation worker는 held listener connection을 만들지 않고 기존 engine pool로 짧은 autocommit `pg_notify()`를 실행한다.
- DB connection budget은 `API replicas × 1`을 기존 pool 총합에 더해 계산한다.
- Redis service와 migration은 필요하지 않다.

`chat-svc-deploy-rollback.md`에는 호환 가능한 rollout 순서를 다음처럼 기록한다.

1. 신규 API를 먼저 배포한다. 구 worker에서는 draft가 없지만 durable final은 정상이다.
2. API `draftStreaming.listenerReady=true`를 확인한다.
3. 신규 generation worker를 배포한다.
4. synthetic POST SSE에서 first delta와 final reconciliation을 확인한다.
5. rollback은 worker를 먼저 이전 digest로 내리고 API를 나중에 내린다. 새 worker의 NOTIFY를 구 API가 수신하지 않아도 durable final은 유지된다.

`chat-svc-alerts.md`에는 다음 초기 threshold를 추가한다.

- `listenerReady=false`가 2분 지속되면 warning으로 처리하고 신규 POST stream admission을 중단하되 기존 POST/GET은 유지한다.
- `notificationQueueUsage >= 0.25`가 5분 지속되면 warning으로 처리하고 API/worker replica 및 장기 transaction을 조사한다.
- `notificationQueueUsage >= 0.50`가 2분 지속되면 urgent로 처리하고 신규 draft stream rollout을 중단한 뒤 Redis Pub/Sub 이관 또는 traffic 제한을 검토한다.
- `generation.draft.stream_gap`가 5분에 3건 이상이면 warning으로 처리하고 queue overflow와 listener reconnect를 구분한다.

- [ ] **Step 7: Run documentation and OpenAPI tests**

Run:

```bash
uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_chat_svc_compose_contract.py \
  tests/test_poc_api_internal_auth.py tests/test_async_turn_output_api.py
```

Expected: Markdown/HTML/OpenAPI/compose assertions가 모두 pass한다.

- [ ] **Step 8: Commit client and operations documentation**

```bash
git add docs/deployment/chat-svc-draft-streaming-client-qa.md \
  docs/deployment/platform-api-chat-contract.md \
  docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html \
  docs/deployment/chat-svc-docker.md docs/runbooks/chat-svc-alerts.md \
  docs/runbooks/chat-svc-deploy-rollback.md tests/test_chat_svc_contract_docs.py \
  tests/test_chat_svc_compose_contract.py
git commit -m "docs: specify draft streaming client contract"
```

### Task 9: Full Verification and Release Evidence

**Files:**
- Modify only if a verification failure identifies a defect in a file changed by Tasks 1-8.

**Interfaces:**
- Consumes: 모든 prior task의 committed behavior를 사용한다.
- Produces: lint, complete serving test suite, optional live PostgreSQL suite, clean diff evidence를 제공한다.

- [ ] **Step 1: Run formatting and static lint gates**

Run:

```bash
uv run ruff check src tests
git diff --check
```

Expected: both commands exit 0 without warnings.

- [ ] **Step 2: Run all draft-streaming focused tests together**

Run:

```bash
uv run pytest -q tests/test_draft_stream.py tests/test_postgres_draft_stream.py \
  tests/test_draft_stream_hub.py tests/test_async_turn_output_api.py \
  tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py \
  tests/test_operational_events.py tests/test_operations_snapshot_postgres.py \
  tests/test_chat_svc_contract_docs.py tests/test_chat_svc_compose_contract.py
```

Expected: every non-PostgreSQL test passes. PostgreSQL-marked tests pass when `RQC_DATABASE_URL` is configured and otherwise skip for that single reason.

- [ ] **Step 3: Run the complete serving suite**

Run:

```bash
uv run pytest
```

Expected: baseline `1936 passed, 257 skipped`에서 신규 tests만 증가하며 failure는 0이다. Skip 증가는 live PostgreSQL 환경 부재로 표시된 `pg` tests에서만 허용한다.

- [ ] **Step 4: Run the live PostgreSQL transport suite when the fixture is available**

Run:

```bash
uv run pytest -q -m pg tests/test_postgres_draft_stream.py \
  tests/test_operations_snapshot_postgres.py
```

Expected: publisher → PostgreSQL → listener → hub 전달, notification queue snapshot이 모두 pass한다.

- [ ] **Step 5: Inspect commit and workspace boundaries**

Run:

```bash
git status --short
git log --oneline --decorate -12
git diff 4744296...HEAD --stat
```

Expected: 계획에 명시된 source, tests, docs만 변경되고 PR1 Task 10의 다른 worktree 변경은 포함되지 않는다. Worktree는 clean해야 한다.

- [ ] **Step 6: Keep verification as a clean terminal gate**

Step 1-5에서 failure가 발생하면 Task 9에서 임시 수정하거나 별도 commit을 만들지 않는다.
실패를 처음 도입한 Task 1-8로 돌아가 그 task의 failing test, implementation step, focused
test, exact `git add` 목록을 다시 수행한다. 모든 command가 pass한 상태에서는 Task 9가
새 파일이나 commit을 만들지 않으며, `git status --short`의 빈 출력이 최종 결과다.
