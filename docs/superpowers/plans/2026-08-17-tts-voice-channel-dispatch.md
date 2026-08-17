# TTS Voice-Channel Dispatch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** chat-svc가 tts-svc를 "URL을 돌려주는 동기 합성기"가 아니라 "앱의 음성 채널(`ttsClientId`)로 문장을 순서대로 밀어 넣는 수락형 API"로 호출하도록 인바운드 계약(`POST /messages`·`POST /finalize`)·워커·finalize 경로·영속 모델·문서를 바꾼다.

**Architecture:** 앱이 매 요청에 `ttsClientId`를 실어 보내면 `generation_jobs.tts_client_id`에 저장되고, 생성 워커가 LLM 스트림에서 문장이 닫힐 때마다 job당 직렬 체인으로 `POST {RQC_TTS_BASE_URL}/v1/synthesize {clientId, text, idempotencyKey, runId, turnNo, seq}`를 보낸다(2xx = 수락, `audioRef = "tts:<idempotencyKey>"`; 실패·부재 = `null`). finalize는 최종 대사 commit 직후 같은 클라이언트로 문장별 best-effort 발송을 한다. GW·outbox·콜백은 chat-svc 범위 밖이다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core + Alembic, asyncio 워커, pytest(`uv run pytest -q`), ruff.

**Spec:** `docs/superpowers/specs/2026-08-17-tts-voice-channel-dispatch-design.md`

## Global Constraints

- 저장소 규칙(`CLAUDE.md` §9-9): **commit/push는 사용자가 명시적으로 요청할 때만.** 각 태스크 끝의 "Commit" 단계는 사용자가 이 플랜 실행에서 커밋을 허용했을 때만 수행하고, 아니면 워킹 트리에 두고 다음 태스크로 간다. 커밋 메시지는 `.gitmessage` 템플릿(`<type>(<scope>): 요약` + `[왜]/[무엇을]/[영향]`, `Refs:` 생략).
- versioned persona/prompt/model config/dataset/rule set은 건드리지 않는다(이 플랜은 어느 것도 수정하지 않는다).
- hex 경계(`tests/test_hexagonal_boundaries.py`): application은 `adapters`를 import하지 않는다; ports는 application을 import하지 않는다; domain은 ports·adapters를 import하지 않는다.
- `idempotencyKey` 형식: `rqc:{runId}:{turnNo|final}:{seq}:{sha256(" ".join(text.split()))[:12]}` — 스펙 §"idempotencyKey" 그대로.
- SSE `audioRef` 의미: `"tts:<idempotencyKey>"` = 채널 발송 수락(fetch 불가), `null` = 자막 전용 폴백(부재·실패·미발송 모두).
- 발송 시점은 **스트림 중 문장 닫힘 즉시**(현행 `_accept_sentence` 시점) — commit 뒤로 미루지 않는다(사용자 결정). repair 프리픽스 재생은 수용한 결함이며 코드로 막지 않는다.
- 새 환경변수 없음. `RQC_TTS_BASE_URL` / `RQC_TTS_INTERNAL_TOKEN` / `RQC_TTS_TIMEOUT_SECONDS`만 쓴다.
- 기본 검증: `uv run ruff check .` 와 `uv run pytest -q` (pg marker는 `RQC_DATABASE_URL` 없이 skip — 이 플랜의 pg 경로 테스트도 같은 규약).

---

## File Structure

| 파일 | 책임 | 태스크 |
|---|---|---|
| `src/relationship_quest_chat/domain/turn_output.py` | 순수 함수 `tts_idempotency_key`; `GenerationJob.tts_client_id` 필드 | 1, 3 |
| `src/relationship_quest_chat/ports/turn_output.py` | `TtsUtterance` DTO(+`build`), `TtsClient.speak` 포트 | 1 |
| `src/relationship_quest_chat/adapters/outbound/tts.py` | `HttpTtsClient.speak` / `LocalTtsClient.speak` | 2 |
| `src/relationship_quest_chat/adapters/outbound/catalog.py` | `TTS_SYNTHESIZE` 요청·응답 필드 카탈로그 | 2 |
| `docs/deployment/chat-svc-outbound-internal-api.md` | 아웃바운드 계약 문서 | 2 |
| `src/relationship_quest_chat/ports/chapter_run_repository.py` | `enqueue_generation(..., tts_client_id=)` | 3 |
| `src/relationship_quest_chat/adapters/storage/in_memory.py` | in-memory job 행 + 매퍼 | 3 |
| `src/relationship_quest_chat/adapters/storage/postgres/schema.py` | `generation_jobs.tts_client_id` 컬럼(단일 DDL 소스) | 3 |
| `src/relationship_quest_chat/adapters/storage/postgres/repository.py` | insert / claim RETURNING / row 매퍼 | 3 |
| `migrations/versions/0011_generation_job_tts_client_id.py` | Alembic 0011 | 3 |
| `docs/deployment/chat-svc-schema.md` | 스키마 문서 한 줄 | 3 |
| `src/relationship_quest_chat/chat_generation_worker/loop.py` | job당 직렬 발송 체인, `tts_client_id` 없으면 skip | 4 |
| `src/relationship_quest_chat/application/turn_intake.py` | `accept_message(..., tts_client_id=)` | 5 |
| `src/relationship_quest_chat/adapters/http/service.py` | `RunStore.accept_message`/`finalize` 파라미터, `tts` 주입 | 5, 6 |
| `src/relationship_quest_chat/adapters/http/app.py` | `SendMessageBody`/`FinalizeRunBody.ttsClientId`, 라우트, `_build_default_store` tts 조립 | 5, 6 |
| `src/relationship_quest_chat/application/voice_dispatch.py` (신규) | 최종 대사 문장별 best-effort 발송 | 6 |
| `src/relationship_quest_chat/application/chapter_close.py` | `tts_client_id` 전달, `_complete_final` 발송 호출 | 6 |
| `src/relationship_quest_chat/application/assembly.py` | `assemble_application(..., tts=)` | 6 |
| `docs/deployment/chat-svc-internal-api.md` / `.html`, `docs/deployment/platform-api-chat-contract.md`, `CLAUDE.md` | 인바운드 계약·인수인계 문서 | 7 |
| 테스트: `tests/test_turn_output_domain.py`, `tests/test_outbound_internal_tts.py`, `tests/test_turn_output_repository_contract.py`, `tests/test_fresh_migration_path.py`, `tests/test_chat_generation_worker.py`, `tests/test_poc_identity_idempotency.py`, `tests/test_async_turn_output_api.py`, `tests/test_application_services.py`, `tests/test_chat_svc_contract_docs.py` | | 1–7 |

---

### Task 1: 도메인 키 함수 + `TtsUtterance` 포트

**Files:**
- Modify: `src/relationship_quest_chat/domain/turn_output.py` (import 블록과 `segment_dialogue` 바로 뒤)
- Modify: `src/relationship_quest_chat/ports/turn_output.py` (전체 — `AudioResult` 아래에 DTO 추가, `TtsClient` 교체)
- Test: `tests/test_turn_output_domain.py`

**Interfaces:**
- Consumes: 없음(도메인 리프).
- Produces:
  - `relationship_quest_chat.domain.turn_output.tts_idempotency_key(run_id: str, turn_ref: str, seq: int, text: str) -> str`
  - `relationship_quest_chat.ports.turn_output.TtsUtterance` — frozen dataclass 필드 `client_id: str, run_id: str, turn_ref: str, seq: int, segment_id: str, text: str, idempotency_key: str`; 클래스메서드 `TtsUtterance.build(*, client_id, run_id, turn_ref, seq, segment_id, text) -> TtsUtterance`(키를 채워 준다)
  - `relationship_quest_chat.ports.turn_output.TtsClient` Protocol — `speak(self, utterance: TtsUtterance) -> AudioResult` (기존 `synthesize`는 **삭제**)

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_turn_output_domain.py` 끝에 추가:

```python
def test_tts_idempotency_key_is_stable_for_same_sentence_and_differs_by_text() -> None:
    """Catch a key that ignores content (repair sentence deduped away) or that
    changes on whitespace alone (reclaim resend not deduped)."""
    from relationship_quest_chat.domain.turn_output import tts_idempotency_key

    key = tts_idempotency_key("run_1", "3", 0, "반가워요.  오늘 좋네요.")
    assert key.startswith("rqc:run_1:3:0:")
    assert len(key.rsplit(":", 1)[1]) == 12
    assert key == tts_idempotency_key("run_1", "3", 0, "반가워요. 오늘 좋네요.")
    assert key != tts_idempotency_key("run_1", "3", 0, "반가워요. 오늘 흐리네요.")
    assert key != tts_idempotency_key("run_1", "3", 1, "반가워요. 오늘 좋네요.")
    assert key != tts_idempotency_key("run_1", "final", 0, "반가워요. 오늘 좋네요.")


def test_tts_utterance_build_fills_the_key_from_its_own_fields() -> None:
    from relationship_quest_chat.domain.turn_output import tts_idempotency_key
    from relationship_quest_chat.ports.turn_output import TtsUtterance

    utterance = TtsUtterance.build(
        client_id="cl_1",
        run_id="run_1",
        turn_ref="final",
        seq=2,
        segment_id="final-2",
        text="그럼 다음에 봐요.",
    )

    assert utterance.client_id == "cl_1"
    assert utterance.turn_ref == "final"
    assert utterance.seq == 2
    assert utterance.segment_id == "final-2"
    assert utterance.idempotency_key == tts_idempotency_key(
        "run_1", "final", 2, "그럼 다음에 봐요."
    )
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_turn_output_domain.py -q -k "idempotency or utterance"`
Expected: FAIL — `ImportError: cannot import name 'tts_idempotency_key'`

- [ ] **Step 3: 구현**

`src/relationship_quest_chat/domain/turn_output.py` — import 블록에 `import hashlib` 추가하고 `segment_dialogue` 함수 바로 아래에:

```python
def tts_idempotency_key(run_id: str, turn_ref: str, seq: int, text: str) -> str:
    """Voice-channel dedupe key: same sentence at the same slot dedupes (worker
    reclaim), a repaired sentence at the same slot does not (content hash)."""

    normalized = " ".join(text.split())
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
    return f"rqc:{run_id}:{turn_ref}:{seq}:{digest}"
```

`src/relationship_quest_chat/ports/turn_output.py` — 전체를 다음으로 교체:

```python
"""Adapter boundaries for asynchronous turn generation."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    TextSegment,
    tts_idempotency_key,
)


@dataclass(frozen=True, slots=True)
class AudioResult:
    audio_ref: str


@dataclass(frozen=True, slots=True)
class VideoResult:
    video_ref: str


@dataclass(frozen=True, slots=True)
class TtsUtterance:
    """One sentence to push into the app's voice channel.

    `segment_id` is local correlation only (never sent to tts-svc). `turn_ref` is
    the turn number as a string, or ``"final"`` for the chapter's last line.
    """

    client_id: str
    run_id: str
    turn_ref: str
    seq: int
    segment_id: str
    text: str
    idempotency_key: str

    @classmethod
    def build(
        cls,
        *,
        client_id: str,
        run_id: str,
        turn_ref: str,
        seq: int,
        segment_id: str,
        text: str,
    ) -> TtsUtterance:
        return cls(
            client_id=client_id,
            run_id=run_id,
            turn_ref=turn_ref,
            seq=seq,
            segment_id=segment_id,
            text=text,
            idempotency_key=tts_idempotency_key(run_id, turn_ref, seq, text),
        )


class TextGenerator(Protocol):
    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
    ) -> tuple[TextSegment, ...]: ...


class TtsClient(Protocol):
    def speak(self, utterance: TtsUtterance) -> AudioResult: ...


class MediaClient(Protocol):
    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[Mapping[str, str], ...] = (),
    ) -> VideoResult: ...
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_turn_output_domain.py -q`
Expected: PASS (신규 2건 포함). 다른 스위트는 이 시점에 `synthesize` 부재로 깨질 수 있다 — Task 2·4에서 고친다.

- [ ] **Step 5: Commit (사용자 커밋 허용 시)**

```bash
git add src/relationship_quest_chat/domain/turn_output.py src/relationship_quest_chat/ports/turn_output.py tests/test_turn_output_domain.py
git commit -F- <<'EOF'
feat(turn-output): add voice-channel utterance port and dedupe key

[왜]
tts-svc가 URL 반환형에서 채널 발송 수락형으로 바뀌어, 발송 단위(문장)에
클라이언트 id·순번·멱등키를 함께 실어야 한다. 멱등키는 워커 재클레임의
재발송은 흡수하고 repair로 바뀐 문장은 흡수하지 않아야 하므로 내용 해시를 넣는다.

[무엇을]
- domain.turn_output.tts_idempotency_key(run, turn_ref, seq, text)
- ports.turn_output.TtsUtterance(+build), TtsClient.speak(utterance)

[영향]
TtsClient.synthesize 제거 — 어댑터·워커·테스트 더블는 후속 커밋에서 speak로 이동
EOF
```

---

### Task 2: 아웃바운드 TTS 어댑터·카탈로그·문서

**Files:**
- Modify: `src/relationship_quest_chat/adapters/outbound/tts.py` (전체)
- Modify: `src/relationship_quest_chat/adapters/outbound/catalog.py:29-37` (`TTS_SYNTHESIZE`)
- Modify: `docs/deployment/chat-svc-outbound-internal-api.md`
- Test: `tests/test_outbound_internal_tts.py`

**Interfaces:**
- Consumes: Task 1의 `TtsUtterance`, `TtsClient`, `AudioResult`.
- Produces: `HttpTtsClient.speak(utterance) -> AudioResult` (2xx면 `AudioResult(f"tts:{utterance.idempotency_key}")`, 아니면 `TtsHttpError`), `LocalTtsClient.speak(utterance) -> AudioResult`(같은 참조, 호출 없음), `tts_client_for(...)` 시그니처 불변. `TTS_SYNTHESIZE.request_fields == ("clientId","text","idempotencyKey","runId","turnNo","seq")`, `response_fields == ()`.

- [ ] **Step 1: 실패하는 테스트로 교체**

`tests/test_outbound_internal_tts.py`의 `test_outbound_catalog_lists_tts_synthesize_without_emotion`, `test_http_tts_posts_only_the_sentence_text`, `test_http_tts_rejects_a_body_without_audio_url`, `test_factory_uses_local_stub_until_a_base_url_is_set`, `test_outbound_doc_matches_the_code_catalog` 5개를 아래로 **교체**한다(나머지 테스트·`_Response`·import는 유지하되 import에 `from urllib.error import HTTPError`와 `from relationship_quest_chat.ports.turn_output import TtsUtterance` 추가):

```python
def _utterance(**overrides) -> TtsUtterance:
    fields = dict(
        client_id="cl_ab12cd",
        run_id="run_01",
        turn_ref="3",
        seq=0,
        segment_id="character-0",
        text="  반가워요.  ",
    )
    fields.update(overrides)
    return TtsUtterance.build(**fields)


def test_outbound_catalog_lists_tts_channel_dispatch_without_emotion() -> None:
    assert TTS_SYNTHESIZE.service == "tts-svc"
    assert TTS_SYNTHESIZE.method == "POST"
    assert TTS_SYNTHESIZE.path == "/v1/synthesize"
    assert TTS_SYNTHESIZE.request_fields == (
        "clientId",
        "text",
        "idempotencyKey",
        "runId",
        "turnNo",
        "seq",
    )
    assert TTS_SYNTHESIZE.response_fields == ()
    assert TTS_SYNTHESIZE in OUTBOUND_INTERNAL_APIS
    assert "emotion" not in TTS_SYNTHESIZE.request_fields


def test_http_tts_posts_the_utterance_and_treats_2xx_as_accepted() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        seen["token"] = request.get_header("X-rqc-internal-token")
        return _Response({})  # tts-svc body is ignored

    client = HttpTtsClient(
        base_url="http://tts-svc:8080/",
        internal_token="svc-secret",
        timeout_seconds=7.5,
        opener=opener,
    )
    utterance = _utterance()
    result = client.speak(utterance)

    assert result.audio_ref == f"tts:{utterance.idempotency_key}"
    assert seen == {
        "url": "http://tts-svc:8080/v1/synthesize",
        "method": "POST",
        "body": {
            "clientId": "cl_ab12cd",
            "text": "반가워요.",
            "idempotencyKey": utterance.idempotency_key,
            "runId": "run_01",
            "turnNo": 3,
            "seq": 0,
        },
        "timeout": 7.5,
        "token": "svc-secret",
    }


def test_http_tts_sends_final_turn_ref_as_the_string_final() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["body"] = json.loads(request.data)
        return _Response(None)

    HttpTtsClient(base_url="http://tts-svc:8080", opener=opener).speak(
        _utterance(turn_ref="final", seq=1, segment_id="final-1")
    )

    assert seen["body"]["turnNo"] == "final"
    assert seen["body"]["seq"] == 1


def test_http_tts_raises_on_non_2xx_and_on_unreachable() -> None:
    def rejecting(request, timeout):
        raise HTTPError(request.full_url, 503, "busy", hdrs=None, fp=None)

    with pytest.raises(TtsHttpError, match="503"):
        HttpTtsClient(base_url="http://tts-svc:8080", opener=rejecting).speak(_utterance())

    def unreachable(request, timeout):
        from urllib.error import URLError

        raise URLError("connection refused")

    with pytest.raises(TtsHttpError, match="unreachable"):
        HttpTtsClient(base_url="http://tts-svc:8080", opener=unreachable).speak(_utterance())


def test_http_tts_refuses_an_empty_sentence_without_calling_out() -> None:
    calls = 0

    def opener(request, timeout):
        nonlocal calls
        calls += 1
        return _Response({})

    with pytest.raises(TtsHttpError, match="empty"):
        HttpTtsClient(base_url="http://tts-svc:8080", opener=opener).speak(_utterance(text="   "))
    assert calls == 0


def test_factory_uses_local_stub_until_a_base_url_is_set() -> None:
    assert isinstance(tts_client_for(base_url=None), LocalTtsClient)
    assert isinstance(
        tts_client_for(base_url="http://tts-svc:8080"),
        HttpTtsClient,
    )
    utterance = _utterance()
    assert (
        tts_client_for(base_url=None).speak(utterance).audio_ref
        == f"tts:{utterance.idempotency_key}"
    )


def test_outbound_doc_matches_the_code_catalog() -> None:
    from pathlib import Path

    text = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "deployment"
        / "chat-svc-outbound-internal-api.md"
    ).read_text(encoding="utf-8")
    assert TTS_SYNTHESIZE.path in text
    for field in TTS_SYNTHESIZE.request_fields:
        assert f'"{field}"' in text
    assert "audioUrl" not in text
    assert "emotion" in text and "not sent" in text
    assert "idempotencyKey" in text and "2xx" in text
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_outbound_internal_tts.py -q`
Expected: FAIL — `AttributeError: 'HttpTtsClient' object has no attribute 'speak'` 및 카탈로그 필드 불일치.

- [ ] **Step 3: 어댑터 구현**

`src/relationship_quest_chat/adapters/outbound/tts.py` 전체를 교체:

```python
"""TTS adapters: local stub or outbound HTTP using the internal catalog.

tts-svc no longer returns an audio URL. It accepts one sentence for the app's
voice channel (identified by `clientId`) and streams it through the gateway;
chat-svc only learns "accepted" (any 2xx). The returned `audio_ref` is the
opaque `tts:<idempotencyKey>` marker the SSE `audio` event carries.
"""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import TTS_SYNTHESIZE
from relationship_quest_chat.ports.turn_output import AudioResult, TtsClient, TtsUtterance


class TtsHttpError(RuntimeError):
    """tts-svc rejected the dispatch or was unreachable."""


def _accepted(utterance: TtsUtterance) -> AudioResult:
    return AudioResult(f"tts:{utterance.idempotency_key}")


def _turn_no_field(turn_ref: str) -> int | str:
    return int(turn_ref) if turn_ref.isdigit() else turn_ref


class LocalTtsClient:
    """In-process stand-in. Used when `RQC_TTS_BASE_URL` is unset."""

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        return _accepted(utterance)


class HttpTtsClient:
    """POST one sentence for the app's voice channel. No emotion, no character id."""

    def __init__(
        self,
        *,
        base_url: str,
        internal_token: str | None = None,
        timeout_seconds: float = 10.0,
        opener=urlopen,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._timeout_seconds = timeout_seconds
        self._opener = opener

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        spoken = utterance.text.strip()
        if not spoken:
            raise TtsHttpError("speak text must not be empty")
        payload = json.dumps(
            {
                "clientId": utterance.client_id,
                "text": spoken,
                "idempotencyKey": utterance.idempotency_key,
                "runId": utterance.run_id,
                "turnNo": _turn_no_field(utterance.turn_ref),
                "seq": utterance.seq,
            },
            ensure_ascii=False,
        ).encode()
        request = Request(
            f"{self._base_url}{TTS_SYNTHESIZE.path}",
            data=payload,
            method=TTS_SYNTHESIZE.method,
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        if self._internal_token:
            request.add_header("X-RQC-Internal-Token", self._internal_token)
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                response.read()  # drain; any 2xx is acceptance, body is not a contract
        except HTTPError as exc:
            raise TtsHttpError(f"tts-svc speak failed with HTTP {exc.code}") from exc
        except URLError as exc:
            raise TtsHttpError("tts-svc speak is unreachable") from exc
        return _accepted(utterance)


def tts_client_for(
    *,
    base_url: str | None,
    internal_token: str | None = None,
    timeout_seconds: float = 10.0,
) -> TtsClient:
    if base_url:
        return HttpTtsClient(
            base_url=base_url,
            internal_token=internal_token,
            timeout_seconds=timeout_seconds,
        )
    return LocalTtsClient()
```

`src/relationship_quest_chat/adapters/outbound/catalog.py`의 `TTS_SYNTHESIZE`를 교체:

```python
TTS_SYNTHESIZE = OutboundInternalApi(
    service="tts-svc",
    operation="synthesize",
    method="POST",
    path="/v1/synthesize",
    request_fields=("clientId", "text", "idempotencyKey", "runId", "turnNo", "seq"),
    response_fields=(),  # any 2xx is acceptance; the body is not part of the contract
    wired=True,
)
```

- [ ] **Step 4: 아웃바운드 문서 갱신**

`docs/deployment/chat-svc-outbound-internal-api.md`에서 "## Trust boundary" 첫 문단의 `tts-svc must not webhook chat-svc.` 문장은 유지하고, `## Catalog` 표의 tts-svc 행과 `## POST /v1/synthesize` 절 전체를 아래로 교체한다:

```markdown
| Service | Operation | Method | Path | Request | Response | Wired |
|---|---|---|---|---|---|---|
| tts-svc | synthesize | POST | `/v1/synthesize` | `{ "clientId", "text", "idempotencyKey", "runId", "turnNo", "seq" }` | any 2xx (body ignored) | yes |
| vod-svc | render | POST | `/v1/render` | `{ "history", "text" }` | `{ "videoUrl" }` | yes |

## `POST /v1/synthesize`

One finished spoken sentence for the app's **voice channel**. The app opens that
channel on the streaming gateway and passes its identifier to chat-svc as
`ttsClientId` on `POST /messages` / `POST /finalize`; chat-svc forwards it as
`clientId` without interpreting it. chat-svc splits streamed dialogue at
`. ! ? … ~` / newline (fragments under 4 characters merge into the next
sentence) and calls this **once per closed sentence, in sentence order** —
sentence `seq` n is sent only after n-1 was accepted or gave up. emotion and
characterId are not sent.

```json
{
  "clientId": "cl_ab12cd",
  "text": "반가워요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "idempotencyKey": "rqc:run_01:3:0:ab12cd34ef56",
  "runId": "run_01",
  "turnNo": 3,
  "seq": 0
}
```

- Response: **any 2xx = accepted.** chat-svc drains and ignores the body. No
  audio URL comes back; audio reaches the app through the gateway, and the file
  tts-svc keeps (S3) is tts-svc's own concern.
- `idempotencyKey` = `rqc:{runId}:{turnNo|final}:{seq}:{sha256(text)[:12]}`.
  This path is at-least-once (worker crash → reclaim → same sentence resent), so
  tts-svc / the gateway must dedupe on this key — forward it as the gateway cue's
  `idempotency_key`. The content hash keeps a repaired sentence at the same `seq`
  from being mistaken for a duplicate.
- `runId` / `turnNo` / `seq` are correlation only (logs, S3 key naming). `turnNo`
  is an integer for ordinary turns and the string `"final"` for the chapter's
  last line.
- Failures (timeout, non-2xx) stay inside the worker. The turn still commits;
  that sentence's SSE `audio.audioRef` is `null` (caption-only fallback). On
  acceptance `audioRef` is the opaque `tts:<idempotencyKey>` marker — not a URL.
- If the request carried no `ttsClientId`, chat-svc makes no call and every
  `audioRef` for that turn is `null`.
```

- [ ] **Step 5: 통과 확인**

Run: `uv run pytest tests/test_outbound_internal_tts.py -q && uv run ruff check src/relationship_quest_chat/adapters/outbound`
Expected: PASS / All checks passed

- [ ] **Step 6: Commit (사용자 커밋 허용 시)**

```bash
git add src/relationship_quest_chat/adapters/outbound/tts.py src/relationship_quest_chat/adapters/outbound/catalog.py docs/deployment/chat-svc-outbound-internal-api.md tests/test_outbound_internal_tts.py
git commit -F- <<'EOF'
feat(outbound): dispatch sentences to tts-svc voice channel, accept 2xx

[왜]
tts-svc가 audioUrl을 돌려주지 않고 clientId로 식별한 GW 채널로 스트리밍한다.
chat-svc는 수락만 확인하고 멱등키·순번을 실어 보내야 한다.

[무엇을]
- HttpTtsClient.speak: {clientId,text,idempotencyKey,runId,turnNo,seq} POST, 2xx 수락
- LocalTtsClient.speak 스텁, TTS_SYNTHESIZE 카탈로그 필드 갱신
- chat-svc-outbound-internal-api.md synthesize 절 재작성

[영향]
audioRef는 이제 "tts:<idempotencyKey>"(fetch 불가) 또는 null
EOF
```

---

### Task 3: 영속 모델 — `generation_jobs.tts_client_id`

**Files:**
- Modify: `src/relationship_quest_chat/domain/turn_output.py` (`GenerationJob` dataclass)
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py:157-159`
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py:189-200, 700-731, 919-930`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py:397-434`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py:106-107, 826-886, 1152-1168`
- Create: `migrations/versions/0011_generation_job_tts_client_id.py`
- Modify: `tests/test_fresh_migration_path.py:85`
- Modify: `docs/deployment/chat-svc-schema.md` (`generation_jobs` 절)
- Test: `tests/test_turn_output_repository_contract.py`

**Interfaces:**
- Consumes: 없음.
- Produces: `GenerationJob.tts_client_id: str | None = None`; `ChapterRunRepository.enqueue_generation(run_id, client_message_id, user_text, *, tts_client_id: str | None = None) -> GenerationJob`; claim·`generation_job_for_run`이 같은 값을 돌려준다.

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_turn_output_repository_contract.py`의 `test_same_client_message_id_returns_one_generation_job` 바로 뒤에 추가:

```python
def test_enqueue_stores_the_voice_channel_id_and_claim_returns_it(repository) -> None:
    """Catch a worker (separate process) that cannot see which channel to speak on."""
    _created(repository, "run_1")

    job = repository.enqueue_generation("run_1", "m_1", "hello", tts_client_id="cl_ab12cd")
    assert job.tts_client_id == "cl_ab12cd"

    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)
    assert [item.tts_client_id for item in claimed] == ["cl_ab12cd"]
    assert repository.generation_job_for_run("run_1").tts_client_id == "cl_ab12cd"


def test_enqueue_without_voice_channel_id_leaves_it_none(repository) -> None:
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    assert job.tts_client_id is None
    assert repository.claim_generation_jobs(batch=1, lease_seconds=30)[0].tts_client_id is None


def test_retry_of_same_client_message_id_keeps_the_first_voice_channel_id(repository) -> None:
    """Catch a resend rebinding the job to a different channel."""
    _created(repository, "run_1")
    first = repository.enqueue_generation("run_1", "m_1", "hello", tts_client_id="cl_first")
    second = repository.enqueue_generation("run_1", "m_1", "hello", tts_client_id="cl_second")
    assert second.job_id == first.job_id
    assert second.tts_client_id == "cl_first"
```

`tests/test_fresh_migration_path.py:85`의 `assert stamped == "0010_opening_dialogue"`를
`assert stamped == "0011_generation_tts_client_id"`로 바꾼다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_turn_output_repository_contract.py -q -k "voice_channel"`
Expected: FAIL — `TypeError: enqueue_generation() got an unexpected keyword argument 'tts_client_id'` (memory 파라미터; pg는 skip)

- [ ] **Step 3: 도메인·포트 필드**

`src/relationship_quest_chat/domain/turn_output.py`의 `GenerationJob`에 필드 추가(`preset_id` 뒤):

```python
    preset_id: str | None = None
    tts_client_id: str | None = None
    committed_turn_no: int | None = None
    committed_segments: tuple[TextSegment, ...] = ()
```

`src/relationship_quest_chat/ports/chapter_run_repository.py`의 포트 메서드를:

```python
    def enqueue_generation(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationJob: ...
```

- [ ] **Step 4: in-memory 어댑터**

`src/relationship_quest_chat/adapters/storage/in_memory.py`:

`_GenerationJob`(189행)에 필드 추가:

```python
    committed_segments: tuple[TextSegment, ...] = ()
    tts_client_id: str | None = None
```

`enqueue_generation`(700행) 시그니처와 생성자:

```python
    def enqueue_generation(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationJob:
        ...
            job = _GenerationJob(
                job_id=f"gen_{uuid4().hex}",
                run_id=run_id,
                turn_no=int(run.run_fields["current_turn_no"]) + 1,
                client_message_id=client_message_id,
                user_text=user_text,
                created_seq=self._generation_seq,
                tts_client_id=tts_client_id,
            )
```

`_generation_job`(919행) 매퍼에 `tts_client_id=job.tts_client_id,` 추가(`attempts=` 뒤).

- [ ] **Step 5: PostgreSQL 스키마·마이그레이션·어댑터**

`src/relationship_quest_chat/adapters/storage/postgres/schema.py` `generation_jobs`의 `preset_id` 컬럼 뒤에:

```python
    sa.Column("preset_id", sa.Text),
    sa.Column("tts_client_id", sa.Text),
```

`migrations/versions/0011_generation_job_tts_client_id.py` 생성:

```python
"""add the app voice-channel id on generation_jobs

Revision ID: 0011_generation_tts_client_id
Revises: 0010_opening_dialogue

revision id는 `alembic_version.version_num` varchar(32) 한도 안이어야 한다.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_generation_tts_client_id"
down_revision = "0010_opening_dialogue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "generation_jobs",
        sa.Column("tts_client_id", sa.Text(), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("generation_jobs", "tts_client_id", schema="runtime")
```

`src/relationship_quest_chat/adapters/storage/postgres/repository.py`:

`_CLAIM_GENERATION_SQL`의 RETURNING(106-107행)을

```sql
    RETURNING job_id, run_id, turn_no, client_message_id, user_text, status, attempts,
              context_ref, preset_id, tts_client_id, committed_turn_no, committed_segments
```

`enqueue_generation`(826행) 시그니처에 `*, tts_client_id: str | None = None` 추가하고 insert `.values(...)`에 `tts_client_id=tts_client_id,` 추가.

`_generation_job_from_row`(1152행)에 `tts_client_id=row["tts_client_id"],` 추가(`preset_id=` 뒤).

- [ ] **Step 6: 스키마 문서 한 줄**

`docs/deployment/chat-svc-schema.md`의 `context_ref` / `preset_id`는 미디어 스텁이 쓸 장면 힌트다. 재생 URL이 아니다.` 뒤에 한 문단 추가:

```markdown
`tts_client_id`는 앱이 `POST /messages`에 실어 보낸 음성 채널 식별자다. 워커가
문장을 tts-svc로 보낼 때 그대로 넘긴다. null이면 그 턴은 TTS를 부르지 않는다.
```

- [ ] **Step 7: 통과 확인**

Run: `uv run pytest tests/test_turn_output_repository_contract.py tests/test_fresh_migration_path.py -q`
Expected: PASS(memory), pg는 skip. `RQC_DATABASE_URL`이 있는 환경이면 `uv run pytest -m pg tests/test_turn_output_repository_contract.py tests/test_fresh_migration_path.py -q`도 PASS여야 하고, **pg 스위트를 돌린 뒤에는 `uv run relationship-quest-content publish --data-dir data`로 콘텐츠를 재발행한다**(CLAUDE.md §9-18).

- [ ] **Step 8: Commit (사용자 커밋 허용 시)**

```bash
git add src/relationship_quest_chat/domain/turn_output.py src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/postgres/schema.py src/relationship_quest_chat/adapters/storage/postgres/repository.py migrations/versions/0011_generation_job_tts_client_id.py docs/deployment/chat-svc-schema.md tests/test_turn_output_repository_contract.py tests/test_fresh_migration_path.py
git commit -F- <<'EOF'
feat(storage): persist the voice-channel id on generation jobs

[왜]
생성 워커는 별도 프로세스라 어느 채널로 말할지 DB의 job 행에서 읽어야 한다.

[무엇을]
- GenerationJob.tts_client_id, enqueue_generation(tts_client_id=)
- in-memory·pg 어댑터, claim RETURNING, row 매퍼
- Alembic 0011_generation_tts_client_id (nullable TEXT)

[영향]
마이그레이션 필요: alembic upgrade head. 같은 clientMessageId 재전송은 첫 값을 유지
EOF
```

---

### Task 4: 워커 — 문장 순서를 지키는 채널 발송

**Files:**
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py` (import, `_accept_sentence`, `_synthesize_or_fallback` 교체)
- Modify: `tests/test_chat_generation_worker.py` (더블·헬퍼 이관 + 신규 테스트)
- Modify: `tests/test_poc_identity_idempotency.py:60-62` (`_Tts` 더블)

**Interfaces:**
- Consumes: Task 1 `TtsUtterance.build`, `TtsClient.speak`; Task 3 `GenerationJob.tts_client_id`, `enqueue_generation(tts_client_id=)`.
- Produces: 워커 내부 메서드 `_speak_in_order(job, segment, seq, previous, repo_lock) -> str | None`, `_speak_or_fallback(job, segment, seq, repo_lock) -> str | None`. 외부 시그니처(`GenerationWorker(...)`) 불변.

- [ ] **Step 1: 테스트 더블·헬퍼 이관 + 실패하는 테스트 작성**

`tests/test_chat_generation_worker.py`:

(a) import에 `from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance, VideoResult`
(기존 줄 교체) 및 `from relationship_quest_chat.domain.turn_output import (GenerationJob, GenerationStatus, TextSegment, tts_idempotency_key)`.

(b) `FakeTts` 교체:

```python
@dataclass
class FakeTts:
    prefix: str
    calls: list[tuple[str, str]] = field(default_factory=list)
    utterances: list[TtsUtterance] = field(default_factory=list)

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.calls.append((utterance.segment_id, utterance.text))
        self.utterances.append(utterance)
        return AudioResult(f"{self.prefix}/{utterance.segment_id}")
```

(c) `FailingTts.synthesize` → `def speak(self, utterance: TtsUtterance) -> AudioResult: raise RuntimeError("tts unavailable")`.
`FirstSentenceTts.synthesize`(test_worker_starts_tts_on_the_first_sentence_before_later_text_exists) → `def speak(self, utterance): if utterance.segment_id == "segment-0": first_tts.set(); return AudioResult(f"audio/{utterance.segment_id}")`.
`SlowTts.synthesize`(test_worker_starts_media_with_full_text_without_waiting_for_tts) → `def speak(self, utterance): assert release.wait(timeout=2); return AudioResult(f"audio/{utterance.segment_id}")`.

(d) 헬퍼:

```python
def _repository_with_job(*, tts_client_id: str | None = "client-test") -> InMemoryChapterRunRepository:
    return _repository_with_jobs("run_1", tts_client_id=tts_client_id)


def _repository_with_jobs(
    *run_ids: str, tts_client_id: str | None = "client-test"
) -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data")
    )
    for run_id in run_ids:
        _created(repository, run_id, user_id=f"user_{run_id}")
        repository.enqueue_generation(
            run_id, f"message_{run_id}", "안녕", tts_client_id=tts_client_id
        )
    return repository
```

(e) 신규 테스트(파일 끝에 추가):

```python
def test_worker_dispatches_tts_in_sentence_order() -> None:
    """Catch sentence 2 reaching tts-svc before sentence 1 — the gateway queue is
    FIFO, so request order is playback order."""
    repository = _repository_with_job()
    events: list[tuple[str, int]] = []
    second_started = threading.Event()

    class OrderProbe:
        def speak(self, utterance: TtsUtterance) -> AudioResult:
            events.append(("start", utterance.seq))
            if utterance.seq == 0:
                # Concurrent dispatch would start seq 1 while seq 0 is still open.
                second_started.wait(timeout=0.3)
            else:
                second_started.set()
            events.append(("end", utterance.seq))
            return AudioResult(f"tts:{utterance.idempotency_key}")

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=OrderProbe(),
        media=FakeMedia("video/1"),
    ).run_once()

    assert events == [("start", 0), ("end", 0), ("start", 1), ("end", 1)]
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert all(ref.startswith("tts:rqc:run_1:1:") for ref in ready.payload["audioRefs"])


def test_worker_builds_utterances_with_channel_turn_and_seq() -> None:
    repository = _repository_with_job(tts_client_id="cl_ab12cd")
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert [(u.client_id, u.run_id, u.turn_ref, u.seq) for u in tts.utterances] == [
        ("cl_ab12cd", "run_1", "1", 0),
        ("cl_ab12cd", "run_1", "1", 1),
    ]
    assert tts.utterances[0].idempotency_key == tts_idempotency_key("run_1", "1", 0, "첫 문장.")


def test_worker_skips_tts_when_the_message_carried_no_channel_id() -> None:
    """Catch a call to tts-svc with no channel to speak on, or a turn that fails
    because it had none."""
    repository = _repository_with_job(tts_client_id=None)
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert tts.calls == []
    events = repository.generation_events_after("run_1", after_event_id=0)
    ready = events[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (None, None)
    audio_events = [event for event in events if event.event_type == "audio"]
    assert [event.payload["audioRef"] for event in audio_events] == [None, None]


def test_reclaimed_committed_job_resends_the_same_idempotency_keys() -> None:
    """Catch a resend after a crash that mints new keys (double speech) — the key
    must depend on (run, turn, seq, text) only, never on the claim attempt."""
    repository = _repository_with_job(tts_client_id="cl_1")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=0.001)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사."
    )
    repository.project_generation_text(
        claimed.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("segment-0", "정식 대사."),),
    )
    time.sleep(0.01)
    assert repository.recover_expired_generation_leases() == 1
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=CountingText(("다시 생성되면 안 됨",)), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert [u.idempotency_key for u in tts.utterances] == [
        tts_idempotency_key("run_1", "1", 0, "정식 대사.")
    ]
    assert tts.utterances[0].seq == 0


def test_repaired_sentence_gets_a_different_key_than_the_discarded_prefix() -> None:
    """Catch the repaired line being deduped away because it shares (turn, seq)
    with the streamed prefix that guard/repair threw out."""

    class RepairThenReplace:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if on_sentence is not None:
                on_sentence(TextSegment("s0", "가드에 걸린 접두."))
            return (TextSegment("s0", "검증된 대사예요."),)

    repository = _repository_with_job(tts_client_id="cl_1")
    tts = FakeTts("audio")
    GenerationWorker(
        repository, text=RepairThenReplace(), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    keys = [u.idempotency_key for u in tts.utterances]
    assert len(keys) == 2
    assert keys[0] != keys[1]
    assert keys[0] == tts_idempotency_key("run_1", "1", 0, "가드에 걸린 접두.")
    assert keys[1] == tts_idempotency_key("run_1", "1", 0, "검증된 대사예요.")
```

`tests/test_poc_identity_idempotency.py`의 `_Tts`를:

```python
class _Tts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        return AudioResult(f"audio/{utterance.segment_id}")
```

로 바꾸고 import를 `from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance, VideoResult`로.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_chat_generation_worker.py -q -x`
Expected: FAIL — 워커가 아직 `self._tts.synthesize(...)`를 호출해 `AttributeError`(또는 첫 테스트에서 `unexpected keyword tts_client_id`가 없어야 함 — Task 3 완료 전제).

- [ ] **Step 3: 워커 구현**

`src/relationship_quest_chat/chat_generation_worker/loop.py`:

import 줄

```python
from relationship_quest_chat.ports.turn_output import MediaClient, TextGenerator, TtsClient
```

을

```python
from relationship_quest_chat.ports.turn_output import (
    MediaClient,
    TextGenerator,
    TtsClient,
    TtsUtterance,
)
```

으로. `_accept_sentence`와 `_synthesize_or_fallback`를 아래로 교체(위치 동일):

```python
    async def _accept_sentence(
        self,
        job: GenerationJob,
        segment: TextSegment,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
    ) -> None:
        text = segment.text.strip()
        if not text:
            return
        accepted = TextSegment(segment.segment_id, text)
        if any(existing.segment_id == accepted.segment_id for existing in segments):
            return
        seq = len(segments)
        segments.append(accepted)
        previous = tts_tasks.get(seq - 1)
        tts_tasks[seq] = asyncio.create_task(
            self._speak_in_order(job, accepted, seq, previous, repo_lock)
        )

    async def _speak_in_order(
        self,
        job: GenerationJob,
        segment: TextSegment,
        seq: int,
        previous: asyncio.Task[str | None] | None,
        repo_lock: threading.Lock,
    ) -> str | None:
        """Voice-channel playback order is request arrival order, so seq n is
        sent only after seq n-1 settled (accepted or gave up). No channel → no call."""
        if job.tts_client_id is None:
            return None
        if previous is not None:
            await asyncio.wait({previous})
        return await asyncio.to_thread(self._speak_or_fallback, job, segment, seq, repo_lock)
```

```python
    def _speak_or_fallback(
        self,
        job: GenerationJob,
        segment: TextSegment,
        seq: int,
        repo_lock: threading.Lock,
    ) -> str | None:
        assert job.tts_client_id is not None
        utterance = TtsUtterance.build(
            client_id=job.tts_client_id,
            run_id=job.run_id,
            turn_ref=str(job.turn_no),
            seq=seq,
            segment_id=segment.segment_id,
            text=segment.text,
        )
        try:
            return self._retry(
                job,
                lambda: self._tts.speak(utterance).audio_ref,
                repo_lock,
            )
        except Exception:
            LOGGER.exception(
                "TTS dispatch failed for segment %s; using text fallback", segment.segment_id
            )
            return None
```

`_finish_presentation`, `_abandon_attempt`, `_retry`는 그대로 둔다(`tts_tasks[seq]`를 await·cancel하는 규약이 유지된다).

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_chat_generation_worker.py tests/test_poc_identity_idempotency.py -q`
Expected: PASS. 특히 `test_worker_dispatches_tts_in_sentence_order`가 통과하고, Step 3 전 실행 시 `events == [("start", 0), ("start", 1), ("end", 1), ("end", 0)]`로 실패했음을 확인한다.

- [ ] **Step 5: 전체 게이트**

Run: `uv run ruff check . && uv run pytest -q`
Expected: All checks passed / 전부 PASS(pg skip). 실패가 남으면 `synthesize`를 부르는 잔여 더블이 있는지 `grep -rn "synthesize(" tests src`로 찾아 `speak`로 옮긴다.

- [ ] **Step 6: Commit (사용자 커밋 허용 시)**

```bash
git add src/relationship_quest_chat/chat_generation_worker/loop.py tests/test_chat_generation_worker.py tests/test_poc_identity_idempotency.py
git commit -F- <<'EOF'
feat(worker): send sentences to the voice channel in order, skip without one

[왜]
GW 큐는 도착 순 FIFO라 문장별 독립 task는 재생 순서를 뒤집을 수 있다.
채널 id가 없는 턴은 tts-svc를 부를 이유가 없다.

[무엇을]
- _accept_sentence: job당 직렬 체인(seq n은 n-1 종료 뒤 발송)
- _speak_or_fallback: TtsUtterance.build + retry, 실패 시 audioRef null
- tts_client_id None → 호출 0, audio 이벤트는 null로 발행

[영향]
발송 시점은 스트림 중 문장 닫힘 즉시로 유지 — repair 프리픽스 재생은 수용한 결함(스펙 참조)
EOF
```

---

### Task 5: `POST /messages`의 `ttsClientId`

**Files:**
- Modify: `src/relationship_quest_chat/adapters/http/app.py:197-206` (`SendMessageBody`), `:514-524` (`send_message` 라우트), 라우트 `description`
- Modify: `src/relationship_quest_chat/adapters/http/service.py:253-263` (`RunStore.accept_message`)
- Modify: `src/relationship_quest_chat/application/turn_intake.py:50-74` (`TurnIntake.accept_message`)
- Test: `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes: Task 3 `enqueue_generation(tts_client_id=)`.
- Produces: `RunStore.accept_message(run_id, user_message, *, user_id=..., client_message_id=..., tts_client_id: str | None = None)`; `TurnIntake.accept_message(..., tts_client_id: str | None = None)`; HTTP 바디 `ttsClientId: str | None`(trim 후 1–128, 빈 문자열 422).

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/test_async_turn_output_api.py`의 `test_message_with_blank_client_message_id_is_rejected` 뒤에 추가:

```python
def test_message_stores_the_voice_channel_id_on_the_generation_job(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": " cl_ab12cd "},
        headers=headers,
    )

    assert response.status_code == 202
    job = store._repository.generation_job_for_run("run_1")
    assert job is not None
    assert job.tts_client_id == "cl_ab12cd"


def test_message_without_voice_channel_id_enqueues_a_caption_only_job(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )

    assert response.status_code == 202
    assert store._repository.generation_job_for_run("run_1").tts_client_id is None


def test_message_with_blank_voice_channel_id_is_rejected(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Same rule as clientMessageId: blank is 422, absent is allowed."""
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": "   "},
        headers=headers,
    )

    assert response.status_code == 422
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_retry_keeps_the_first_voice_channel_id(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    first = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": "cl_first"},
        headers=headers,
    )
    second = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": "cl_second"},
        headers=headers,
    )

    assert first.status_code == 202 and second.status_code == 202
    assert second.json()["generationJobId"] == first.json()["generationJobId"]
    assert store._repository.generation_job_for_run("run_1").tts_client_id == "cl_first"
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_async_turn_output_api.py -q -k voice_channel`
Expected: FAIL — `job.tts_client_id is None`(필드가 무시됨), blank 케이스는 202(422 아님).

- [ ] **Step 3: 구현**

`src/relationship_quest_chat/adapters/http/app.py` `SendMessageBody`:

```python
class SendMessageBody(BaseModel):
    userMessage: str = Field(min_length=1, max_length=4000)
    clientMessageId: str = Field(min_length=1, max_length=128)
    ttsClientId: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("clientMessageId", "userMessage", "ttsClientId", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
```

라우트 `send_message`:

```python
def send_message(
    run_id: str,
    body: SendMessageBody,
    x_user_id: str | None = Header(default=None),
):
    return _store.accept_message(
        run_id,
        body.userMessage,
        user_id=_resolve_user(x_user_id),
        client_message_id=body.clientMessageId,
        tts_client_id=body.ttsClientId,
    )
```

라우트 `description`을:

```python
    description=(
        "챕터 실행에 일반 대화 발화를 비동기로 접수한다. clientMessageId를 재시도에도 같은 "
        "값으로 사용하고, 응답의 generationJobId를 GET /events에서 구독한다. ttsClientId를 "
        "주면 캐릭터 대사가 그 음성 채널로 문장 단위로 발송된다(없으면 자막만)."
    ),
```

`src/relationship_quest_chat/adapters/http/service.py` `RunStore.accept_message`:

```python
    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        return self._turns.accept_message(
            run_id,
            user_message,
            user_id=user_id,
            client_message_id=client_message_id,
            tts_client_id=tts_client_id,
        )
```

`src/relationship_quest_chat/application/turn_intake.py` `accept_message`:

```python
    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist one turn-generation request without waiting for provider output.

        `tts_client_id` is the app's voice-channel id; it rides on the job so the
        worker (another process) can speak on it. None → caption-only turn.
        """

        self._handle.require(run_id, user_id=user_id)
        message = user_message.strip()
        if not message:
            raise RuntimeUseCaseError("userMessage must not be empty")
        message_id = client_message_id.strip() if client_message_id is not None else ""
        if not message_id:
            # HTTP missing/blank is rejected by SendMessageBody before this path.
            # Non-HTTP callers must supply a stable key so retries can resume the same job.
            raise RuntimeUseCaseError("clientMessageId must not be empty")
        channel = tts_client_id.strip() if tts_client_id is not None else None
        job = self._handle._repository.enqueue_generation(
            run_id, message_id, message, tts_client_id=channel or None
        )
        return {
            "runId": run_id,
            "generationJobId": job.job_id,
            "status": public_generation_status(job.status),
        }
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_async_turn_output_api.py tests/test_poc_api_app.py -q`
Expected: PASS

- [ ] **Step 5: Commit (사용자 커밋 허용 시)**

```bash
git add src/relationship_quest_chat/adapters/http/app.py src/relationship_quest_chat/adapters/http/service.py src/relationship_quest_chat/application/turn_intake.py tests/test_async_turn_output_api.py
git commit -F- <<'EOF'
feat(http): accept ttsClientId on POST /messages

[왜]
앱만 GW 음성 채널 id를 알므로 매 메시지에 실어 보내야 워커가 그 채널로 말할 수 있다.

[무엇을]
- SendMessageBody.ttsClientId (optional, trim 후 1–128, 빈 문자열 422)
- RunStore/TurnIntake.accept_message(tts_client_id=) → enqueue_generation

[영향]
계약 추가만. 같은 clientMessageId 재전송은 첫 값을 유지하고 새 값을 무시
EOF
```

---

### Task 6: finalize 최종 대사 발송

**Files:**
- Create: `src/relationship_quest_chat/application/voice_dispatch.py`
- Modify: `src/relationship_quest_chat/application/chapter_close.py:46-52, 54-115, 117-165, 167-204, 206-215, 305-402`
- Modify: `src/relationship_quest_chat/application/assembly.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py:87-131` (`RunStore.__init__`), `:284-293` (`RunStore.finalize`)
- Modify: `src/relationship_quest_chat/adapters/http/app.py:209-210` (`FinalizeRunBody`), `:600-608` (라우트), `:136-177` (`_build_default_store`)
- Test: `tests/test_application_services.py`, `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes: Task 1 `TtsUtterance.build`, `TtsClient`; `domain.turn_output.segment_dialogue`.
- Produces:
  - `application.voice_dispatch.speak_final_dialogue(tts: TtsClient | None, *, client_id: str | None, run_id: str, dialogue: str) -> int` — 수락된 문장 수, 절대 raise하지 않음. `FINAL_TURN_REF = "final"`.
  - `assemble_application(..., tts: TtsClient | None = None)`; `ChapterClose(handle, query, *, tts=None)`; `ChapterClose.finalize(run_id, *, user_id=..., client_action_id, tts_client_id: str | None = None)`; `handle_final(..., client_message_id=None, tts_client_id=None)`; `retry_final(rec, *, client_message_id=None, tts_client_id=None)`.
  - `RunStore(..., tts: TtsClient | None = None)`; `RunStore.finalize(run_id, *, user_id=..., client_action_id, tts_client_id=None)`.
  - HTTP `FinalizeRunBody.ttsClientId: str | None`.

- [ ] **Step 1: 실패하는 테스트 작성 (application 레벨)**

`tests/test_application_services.py` 상단 import에 `from dataclasses import dataclass, field`와 `from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance`를 추가하고, `application_services` 헬퍼를 다음으로 교체한다:

```python
def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    assessment_mode: str = "inline",
    tts=None,
):
    source = FileContentSource(REPO / "data")
    repository = InMemoryChapterRunRepository(content_source=source)
    return assemble_application(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_source=source,
        repository=repository,
        assessment_mode=assessment_mode,
        tts=tts,
    )
```

그리고 파일 끝에 추가:

```python
@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)
    fail_seq: int | None = None

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        if self.fail_seq is not None and utterance.seq == self.fail_seq:
            raise RuntimeError("tts down")
        self.utterances.append(utterance)
        return AudioResult(f"tts:{utterance.idempotency_key}")


def _final_pipeline() -> ScriptedPipeline:
    return ScriptedPipeline(
        user_final_script=[StubUserFinalMessage("다음에 같이 뮤지컬 보러 가실래요?")],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요. 연락 주세요.")],
    )


def test_finalize_speaks_the_final_line_sentence_by_sentence_on_the_channel() -> None:
    tts = _RecordingTts()
    services = application_services(_final_pipeline(), tts=tts)
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    result = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")

    assert result["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요. 연락 주세요."
    assert [(u.client_id, u.run_id, u.turn_ref, u.seq, u.text) for u in tts.utterances] == [
        ("cl_1", run_id, "final", 0, "좋아요."),
        ("cl_1", run_id, "final", 1, "작품이랑 일정은 맞춰 봐요."),
        ("cl_1", run_id, "final", 2, "연락 주세요."),
    ]
    assert [u.segment_id for u in tts.utterances] == ["final-0", "final-1", "final-2"]


def test_finalize_without_channel_id_does_not_call_tts() -> None:
    tts = _RecordingTts()
    services = application_services(_final_pipeline(), tts=tts)
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    services.close.finalize(run_id, client_action_id="action-1")

    assert tts.utterances == []


def test_finalize_replay_does_not_speak_again_and_tts_failure_does_not_fail_finalize() -> None:
    """Catch a resent clientActionId re-speaking the line, and a tts outage turning
    a settled chapter into an error."""
    tts = _RecordingTts(fail_seq=1)
    services = application_services(_final_pipeline(), tts=tts)
    run_id = services.journey.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")[
        "runId"
    ]

    first = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")
    second = services.close.finalize(run_id, client_action_id="action-1", tts_client_id="cl_1")

    assert first["settlement"] is not None
    assert second["characterDialogue"] == first["characterDialogue"]
    # seq 1 failed and was skipped; seq 0 and 2 went out exactly once.
    assert [u.seq for u in tts.utterances] == [0, 2]
```

`tests/test_async_turn_output_api.py` 끝에 HTTP 검증 추가:

```python
def test_finalize_body_accepts_optional_voice_channel_id_and_rejects_blank(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Field-level contract only; the dispatch itself is covered at the application layer."""
    blank = client.post(
        "/v1/runs/run_1/finalize",
        json={"clientActionId": "a_1", "ttsClientId": "  "},
        headers=headers,
    )
    assert blank.status_code == 422

    too_long = client.post(
        "/v1/runs/run_1/finalize",
        json={"clientActionId": "a_1", "ttsClientId": "x" * 129},
        headers=headers,
    )
    assert too_long.status_code == 422
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_application_services.py -q -k "speaks or channel or replay_does_not_speak" ; uv run pytest tests/test_async_turn_output_api.py -q -k finalize_body`
Expected: FAIL — `application_services() got an unexpected keyword argument 'tts'` / `finalize() got an unexpected keyword argument 'tts_client_id'` / blank 케이스가 422가 아님.

- [ ] **Step 3: `voice_dispatch.py` 생성**

`src/relationship_quest_chat/application/voice_dispatch.py`:

```python
"""Best-effort dispatch of the chapter's final line to the app's voice channel.

Ordinary turns are spoken by the generation worker as sentences stream in
(`chat_generation_worker.loop`). `/finalize` is synchronous and has no job, so
the committed final line is sent here, sentence by sentence, right after
`record_completion`. Failures are logged and never change the finalize result —
the text is the truth; audio is a courtesy.
"""

from __future__ import annotations

import logging

from relationship_quest_chat.domain.turn_output import segment_dialogue
from relationship_quest_chat.ports.turn_output import TtsClient, TtsUtterance

LOGGER = logging.getLogger("relationship_quest_chat.application.voice_dispatch")

FINAL_TURN_REF = "final"


def speak_final_dialogue(
    tts: TtsClient | None,
    *,
    client_id: str | None,
    run_id: str,
    dialogue: str,
) -> int:
    """Send `dialogue` sentence by sentence; return how many were accepted.

    One attempt per sentence, sequential (channel order = arrival order). Never
    raises. No client or no channel id → 0 without calling anything.
    """

    if tts is None or client_id is None:
        return 0
    accepted = 0
    for seq, text in enumerate(segment_dialogue(dialogue)):
        utterance = TtsUtterance.build(
            client_id=client_id,
            run_id=run_id,
            turn_ref=FINAL_TURN_REF,
            seq=seq,
            segment_id=f"final-{seq}",
            text=text,
        )
        try:
            tts.speak(utterance)
        except Exception:
            LOGGER.exception("final dialogue TTS dispatch failed for %s seq %d", run_id, seq)
            continue
        accepted += 1
    return accepted
```

- [ ] **Step 4: `ChapterClose`에 스레딩**

`src/relationship_quest_chat/application/chapter_close.py`:

import에 `from relationship_quest_chat.application.voice_dispatch import speak_final_dialogue`와 `from relationship_quest_chat.ports.turn_output import TtsClient` 추가.

`__init__`:

```python
    def __init__(self, handle: RunHandle, query: RunQuery, *, tts: TtsClient | None = None) -> None:
        self._handle = handle
        self._query = query
        self._tts = tts
        self._recovery: TurnRecovery
```

`finalize` 시그니처에 `tts_client_id: str | None = None` 추가하고, 본문의 두 호출을:

```python
        if rec.pending_final:
            return self.retry_final(
                rec, client_message_id=action_id, tts_client_id=tts_client_id
            )
```

```python
        return self.handle_final(
            rec,
            message,
            message,
            prev,
            client_message_id=action_id,
            tts_client_id=tts_client_id,
        )
```

`handle_final(self, rec, message, evidence, prev, *, client_message_id=None, tts_client_id: str | None = None)`:
- enqueue 분기: `return self._handle_final_enqueued(rec, message, evidence, prev, client_message_id=client_message_id, tts_client_id=tts_client_id)`
- 끝: `return self._complete_final(rec, prev, client_message_id=client_message_id, tts_client_id=tts_client_id)`

`_handle_final_enqueued(..., client_message_id=None, tts_client_id: str | None = None)` — 끝의 `return self._complete_final(rec, prev, client_message_id=client_message_id, tts_client_id=tts_client_id)`.

`retry_final(self, rec, *, client_message_id=None, tts_client_id: str | None = None)` — 끝의 `return self._complete_final(rec, prev, client_message_id=client_message_id, tts_client_id=tts_client_id)`.

`_complete_final(self, rec, prev, *, client_message_id=None, tts_client_id: str | None = None)` — `record_completion` 호출 뒤, `rec.pass_archive = ...` 앞에:

```python
        if snap.final_character_dialogue is not None:
            # After the completion write only: a failed write must not have spoken,
            # and a replayed clientActionId never reaches this line.
            speak_final_dialogue(
                self._tts,
                client_id=tts_client_id,
                run_id=rec.run_id,
                dialogue=snap.final_character_dialogue,
            )
```

`src/relationship_quest_chat/application/assembly.py`: import `from relationship_quest_chat.ports.turn_output import TtsClient`; `assemble_application(..., include_debug: bool = True, tts: TtsClient | None = None)`; `close = ChapterClose(handle, query, tts=tts)`.

- [ ] **Step 5: `RunStore`·HTTP 조립**

`src/relationship_quest_chat/adapters/http/service.py`:
- import `from relationship_quest_chat.ports.turn_output import TtsClient`.
- `RunStore.__init__(..., include_debug: bool = True, tts: TtsClient | None = None)` → `assemble_application(..., include_debug=include_debug, tts=tts)`.
- `RunStore.finalize(self, run_id, *, user_id=DEFAULT_LOCAL_USER_ID, client_action_id: str, tts_client_id: str | None = None)` → `self._close.finalize(run_id, user_id=user_id, client_action_id=client_action_id, tts_client_id=tts_client_id)`.

`src/relationship_quest_chat/adapters/http/app.py`:

```python
class FinalizeRunBody(BaseModel):
    clientActionId: str = Field(min_length=1, max_length=128)
    ttsClientId: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("clientActionId", "ttsClientId", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
```

라우트 `finalize_run`:

```python
    return _store.finalize(
        run_id,
        user_id=_resolve_user(x_user_id),
        client_action_id=body.clientActionId,
        tts_client_id=body.ttsClientId,
    )
```

라우트 `description`을 `"챕터 실행을 종료하고 결과를 정산한다. clientActionId는 필수이며, 재시도에도 같은 값을 사용한다. ttsClientId를 주면 최종 대사가 그 음성 채널로 발송된다(best-effort)."`로.

`_build_default_store`: import `from relationship_quest_chat.adapters.outbound.tts import tts_client_for` 추가하고 `return RunStore(...)`에

```python
        tts=tts_client_for(
            base_url=settings.tts_base_url,
            internal_token=settings.tts_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.tts_timeout_seconds,
        ),
```

추가(`tts_client_for`는 네트워크를 열지 않는다 — import 순수성 유지).

- [ ] **Step 6: 통과 확인**

Run: `uv run pytest tests/test_application_services.py tests/test_async_turn_output_api.py tests/test_poc_identity_idempotency.py tests/test_hexagonal_boundaries.py -q`
Expected: PASS (application이 `adapters`를 import하지 않았는지 hex 테스트가 확인)

- [ ] **Step 7: Commit (사용자 커밋 허용 시)**

```bash
git add src/relationship_quest_chat/application/voice_dispatch.py src/relationship_quest_chat/application/chapter_close.py src/relationship_quest_chat/application/assembly.py src/relationship_quest_chat/adapters/http/service.py src/relationship_quest_chat/adapters/http/app.py tests/test_application_services.py tests/test_async_turn_output_api.py
git commit -F- <<'EOF'
feat(finalize): speak the final chapter line on the voice channel

[왜]
일반 턴만 음성이 나가고 챕터 마지막 대사가 무음이면 앱 경험이 끊긴다.
finalize는 동기 경로라 워커 job이 없으므로 commit 직후 best-effort로 발송한다.

[무엇을]
- application/voice_dispatch.speak_final_dialogue (문장별·순차·1회 시도·예외 삼킴)
- ChapterClose(tts=)·finalize/handle_final/retry_final(tts_client_id=)
- FinalizeRunBody.ttsClientId, RunStore(tts=), _build_default_store 조립

[영향]
응답 DTO 불변. replay(clientActionId 재전송)는 재발송하지 않음
EOF
```

---

### Task 7: 인바운드 계약 문서·인수인계 문서

**Files:**
- Modify: `docs/deployment/chat-svc-internal-api.md` (§6 `/messages` 바디·설명, `/finalize` 바디·설명, SSE `audio`/`output_ready`/opaque 문장)
- Modify: `docs/deployment/chat-svc-internal-api.html` (같은 세 지점)
- Modify: `docs/deployment/platform-api-chat-contract.md` (pass-through 한 줄)
- Modify: `CLAUDE.md` (§5 파일 목록 한 줄, §9 함정 한 줄)
- Test: `tests/test_chat_svc_contract_docs.py`

**Interfaces:** 없음(문서).

- [ ] **Step 1: 실패하는 문서 고정 테스트 작성**

`tests/test_chat_svc_contract_docs.py` 끝에 추가:

```python
def test_contracts_describe_the_voice_channel_and_not_a_playable_audio_url() -> None:
    """Catch docs that still promise audioRef is a playable URL or omit ttsClientId."""
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    platform = _read("platform-api-chat-contract.md")
    outbound = _read("chat-svc-outbound-internal-api.md")
    for text in (md, html, platform):
        assert "ttsClientId" in text
    assert "tts:<idempotencyKey>" in md
    assert "tts:&lt;idempotencyKey&gt;" in html or "tts:<idempotencyKey>" in html
    assert "not a URL" in md or "not fetchable" in md
    assert "audioUrl" not in outbound
    assert "pass-through" in platform or "그대로 전달" in platform
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_chat_svc_contract_docs.py -q -k voice_channel`
Expected: FAIL — `ttsClientId` 부재.

- [ ] **Step 3: `chat-svc-internal-api.md` 갱신**

§6 `POST /v1/runs/{runId}/messages` 요청 예시를:

```json
{
  "userMessage": "안녕하세요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "clientMessageId": "message-retry-key-01",
  "ttsClientId": "cl_ab12cd"
}
```

그 아래 문단 `userMessage` is required ... never returns dialogue.` 뒤에 추가:

```markdown
`ttsClientId` is optional: the app's voice-channel id on the streaming gateway, 1–128 characters after trim.
chat-svc does not interpret it; the generation worker forwards it to tts-svc as `clientId` and speaks each
committed sentence on that channel in order. A blank string is `422` (same rule as `clientMessageId`); omit the
field or send `null` for a caption-only turn (every `audioRef` is then `null`). A retry of the same
`clientMessageId` keeps the first accepted `ttsClientId` and ignores a different value.
```

`POST /v1/runs/{runId}/finalize` 요청 예시를 `{ "clientActionId": "finalize-retry-key-01", "ttsClientId": "cl_ab12cd" }`로 바꾸고, `clientActionId` is required ...` 문단 뒤에 추가:

```markdown
`ttsClientId` follows the same optional rule as on `POST /messages`. When present and the final character line
is newly committed, chat-svc speaks that line sentence by sentence on the channel, best-effort, after the
completion is written; the result never changes the response, and a replayed `clientActionId` does not speak
again.
```

SSE 절의 `audio` 불릿을:

```markdown
- `audio`: TTS dispatch result for one sentence (`seq`, `segmentId`, `audioRef`). `audioRef` is the opaque
  marker `tts:<idempotencyKey>` when the sentence was accepted for the app's voice channel — it is not a URL
  and not fetchable; the audio itself arrives through the streaming gateway. `audioRef` is `null` for a
  caption-only fallback (no `ttsClientId`, tts-svc failure, or not dispatched). It means accepted, not played.
```

`output_ready` 불릿의 `A `null` audio reference means the adapter renders that segment's text fallback.`는 유지하고, 마지막 문장

```markdown
`audioRef` and `videoRef` are opaque asset references; this contract does not fix a URL scheme or CDN.
```

을

```markdown
`videoRef` is an opaque asset reference; this contract does not fix a URL scheme or CDN. `audioRef` is opaque
too, but in voice-channel mode it identifies an accepted utterance (`tts:<idempotencyKey>`) rather than an asset —
clients only distinguish `null` (caption-only) from non-null (audio is coming through the channel).
```

으로 바꾼다.

- [ ] **Step 4: `chat-svc-internal-api.html` 갱신**

세 지점을 같은 뜻으로 고친다(문자열은 HTML 이스케이프):

1. `/messages` 블록(93행 부근)의 `<pre>{ "userMessage": ..., "clientMessageId": "message-retry-key-01" }</pre>`를 `<pre>{ "userMessage": "안녕하세요. 오늘 이야기 나눌 수 있어서 반가워요.", "clientMessageId": "message-retry-key-01", "ttsClientId": "cl_ab12cd" }</pre>`로 바꾸고, 바로 뒤 `<p><code>userMessage</code>: required, ...</p>` 뒤에 `<p><code>ttsClientId</code>: optional, 앱의 음성 채널 id(trim 후 1–128 chars). chat-svc는 해석하지 않고 tts-svc에 <code>clientId</code>로 넘겨 문장을 순서대로 발송한다. 공백은 <code>422</code>, 생략/null은 자막 전용 턴. 같은 clientMessageId 재전송은 첫 값을 유지한다.</p>` 추가.
2. `/finalize` 블록의 `<pre>{ "clientActionId": "finalize-retry-key-01" }</pre>`를 `<pre>{ "clientActionId": "finalize-retry-key-01", "ttsClientId": "cl_ab12cd" }</pre>`로 바꾸고 뒤에 `<p><code>ttsClientId</code>: optional, <code>POST /messages</code>와 같은 규칙. 최종 대사가 새로 commit되면 그 채널로 문장별 best-effort 발송한다. 응답은 바뀌지 않고 replay는 재발송하지 않는다.</p>` 추가.
3. 이벤트 표의 `audio` 행 Meaning을 `TTS dispatch result for one sentence (<code>seq</code>, <code>segmentId</code>, <code>audioRef</code>). <code>audioRef</code>는 채널 발송 수락 시 <code>tts:&lt;idempotencyKey&gt;</code>(URL 아님, not fetchable — 오디오는 게이트웨이로 온다), 자막 전용 폴백이면 null. 수락이지 재생 완료가 아니다.`로 바꾼다.

- [ ] **Step 5: `platform-api-chat-contract.md`와 `CLAUDE.md`**

`docs/deployment/platform-api-chat-contract.md`의 `` `POST /messages`의 `clientMessageId`는 필수다. `` 문단 뒤에:

```markdown
`POST /messages`와 `POST /finalize`의 `ttsClientId`(optional)는 앱이 스트리밍 게이트웨이에 연 음성 채널
id다. Platform은 검증 없이 pass-through 한다(그대로 전달). chat-svc가 tts-svc에 넘겨 캐릭터 대사가 그
채널로 문장 단위로 발송되고, SSE `audio.audioRef`는 URL이 아니라 `tts:<idempotencyKey>` 수락 표시다.
```

`CLAUDE.md` §5 `src/relationship_quest_chat/adapters/outbound/…` 항목이 없으므로 `- \`src/relationship_quest_chat/adapters/http/service.py\`` 항목 뒤에 추가:

```markdown
- `src/relationship_quest_chat/adapters/outbound/tts.py`,
  `src/relationship_quest_chat/application/voice_dispatch.py`
  - tts-svc **음성 채널 발송**(2026-08-17): 앱이 `POST /messages`/`/finalize`에 실은
    `ttsClientId`로 문장을 순서대로 `POST /v1/synthesize`(2xx 수락)한다. `audioRef`는
    `tts:<idempotencyKey>` 수락 표시(URL 아님)거나 `null`(자막 폴백). GW·outbox·
    `cue_played`는 chat-svc 범위 밖. 정본은
    `docs/superpowers/specs/2026-08-17-tts-voice-channel-dispatch-design.md`
```

`CLAUDE.md` §9 끝(20번 뒤)에:

```markdown
21. **채널 TTS는 스트림 중 문장 닫힘 즉시 발송한다(사용자 결정, 2026-08-17).** writer
    guard/repair(~3%)로 버려진 프리픽스는 취소되지 않고 그대로 재생된다 — 수용한 결함이며
    tts-svc 취소 API가 생기면 `_abandon_attempt`에서 닫는다. `audio` 이벤트는 "수락"이지
    "재생됨"이 아니고, chat-svc는 유실 발화를 재전송하지 않는다.
```

- [ ] **Step 6: 통과 확인 + 전체 게이트**

Run: `uv run pytest tests/test_chat_svc_contract_docs.py tests/test_outbound_internal_tts.py -q && uv run ruff check . && uv run pytest -q`
Expected: 전부 PASS(pg skip), All checks passed.

- [ ] **Step 7: Commit (사용자 커밋 허용 시)**

```bash
git add docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html docs/deployment/platform-api-chat-contract.md CLAUDE.md tests/test_chat_svc_contract_docs.py
git commit -F- <<'EOF'
docs(contract): document ttsClientId and voice-channel audioRef semantics

[왜]
인바운드 계약(Platform·앱)이 새 필드와 audioRef 의미 변화를 알아야 한다.

[무엇을]
- internal-api md/html: /messages·/finalize ttsClientId, SSE audio 의미
- platform 계약: pass-through 한 줄
- CLAUDE.md §5·§9: 채널 발송 파일과 수용 결함

[영향]
문서만
EOF
```

---

## Self-Review

**Spec coverage**
- 결정 요약(tts-svc만, 매 요청 식별자, 202 수락, 스트림 즉시 발송, finalize 포함) → Task 2·5·4·6.
- 인바운드 계약(`ttsClientId` 규칙, 재전송 시 첫 값 유지, SSE audio 의미) → Task 5(코드·테스트), Task 3(재전송 첫 값 — 저장소 계약 테스트), Task 7(문서).
- 아웃바운드 계약(바디·2xx·키 형식·`"final"`) → Task 1·2.
- 워커(포트 `speak`, 직렬 체인, None skip, 실패 폴백, 재클레임 동일 키, repair 상이 키) → Task 1·4.
- finalize(commit 후 발송, 1회 시도, replay 무발송, HOLD 무대사 분기 무발송 — `final_character_dialogue is None` 가드) → Task 6.
- 영속(0011, `GenerationJob.tts_client_id`, in-memory·pg, fresh-head pin) → Task 3.
- 문서 4종 + 계약 테스트 → Task 2·3·7.
- 비목표(동기 `send_message`에 TTS 미부착) → `handle_final`의 `tts_client_id` 기본값 None으로 자연 충족(Task 6).

**Placeholder scan** — TBD/TODO 없음. 모든 코드 단계에 실제 코드가 있다.

**Type consistency** — `TtsUtterance.build(client_id, run_id, turn_ref, seq, segment_id, text)`가 Task 1·2·4·6에서 동일; `speak(utterance) -> AudioResult` 동일; `enqueue_generation(..., tts_client_id=)`가 Task 3·5 동일; `finalize(..., tts_client_id=)`가 Task 6의 application·service·app에서 동일; `tts_idempotency_key(run_id, turn_ref, seq, text)` 시그니처가 Task 1·4 동일.
