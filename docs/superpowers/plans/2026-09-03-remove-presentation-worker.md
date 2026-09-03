# Presentation Worker 제거 및 커밋 직후 음성 발화 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax로 진행 상황을 추적한다.

**Goal:** presentation worker와 그 outbox(`presentation_jobs`), `turn_outputs`, audio/video durable event, VOD 어댑터를 제거하고, 확정된 텍스트를 커밋 직후 곧바로 voice-service에 한 번 발화하는 경로만 남긴다.

**Architecture:** 텍스트가 유일한 진실이고 음성은 부가 서비스다. `commit_generation_text`/`commit_opening_text`가 job을 READY terminal까지 원자적으로 끝내므로, 별도 presentation 단계는 존재 이유가 없다. 발화는 `/finalize`가 이미 쓰는 in-process 방식(`speak_final_dialogue`)을 일반화한 함수 하나로 통일하고, inline SSE 경로와 worker 경로 모두 커밋 성공 직후 fire-and-forget으로 호출한다. 음성 데이터는 voice-service → streaming-gateway 회선으로 앱에 직접 전달되므로 SSE 연결이 끊겨도 발화는 진행된다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 Core, PostgreSQL, pytest, Ruff.

**Spec:** `docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md` (12장 "Text와 presentation 분리"는 이 계획으로 폐기되며, Task 7에서 문서를 갱신한다.)

## Global Constraints

- 작업 브랜치는 현재 worktree의 `main`에서 새 브랜치 `codex/remove-presentation-worker`를 만들어 진행한다. worktree에 이미 있는 사용자 변경(compose/env/README/CLAUDE.md/data)은 커밋에 포함하지 않는다.
- TTS 실패는 로그와 ops event만 남기고 절대 raise하지 않으며, 텍스트 terminal(output_ready/failed)을 바꾸지 않는다.
- DB connection을 쥔 채 TTS를 호출하지 않는다. 발화는 커밋 트랜잭션이 끝난 뒤에만 한다.
- `RQC_TEXT_ONLY_BETA=true`이면 어떤 경로에서도 TTS를 호출하지 않는다.
- 고정 opening replay(`READY_REPLAY` disposition)와 terminal replay에서는 발화하지 않는다. 발화는 "이번 요청에서 새로 커밋된 경우"에만 일어난다.
- `presentation_jobs`/`turn_outputs` 테이블 자체는 이번 릴리스에서 drop하지 않는다. 코드가 더 이상 읽고 쓰지 않는 상태로 한 릴리스를 유지한 뒤 별도 migration으로 drop한다.
- 각 task는 실패하는 테스트를 먼저 확인하고 최소 구현으로 통과시킨다. 커밋에는 해당 task의 파일만 포함한다.
- 전체 게이트: `uv run pytest -q`와 `uv run ruff check`가 통과해야 한다.

## 배포 순서 (구현 뒤 운영 절차 — 코드 task 아님)

1. chat-api와 chat-generation-worker를 새 이미지로 배포한다.
2. `SELECT count(*) FROM runtime.presentation_jobs WHERE status IN ('PENDING','RUNNING')`이 0이 되고 outbox가 비었음을 확인한다.
3. chat-presentation-worker 컨테이너를 내린다.
4. 다음 릴리스에서 `presentation_jobs`, `turn_outputs` drop migration을 별도 계획으로 진행한다.

---

### Task 1: voice_dispatch 일반화 — `speak_committed_segments`

**Files:**
- Modify: `src/relationship_quest_chat/application/voice_dispatch.py`
- Test: `tests/test_voice_dispatch.py` (신규)

**Interfaces:**
- Consumes: `TtsClient`, `TtsUtterance.build`, `VoiceChannel` (`ports/turn_output.py`), `TtsDispatchMode`, `TextSegment`, `segment_dialogue` (`domain/turn_output.py`)
- Produces: `speak_committed_segments(tts, *, channel, run_id, turn_ref, segments, mode) -> int` — Task 2와 Task 3이 이 시그니처 그대로 호출한다. 기존 `speak_final_dialogue`는 이 함수를 감싸는 wrapper로 유지되어 `/finalize` 경로(`chapter_close.py:602`)가 변경 없이 동작한다.

- [ ] **Step 1: 실패하는 테스트를 작성한다**

```python
"""tests/test_voice_dispatch.py — 커밋된 segments를 음성 채널로 보내는 규약."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from relationship_quest_chat.application.voice_dispatch import (
    speak_committed_segments,
    speak_final_dialogue,
)
from relationship_quest_chat.domain.turn_output import TextSegment, TtsDispatchMode
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance, VoiceChannel

_CHANNEL = VoiceChannel(
    client_id="client-1",
    character_uid=UUID("00000000-0000-0000-0000-000000000001"),
    user_id="user-1",
    voice_set="voice-uuid",
)
_SEGMENTS = (TextSegment("segment-0", "첫 문장."), TextSegment("segment-1", "둘째 문장."))


@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.utterances.append(utterance)
        return AudioResult(f"audio/{utterance.segment_id}")


class _FailingTts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        raise RuntimeError("tts unavailable")


def test_sentence_mode_sends_one_request_per_segment_in_order() -> None:
    tts = _RecordingTts()
    accepted = speak_committed_segments(
        tts, channel=_CHANNEL, run_id="run-1", turn_ref="3", segments=_SEGMENTS
    )
    assert accepted == 2
    assert [(u.turn_ref, u.seq, u.segment_id, u.text) for u in tts.utterances] == [
        ("3", 0, "segment-0", "첫 문장."),
        ("3", 1, "segment-1", "둘째 문장."),
    ]


def test_utterance_mode_sends_whole_line_once() -> None:
    tts = _RecordingTts()
    accepted = speak_committed_segments(
        tts,
        channel=_CHANNEL,
        run_id="run-1",
        turn_ref="3",
        segments=_SEGMENTS,
        mode=TtsDispatchMode.UTTERANCE,
    )
    assert accepted == 1
    assert tts.utterances[0].seq == 0
    assert tts.utterances[0].segment_id == "utterance"
    assert tts.utterances[0].text == "첫 문장.\n둘째 문장."


def test_no_client_or_channel_or_segments_returns_zero() -> None:
    assert speak_committed_segments(
        None, channel=_CHANNEL, run_id="r", turn_ref="1", segments=_SEGMENTS
    ) == 0
    assert speak_committed_segments(
        _RecordingTts(), channel=None, run_id="r", turn_ref="1", segments=_SEGMENTS
    ) == 0
    assert speak_committed_segments(
        _RecordingTts(), channel=_CHANNEL, run_id="r", turn_ref="1", segments=()
    ) == 0


def test_failure_never_raises_and_counts_only_accepted() -> None:
    accepted = speak_committed_segments(
        _FailingTts(), channel=_CHANNEL, run_id="r", turn_ref="1", segments=_SEGMENTS
    )
    assert accepted == 0


def test_speak_final_dialogue_still_uses_final_turn_ref() -> None:
    tts = _RecordingTts()
    accepted = speak_final_dialogue(
        tts, channel=_CHANNEL, run_id="run-1", dialogue="마지막 문장."
    )
    assert accepted == 1
    assert tts.utterances[0].turn_ref == "final"
```

- [ ] **Step 2: 테스트가 실패함을 확인한다**

Run: `uv run pytest tests/test_voice_dispatch.py -v`
Expected: FAIL — `ImportError: cannot import name 'speak_committed_segments'`

- [ ] **Step 3: 최소 구현을 작성한다**

`voice_dispatch.py`에 아래 함수를 추가하고, `speak_final_dialogue` 본문을 이 함수 호출로 바꾼다.

```python
from collections.abc import Sequence

from relationship_quest_chat.domain.turn_output import (
    TextSegment,
    TtsDispatchMode,
    segment_dialogue,
)

UTTERANCE_SEGMENT_ID = "utterance"


def speak_committed_segments(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    turn_ref: str,
    segments: Sequence[TextSegment],
    mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
) -> int:
    """커밋된 segments를 채널에 보낸다. 수락된 요청 수를 돌려주고 절대 raise하지 않는다.

    SENTENCE는 문장마다 한 요청을 순서대로 보내고, UTTERANCE는 전체 대사를 seq 0
    한 요청으로 보낸다. 클라이언트나 채널이 없거나 segments가 비면 아무것도
    호출하지 않고 0을 돌려준다. 각 요청은 한 번만 시도한다.
    """

    if tts is None or channel is None or not segments:
        return 0
    if TtsDispatchMode(mode) is TtsDispatchMode.UTTERANCE:
        whole = "\n".join(segment.text for segment in segments)
        pieces = [(UTTERANCE_SEGMENT_ID, whole)]
    else:
        pieces = [(segment.segment_id, segment.text) for segment in segments]
    accepted = 0
    for seq, (segment_id, text) in enumerate(pieces):
        utterance = TtsUtterance.build(
            channel=channel,
            run_id=run_id,
            turn_ref=turn_ref,
            seq=seq,
            segment_id=segment_id,
            text=text,
        )
        try:
            tts.speak(utterance)
        except Exception:
            LOGGER.exception(
                "committed dialogue TTS dispatch failed for %s turn %s seq %d",
                run_id,
                turn_ref,
                seq,
            )
            continue
        accepted += 1
    return accepted
```

`speak_final_dialogue`는 시그니처를 유지한 채 다음처럼 위임한다.

```python
def speak_final_dialogue(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    dialogue: str,
    mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
) -> int:
    segments = tuple(
        TextSegment(f"final-{seq}", text)
        for seq, text in enumerate(segment_dialogue(dialogue))
    )
    return speak_committed_segments(
        tts,
        channel=channel,
        run_id=run_id,
        turn_ref=FINAL_TURN_REF,
        segments=segments,
        mode=mode,
    )
```

주의: UTTERANCE mode의 final 경로는 기존에 `segment_id="final"`을 썼지만 이제 `"utterance"`가 된다. idempotency key는 `(run_id, turn_ref, seq, text)`로 계산되므로(`tts_idempotency_key`) 중복 발화 위험은 없다. `tests/test_application_collaborators.py`의 도달성 검사(`speak_final_dialogue` 항목)는 이름이 유지되므로 통과한다.

- [ ] **Step 4: 테스트가 통과함을 확인한다**

Run: `uv run pytest tests/test_voice_dispatch.py tests/test_application_collaborators.py -v`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/application/voice_dispatch.py tests/test_voice_dispatch.py
git commit -m "feat(voice): generalize committed-segment dispatch for post-commit speech"
```

---

### Task 2: inline SSE 경로에 커밋 직후 발화를 연결한다

**Files:**
- Modify: `src/relationship_quest_chat/application/inline_generation.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py:274` (서비스 생성부)
- Test: `tests/test_inline_generation_voice.py` (신규)

**Interfaces:**
- Consumes: Task 1의 `speak_committed_segments(tts, *, channel, run_id, turn_ref, segments, mode) -> int`
- Produces: `InlineGenerationService.__init__`에 keyword 인자 `tts: TtsClient | None = None`, `tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE`, `text_only_beta: bool = False`, `voice_live_channel_ttl_seconds: float = 30.0`이 추가된다. 내부 메서드 `dispatch_voice(job, segments, *, opened_at) -> None`은 fire-and-forget task를 만들고, 테스트는 `service._speech_tasks`를 await해 완료를 기다린다.

설계 근거를 요약한다. 발화 task는 `output_ready`를 yield하기 **전**에 `asyncio.create_task`로 예약한다. yield 후에 호출하면 클라이언트가 끊긴 경우 `GeneratorExit`이 먼저 발생해서 "commit은 성공했지만 SSE가 끊긴" 케이스에 발화가 누락된다. task 예약은 non-blocking이므로 output_ready 이벤트 전달을 지연시키지 않고, 음성은 voice-service → streaming-gateway 회선으로 앱에 직접 도달한다. TTS 호출은 `asyncio.to_thread`로 실행해서 inline DB 스레드 풀(`BoundedCallRunner`)을 점유하지 않으며, `load_run`(DB 읽기)만 `_calls.run`으로 실행한 뒤 connection을 놓고 나서 발화한다.

- [ ] **Step 1: 실패하는 테스트를 작성한다**

```python
"""tests/test_inline_generation_voice.py — inline 커밋 직후 발화 규약."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.application.safety import DEFAULT_SAFETY_POLICY
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.turn_output import character_text_segments
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance
from tests.test_split_run_repository_contract import _created

_DATA = Path(__file__).resolve().parents[1] / "data"


class _Calls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class _Lease:
    async def release(self):
        pass


class _Capacity:
    async def acquire(self):
        return _Lease()


@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.utterances.append(utterance)
        return AudioResult(f"audio/{utterance.segment_id}")


class _FailingTts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        raise RuntimeError("tts unavailable")


class _OpeningText:
    def __init__(self, repository: InMemoryChapterRunRepository) -> None:
        self.repository = repository

    async def stream_opening(self, job):
        persisted = self.repository.load_run(job.run_id)
        yield GeneratedTurnText(
            segments=character_text_segments("생성된 오프닝 문장."),
            dialogue="생성된 오프닝 문장.",
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


def _repository() -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
    _created(repository, "run-voice-inline")
    return repository


def _service(repository, tts, **overrides) -> InlineGenerationService:
    kwargs = dict(
        text=_OpeningText(repository),
        capacity=_Capacity(),
        calls=_Calls(),
        lease_seconds=10,
        provider_timeout_seconds=5,
        safety_policy=DEFAULT_SAFETY_POLICY,
        generated_session_opening_enabled=True,
        tts=tts,
    )
    kwargs.update(overrides)
    return InlineGenerationService(repository, **kwargs)


async def _drain(session) -> list[str]:
    return [event.event for event in [e async for e in session.events()] if event.event]


async def _settle(service) -> None:
    await asyncio.gather(*service._speech_tasks, return_exceptions=True)


def test_fresh_opening_commit_dispatches_voice_and_yields_output_ready_first() -> None:
    async def scenario():
        tts = _RecordingTts()
        service = _service(_repository(), tts)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        assert events[-1] == "output_ready"
        await _settle(service)
        assert [u.turn_ref for u in tts.utterances] == ["0"]
        assert tts.utterances[0].channel.client_id == "client-1"
        assert tts.utterances[0].channel.voice_set == "1-ai"

    asyncio.run(scenario())


def test_terminal_replay_does_not_dispatch_again() -> None:
    async def scenario():
        tts = _RecordingTts()
        repository = _repository()
        service = _service(repository, tts)
        first = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        await _drain(first)
        await _settle(service)
        replay = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(replay)
        await _settle(service)
        assert events[-1] == "output_ready"
        assert len(tts.utterances) == 1

    asyncio.run(scenario())


def test_text_only_beta_and_missing_client_never_dispatch() -> None:
    async def scenario():
        tts = _RecordingTts()
        service = _service(_repository(), tts, text_only_beta=True)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        await _drain(session)
        await _settle(service)
        assert tts.utterances == []

        quiet = _RecordingTts()
        service_no_client = _service(_repository(), quiet)
        session = await service_no_client.open_opening(
            "run-voice-inline", "open-2", tts_client_id=None
        )
        await _drain(session)
        await _settle(service_no_client)
        assert quiet.utterances == []

    asyncio.run(scenario())


def test_tts_failure_never_disturbs_output_ready() -> None:
    async def scenario():
        service = _service(_repository(), _FailingTts())
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        await _settle(service)
        assert events[-1] == "output_ready"

    asyncio.run(scenario())


def test_expired_live_channel_ttl_skips_dispatch() -> None:
    async def scenario():
        tts = _RecordingTts()
        service = _service(_repository(), tts, voice_live_channel_ttl_seconds=0.0)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        session._opened_at -= 1.0
        events = await _drain(session)
        await _settle(service)
        assert events[-1] == "output_ready"
        assert tts.utterances == []

    asyncio.run(scenario())
```

- [ ] **Step 2: 테스트가 실패함을 확인한다**

Run: `uv run pytest tests/test_inline_generation_voice.py -v`
Expected: FAIL — `TypeError: InlineGenerationService.__init__() got an unexpected keyword argument 'tts'`

- [ ] **Step 3: InlineGenerationService에 발화 훅을 구현한다**

`inline_generation.py`의 import에 다음을 추가한다.

```python
from relationship_quest_chat.application.voice_dispatch import speak_committed_segments
from relationship_quest_chat.domain.turn_output import TtsDispatchMode
from relationship_quest_chat.ports.turn_output import TtsClient, VoiceChannel
```

`InlineGenerationService.__init__`(82행)에 keyword 인자와 상태를 추가한다.

```python
        tts: TtsClient | None = None,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        text_only_beta: bool = False,
        voice_live_channel_ttl_seconds: float = 30.0,
```

```python
        self._tts = tts
        self._tts_dispatch_mode = TtsDispatchMode(tts_dispatch_mode)
        self._text_only_beta = text_only_beta
        self._voice_live_channel_ttl = voice_live_channel_ttl_seconds
        self._speech_tasks: set[asyncio.Task[None]] = set()
```

서비스에 두 메서드를 추가한다.

```python
    def dispatch_voice(
        self,
        job: GenerationJob,
        segments: tuple[TextSegment, ...],
        *,
        opened_at: float,
    ) -> None:
        """커밋 직후 한 번, 확정 segments를 음성 채널로 보내는 task를 예약한다.

        output_ready yield보다 먼저 예약해야 클라이언트가 끊겨도 발화가 살아남는다.
        예약만 하고 기다리지 않으므로 텍스트 이벤트 전달을 지연시키지 않는다.
        """

        if self._tts is None or self._text_only_beta:
            return
        if job.tts_client_id is None or not segments:
            return
        if time.monotonic() - opened_at > self._voice_live_channel_ttl:
            return
        task = asyncio.create_task(self._speak_committed(job, segments))
        self._speech_tasks.add(task)
        task.add_done_callback(self._speech_tasks.discard)

    async def _speak_committed(
        self, job: GenerationJob, segments: tuple[TextSegment, ...]
    ) -> None:
        try:
            persisted = await self._calls.run(self._repository.load_run, job.run_id)
            channel = VoiceChannel(
                client_id=job.tts_client_id,
                character_uid=persisted.character_uid,
                user_id=persisted.user_id,
                voice_set=persisted.voice_set,
            )
            await asyncio.to_thread(
                speak_committed_segments,
                self._tts,
                channel=channel,
                run_id=job.run_id,
                turn_ref=str(job.turn_no),
                segments=segments,
                mode=self._tts_dispatch_mode,
            )
        except Exception:
            LOGGER.exception("inline voice dispatch failed for %s", job.run_id)
```

`TextSegment`는 이미 `domain/turn_output` import 목록에 없으면 추가한다. `InlineGenerationSession.__init__`(311행)에 `self._opened_at = time.monotonic()`을 추가한다.

호출 지점은 세 곳이며, 모두 fresh commit 직후 `self._committed = True` 다음 줄이다. terminal replay(`events()` 앞부분의 `self._terminal is not None` 분기)와 `READY_REPLAY` disposition은 commit을 거치지 않으므로 자연히 발화하지 않는다.

일반 대화 경로(약 466행, `commit_generation_text` 성공 뒤):

```python
                    self._committed = True
                    self._service.dispatch_voice(
                        self.job,
                        committed.job.committed_segments,
                        opened_at=self._opened_at,
                    )
```

생성 opening 경로(약 645행, `_commit_opening` 성공 뒤)와 opening fallback 경로(약 702행):

```python
                    self._committed = True
                    self._service.dispatch_voice(
                        self.job,
                        committed.job.committed_segments,
                        opened_at=self._opened_at,
                    )
```

- [ ] **Step 4: app 조립부를 연결한다**

`adapters/http/app.py:274`의 `InlineGenerationService(...)` 생성에 인자를 추가한다.

```python
_inline_generation = InlineGenerationService(
    _store._repository,
    text=_inline_text,
    capacity=_inline_capacity,
    calls=_inline_calls,
    lease_seconds=_inline_settings.worker_lease_seconds,
    provider_timeout_seconds=_inline_settings.provider_timeout_seconds,
    generated_session_opening_enabled=(_inline_settings.generated_session_opening_enabled),
    tts=tts_client_for(
        base_url=_inline_settings.tts_base_url,
        api_token=_inline_settings.tts_internal_token or _inline_settings.internal_auth_token,
        timeout_seconds=_inline_settings.tts_timeout_seconds,
    ),
    tts_dispatch_mode=_inline_settings.tts_dispatch_mode,
    text_only_beta=_inline_settings.text_only_beta,
    voice_live_channel_ttl_seconds=_inline_settings.presentation_live_channel_ttl_seconds,
)
```

(설정 필드 이름은 Task 5에서 `voice_live_channel_ttl_seconds`로 바뀐다. 이 시점에는 기존 이름을 그대로 쓴다.)

- [ ] **Step 5: 테스트가 통과함을 확인한다**

Run: `uv run pytest tests/test_inline_generation_voice.py tests/test_inline_generation.py -v`
Expected: PASS

- [ ] **Step 6: 커밋한다**

```bash
git add src/relationship_quest_chat/application/inline_generation.py src/relationship_quest_chat/adapters/http/app.py tests/test_inline_generation_voice.py
git commit -m "feat(inline): dispatch committed dialogue to voice channel right after commit"
```

---

### Task 3: generation worker 경로를 커밋 직후 발화로 단순화한다

**Files:**
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Test: `tests/test_chat_generation_worker.py` (기존 파일 수정)

**Interfaces:**
- Consumes: Task 1의 `speak_committed_segments(tts, *, channel, run_id, turn_ref, segments, mode) -> int`
- Produces: `GenerationWorker.__init__`에서 `media: MediaClient` 인자가 사라진다. worker는 스트리밍 중 문장별 TTS(`_accept_sentence` → `_speak_in_order`)를 유지하되, `legacy_presentation` 분기, `_finish_presentation`, `_render_or_fallback`, audio/video event 방출, `complete_generation` 호출을 모두 제거한다.

동작 정리를 먼저 한다. 현재 worker의 `_process`(218행)는 `job.committed_turn_no is not None`이면 "이미 커밋됐지만 presentation이 안 끝난 구 형식 job"으로 보고 `_finish_presentation`(TTS 재발화 + VOD 렌더 + `turn_outputs` insert + `complete_generation`)을 실행했다. 새 형식에서 `commit_generation_text`는 job을 READY까지 원자적으로 끝내므로 재클레임될 수 없고, 이 분기 전체가 죽은 코드가 된다. 스트리밍 중 문장별 발화는 지금도 살아있는 가치이므로 유지하되, 그 결과인 `audio_ref`를 어디에도 기록하지 않는다(음성은 gateway 회선으로 직접 간다).

- [ ] **Step 1: 실패하는 테스트를 확인·수정한다**

`tests/test_chat_generation_worker.py`에서 다음을 수행한다.

1. `test_worker_persists_ready_text_and_presentation_outbox`(1461행)와 `test_generation_worker_does_not_start_media`(1425행) 등 `FakeMedia`/`media=` 인자를 쓰는 테스트에서 `media=` 인자와 media 관련 단언을 제거한다. presentation outbox 단언(`claim_presentation_jobs`로 잡히는지 확인하는 부분)은 Task 4에서 저장소가 outbox 기록을 멈춘 뒤 제거하므로, 이 task에서는 worker 생성 인자만 고친다.
2. 새 테스트를 추가한다.

```python
def test_worker_speaks_streamed_sentences_without_finishing_presentation() -> None:
    """worker는 스트리밍 문장을 발화하되 turn_outputs/audio/video를 만들지 않는다."""
    repository = _repository_with_job()
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts
    ).run_once()

    assert [segment_id for segment_id, _ in tts.calls] == ["segment-0", "segment-1"]
    events = repository.generation_events_after("run_1", after_event_id=0)
    event_types = [event.event_type for event in events]
    assert "audio" not in event_types
    assert "video" not in event_types
    assert event_types[-1] == "output_ready"


def test_generation_worker_no_longer_accepts_media() -> None:
    import inspect

    from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker

    assert "media" not in inspect.signature(GenerationWorker.__init__).parameters
```

Run: `uv run pytest tests/test_chat_generation_worker.py -v`
Expected: 새 테스트 두 개가 FAIL한다(`media` 인자가 아직 존재하고, audio event가 아직 방출되지 않는지는 기존 경로 기준으로 확인).

- [ ] **Step 2: loop.py를 단순화한다**

`chat_generation_worker/loop.py`에서 다음을 수행한다.

1. `__init__`에서 `media: MediaClient` 인자와 `self._media`를 제거하고, `MediaClient` import를 지운다.
2. `_process`(216행)에서 `legacy_presentation` 변수를 지우고, 채널 결정을 무조건 실행한다.

```python
    async def _process(self, job: GenerationJob) -> None:
        started = time.monotonic()
        segments: list[TextSegment] = []
        tts_tasks: dict[int, asyncio.Task[str | None]] = {}
        repo_lock = threading.Lock()
        heartbeat = asyncio.create_task(self._lease_heartbeat(job, repo_lock))
        try:
            try:
                channel = await self._voice_channel(job, repo_lock)
                committed_job = await self._generate_and_commit(
                    job, segments, tts_tasks, repo_lock, channel=channel
                )
                if committed_job is None:
                    return
                job = committed_job
            except ChapterRepositoryError:
                ...  # 기존 stale-claim 처리 유지
            except Exception as exc:
                ...  # 기존 실패 처리 유지
            await self._await_sentence_speech(tts_tasks)
            emit_operational_event(
                LOGGER,
                "generation.completed",
                role="generation",
                executionMode="worker",
                attempt=job.attempts,
                latencyMs=max(0, round((time.monotonic() - started) * 1000)),
            )
        finally:
            ...  # 기존 finally 유지
```

3. `_finish_presentation`(1043행), `_render_or_fallback`(1289행), `_emit_once`(1268행)와 `GenerationEventType.AUDIO`/`VIDEO` 방출 코드를 삭제하고, 대기만 담당하는 헬퍼를 추가한다.

```python
    async def _await_sentence_speech(
        self, tts_tasks: dict[int, asyncio.Task[str | None]]
    ) -> None:
        """스트리밍 중 예약된 문장 발화가 끝나기를 기다린다. 실패는 이미 로그됐다."""

        if tts_tasks:
            await asyncio.gather(*set(tts_tasks.values()), return_exceptions=True)
```

4. `_generate_and_commit`(376행)의 `committed_turn_no is not None` 재클레임 분기(422~424행)는 유지한다. 커밋과 발화 사이에 worker가 죽으면 job이 READY로 재클레임되는데, 이때 `_normalize_segments(job.committed_segments)`를 `_accept_sentence`로 흘려 발화만 다시 시도하는 기존 동작이 그대로 맞는다. `job.status is not GenerationStatus.READY`일 때만 sentence event를 방출하는 기존 가드도 유지한다.
5. `_speak_or_fallback`의 반환값 `audio_ref`는 더 이상 소비되지 않지만 시그니처는 그대로 둔다(문장 체인 직렬화에 쓰인다).
6. `presentation.`으로 시작하는 event를 이 파일에서 방출하는 곳이 없는지 `rg -n 'presentation' src/relationship_quest_chat/chat_generation_worker/loop.py`로 확인하고 남은 참조(주석 포함)를 정리한다.

- [ ] **Step 3: __main__.py에서 VOD 의존을 제거한다**

`chat_generation_worker/__main__.py`(107~110행)에서 `media=vod_client_for(...)` 인자를 삭제하고 `vod_client_for` import를 지운다.

- [ ] **Step 4: 테스트가 통과함을 확인한다**

Run: `uv run pytest tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py -v`
Expected: PASS (outbox 단언을 유지한 기존 테스트는 Task 4 전까지 저장소가 계속 outbox를 기록하므로 통과한다)

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/chat_generation_worker/loop.py src/relationship_quest_chat/chat_generation_worker/__main__.py tests/test_chat_generation_worker.py
git commit -m "refactor(worker): drop legacy presentation finishing and media rendering"
```

---

### Task 4: 저장소·포트·도메인에서 presentation 표면을 제거한다

**Files:**
- Delete: `src/relationship_quest_chat/presentation_worker/` (`__init__.py`, `__main__.py`, `loop.py`)
- Delete: `src/relationship_quest_chat/ports/presentation_repository.py`
- Delete: `src/relationship_quest_chat/adapters/outbound/vod.py`
- Delete: `tests/test_presentation_worker.py`, `tests/test_presentation_worker_main.py`
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`, `src/relationship_quest_chat/ports/turn_output.py`, `src/relationship_quest_chat/domain/turn_output.py`, `src/relationship_quest_chat/adapters/storage/postgres/repository.py`, `src/relationship_quest_chat/adapters/storage/in_memory.py`, `src/relationship_quest_chat/adapters/outbound/catalog.py`, `src/relationship_quest_chat/operations/snapshot.py`, `src/relationship_quest_chat/operations/events.py`, `src/relationship_quest_chat/adapters/http/app.py`
- Test: `tests/test_turn_output_repository_contract.py`, `tests/test_async_turn_output_api.py`, `tests/test_turn_output_domain.py`, `tests/test_session_opening_repository.py`, `tests/test_inline_generation_postgres_integration.py`, `tests/test_chat_svc_observability.py`, `tests/test_operational_events.py`, `tests/test_operations_snapshot.py`, `tests/test_legacy_path_retired.py`, `tests/test_outbound_internal_tts.py`(인접 확인), `tests/test_chat_generation_worker.py`

**Interfaces:**
- Consumes: Task 3까지 완료된 코드. 이 시점에서 `claim_presentation_jobs` 등 presentation 메서드의 프로덕션 호출자는 없다.
- Produces: `ChapterRunRepository` 프로토콜에서 presentation 메서드 다섯 개와 `complete_generation`이 사라진다. `domain/turn_output.py`에서 `PresentationJob`, `PresentationStatus`, `TurnOutput`, `GenerationEventType.AUDIO`/`VIDEO`가 사라진다. `ports/turn_output.py`에서 `MediaClient`, `VideoResult`가 사라진다.

제거 항목을 파일별로 명시한다. 각 항목을 지운 뒤 `rg -n '<symbol>' src tests`로 잔존 참조가 없음을 확인한다.

| 파일 | 제거 대상 |
| --- | --- |
| `ports/chapter_run_repository.py` | `claim_presentation_jobs`, `renew_presentation_lease`, `complete_presentation`, `fail_presentation_job`(344~360행 부근), `load_presentation_context`, `complete_generation`, import 목록의 `PresentationJob`/`TurnOutput` |
| `ports/presentation_repository.py` | 파일 전체 |
| `ports/turn_output.py` | `VideoResult`(23행), `MediaClient`(109~119행) |
| `domain/turn_output.py` | `PresentationJob`(211행), `PresentationStatus`, `TurnOutput`(258~300행, `ready`/`presentation_ref` 포함), `GenerationEventType.AUDIO`/`VIDEO`(146~147행) |
| `adapters/storage/postgres/repository.py` | `presentation_jobs` insert 3곳(약 1315, 1583, 1843행), `turn_outputs` insert 2곳(1739, 2161행), `complete_generation`(1727행), presentation 메서드 일체(2077~2400행 부근: `claim_presentation_jobs`, `renew_presentation_lease`, `complete_presentation`, `fail_presentation_job`, `load_presentation_context`), `PresentationStatus` import |
| `adapters/storage/in_memory.py` | `_PresentationJob` dataclass와 `self._presentation_jobs`(362행), insert 3곳(1078, 1296, 1472행), `complete_generation`, presentation 메서드 일체(1637~1905행 부근), `_TurnOutput` 흔적 |
| `adapters/outbound/vod.py` | 파일 전체 (`HttpVodClient`, `vod_client_for`, `LocalVodClient`) |
| `adapters/outbound/catalog.py` | `VOD_RENDER`(49행)와 카탈로그 등록(87행) |
| `operations/snapshot.py` | `presentation` 필드(28행)와 `_read_queue(connection, schema.presentation_jobs)`(75행) |
| `operations/events.py` | `presentation.failed`/`presentation.lease_recovered`/`presentation.retry`(87~89행) |
| `adapters/http/app.py` | ops 응답의 `"presentation"` 항목(683행), 945행 docstring의 audio/video 서술("accepted, draft_delta, draft_reset, sentence, output_ready 또는 failed"로 수정) |
| `presentation_worker/` | 패키지 전체 |

주의: schema(`adapters/storage/postgres/schema.py`)의 `presentation_jobs`/`turn_outputs` 테이블 정의는 이번 릴리스에 남긴다(Global Constraints 참조). 코드가 참조하지 않는 테이블 정의만 남는 상태가 목표다.

- [ ] **Step 1: 실패 상태를 만든다 — 테스트를 먼저 정리한다**

다음 테스트 파일에서 presentation/turn_outputs/audio/video 관련 테스트와 단언을 제거하거나 수정한다.

1. `tests/test_presentation_worker.py`, `tests/test_presentation_worker_main.py`를 삭제한다.
2. `tests/test_turn_output_repository_contract.py`(16곳), `tests/test_async_turn_output_api.py`(28곳), `tests/test_turn_output_domain.py`(20곳), `tests/test_session_opening_repository.py`, `tests/test_inline_generation_postgres_integration.py`, `tests/test_operations_snapshot.py`에서 presentation job·turn_outputs·audio/video event를 단언하는 부분을 지운다. 계약의 새 모습은 "commit 후 event 시퀀스가 sentence*를 지나 output_ready로 끝나고, audio/video event와 presentation outbox 항목이 존재하지 않는다"이다. 예를 들어 outbox 단언은 다음으로 대체한다.

```python
    events = repository.generation_events_after(run_id, after_event_id=0)
    assert [e.event_type for e in events if e.event_type in {"audio", "video"}] == []
    assert not hasattr(repository, "claim_presentation_jobs")
```

3. `tests/test_chat_generation_worker.py`에서 Task 3이 남겨둔 outbox 단언(`test_worker_persists_ready_text_and_presentation_outbox` 등)을 위 모습으로 바꾸고 테스트 이름도 `test_worker_persists_ready_text_atomically`로 바꾼다.
4. `tests/test_chat_svc_observability.py`(573, 634, 636행)와 `tests/test_operational_events.py`(251~253행)에서 `presentation.*` event 케이스를 제거한다.
5. `tests/test_legacy_path_retired.py`의 `PRODUCTION_ROOTS`에서 `"presentation_worker.__main__"`을 제거한다.

Run: `uv run pytest tests/test_turn_output_repository_contract.py tests/test_chat_generation_worker.py -x -q`
Expected: FAIL — 저장소가 아직 outbox를 기록하고 presentation 메서드를 갖고 있으므로 `not hasattr` 단언 등이 실패한다.

- [ ] **Step 2: 프로덕션 코드를 위 표대로 제거한다**

표의 순서(포트 → 도메인 → 저장소 → 어댑터 → operations → app)로 지우면 import 오류가 안내자 역할을 한다. 삭제 명령은 다음과 같다.

```bash
git rm -r src/relationship_quest_chat/presentation_worker
git rm src/relationship_quest_chat/ports/presentation_repository.py
git rm src/relationship_quest_chat/adapters/outbound/vod.py
git rm tests/test_presentation_worker.py tests/test_presentation_worker_main.py
```

- [ ] **Step 3: 잔존 참조를 검색으로 확인한다**

Run: `rg -n 'presentation|PresentationJob|MediaClient|VideoResult|VOD_RENDER|vod_client_for|complete_generation|TurnOutput\b|turn_outputs' src tests --type py | rg -v 'schema.py|docs'`
Expected: schema 정의와 이 계획이 남기기로 한 주석 외에 결과가 없다.

- [ ] **Step 4: 전체 테스트가 통과함을 확인한다**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add -A src tests
git commit -m "refactor: remove presentation outbox, turn_outputs writes, and VOD surface"
```

---

### Task 5: 설정·프로세스·compose·deploy에서 presentation을 걷어낸다

**Files:**
- Modify: `src/relationship_quest_chat/config.py`, `compose.yaml`, `compose.local.yaml`, `deploy/roles.yaml`, `pyproject.toml`, `.env.chat.example`
- Modify: `src/relationship_quest_chat/adapters/http/app.py` (Task 2에서 넣은 TTL 인자 이름 갱신)
- Test: `tests/test_runtime_config.py`, `tests/test_chat_svc_compose_contract.py`, `tests/test_admin_deployment_contract.py`

**Interfaces:**
- Consumes: Task 2의 `InlineGenerationService(voice_live_channel_ttl_seconds=...)` 인자.
- Produces: `RuntimeSettings.voice_live_channel_ttl_seconds`(env `RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS`, 기본 30.0). `presentation_live_channel_ttl_seconds`, `vod_base_url`, `vod_internal_token`, `vod_timeout_seconds`, `validate_presentation`은 사라진다.

- [ ] **Step 1: 실패하는 테스트를 만든다**

`tests/test_runtime_config.py`에서 다음을 수행한다.

1. `test_validate_presentation_*` 세 테스트(474~506행)를 삭제한다.
2. 새 테스트를 추가한다.

```python
def test_voice_live_channel_ttl_reads_new_env_name(monkeypatch) -> None:
    monkeypatch.setenv("RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS", "12.5")
    settings = RuntimeSettings.from_env()
    assert settings.voice_live_channel_ttl_seconds == 12.5
    assert not hasattr(settings, "presentation_live_channel_ttl_seconds")
    assert not hasattr(settings, "vod_base_url")
```

Run: `uv run pytest tests/test_runtime_config.py -v`
Expected: 새 테스트가 FAIL한다.

- [ ] **Step 2: config.py를 수정한다**

1. 필드 `presentation_live_channel_ttl_seconds`(162행)를 `voice_live_channel_ttl_seconds`로 바꾸고, `from_env`(249행)의 env 키를 `RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS`(기본 30.0)로 바꾼다.
2. `vod_base_url`/`vod_internal_token`/`vod_timeout_seconds` 필드(168~170행)와 `from_env`의 대응 항목(257~259행)을 삭제한다.
3. `validate_presentation`(335~350행 부근)을 삭제한다.
4. `adapters/http/app.py`의 서비스 생성 인자를 `voice_live_channel_ttl_seconds=_inline_settings.voice_live_channel_ttl_seconds`로 갱신한다.

- [ ] **Step 3: compose·deploy·pyproject·env를 정리한다**

1. `compose.yaml`: `chat-presentation-worker` 서비스 블록(281~303행)을 삭제한다. runtime-environment 앵커의 `RQC_PRESENTATION_LIVE_CHANNEL_TTL_SECONDS`(18행)를 `RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS: \${RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS:-30}`으로 바꾼다. `chat-generation-worker` 블록의 `RQC_VOD_*` 세 줄(265~267행)과 39행 주석("tts-svc is called from two processes...")을 실제 호출자(chat-api inline/finalize, chat-generation-worker 문장 스트리밍)에 맞게 고친다.
2. `compose.local.yaml`: `chat-presentation-worker` 블록(64~70행)을 삭제한다.
3. `deploy/roles.yaml`: `presentation-worker` 항목(52~57행)을 삭제한다.
4. `pyproject.toml`: entry point `relationship-quest-presentation-worker`(26행)를 삭제한다.
5. `.env.chat.example`: `RQC_PRESENTATION_LIVE_CHANNEL_TTL_SECONDS=30`(26행)을 `RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS=30`으로 바꾸고 `RQC_VOD_*` 항목이 있으면 삭제한다.
6. 계약 테스트를 맞춘다: `tests/test_chat_svc_compose_contract.py`의 `RUNTIME_SERVICES`(17행)와 `tests/test_admin_deployment_contract.py`(322행)에서 `"chat-presentation-worker"`를 제거한다.

- [ ] **Step 4: 테스트가 통과함을 확인한다**

Run: `uv run pytest tests/test_runtime_config.py tests/test_chat_svc_compose_contract.py tests/test_admin_deployment_contract.py -q`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/config.py src/relationship_quest_chat/adapters/http/app.py compose.yaml compose.local.yaml deploy/roles.yaml pyproject.toml .env.chat.example tests/test_runtime_config.py tests/test_chat_svc_compose_contract.py tests/test_admin_deployment_contract.py
git commit -m "chore: retire presentation worker process, VOD settings, and rename live-channel TTL"
```

---

### Task 6: 운영 문서와 계약 문서를 새 구조에 맞춘다

**Files:**
- Modify: `README.md`, `docs/deployment/chat-svc-schema.md`, `docs/deployment/chat-svc-docker.md`, `docs/deployment/chat-svc-internal-api.md`, `docs/deployment/platform-api-chat-contract.md`, `docs/runbooks/chat-svc-deploy-rollback.md`, `docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md`
- Test: `tests/test_chat_svc_contract_docs.py`

**Interfaces:**
- Consumes: Task 5까지의 최종 구조(8개 프로세스가 아닌 role 표, audio/video 없는 SSE event 목록).
- Produces: 계약 문서와 doc 테스트가 일치하는 상태.

- [ ] **Step 1: doc 계약 테스트를 새 모습으로 고쳐 실패시킨다**

`tests/test_chat_svc_contract_docs.py`에서 다음 단언을 수정한다.

1. 878행 부근의 event 표에서 `audio/video` 행을 제거한다.
2. 913~923행의 "audio/video are later presentation events..." 서술을 "voice is dispatched to the gateway right after commit; SSE carries text events only"로 바꾼다.
3. 935~939행과 1016행의 `chat-presentation-worker`/`| presentation-worker | ... |` 단언을 제거한다.

Run: `uv run pytest tests/test_chat_svc_contract_docs.py -q`
Expected: FAIL — 문서가 아직 옛 서술을 담고 있다.

- [ ] **Step 2: 문서를 갱신한다**

1. `README.md`: 8~9행의 "audio, video, and turn_outputs may arrive later through the presentation worker"를 "확정 텍스트는 커밋 직후 voice-service로 발화되고, 음성은 streaming-gateway 회선으로 앱에 직접 전달된다"로 바꾼다. role 표(89행), 실행 명령(357행), compose 나열(377·380·403행), 16~18행의 presentation 설정 서술을 정리하고 `RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS`를 소개한다.
2. `docs/deployment/chat-svc-schema.md`: `presentation_jobs`/`turn_outputs`를 "코드가 더 이상 읽고 쓰지 않으며 다음 릴리스에서 drop 예정"으로 표시한다.
3. `docs/deployment/chat-svc-internal-api.md`와 `platform-api-chat-contract.md`: SSE event 목록에서 audio/video를 제거하고, GET /events 복구 서술을 텍스트 event 기준으로 고친다. Worker rollback sequence의 presentation 서술을 삭제한다.
4. `docs/runbooks/chat-svc-deploy-rollback.md`와 `chat-svc-docker.md`: 프로세스 목록과 순서에서 presentation-worker를 제거하고, 이 계획 상단의 "배포 순서"를 반영한다.
5. `docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md`: 12장과 6.4절 머리에 "2026-09-03: presentation 단계는 제거되었다. 커밋 직후 in-process 발화로 대체. docs/superpowers/plans/2026-09-03-remove-presentation-worker.md 참조."라는 개정 주석을 추가한다(역사 문서이므로 본문 재작성은 하지 않는다).

- [ ] **Step 3: 테스트가 통과함을 확인한다**

Run: `uv run pytest tests/test_chat_svc_contract_docs.py -q`
Expected: PASS

- [ ] **Step 4: 전체 게이트를 실행하고 커밋한다**

Run: `uv run pytest -q` 그리고 `uv run ruff check`
Expected: PASS

```bash
git add README.md docs tests/test_chat_svc_contract_docs.py
git commit -m "docs: describe post-commit voice dispatch and retire presentation worker docs"
```

---

### Task 7 (선택, chat-svc 배포 후): 인접 저장소 정리

**Files:**
- Modify: `/Users/johnhuh619/projects/api-svc/app/services/chat_stream/sse.py` (17행 허용 목록, 472~485행 검증기)
- Modify: iOS `ConversationStreamAPI.swift`의 audio/video `.ignored` 분기와 `ConversationStreamAPITests.swift:83`

**Interfaces:**
- Consumes: chat-svc가 audio/video event를 더 이상 방출하지 않는 배포 상태.
- Produces: api-svc SSE 허용 목록과 iOS 파서에서 audio/video가 사라진 상태.

- [ ] **Step 1:** chat-svc 배포가 완료되어 audio/video event가 더 이상 흐르지 않음을 확인한다.
- [ ] **Step 2:** api-svc `sse.py` 허용 목록에서 `"audio"`, `"video"`를 제거하고 관련 테스트를 고친 뒤 api-svc 테스트 스위트를 실행한다.
- [ ] **Step 3:** iOS에서 `.ignored` 처리 분기와 관련 테스트 단언을 제거하고 XCTest를 실행한다.
- [ ] **Step 4:** 각 저장소에서 별도 커밋한다.

---

## Self-Review 체크리스트 (계획 작성자용, 완료됨)

- 스펙 커버리지: inline 설계 문서 12장(분리 구조)은 Task 3·4가 해체하고 Task 6이 문서화한다. `/finalize` 경로는 Task 1의 wrapper가 보존한다.
- 타입 일관성: `speak_committed_segments`의 시그니처가 Task 1 정의와 Task 2·3 호출에서 동일하다. `voice_live_channel_ttl_seconds` 이름이 Task 2(주입)와 Task 5(설정) 사이에서 일치하도록 Task 5 Step 2-4에서 갱신한다.
- 잔존 위험: 배포 사이(구 이미지 worker가 남긴 PENDING presentation job)는 배포 순서 2단계의 outbox 소진 확인으로 흡수한다.
