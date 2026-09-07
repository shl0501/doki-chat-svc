# 공개 generation 계약 정합 설계

- 대체됨(2026-09-07 인덱스 감사): 부분 → `2026-08-26-postgres-notify-draft-delta-streaming-design.md`·`2026-08-28-inline-sse-generation-design.md` — '한 가지 수송' 원칙과 POST SSE 삭제가 뒤집힘. 상태 어휘·`clientMessageId` 필수는 현행. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-15
- 상태: APPROVED — 2026-08-15 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-15-public-generation-contract-align.md`
- 선행:
  `docs/superpowers/specs/2026-08-14-chat-svc-async-turn-output-design.md`,
  `docs/deployment/chat-svc-internal-api.md`
- 전제 코드: `POST /messages`는 202 + job INSERT, 출력은 `GET /events`,
  `GET /run.generation`은 이미 내부 상태를 `GENERATING | READY | FAILED`로 접음

## 1. 목표

타 팀이 현행 계약을 보고 어댑터를 짤 수 있게, **공개 표면이 한 가지 상태 어휘와
한 가지 수송을 말하게** 한다. 호출자에게 거짓을 말하는 코드는 고치고, 문서가
구현·서로와 모순되는 문장은 같은 이야기로 맞춘다.

한 줄: 202 / `accepted` / `GET /run.generation`은 같은 공개 상태이고,
플랫폼 요약은 202 + `GET /events`다. 챕터 선택(카드 3장)의 목표는
`GET /v1/characters`의 `chapters[].goal`이다.

## 2. 범위

### 포함

- 202 멱등 응답의 `status`를 해당 job의 공개 상태로 반환한다.
- SSE `accepted.status`를 같은 공개 매퍼로 내보낸다. 저장 로그의 `PENDING`은
  마이그레이션하지 않고 **응답 시** 접는다.
- `clientMessageId`를 필수로 올린다. 없거나 공백이면 422, job을 만들지 않는다.
- 정본 `chat-svc-internal-api.md`, 동기화 `chat-svc-internal-api.html`,
  플랫폼 요약 `platform-api-chat-contract.md`를 한 수송으로 맞춘다.
- 챕터 선택 페이지는 기존 카탈로그의 `goal`을 쓴다고 문서에 고정한다. 새 API 없음.
- 위 동작을 고정하는 테스트와, 필수 `clientMessageId`에 걸린 POC/테스트 호출 수정.

### 제외

- SSE 스트림 시작 후 `error` 이벤트 신규 구현. 문서에서 삭제한다.
- 이미 본 터미널 이벤트 뒤 reconnect를 자동 close. 문서에 “재구독하지 말고
  `GET /run`으로 맞춰라”고 적는다. 연결은 keepalive로 남을 수 있다.
- TTS/media 아웃바운드 HTTP 스펙. `audioRef`/`videoRef`는 opaque다.
- 워커 내부 상태머신·컬럼명 `PENDING` 변경, LISTEN/NOTIFY, finalize를 워커로 이전.
- carryover `characterId` 기본값 `han-seoyun` 제거, `/health` 본문 정리.
- 챕터 시작 시 캐릭터 선제 대사. 세션 생성·generation 계약이 달라져 별 스펙이다.
- 카탈로그 `goal`과 런 `goalSummary` 필드명을 하나로 합치는 브레이킹 변경.

## 3. 공개 상태

공개 값 세 개: `GENERATING | READY | FAILED`.

내부 → 공개 접기는 기존 `_generation_payload`와 같다.

```text
PENDING
GENERATING_TEXT
TEXT_COMMITTED
PREPARING_TURN_OUTPUT  →  GENERATING

READY                  →  READY
FAILED                 →  FAILED
```

같은 함수(또는 그 함수가 쓰는 순수 매퍼)를 다음 세 곳에 쓴다.

| 표면 | 규칙 |
|---|---|
| `POST /messages` 202 | 새 job은 `GENERATING`. 같은 `clientMessageId` 재요청은 **그 job의 현재** 공개 상태 |
| SSE `accepted` | accept 시점 의미는 항상 진행 중 → 공개 `GENERATING`. 저장된 payload가 `PENDING`이어도 내보낼 때 접음 |
| `GET /run.generation` | 이미 이 매퍼. 변경 없음 |

`READY`/`FAILED`는 `output_ready`/`failed` 이벤트와 `GET /run`에만 등장한다.
`accepted`가 라이브 job을 다시 조회해 `READY`로 바뀌면 안 된다. 이벤트는 accept
시점의 스냅샷이고, 그 스냅샷의 공개 표현만 `GENERATING`이다.

워커/DB 컬럼은 `PENDING`을 유지한다.

## 4. 메시지 접수

`POST /v1/runs/{runId}/messages`

```json
{ "userMessage": "…", "clientMessageId": "message-retry-key-01" }
```

- `userMessage`: 필수, 1–4,000자 (현행).
- `clientMessageId`: **필수**, trim 후 1–128자. Pydantic `None` 허용과
  `accept_message`의 `message_{uuid}` 발급을 제거한다.
- 필드 누락·null·trim 후 공백: 요청 검증 실패. FastAPI/Pydantic 경로면 HTTP
  `422` (`{"detail":[...]}`, 기존 검증 envelope). job INSERT 없음.
  새 error code를 만들지 않는다.
- 같은 `clientMessageId`: 같은 job, 202 본문의 `status`는 §3.
- 다른 메시지 또는 `/finalize` + 활성 job: 409 `GENERATION_IN_PROGRESS` (현행).

POC 웹·테스트에 `clientMessageId`가 없는 호출이 있으면 같은 작업에서 키를 넣는다.

## 5. 이벤트와 재접속

이벤트 집합은 불변이다.

```text
accepted → sentence* → audio* → video → output_ready | failed
```

- `sentence`는 성공 persist(`TEXT_COMMITTED`) 뒤에만. 실패 retry는 `sentence` 없음.
- `audio`는 `seq`로 재정렬. `audioRef`는 null 가능(텍스트 fallback).
- `video`는 전체 확정 대사로 시작. `videoRef` null이면 `presetRef`.
- `audioRef`/`videoRef`는 opaque asset ref. 스킴·CDN·`local-audio://`를 계약에 고정하지 않는다.
- keepalive comment는 `: keepalive` (하이픈 없음). 최대 10초마다.

스트림은 latest job의 `output_ready` 또는 `failed`에서 닫힌다. `Last-Event-ID`가
그 이후면 닫지 않고 keepalive를 유지한다. 이미 터미널을 본 호출자는 재구독하지
말고 `GET /v1/runs/{runId}`로 reconcile한다.

스트림 시작 후 실패를 `error` 이벤트로 보내지 않는다. 연결이 끊기면
`GET /run` + 같은 `clientMessageId`로 맞춘다.

## 6. 챕터 선택과 목표

챕터 3장이 뜨는 선택 화면은 **새 엔드포인트가 아니다.**

| 화면 | 호출 | 목표 필드 | 잠금·진행 |
|---|---|---|---|
| 챕터 선택 (카드 3장) | `GET /v1/characters` | `chapters[].goal` | `GET …/journey`의 card status |
| 세션 안 (채팅) | `GET /v1/runs/{id}`, session 응답 | `chapter.goalSummary` | `chapter.status` |

두 필드는 같은 문구다. 출처는 콘텐츠 `display.goalSummary`(없으면 모듈
`goal_summary`)다. 이름을 바꾸지 않는다. 플랫폼은 선택 페이지에서 `goal`을
그리고, 들어간 뒤에야 `goalSummary`를 보면 된다. 세션을 열기 전에 목표가
보여야 하므로 런 DTO를 기다리면 안 된다.

`inputHint`는 콘텐츠에만 있고 이 스펙에서 API에 올리지 않는다.

문서에 적을 문장: 챕터 선택 = 카탈로그 `goal`. journey는 잠금/진행만.
새 `GET /goals` 같은 경로를 만들지 않는다.

## 7. 문서

정본은 `docs/deployment/chat-svc-internal-api.md`다.

반드시 맞출 문장:

- 호출 순서: **GET /characters** (선택 카드·`goal`) → journey → session → GET run
  (`goalSummary`) → **202 POST /messages** → **GET /events** → finalize.
- 챕터 선택 페이지는 `GET /v1/characters`의 `chapters[].goal`을 표시한다.
  런의 `chapter.goalSummary`와 문구는 같고 필드명만 다르다.
- `clientMessageId` 필수. 202 `status`는 job의 공개 상태.
- §2 Turn result에서 “enqueue면 대사를 먼저 주고 assessment는 나중”을 삭제.
  `/messages`는 대사를 반환하지 않는다. 대사는 SSE와 `GET /run.messages`다.
- `meetingContext`: `CHANCE_ENCOUNTER` \| `ARRANGED_INTRODUCTION`. ch1만 의미 있음.
  `BLIND_DATE`는 400.
- `/finalize`는 동기. 플랫폼 긴 타임아웃은 finalize와 `GET /events`에만 해당.
  `POST /messages`는 짧게 끝난다.

`chat-svc-internal-api.html`은 md와 같은 수송·이벤트·실패 코드를 가진다.
sentence는 persist 이후라고 적는다. `/messages` 실패 목록에
`CHAPTER_NOT_ACTIVE` / `GENERATION_IN_PROGRESS` / `FINAL_BARRIER_TIMEOUT`을 포함한다.

`platform-api-chat-contract.md`는 전면 교체한다. 삭제할 내용:

- `POST /messages`에 `Accept: text/event-stream`
- 이벤트 `turn_result`
- “`Last-Event-ID` 미지원”

넣을 내용: 내부 API와 같은 호출 순서(카탈로그 `goal` 포함), 헤더,
202 + `GET /events` + `Last-Event-ID`, 공개 상태 세 개, `/finalize`만 동기.
Related 링크는 유지한다.

## 8. 테스트

| 케이스 | 기대 |
|---|---|
| 같은 `clientMessageId`로 READY job 재요청 | 202, 같은 `generationJobId`, `status=READY` |
| 같은 키로 FAILED job 재요청 | 202, `status=FAILED` |
| 새 job | 202, `status=GENERATING` |
| 저장된 `accepted` payload `status=PENDING` | SSE `accepted.status=GENERATING` |
| `clientMessageId` 생략·null·trim 후 공백 | 422, generation job 없음 |
| 플랫폼 요약 | `turn_result` / POST SSE / “Last-Event-ID 미지원” 없음 |
| internal md/html | `error` 이벤트 없음, “enqueue면 대사 먼저” 없음, `clientMessageId` 필수 |
| 카탈로그·플랫폼 문서 | 챕터 선택 = `GET /v1/characters` `chapters[].goal`. 선택용 새 path 없음 |

기존 202 테스트가 `status == GENERATING`만 단언하면, 신규 접수 케이스에만 그렇게
두고 멱등 READY 케이스를 분리한다.

## 9. 영향

- 마이그레이션 없음.
- `clientMessageId` 없는 `POST /messages`는 422. 플랫폼이 붙기 전 의도적 파손.
- 202/`accepted`를 항상 `GENERATING`으로 읽던 클라이언트는 재시도 후
  `READY`/`FAILED`를 볼 수 있다. 그것이 계약이다.

## 10. 하지 않는 것 (나중에 여는 조건)

- SSE `error` 이벤트: 플랫폼이 단절만으로 reconcile하지 못할 때.
- 터미널 이후 idle close: SSE 연결 수가 문제가 될 때.
- TTS/media 아웃바운드 계약: 실 클라이언트를 붙일 때. 별 스펙.
- carryover `characterId` 기본값 제거: 다캐릭터 플랫폼 연동 때.
- 챕터 시작 캐릭터 선제 대사: 세션이 userMessage 없이 generation을 열 때. 별 스펙.

