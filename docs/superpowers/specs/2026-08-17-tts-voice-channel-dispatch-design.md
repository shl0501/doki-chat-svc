# chat-svc → tts-svc 음성 채널 발송 설계

- 대체됨(2026-09-07 인덱스 감사): 부분 → `2026-08-28-inline-sse-generation-design.md` §9.4·§12 — '스트림 중 문장 닫힘 즉시 발송'이 커밋 후 발송으로 바뀜(`sentence` 모드 의미 변경). wire·발송 모드 설정은 현행. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 대체됨(2026-09-11, 음성 선택): 부분 → api-svc `llmwiki/decisions/ADR-0018-character-voice-id-uuid.md`, `docs/deployment/chat-svc-outbound-internal-api.md` — §"2026-08-18 wire 확정"의 음성 선택 wire(`character_id`·`user_id` 전송)와 voice-service 쪽 캐릭터 매핑·사용자 오버라이드는 대체됨. 연결 정본은 api-svc `character.voice_id`(ADR-0018)이고 voice-service는 `voice_id` 직접 지정만 받는다. 사용자별 오버라이드는 없다. 본문은 역사 기록으로 불변.
- 작성일: 2026-08-17
- 상태: 구현 완료(2026-08-17) + **wire 확정 개정 2026-08-18** — 아웃바운드 절의 `POST /v1/synthesize`·camelCase 바디는 tts-svc 실체 확인 전의 placeholder였다. 현행 wire는 맨 아래 §"2026-08-18 wire 확정"이 정본이며 본문 아웃바운드 절과 어긋나면 그쪽이 맞다. **발송 모드 A/B 개정 2026-08-18(같은 날, 이후)** — 팀 피드백으로 "발화 전체 완성 후 요청 하나" 모드가 추가됐고 `RQC_TTS_DISPATCH_MODE`로 고른다(기본은 본문의 문장 단위). §"2026-08-18 발송 모드 A/B"가 정본이며 본문 "발송 시점·순서"·"수용한 결함"·"설정" 절은 `sentence` 모드의 서술로 읽는다
- 선행 정본: `docs/superpowers/specs/2026-08-14-chat-svc-async-turn-output-design.md`
  (비동기 턴 출력), `docs/deployment/chat-svc-outbound-internal-api.md`(현행 아웃바운드
  계약), `docs/deployment/chat-svc-internal-api.md`(현행 인바운드 계약)
- 외부 참조: `~/projects/streaming-gateway/docs/integration.md`·`backend-guide.md`
  (WebRTC 게이트웨이 계약 — 이 스펙은 그 계약을 **chat-svc가 직접 이행하지 않는다**는
  전제 위에 있다)

## 목표

tts-svc가 "생성한 음성 파일 URL을 돌려주는" 서비스에서 "앱이 게이트웨이(GW)에 열어 둔
음성 채널로 스트리밍하는" 서비스로 바뀌었다. chat-svc는 이 변화에 맞춰

1. 앱이 가진 채널 식별자(`ttsClientId`)를 받아 tts-svc에 넘기고,
2. 캐릭터 대사를 문장 단위로, **순서를 지켜**, 스트림 중 즉시 발송하며,
3. 챕터 마지막 대사(`/finalize`)도 같은 채널로 발송한다.

텍스트 전사·정산·이벤트 로그 등 chat-svc의 진실은 바뀌지 않는다.

## 범위와 경계

팀이 전달한 tts-svc·GW 동작:

```text
[앱] --connection--> [GW] (client id 발급/보유) --connection--> [TTS 서버]
[chat-svc] --TTS 요청(client id, text)--> [tts-svc]
[tts-svc] client id로 채널 식별 → 생성 → [GW]가 스트리밍 데이터 pull → 앱 재생
[tts-svc] 스트리밍하면서 오디오 파일을 S3에 저장
```

여기서 chat-svc의 역할은 **tts-svc 호출 하나**다.

- chat-svc는 GW를 모른다. `session_id`·`instance_url` 매핑, 앱→백엔드 세션 등록 API,
  outbox·재전송, `cue_played` 콜백 수신은 전부 chat-svc 범위 밖이다(GW `backend-guide.md`
  §1~5의 "백엔드"는 chat-svc가 아니다). chat-svc로 들어오는 웹훅은 없다 — 8/12
  아키텍처 원칙 "요청 방향 불변"이 chat-svc 쪽에서는 그대로 성립한다.
- 채팅 전사는 S3에 저장하지 않는다. S3 저장은 tts-svc가 자기 산출물(오디오)을 남기는
  일이고 chat-svc의 진실은 PostgreSQL이다. 과거 턴 오디오 재생(`turn_media`)은 8/12
  문서 §7-3의 미합의 안건 그대로 남는다 — 이 스펙은 그 결정을 앞당기지 않는다.
- WebRTC 채택 자체는 tts/GW 담당자 결정이며 이 스펙은 그 결정을 재론하지 않는다.
- **`ttsClientId`는 capability다.** chat-svc는 이 값을 앱에서 받은 그대로 tts-svc에
  `clientId`로 넘기며, 사용자↔채널 매핑을 갖고 있지 않아 소유권을 확인할 수 없다. 남의 채널
  id를 알고 유효한 chat 세션만 있으면 그 사용자의 세션으로 캐릭터 음성을 재생시킬 수 있다.
  채널을 인증된 사용자에게 묶는 일은 id를 발급하고 연결을 아는 **tts-svc/GW의 책임**이다.
  그 확인이 생기기 전까지 chat-svc는 이 값을 비밀로 취급한다 — 로그·트레이스·에러 바디에
  남기지 않는다.

## 사용자 결정 기록 (2026-08-17)

| 질문 | 결정 |
|---|---|
| chat-svc가 부르는 상대 | **tts-svc만** (GW cue 직접 호출 안 함) |
| 식별자 출처 | **매 요청 바디**(`ttsClientId`) — 재연결로 id가 갈려도 그 턴은 현재 채널로 |
| tts-svc 응답 | **수락(2xx)만**, URL 없음 |
| 발송 시점 | **스트림 중 문장이 닫힐 때 즉시**, 문장 단위(현행 유지). repair 프리픽스 재생 위험을 알고 수용. → 2026-08-18: 이 결정은 `sentence` 모드(기본)로 남고, 팀 요청으로 `utterance` 모드(발화 완성·commit 후 요청 하나)를 나란히 추가해 시험한다(§"2026-08-18 발송 모드 A/B") |
| finalize 최종 대사 | **포함** — commit 후 문장별 순차 발송 |

## 흐름

```text
POST /v1/runs/{runId}/messages
  {userMessage, clientMessageId, ttsClientId?}
  → generation_jobs 행에 tts_client_id 저장 → 202 (현행과 동일)

chat-generation-worker
  LLM 스트림 → 문장 닫힘(on_sentence)
    → [job당 직렬] POST {RQC_TTS_BASE_URL}/v1/synthesize
         {clientId, text, idempotencyKey, runId, turnNo, seq}
    → 2xx  → SSE audio {seq, segmentId, audioRef: "tts:<idempotencyKey>"}
    → 실패(1회 시도, 재시도 없음) → SSE audio {…, audioRef: null}   ← 자막 폴백
  → text commit → sentence 이벤트 → … → output_ready (현행과 동일)

POST /v1/runs/{runId}/finalize
  {clientActionId, ttsClientId?}
  → (현행) 사용자 최종 발화 생성 → 정산 → 최종 대사 생성 → record_completion
  → 최종 대사를 segment_dialogue로 나눠 [순차·best-effort] tts-svc 발송
  → (현행) Turn result DTO 반환 — 발송 성공/실패는 응답에 나타나지 않는다
```

## API 계약 — 인바운드 (`docs/deployment/chat-svc-internal-api.md` 갱신)

### `POST /v1/runs/{runId}/messages`

```json
{ "userMessage": "…", "clientMessageId": "message-retry-key-01", "ttsClientId": "cl_ab12cd" }
```

- `ttsClientId`: optional. 1~128자(trim 후). 빈 문자열은 `clientMessageId`와 같은 규칙으로
  HTTP 422(`{"detail":[...]}`) — "없음"은 필드 생략 또는 `null`이다.
- 의미: 앱이 GW에 열어 둔 음성 채널의 식별자. chat-svc는 해석하지 않고 tts-svc에
  그대로 넘긴다.
- 없으면 그 턴은 TTS 호출을 하지 않고 모든 `audioRef`가 `null`(자막 전용)이다.
- 같은 `clientMessageId` 재전송은 기존 job을 돌려준다. **첫 수락의 `ttsClientId`가
  유지되고 재전송의 값은 무시된다.**
- Platform은 이 필드를 검증 없이 pass-through 한다(`platform-api-chat-contract.md`에
  한 줄 추가).

### `POST /v1/runs/{runId}/finalize`

```json
{ "clientActionId": "finalize-retry-key-01", "ttsClientId": "cl_ab12cd" }
```

- 같은 규칙의 optional 필드. 최종 대사가 실제로 새로 commit된 경우에만 발송한다.
  `clientActionId` replay(이미 완료된 결과 재반환), HOLD 무대사 분기, 정산 재개
  경로 중 최종 대사를 다시 쓰지 않는 분기에서는 발송하지 않는다.
- 발송 결과는 응답에 실리지 않는다. tts-svc 장애는 finalize 성공/실패에 영향을 주지
  않는다.

### SSE `audio` / `output_ready.audioRefs` 의미 갱신

`audioRef`는 여전히 opaque 참조다. 채널 모드에서의 의미는:

| 값 | 뜻 |
|---|---|
| `"tts:<idempotencyKey>"` | 이 문장이 앱의 음성 채널로 **발송 수락**됨. fetch 가능한 URL이 아니다. 오디오는 GW/WebRTC로 도착한다 |
| `null` | 자막 전용 폴백 — `ttsClientId` 부재, tts-svc 실패, 미발송 모두 |

앱은 null/non-null만 본다. `TurnOutput.audio_fallback`(어느 하나라도 null) 의미는
그대로다. **`audio` 이벤트는 "수락"이지 "재생됨"이 아니다.** 재생 완료(`cue_played`)는
GW→(GW의 백엔드) 경로이며 chat-svc는 받지 않는다.

## API 계약 — 아웃바운드 (`adapters/outbound/catalog.py` + `docs/deployment/chat-svc-outbound-internal-api.md` 갱신)

```http
POST {RQC_TTS_BASE_URL}/v1/synthesize
Content-Type: application/json
X-RQC-Internal-Token: …          (있을 때)

{
  "clientId": "cl_ab12cd",
  "text": "반가워요. 오늘 이야기 나눌 수 있어서 좋아요.",
  "idempotencyKey": "rqc:run_01:3:0:ab12cd34ef56",
  "runId": "run_01",
  "turnNo": 3,
  "seq": 0
}
```

- 응답: **2xx = 수락.** 본문은 무시한다(있어도 파싱 실패로 취급하지 않는다).
  비2xx·타임아웃·연결 실패는 `TtsHttpError`.
- 경로 `/v1/synthesize`와 필드명은 tts-svc 담당자와 확정한다. 바뀌면 `catalog.py`의
  `TTS_SYNTHESIZE` 한 곳만 고친다(클라이언트는 path를 catalog에서 가져온다).
- `runId`/`turnNo`/`seq`는 상관관계·S3 키 명명용 부가 정보다. `turnNo`는 일반 턴이면
  정수, 최종 대사면 문자열 `"final"`.
- emotion·characterId는 여전히 보내지 않는다(현행 계약 유지).

### `idempotencyKey`

```text
rqc:{runId}:{turnNo|final}:{seq}:{sha256(정규화된 text)[:12]}
```

- 정규화 = `" ".join(text.split())`.
- **내용 해시가 들어가는 이유.** 이 경로는 at-least-once다. 워커 크래시 뒤 재클레임하면
  `committed_segments`를 같은 seq·같은 문장으로 다시 발송하므로 **같은 키 → tts-svc/GW가
  dedupe** 해야 한다. 반대로 writer repair가 같은 seq에 다른 문장을 내면 **다른 키 →
  말해야 한다.** 해시 없이 `(run, turn, seq)`만 쓰면 고친 문장이 "중복"으로 버려져
  사용자가 버려진 프리픽스만 듣게 된다.
- `job.attempts`는 키에 넣지 않는다(재클레임마다 값이 바뀌어 dedupe가 깨진다).
- 생성은 `domain/turn_output.py`의 순수 함수 `tts_idempotency_key(run_id, turn_ref, seq, text)`
  한 곳. tts-svc는 이 키를 GW cue의 `idempotency_key`로 그대로 전달하면 된다.

## worker 변경 (`chat_generation_worker/loop.py`)

### 포트 (`ports/turn_output.py`)

```python
@dataclass(frozen=True, slots=True)
class TtsUtterance:
    client_id: str
    run_id: str
    turn_ref: str          # "3" 또는 "final"
    seq: int
    text: str
    idempotency_key: str

class TtsClient(Protocol):
    def speak(self, utterance: TtsUtterance) -> AudioResult: ...
```

`AudioResult.audio_ref`는 수락 참조(`tts:<idempotencyKey>`)다. `synthesize(segment_id, text)`는
제거한다(호출자는 워커와 finalize 두 곳뿐).

- `HttpTtsClient.speak`: 위 바디로 POST, 2xx면 `AudioResult(f"tts:{key}")`, 아니면
  `TtsHttpError`. 본문 미파싱.
- `LocalTtsClient.speak`(`RQC_TTS_BASE_URL` 미설정): 호출 없이 같은 참조를 돌려준다.

### 발송 시점·순서

- 시점은 현행 그대로 `_accept_sentence`(스트림 중 문장 닫힘)다.
- **순서 보장**: 지금은 문장마다 `asyncio.to_thread(...)` task가 독립이라 문장 2의
  요청이 문장 1보다 먼저 tts-svc에 닿을 수 있다. GW 큐는 도착 순 FIFO이므로 이는 곧
  재생 순서 역전이다. → job당 직렬 체인으로 바꾼다: seq n의 발송은 seq n-1의
  결과(2xx 또는 실패) 뒤에 시작한다. 2xx는 ms 단위라 첫 오디오 지연에
  영향이 없다. 구현은 `tts_tasks[seq]`가 이전 task를 await한 뒤 발송하는 형태로,
  `_finish_presentation`의 `take_tts`·`_abandon_attempt`의 취소 규약은 그대로 둔다.
- `job.tts_client_id is None`이면 `_accept_sentence`는 TTS task를 만들지 않고, 그
  seq의 `audioRef`는 `null`이다(`audio` 이벤트는 여전히 발행 — 이벤트 어휘 불변).
- 실패 처리: **문장당 1회 시도, 재시도 없음**. 비2xx·타임아웃·예외는 로그 후 그 문장
  `audioRef = null`이고 다음 문장으로 넘어간다(`_speak_or_fallback`은 `_retry`를 쓰지
  않는다). 이유 둘 — 음성 큐는 늦으면 값이 없어 자막 폴백이 정상 결과이고, 발송이
  직렬 체인이라 재시도하면 hang 하나가 `문장 수 × 시도 수 × timeout`으로 곱해져 뒤
  문장을 전부 막는다. 텍스트·미디어 호출은 `_retry`를 그대로 쓴다.

### 수용한 결함: repair 프리픽스 재생

writer guard/repair(live 기준 195회 중 6회, ~3%)로 스트림 프리픽스가 버려지면, 이미
tts-svc에 넘어간 문장은 **취소되지 않고 재생된다**(GW cue 큐에 취소 API 없음). 사용자
결정으로 스트림 중 즉시 발송을 택했으므로 이 결함은 수용한다. 재현 시 사용자는
"버려진 문장 → 고친 문장" 순으로 듣는다. tts-svc가 `idempotencyKey` 기준 취소 API를
제공하면 `_abandon_attempt`에서 취소를 호출하는 것으로 닫는다 — 그 전까지 회귀
목록에 남긴다. abandon 경계에서는 취소된 발송 스레드가 계속 돌아 버려진 프리픽스가
고친 문장 **뒤에** 도착할 수도 있다(느린 tts-svc에서 재현 가능) — 같은 취소 API로
함께 닫는다.

## finalize 경로 (`application/chapter_close.py`)

- `ChapterClose`는 `TtsClient` 포트를 optional로 주입받는다(`RunStore` 생성자 →
  `app.py` 조립에서 `tts_client_for(settings…)`). application은 ports만 본다 —
  `tests/test_hexagonal_boundaries.py`가 지키는 경계 안이다.
- `_complete_final`에서 `record_completion`이 성공하고 `snap.final_character_dialogue`가
  있을 때만: `segment_dialogue(dialogue)` → seq 순으로 `speak(...)`. 문장당 **1회 시도**,
  `RQC_TTS_TIMEOUT_SECONDS` 적용, 모든 예외는 로그(`LOGGER.exception`)로 삼키고 다음
  문장으로 진행. 응답 DTO 조립은 그 뒤 현행 그대로.
- 동기 요청 안에서 인라인 실행한다. 정상 시 문장당 수 ms(202)라 체감 없음. tts-svc가
  hang이면 최악 `문장 수 × timeout`이 finalize 지연에 더해진다 — 연결 거부(즉시 실패)가
  일반적이므로 수용하고, 실측에서 문제가 되면 백그라운드 executor로 옮긴다.
- `ttsClientId`는 `finalize(run_id, …, tts_client_id=)`로 전달되어 `handle_final` →
  `_complete_final`까지 내려간다. `retry_final`(pending_final 재개)에도 같은 값을 준다 —
  그 경로도 최종 대사를 새로 commit하기 때문이다.

## 영속 모델

- migration `0011_generation_job_tts_client_id`: `runtime.generation_jobs.tts_client_id TEXT NULL`.
  `schema.py`의 `generation_jobs` 테이블에 컬럼 추가(단일 DDL 소스 규약).
- `GenerationJob.tts_client_id: str | None = None`.
- `ChapterRunRepository.enqueue_generation(run_id, client_message_id, user_text, *, tts_client_id=None)`.
  pg·in-memory 양쪽 구현, `claim_generation_jobs`/`generation_job_for_run`이 읽어 온다.
- `tests/test_fresh_migration_path.py`의 fresh-head pin(`0010_opening_dialogue`)을 `0011` revision으로 올린다.

## 설정

새 환경변수 없음. `RQC_TTS_BASE_URL`/`RQC_TTS_INTERNAL_TOKEN`/`RQC_TTS_TIMEOUT_SECONDS`
그대로. `chat-svc-outbound-internal-api.md`의 표만 의미 갱신.
(2026-08-18 이후: `RQC_TTS_DISPATCH_MODE`가 추가됐다 — §"2026-08-18 발송 모드 A/B".)

## 실패와 fallback

| 상황 | 결과 |
|---|---|
| `ttsClientId` 없음 | TTS 호출 0, 모든 `audioRef` null, 턴 정상 완료 |
| tts-svc 비2xx/타임아웃(워커) | 재시도 없음(1회 시도) → 그 문장 `audioRef` null, 이후 문장은 계속 발송 |
| tts-svc 비2xx/타임아웃(finalize) | 로그만, 응답 불변 |
| 워커 크래시 후 재클레임 | 같은 키 재발송 → tts-svc/GW dedupe(전제) |
| writer repair | 다른 키 → 재생(수용한 결함) |
| GW 인스턴스 사망 | 발화 유실. chat-svc는 모르고 재전송하지 않는다. 텍스트는 남는다 |

## 동시성·순서 보장

- job당 직렬 발송 체인 = 문장 순서. job 사이 병렬성(K in-flight)은 그대로다.
- 한 run에 활성 job은 하나(`uq_generation_jobs_active_run`)이므로 run 단위로도 순서가
  보장된다. finalize는 `GENERATION_IN_PROGRESS`일 때 거절되므로 최종 대사가 앞 턴
  문장보다 먼저 채널에 들어가는 일은 없다.

## 테스트

- 도메인: `tts_idempotency_key` — 같은 (run, turn, seq, text) → 같은 키, 공백 정규화
  동일, 다른 text → 다른 키, `final` turn_ref.
- 워커(`tests/test_chat_generation_worker.py`): fake `TtsClient`가 호출 순서를 기록 —
  요청 순서 == seq(문장 2의 to_thread가 먼저 스케줄돼도), `tts_client_id=None`이면 호출 0
  이고 `audio` 이벤트 audioRef null, 실패 폴백 null, 재클레임 시 동일 키, repair(스트림
  프리픽스 폐기) 시 프리픽스 키 ≠ 재수락 키.
- 아웃바운드(`tests/test_outbound_internal_tts.py`): 요청 바디 필드·헤더, 202/200 수락,
  본문 없음 허용, 4xx/5xx/URLError → `TtsHttpError`, `LocalTtsClient` 참조 형식.
- HTTP(`tests/test_async_turn_output_api.py` 등): `ttsClientId` 검증(빈 문자열 422,
  생략 허용, 128 초과 422), 같은 `clientMessageId` 재전송 시 첫 값 유지,
  finalize에 `ttsClientId` 주면 commit 후 문장별 speak 호출·응답 DTO 불변, tts 실패해도
  200, replay 시 재발송 없음.
- 저장소 계약(`tests/test_turn_output_repository_contract.py`): `tts_client_id` 왕복
  (pg는 `pg` marker).
- `tests/test_chat_svc_contract_docs.py`에 채널 모드 문구 고정 테스트 1건 추가(내부 API 문서가
  `audioRef`를 재생 URL로 설명하지 않고, 아웃바운드 문서가 `audioUrl` 응답을 더는 약속하지 않음).

## 문서

- `docs/deployment/chat-svc-internal-api.md` §6(두 바디 필드, SSE audio 의미)
- `docs/deployment/chat-svc-outbound-internal-api.md`(synthesize 계약 전면 갱신)
- `docs/deployment/platform-api-chat-contract.md`(pass-through 한 줄)
- `CLAUDE.md` §5·§9에 한 줄씩(채널 모드 audioRef 의미, repair 재생 수용 결함)

## 비목표

- GW cue 직접 호출, 세션 매핑, outbox, `cue_played` 수신 — chat-svc가 아니다.
- 과거 턴 오디오 재생(`turn_media`) — 팀 안건 유지.
- emotion·characterId 전달, 새 tts-svc 경로 — 3자 합의 후 별건.
- 동기 `RunStore.send_message`(HTTP 라우트가 쓰지 않는 평가·테스트 경로)에는 TTS를
  붙이지 않는다.

## 2026-08-18 wire 확정 (voice-service 계약 정렬)

**발견.** 팀의 TTS 쪽 저장소는 둘이다 — `~/projects/streaming-gateway`(WebRTC GW, Python)와
`~/projects/voice-service`(fish-audio-server, Node, 8787). 본문이 "tts-svc"라 부른 상대의
실체는 **voice-service**다. streaming-gateway가 백엔드에 요구하는 면
(`POST {instance_url}/api/session/{session_id}/cue` + `client_id→(session_id, instance_url)`
매핑 + outbox + `cue_played` 수신, `docs/backend-guide.md`)은 이 스펙이 이미 "chat-svc가
아니다"로 결정한 역할이고, voice-service의
`POST /api/v1/tts/delivery/clients/:client_id/utterances`(`server/docs/contract/v1.md`)가
정확히 본문이 전제한 push 모델("client id + text → 202 수락, 오디오는 GW로")이다.
따라서 **설계는 유지, wire만 교체**한다. 본문의 `/v1/synthesize`와 camelCase 필드는 어느
쪽 저장소에도 존재하지 않던 placeholder였다("경로·필드명은 tts-svc 담당자와 확정한다").

**바뀐 것.**

| 항목 | 본문(placeholder) | 확정 wire |
|---|---|---|
| 경로 | `POST {base}/v1/synthesize`, `clientId` 바디 | `POST {base}/api/v1/tts/delivery/clients/{client_id}/utterances` — client id는 **경로**(percent-encoding) |
| 인증 | `X-RQC-Internal-Token` | `Authorization: Bearer <RQC_TTS_INTERNAL_TOKEN>` (= voice-service `API_TOKEN`) |
| 바디 | `clientId, text, idempotencyKey, runId, turnNo, seq` | `text, character_id, user_id, idempotency_key` (snake_case) |
| 성우 | 안 보냄("characterId 전달은 비목표") | **`character_id`(run의 캐릭터) + `user_id`(run 소유자) 전송** — voice-service가 캐릭터 매핑·사용자 오버라이드로 성우를 정한다. `set`/`profile_id`/emotion은 여전히 안 보냄 |
| 상관관계 | `runId/turnNo/seq` 별도 필드 | **`idempotency_key` 안에만** — voice-service는 모르는 필드를 조용히 버리므로 별도 필드로 보내지 않는다 |
| 응답 | 2xx 수락 | 202 수락(2xx 동일 취급), 본문 무시 |
| 실패 | 비2xx 1회 실패 | 400(성우 매핑 없음 포함)·**404(그 client_id로 붙은 GW 없음)**·409(회선 큐 8 초과)·503 전부 1회 실패 → `audioRef: null`. voice-service 계약은 404/409에 outbox 재전송을 권하지만 chat-svc는 8/17 결정대로 재시도 없음 |

**"characterId는 보내지 않는다" 결정의 번복.** 본문 비목표의 그 항목은 "tts-svc가
client id만으로 채널과 성우를 안다"는 전제였는데, voice-service는 채널(client_id)과 성우
(character_id/user_id 매핑)를 분리해 두었고 성우 인자 없이는 400이다. 그래서
`VoiceChannel(client_id, character_id, user_id)`가 발화의 "어디로·누구로"를 한 값으로
나른다 — 워커는 job 시작 시 `load_run` 1회로 채우고 문장 체인에 넘기며(`_voice_channel`),
finalize는 `rec.character_id`/`rec.user_id`로 만든다. `GenerationJob` 행·스키마는 바꾸지
않았다(채널 id만 job에 있고 캐릭터·사용자는 run의 것이다).

**여전히 열려 있는 것(chat-svc 밖).**

- voice-service는 `idempotency_key`를 GW 프레임에 통과만 시키고 자체 dedupe하지 않으며,
  현재 streaming-gateway 저장소에는 voice-service WS에 붙는 코드(`attach`)가 없다 —
  두 저장소가 아직 pull(GW 문서) vs push(voice-service 계약)로 갈려 있다. 재클레임 재발송의
  dedupe 전제("실패와 fallback" 표)는 그쪽 통합이 끝나야 성립한다.
- 캐릭터→성우 매핑(`PUT /characters/:character_id/voice`)은 voice-service 백오피스에서
  chat-svc의 `characterId`(`han-seoyun`, `wang-dagyeong`)로 등록돼야 한다. 없으면 400 →
  자막 폴백이며 chat-svc는 알리지 않는다.
- `RQC_TTS_INTERNAL_TOKEN` 미설정 시 `RQC_INTERNAL_AUTH_TOKEN`으로 폴백하는 규칙은
  그대로다 — voice-service의 `API_TOKEN`과 같은 값이 아니면 401이다. 배포 설정에서
  `RQC_TTS_INTERNAL_TOKEN`을 명시하는 편이 안전하다.

## 2026-08-18 발송 모드 A/B (`RQC_TTS_DISPATCH_MODE`)

**계기.** 팀이 위 구조(앱→GW / 앱→Platform→chat-svc / chat-svc→voice-service)를 맞다고
확인하면서 "발화가 모두 완성됐을 때 보내라"고 요청했고, 이어서 "테스트해 봐야 하니 문장 단위
버전은 유지하고 발화 전체를 요청 하나로 넘기는 것도 만들어 달라"고 했다. 그래서 8/17의
"문장 닫힘 즉시" 결정을 뒤집지 않고 **모드 두 개를 나란히** 둔다.

**먼저 답한 질문 — "스트리밍으로 받으면 전체 발화가 더 빨리 완성되나?"** 아니다. 모델은
어느 모드든 토큰을 같은 속도로 내므로 마지막 토큰 도착 시각은 같다. 스트리밍이 주는 것은
"완성이 빨라짐"이 아니라 "부분을 먼저 쓸 수 있음"이고, 이 저장소에서 그 부분을 먼저 쓰는
소비자는 문장별 TTS 발송 하나였다(SSE `sentence`는 이미 commit 후 발행). 발송을 완성 후로
미루면 첫 오디오 = 전체 생성 + voice-service 지연이 되고, 스트리밍이 남기는 이득은 TTFT
계측과 스트림 중단 시 truncated commit뿐이다. provider 스트리밍은 두 모드 모두 그대로 켠다.

**사용자 결정(2026-08-18).**

| 질문 | 결정 |
|---|---|
| "요청 하나"의 wire | **`/utterances` 1회**, `text` = 문장을 공백으로 이어 붙인 전체 대사(commit되는 `character_dialogue`와 같은 문자열). `/scripts`(줄바꿈 대본·서버 분류·GW `script-delivery-v1` 필요)는 쓰지 않는다 |
| 스위치 위치 | **환경변수** `RQC_TTS_DISPATCH_MODE=sentence\|utterance`, 기본 `sentence`. 배포 단위로 한 변수만 바꿔 비교한다(요청 바디 필드 없음, generation_jobs 컬럼 없음). 잘못된 값은 기동 실패 |
| 앱 계약 | **무변경.** utterance 모드에서도 `audio` 이벤트는 문장 수만큼(seq별) 나가고 전부 같은 `audioRef`(수락) 또는 전부 `null`(실패). `output_ready.audioRefs` 길이 = 문장 수 |

**모드 표.**

| | `sentence`(기본, 8/17 결정) | `utterance`(8/18 추가) |
|---|---|---|
| 발송 시점 | 스트림 중 문장이 닫히는 즉시(commit 전) | 대사 전체가 검증·**commit된 뒤** |
| 요청 수 / `text` | 문장당 1회, 문장 순서(seq n은 n-1 확정 후) | 턴당 **1회**, 전체 대사 |
| 멱등키 | `rqc:{run}:{turn}:{seq}:{hash(문장)}` | `rqc:{run}:{turn}:0:{hash(전체)}` — sentence 모드 seq 0 키와 내용이 달라 겹치지 않고, 같은 commit의 재클레임 재발송엔 같은 키 |
| 첫 오디오 | 첫 문장 도착 + voice-service | 전체 생성 + voice-service (차이 = 전체 생성 − 첫 문장 도착, 실측 필요) |
| repair 프리픽스 재생(§"수용한 결함") | 있음 | **구조적으로 없음** — 발송 시점에 텍스트가 이미 run의 진실 |
| attempt 경계 순서 caveat(`_speak_in_order`) | 있음 | 없음(체인 자체가 없음) |
| finalize 최종 대사 | 문장별 순차(`final-{seq}`) | 1회(`seq=0`, `segment_id="final"`, `text`=최종 대사) |
| 실패 | 그 문장만 `audioRef: null` | 그 턴 전부 `null` — 반쯤 들리는 턴은 없다 |

**구현(코드).**

- `domain/turn_output.py`: `TtsDispatchMode(StrEnum)` — `SENTENCE`/`UTTERANCE`.
- `config.py`: `RuntimeSettings.tts_dispatch_mode` ← `RQC_TTS_DISPATCH_MODE`(`_tts_dispatch_mode`,
  기본 `SENTENCE`, 다른 값은 `SettingsError`).
- `chat_generation_worker/loop.py`: `GenerationWorker(..., tts_dispatch_mode=)`. utterance
  모드에선 `_accept_sentence`가 segments만 쌓고 speak task를 만들지 않으며,
  `_produce_text`가 fresh commit / 재클레임 두 분기 뒤 공통 지점에서 `_speak_utterance`를
  한 번 부른다 — `TextSegment("utterance", 전체)`로 `_speak_or_fallback(seq=0)` task 1개를
  만들어 **모든 seq에 공유 등록**하므로 `_finish_presentation`은 무변경으로 seq별 `audio`
  이벤트(같은 ref)와 `audioRefs`를 낸다. 실패 정책·lease renew·채널 없음(0회) 동일.
- `application/voice_dispatch.py`: `speak_final_dialogue(..., mode=)` — utterance면
  `("final", 최종 대사)` 1건. `ChapterClose(tts_dispatch_mode=)` ← `assemble_application`
  ← `RunStore` ← `app.py`(settings). 워커 `__main__`도 settings에서 넘긴다.
- 어댑터·포트·카탈로그: 코드 무변경(docstring만). 같은 경로·같은 바디.
- `compose.yaml` 공용 anchor에 `RQC_TTS_DISPATCH_MODE: ${RQC_TTS_DISPATCH_MODE:-sentence}`,
  `.env.chat.example` 주석 한 줄.

**테스트.** `tests/test_chat_generation_worker.py`(utterance 모드: commit 뒤 1회·전체
텍스트·키·audio N개 동일 ref / 실패 시 전부 null·텍스트 유지 / 채널 없음 0회 / repair
프리픽스 미발송 / 재클레임 1회 같은 키 / 엔트리포인트 배선), `tests/test_application_services.py`
(finalize utterance 1회), `tests/test_chat_worker.py`(`_build_default_store` → `RunStore`
배선), `tests/test_outbound_internal_tts.py`(설정 파싱·기본값·거절, 문서 언급). 기존
sentence 테스트는 기본값으로 그대로 통과한다.

**운영 메모.** `chat-api`와 `chat-generation-worker`에 **같은 값**을 준다 — 다르면 일반
턴과 최종 대사가 다른 방식으로 발송된다. A/B는 이 변수 하나만 바꿔 같은 시나리오를 돌리고,
첫 오디오 지연(앱 측 첫 `audio` 프레임 시각)과 repair 겹침 유무를 비교한다.

**비목표(그대로).** 요청 바디 필드, `/scripts`, `sentence` 이벤트 시점 변경, tts-svc 재시도,
tts-svc 취소 API.

