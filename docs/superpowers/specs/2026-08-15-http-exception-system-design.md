# HTTP 예외 시스템 설계

- 작성일: 2026-08-15
- 상태: APPROVED — 사용자 지시: Java식 중앙 매핑 + 분산 여부 전수 감사 후 재구성
- 선행: `docs/superpowers/specs/2026-08-15-application-collaborator-split-design.md` 백로그 3
- 전제 코드: `feat/hexagonal-application-boundary` HEAD (`RunHandle` 이후)

## 1. 감사 결과

예외는 네 갈래다. **한 테이블로 합치면 안 된다.**

| 갈래 | 어디 | 하는 일 | 이번 작업 |
|---|---|---|---|
| A. HTTP 매핑 | `poc_api/app.py` ~35개 `except` | 같은 builtin을 라우트마다 다른 코드로 번역 | **중앙화** |
| B. 유스케이스 실패 | `application/{run_handle,journey,turn_intake,chapter_close,catalog}` | `KeyError`/`ValueError`/`PermissionError`/`RuntimeError`를 의미 없이 재사용 | **타입으로 나눔** |
| C. 워커 잡 정책 | `chat_worker/loop.py`, `chat_generation_worker/loop.py` | retry / FAILED / lease. HTTP 코드가 없음 | **손대지 않음** |
| D. 도메인·콘텐츠·평가 검증 | `domain/*`, `content_cli`, `evaluation/*` | 자산/규칙 파싱. API 표면이 아님. 이미 `*Violation`/`*Error` | **손대지 않음** |

준비 프로브(`/ready`), 프로세스 기동, CLI(`ContentLoadError`)는 이미 한 입구다. 합치지 않는다.

A가 위험한 이유 — 같은 builtin이 라우트마다 다른 HTTP다.

| builtin | 라우트에 따라 |
|---|---|
| `KeyError` | `CHARACTER_NOT_FOUND` / `RUN_NOT_FOUND` / `PLAYTHROUGH_NOT_FOUND` |
| `PermissionError` | `CHAPTER_NOT_AVAILABLE` (409) / `CHAPTER_NOT_ACTIVE` (409) |
| `ValueError` | `BAD_REQUEST` / `BAD_CURSOR` / `LAST_EVENT_ID_INVALID` / `RUNTIME_ERROR` / `CATALOG_UNRESOLVABLE` |
| `RuntimeError` | `PROVIDER_UNCONFIGURED` / `SESSION_CREATE_FAILED` / `RUNTIME_ERROR` |

전역 `KeyError` 핸들러는 이 표를 다시 만든다. 타입을 먼저 나눈다.

## 2. 목표

한 줄: **유스케이스는 의미 있는 예외를 던지고, HTTP 어댑터는 표 하나로 envelope를 만든다.**

공개 status·`error.code`·필드·retryable 값은 그대로다. 동작은 옮기기만 한다.

```text
application/*.py          raise CharacterNotFound / RunNotFound / ...
        │
poc_api/http_errors.py    type → (status, code, extras)
        │
poc_api/app.py            register_exception_handlers(app)
                          라우트 본문에 try/except 없음
                          /ready 만 예외 — 모든 실패가 NOT_READY
```

Java의 `@ControllerAdvice` + 에러 코드 enum에 해당한다. FastAPI
`add_exception_handler`가 그 자리다.

## 3. 타입

`application/errors.py` (이미 있는 `GenerationFailure` /
`AssessmentBarrierTimeout`은 유지). 교체 대상 builtin을 같이 상속해서
`pytest.raises(KeyError)` 같은 기존 호출자 테스트가 깨지지 않게 한다.

| 타입 | 부모 | HTTP |
|---|---|---|
| `CharacterNotFound` | `ApplicationError`, `KeyError` | 404 `CHARACTER_NOT_FOUND` |
| `RunNotFound` | `ApplicationError`, `KeyError` | 404 `RUN_NOT_FOUND` |
| `PlaythroughNotFound` | `ApplicationError`, `KeyError` | 404 `PLAYTHROUGH_NOT_FOUND` |
| `ChapterNotActive` | `ApplicationError`, `PermissionError` | 409 `CHAPTER_NOT_ACTIVE` |
| `ChapterNotAvailable` | `ApplicationError`, `PermissionError` | 409 `CHAPTER_NOT_AVAILABLE` |
| `BadRequest` | `ApplicationError`, `ValueError` | 400 `BAD_REQUEST` |
| `BadCursor` | `ApplicationError`, `ValueError` | 400 `BAD_CURSOR` |
| `CatalogUnresolvable` | `ApplicationError` | 500 `CATALOG_UNRESOLVABLE` |
| `SessionCreateFailed` | `ApplicationError`, `RuntimeError` | 503 `SESSION_CREATE_FAILED` |
| `RuntimeUseCaseError` | `ApplicationError`, `RuntimeError` | 400 `RUNTIME_ERROR` |
| `ProviderUnconfigured` | `AuthorClientError` (`ports/author.py`) | 503 `PROVIDER_UNCONFIGURED` |
| `GenerationFailure` | 기존 | 502 `GENERATION_FAILED` |
| `AssessmentBarrierTimeout` | 기존 | 503 `FINAL_BARRIER_TIMEOUT` |
| `GenerationInProgress` | 기존 포트 | 409 `GENERATION_IN_PROGRESS` |
| `ConcurrentRunUpdate` | 기존 포트 | 409 `RUN_CONCURRENTLY_MODIFIED` |
| `ContentSourceError` | 기존 포트 | 500 `CATALOG_UNRESOLVABLE` |

어댑터 전용 (`poc_api/http_errors.py`):

- `LastEventIdInvalid` → 400 `LAST_EVENT_ID_INVALID`
- 미들웨어 인증·`Idempotency-Key` 누락은 요청이 유스케이스에 닿기 전이다. envelope
  헬퍼만 공유하고, 미들웨어/`_resolve_user`는 남긴다.

같은 문자열 `CHAPTER_LOCKED`가 create에서는 `ValueError`→400, session에서는
`PermissionError`→409다. 이 차이는 제품 계약이다. `BadRequest` /
`ChapterNotAvailable`로 각각 유지한다.

`create`의 공급자 미설정은 지금까지 모든 `RuntimeError`를
`PROVIDER_UNCONFIGURED`로 오인했다(`OpenRunExists`를 이미 `ValueError`로 감싼
이유가 그것이다). 팩토리가 `ProviderUnconfigured`를 던지게 바꿔 그 오인을 없앤다.
세션 오픈 경로에서 같은 실패가 나던 `SESSION_CREATE_FAILED`도
`PROVIDER_UNCONFIGURED`로 정정한다 — 타입이 가리키는 원인이 그것이다.

## 4. HTTP 표

`poc_api/http_errors.py`가 타입마다 status·code·retryable·message·추가 필드를
고정한다. `runId` / `turnUnchanged`는 예외가 아니라 **어댑터가 path에서** 채운다.

- `runId`: path param `run_id`
- `turnUnchanged: true`: `.../messages`, `.../finalize` 의 not-found / conflict /
  runtime envelope
- `CHARACTER_NOT_FOUND` message: `/v1/me/characters/...` 는 `"character not found"`,
  그 외는 `str(exc)` (현재 라우트 복붙과 동일)
- `GENERATION_FAILED` / `FINAL_BARRIER_TIMEOUT` 은 지금처럼 `message` 필드가 없다

전역 `KeyError` / `ValueError` / `RuntimeError` / `PermissionError` 핸들러는
두지 않는다. 빠뜨린 raise는 500으로 드러난다.

`/ready`는 계속 `except Exception → 503 NOT_READY`. 내부 메시지를 흘리지 않는다.

## 5. 하지 않는 것

- 워커 재시도/FAILED 정책을 HTTP 표에 넣기
- 도메인 `ValueError` / `*Violation` 을 `ApplicationError`로 바꾸기
- 공개 HTTP 코드·DTO·SSE 변경 (위 세션-경로 provider 정정만 예외)
- `poc_api` rename
- 백로그 4 (`test_poc_*` 를 서비스 직접 호출로 일괄 이전)

## 6. 완료 정의

- `app.py` 라우트 본문에 `except KeyError|ValueError|PermissionError|RuntimeError`
  및 개별 유스케이스 except 가 없다
- 예외→envelope 정본은 `poc_api/http_errors.py` 한 곳
- 기존 `test_poc_*` HTTP 계약 테스트 통과
- `application` → `poc_api` / `adapters` 금지 유지
- 워커 테스트 통과
