# llm service 프로덕션 부착 아키텍처 설계

- 대체됨(2026-09-07 인덱스 감사): 부분 → §4 스트리밍은 `2026-08-14-chat-svc-async-turn-output-design.md`·`2026-08-26-postgres-notify-draft-delta-streaming-design.md`·`2026-08-27-gemini-native-streaming-design.md`·`2026-08-28-inline-sse-generation-design.md`로 구현됨(아래 헤더의 착수 금지는 해제 기록 없이 사문화). PASS/HOLD/FAIL → `2026-08-21-binary-chapter-outcome-design.md`, 15턴 → `2026-08-27-settlement-only-finalize-design.md`, §11-5 조합 모듈은 미착수 폐기. §5·§11 1~3단계는 구현 완료. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-10 (최종 개정 2026-08-11)
- 상태: DRAFT — 팀 토론 자료. 단, §5 스키마와 §11 1~3단계(영속화·멱등/소유자·outbox 워커)는
  chat-svc 내부 사항이라 §12 합의와 무관하게 착수 가능(2026-08-12 사용자 결정) — 구현 편차는
  `docs/superpowers/plans/2026-08-12-chat-db-persistence.md` "의도적 편차" 절이 정본.
  그 외 절(§4 계약·조합 모듈·스트리밍)은 합의 전 구현 착수 금지 유지.
- 선행 정본: `docs/superpowers/specs/2026-08-09-poc-live-play-r5-carryover-design.md`(POC 배선),
  CLAUDE.md §8 P3(영속화 계획), `docs/evaluations/session-handoff-20260810.md`

## 0. 목적과 범위

현행 split runtime POC(`poc_api`, in-memory)를 프로덕션 백엔드에 부착하기 위한
서비스 경계·데이터 규약·DB 스키마·세션 모델을 명문화한다.

제품은 5개 기능(영상통화, 일반 채팅, finder, 캐릭터 프로필, oauth 로그인)으로
구성되며, 플랫폼은 **얇은 API 게이트웨이 + 기능별 수직 서비스** 구조다(§1).
**이 스펙의 상세 설계 대상은 채팅 서버(chat-svc) 경계뿐이다.** finder·프로필·
auth는 각 담당자가 소유하는 별도 기능 서비스이며, 이 문서는 그들과의 접점
(계약)만 정의한다. 일반 채팅(기능 2)은 별도 엔진으로 확정됐고(§9.3) 이
스펙에서는 확장 여지만 잡는다.

### 확정된 결정 (본 스펙의 전제)

| # | 결정 | 근거 |
| --- | --- | --- |
| 1 | 스펙 범위는 chat-svc 경계 중심 | 타 담당자 영역 침범 방지 |
| 2 | llm service 영역은 서비스 그룹: **chat-svc(조합 모듈 포함) + tts-svc + video-svc**(2026-08-11 개정 — 구: orchestrator 포함 4개) | 사용자의 운영 모델 + 결정 3 재개정 반영 |
| 3 | **얇은 API 게이트웨이 + 기능별 수직 서비스. 영상통화 조합은 chat-svc에 병합(조합 모듈)**(2026-08-11 재개정 — 구 결정: orchestrator 별도 서비스) | ①조합 기능 담당자 = chat 담당자 — "담당자 경계 = 서비스 경계" 원칙에 오히려 부합(분리안은 한 사람이 서비스 둘 운영) ②스트리밍 확정으로 chat→orchestrator 구간이 서비스 간 SSE 릴레이가 됐는데, 이 릴레이의 실수 표면(양끝의 flush 정책·Nagle 최대 ~40ms·버퍼링·턴당 커넥션 수립 — 이벤트당 수십 ms~문장 배치화 클래스)이 함수 호출화로 구조적으로 소멸. 홉 이론치(1~5ms)가 아니라 이 표면이 논거다. 게이트웨이는 파싱 없는 바이트 통과 프록시라 성격이 다름(버퍼링 off 설정 1개) |
| 4 | **chat 도메인 계층은 tts/video의 존재를 모른다. 호출은 조합 모듈만 한다**(2026-08-11 문구 조정). 조합 모듈은 chat 런타임을 내부 DTO로만 소비(도메인 객체 직접 접근 금지)하고, 분리 시 DTO가 그대로 API로 승격된다. tts-svc/video-svc는 여전히 **별도 서버·API 콜**이다 — 조합 모듈 병합 ≠ tts/video 병합 | 결합도 최소화. tts/video 담당자의 독립 배포·고도화(원래 목표)는 병합과 무관하게 유지 |
| 5 | 서비스별 전용 DB. 타 서비스는 API로만 접근 | 스키마 변경의 단독 결정권 |
| 6 | 영상통화 턴은 **문장 단위 스트리밍 전달(SSE)**이 1차 계약(2026-08-11 개정 — 구 결정: 단일 조합 응답). 자막은 문장 단위로 음성과 동기(선표시 금지 원칙 유지). 단일 조합 응답 경로는 폴백·테스트용으로 유지 | 첫 오디오까지 2~3초(단일 응답 4~7초 대비 절반 이하), 문장 재생 중 다음 문장 TTS가 진행되는 파이프라인 중첩. 대기 영상이 가릴 시간이 짧아짐 |
| 7 | TTS·클립 실패 시 **턴 성립 + 강등**(자막 단독) | 대사는 선커밋되므로 관계 진행 무손실 |
| 8 | 인증은 **API 게이트웨이**에서 토큰 검증(2026-08-11 확정 — 독립 게이트웨이, 구 안건 해소), 내부는 검증된 `userId` 헤더 | chat-svc는 인증 로직을 모름. 검증 지점은 정확히 한 곳 |
| 9 | assessment는 **별도 워커 + DB 폴링** — 브로커 없음(2026-08-11 개정 — 구 결정: 별도 워커 + 메시지 큐). outbox(`assessment_jobs`)가 곧 큐이며, 워커가 `FOR UPDATE SKIP LOCKED`로 claim. MQ는 후일 "깨우는 신호"로 순수 추가(§6.2) | 정합성 보장(유실=outbox, 중복=멱등 키, 순서=projector, 재시도=잡 테이블)이 전부 DB에 있어 브로커의 기여는 "빨리 깨우기"뿐. 폴링 추가 지연 0.5~1초는 assessor 호출(2~4초) 대비 무시 가능, RESOLVING 우선은 `ORDER BY` 한 줄, 1차 영속화로 PostgreSQL이 처음 도입되므로 추가 인프라 0개. 업계 흐름(Rails 8 Solid Queue 기본값, Oban, pg-boss)과 부합 |
| 10 | 일반 채팅은 별도 엔진. `characterId` 네임스페이스만 공유 | 프롬프트·세션 의미가 다름 |
| 11 | barge-in: 1차는 **재생 완료까지 입력 잠금**(2026-08-11 확정). 생성 중 잠금은 서버 상태 기계(409), 재생 중 잠금은 앱 규약. 확장 순서: ①재생 중단 허용(앱 전용) → ②생성 중 취소(truncated commit 재사용 + cancel 엔드포인트) | 끼어들기는 턴 경제를 낭비시키지 않지만(턴은 유저 발화 시점에 소비) 1차는 단순성 우선. 확장이 기존 메커니즘 위에 그대로 얹힘 |
| 12 | transport는 **SSE 확정**(2026-08-11). 계약 정본은 이벤트 어휘(transport 중립). **WebSocket 트리거 = 음성 입력(STT)**, **WebRTC 트리거 = 미디어가 라이브 생성물이 될 때**(실시간 아바타 렌더링·서브초 음성 대화). TTS 오디오 전달은 사다리 A→B→C(§4.4) — "청크 TTS = WS 필요"가 아니다 | 우리 "영상통화"의 실체는 라이브 미디어가 아니라 **자산 참조**(클립=ID·캐싱/CDN, 오디오=문장 단위 완성 파일) — 지연 바닥이 전송이 아니라 생성. 턴 중 상행 데이터가 없어(입력 잠금) 단방향 push로 충분. `Last-Event-ID` 표준 재접속, 인프라·인증·디버깅 전부 일반 HTTP, **턴 스코프 연결**이라 동시 연결·배포 부담 최소 |
| 13 | **FINAL 턴은 비스트리밍 유지** + 일반 턴 문장 guard 3층(방출 전 rolling window 2문장 → 실패 시점별 처리 → 전문 pass 관측 전용)(2026-08-11, §4.6) | act 모순 검증(P0a 클래스)은 전문 의존 + repair 필수. 정산 직전 침묵은 "뜸" 연출이고 run당 1회라 지연 비용 무시 가능 |
| 14 | **Kafka류 이벤트 스트림 도입하지 않음**(2026-08-11). 도입 트리거: 독립 소비자 2개 이상이 같은 도메인 이벤트를 소비할 때 → 1차 cursor 기반 이벤트 피드 API, 2차 경량 pub/sub, 고빈도·재생 요구 실증 시에만 Kafka류(§6.3) | 잡 전달은 DB 폴링으로 해결, 크로스 서비스 도메인 이벤트(챕터 완료)는 동시 1,000 통화에도 ~1-2건/초 저빈도, 분석 이벤트는 분석 SDK 영역. 턴 이벤트는 고빈도지만 소비자가 chat-svc 자신뿐. 유저별 세션 격리로 순서 요구가 run 내부에만 존재 → 수평 분할로 스케일. append-only 원장이 이미 이벤트 원본이라 후일 스트림 추가는 발행 추가일 뿐 |
| 15 | 동시성 모델은 **asyncio 주력 + 멀티프로세스(코어 활용) + 수평 확장**(2026-08-11, §7). 멀티스레딩은 blocking SDK 탈출구일 뿐 확장 전략이 아님. **영속화(§11 1단계) 전에는 멀티프로세스 불가** | 워크로드 99%가 I/O 대기(LLM·TTS·DB). GIL 때문에 CPU 병렬화는 프로세스로, I/O 병렬화는 asyncio가 더 저렴. in-memory store는 프로세스 간 갈라져 즉시 파탄(POC `--reload` 경고와 같은 뿌리) |
| 16 | 콜 예산·용량 원칙(2026-08-11, §8): **병렬은 asyncio 내장·Batch API 부적합**, quota는 **dialogue 우선 배정**(assessment는 DB 잡 큐가 천연 탄력 버퍼), **context caching**으로 고정 prefix 반복 전송 제거, 워커 용량은 **N ≥ λ×W**(Little's Law) 하한 + 피크·안전계수 | dialogue는 유저가 기다리는 콜(버퍼 없음), assessment는 밀려도 barrier 한 곳에서만 드러남(밀림이 설계된 동작). 유저별 컨텍스트가 달라 프롬프트 병합 불성립, Batch API는 시간 단위 turnaround |

## 1. 서비스 토폴로지

```text
[모바일 앱]
   │ HTTPS + Bearer 토큰 (HTTP/2, TLS 세션 재사용 — §4.7)
[API 게이트웨이]   인증(토큰 검증→X-User-Id)·라우팅·rate limit만. 도메인 로직 없음.
   │               SSE는 무버퍼링 바이트 통과(§4.7)
   ├─▶ [chat-svc(채팅 서버)]   ← 이 스펙의 대상. 아래 상세
   ├─▶ [일반 채팅 서버]        별도 엔진(미래, §9.3)
   ├─▶ [finder/쇼츠 서버]      담당자 소유
   ├─▶ [프로필 서버]           담당자 소유
   └─▶ [auth-svc]             oauth·토큰 발급

┌─ chat-svc(채팅 서버) — 한 배포 단위 ──────────────────────────────┐
│  chat 런타임   split runtime·챕터 계약·정산·장부 (이 저장소 승격)     │
│      ↓ 내부 DTO (함수 호출 — §4.3)                                 │
│  조합 모듈     문장 fan-out(tts ∥ clip)·SSE 방출·강등·장부 필터·계측  │
│                                                                   │
│  chat-worker  assessment 소비자. 같은 코드베이스의 별도 엔트리포인트. │
│               chat DB의 assessment_jobs를 폴링(SKIP LOCKED)        │
└──────┬─────────────┬──────────────┬───────────────────────────────┘
       │ API 콜(문장당) │ API 콜(문장당) │
       ▼             ▼              ▼
  [tts-svc]     [video-svc]     [chat DB]  PostgreSQL. chat-svc(+worker)만 접근
```

책임 경계:

- **API 게이트웨이**: 인증·라우팅·rate limit 같은 횡단 관심사만. 응답 조합 금지
  (아래 가드레일 ①).
- **chat 런타임**: 대사·assessment·관계 장부·정산의 유일한 소유자. 대사 텍스트와
  연출 힌트(emotion·sceneKey)까지만 산출하고 그 소비 방법은 모른다 —
  **tts/video의 존재를 모른다**(결정 4).
- **조합 모듈**: chat 런타임의 문장 이벤트를 함수 호출로 받아 문장마다 tts·clip
  요청으로 변환하고, 앱으로 SSE 방출, 강등 판단, 관계 수치 필터링(장부 은닉),
  스테이지별 지연 계측을 담당한다. chat 런타임은 내부 DTO로만 소비한다(§4.3).
  도메인 판단 없음.
- **tts-svc / video-svc**: 보이스·클립 자산과 매핑 로직을 내부 소유한 **별도
  서버**. 계약(§4.4)만 공개. 조합 모듈이 문장당 요청/응답으로 호출한다.
- **finder·프로필 svc**: `characterId` 네임스페이스만 공유. 프로필 svc의 표시용
  캐릭터 정보와 chat-svc의 persona 자산(`data/personas` 버전 pin)은 서로 다른
  데이터다. 챕터 진행 상태가 필요하면 chat-svc read API를 소비한다.

**플랫폼 가드레일 3종** (이 구조가 변질되는 전형 경로를 막는다):

1. **게이트웨이 비만 금지** — 게이트웨이가 여러 기능 서버의 응답을 모아
   조합(fan-out join)하는 순간 전 팀의 병목이 되는 뚱뚱한 BFF로 변질된다.
   조합은 항상 기능 서버 안에서. 한 화면이 여러 서비스 데이터를 필요로 하면
   앱이 2번 호출하거나 기능 서버가 다른 서버의 read API를 소비한다.
2. **기능 서버 간 의존은 DAG** — 서로 자유 호출하면 그물망이 된다. 접점은
   명시적으로: `characterId` 네임스페이스 공유, 프로필·finder는 chat-svc read
   API(후일 이벤트 피드 API, §6.3)를 소비, 역방향 호출 금지.
3. **게이트웨이 SSE 무버퍼링** — 프록시 버퍼링이 켜져 있으면 스트리밍이 통째로
   죽는다. 배포 체크리스트 항목이다(§4.7).

## 2. 인증과 유저 식별

- oauth 로그인·토큰 발급·갱신은 auth-svc 소유. chat-svc는 무관심하다.
- **API 게이트웨이**가 토큰을 검증하고 내부 요청에 `X-User-Id`를 실어 보낸다
  (독립 게이트웨이로 확정 — 결정 8, 구 안건 해소). 내부 서비스는 이 헤더를
  신뢰한다(내부망 전제). 검증 지점은 정확히 한 곳이다.
- chat-svc는 `userId`를 소유자 필드로 저장·검증(자기 run 접근만 허용)할 뿐 인증
  로직을 갖지 않는다.

## 3. 세션 모델 (3층)

| 층 | 소유 | 수명 | 의미 |
| --- | --- | --- | --- |
| 인증 세션 | auth-svc | 토큰 수명 | 로그인 상태. chat-svc는 `userId`만 안다 |
| quest session | chat-svc | 영구 | 유저×캐릭터의 챕터 진행 계보. carryover의 단위. POC in-memory 계보의 영속 승격 |
| chapter run | chat-svc | 챕터 1회 | `ACTIVE → RESOLVING → COMPLETED` 상태 기계(현행 그대로), 최대 15 사용자 턴 |

- 재접속·기기 변경: `GET /v1/call-sessions/{id}` → 전사·상태 전체 복원.
  POC의 "재시작 시 세션 소멸" 함정이 DB 영속으로 해소된다.
- 동시성: 같은 run에 동시 턴 요청이 오면 `state_version` 낙관 잠금 충돌로 한쪽이
  409를 받는다. 앱은 한 번에 한 턴만 보내는 것이 정상 경로다(barge-in 잠금
  규약은 §4.2).

**세션 매핑 결론**(2026-08-11 — 구 "orchestrator 세션 매핑" 주제):

- 통화 세션과 chapter run이 1:1이고 조합이 chat-svc 안에 있으므로 **매핑 자체가
  소멸한다**: `callSessionId` = `runId`. 단 앱 계약상 `callSessionId`는
  **불투명(opaque) 문자열**이다 — "현재 runId와 동일"은 구현 세부사항이지
  계약이 아니다. 1:1이 깨지는 미래(한 통화에서 챕터 연속 진행 등)에 앱 무변경으로
  매핑 계층을 삽입하기 위한 한 줄이다.
- **진행 중 턴의 스트리밍 상태(문장 버퍼·seq·fan-out 진행)는 요청 스코프
  메모리이며 영속화를 금지한다.** SSE는 긴 HTTP 요청 하나라 턴은 자연히 한
  프로세스에 붙지만, 프로세스가 죽으면 재동기화는 상태 복구가 아니라 DB
  재조회다(턴은 truncated commit됐거나 안 됐거나 — §4.6). "잃어버려도 되는
  상태"로 유지하는 것 자체가 규율이고, 여기에 영속화를 얹고 싶어지는 순간이
  설계 침식 신호다. 이 규율이 멀티프로세스·수평 확장의 면허다(§7).

## 4. 서비스 간 데이터 규약

### 4.1 공통 규칙

- HTTP JSON, camelCase(현행 POC 계약 유지), URL 버저닝 `/v1`(파괴 변경은 `/v2`).
- 공통 에러 envelope(POC 검증분 승격):

```jsonc
{ "error": { "code": "GENERATION_FAILED", "message": "…", "retryable": true,
             "turnUnchanged": true /* 턴 성립 여부. 재시도 판단의 근거 */ } }
```

- 전파 헤더: `X-User-Id`(경계 검증 완료), `X-Request-Id`(턴 단위 상관관계).
- 멱등성: 턴 요청의 `clientMessageId`(POC body에 존재하나 현재 미사용)를 실제
  구현한다. 같은 run에서 동일 `clientMessageId` 재요청은 새 턴을 만들지 않고
  저장된 결과를 재반환한다. 모바일 재시도의 중복 턴 방지 핵심 규약.

### 4.2 chat-svc 앱 표면 API (구 orchestrator 대외 API — 결정 3 재개정으로 chat-svc가 직접 서빙)

```text
POST /v1/call-sessions            {characterId, chapterId, meetingContext?, carryoverFromSessionId?}
GET  /v1/call-sessions/{id}       전사·상태 복원
GET  /v1/carryover-options?chapterId=...
POST /v1/call-sessions/{id}/turns {userMessage, clientMessageId}
```

`callSessionId`는 opaque 문자열이다(§3 세션 매핑 결론).

**턴 진행은 문장 단위 스트리밍(SSE)이 1차 계약이다**(2026-08-11 개정). 앱은
`POST /v1/call-sessions/{id}/turns`를 `Accept: text/event-stream`으로 열고,
조합 모듈이 준비되는 대로 이벤트를 push한다:

```text
event: turn_meta      {turnNo, sceneKey}
event: sentence       {seq, text, emotion}      ← 문장마다 반복
event: audio          {seq, url, durationMs}    ←   〃 (status=FAILED면 url 생략)
event: clip           {seq, clipId}             ←   〃
event: dialogue_done  {fullText}
event: turn_result    {chapter, degraded, …}    ← 종결. chat-turn-result-v1에서
                                                   dialogue를 제외한 골격(§4.3)
event: error          {…}                       ← 공통 envelope(§4.1)
```

- 재생 규약: 앱은 `seq` 순서로만 재생한다(오디오가 역순 도착해도 대기). 자막은
  해당 문장의 audio 재생 시작과 동기 표시 — 선표시 금지 원칙은 문장 단위에서도
  유지된다.
- SSE 끊김 시 앱은 `Last-Event-ID`(마지막 수신 seq)로 재접속하고 조합 모듈이
  이후 이벤트를 재전송한다. 상세 재동기화 규약은 앱 담당과 합의한다(§12 안건 5).
- **단일 조합 응답(비스트리밍)은 폴백·테스트 경로로 유지**한다. `Accept:
  application/json`이면 아래 형태 — 이벤트 블록을 그대로 접은 모양이라 두 경로가
  같은 어휘를 쓴다:

```jsonc
{
  "turnNo": 3,
  "dialogue": { "text": "…", "emotion": "SHY_SMILE" },
  "media": {
    "audio": { "status": "READY", "url": "…", "durationMs": 3200 },  // status="FAILED"면 url/durationMs 생략
    "clip":  { "status": "READY", "clipId": "…" }
  },
  "chapter": { "state": "ACTIVE", "turnNo": 3, "maxTurns": 15, "outcome": null },
  "degraded": false
}
```

- 관계 4축·meaningful·blocker 등 장부 수치는 내부 DTO(§4.3)에는 있지만 **조합
  모듈이 앱 응답에서 제거**한다(난이도 로드맵 5단계 "장부 은닉"의 구현 지점).
  노출 범위 조정은 조합 모듈(앱 표면 어댑터) 변경만으로 가능하다.
- 정산 턴(final proposal)의 결과는 `chapter.state="COMPLETED"`, `outcome`
  (`PASS/HOLD/FAIL` + character act), PASS 시 다음 챕터 전이 정보를 포함한다 —
  스트리밍에서는 종결 `turn_result` 이벤트에 실린다.
- **FINAL 턴은 스트리밍하지 않는다**(§4.6). final proposal로 라우팅된 턴은
  `Accept: text/event-stream`이어도 문장 이벤트 없이 단일 `turn_result`
  이벤트(이때만 dialogue 포함)로 응답한다. act 모순 검증이 전문 의존이고
  repair가 필수이기 때문이며, 정산 답변 직전의 침묵은 연출상 "뜸"으로
  자연스럽다.

**barge-in(끼어들기) 규약** — 1차는 재생 완료까지 입력 잠금이다(결정 11):

- 생성 중(스트림 진행 중)의 새 턴 요청은 **서버 상태 기계가 거부**한다(409,
  `turnUnchanged: true` — §3 동시성 규칙 그대로).
- 재생 중(턴은 완결됐고 앱이 오디오·클립을 재생 중)은 서버가 알 수 없는
  상태이므로 **앱 규약**이다: 재생이 끝날 때까지 입력창을 비활성화한다.
- 확장 순서(추후): ① 재생 중단 허용 — 앱 전용 변경(재생을 멈추고 다음 턴 전송,
  서버 무관). ② 생성 중 취소 — cancel 요청 하나로 §4.6의 truncated commit을
  트리거한다(별도 HTTP 요청이면 충분, WebSocket 불필요).
- 끼어들기는 턴 경제(15턴)를 낭비시키지 않는다 — 턴은 유저 발화 시점에 이미
  소비됐고, 절단은 캐릭터 답변 길이에만 영향을 준다.

**transport 중립 원칙(결정 12)**: 이 계약의 정본은 이벤트 어휘
(`turn_meta/sentence/audio/clip/dialogue_done/turn_result`)이지 SSE라는 운반
수단이 아니다. **WebSocket 도입 트리거는 음성 입력(STT) 도입 시점**이다 —
마이크 오디오 업스트림과 TTS 다운스트림이 동시에 필요한 전이중(VAD 기반
barge-in 포함)이 그때 처음 생긴다. 전환 시에도 같은 이벤트·스키마를 그대로
흘리므로 비용은 transport 계층에 국한된다. 각주: 브라우저 `EventSource`는 GET
전용이므로 POST 위에는 fetch 기반 SSE 파싱으로 얹는다(자체 클라이언트 전제라
표준적 방식).

**WebRTC 비교(2026-08-11 보강)**: "영상통화"는 UX 이름이고 전송 관점의 실체는
**이벤트 + 자산 참조**다 — 영상은 클립 ID(앱 캐싱/CDN 재생, 서버에서 픽셀이
흐르지 않음), 오디오는 문장 단위 완성 파일(합성이 끝나야 재생 가능 — 지연
바닥이 전송이 아니라 생성). 따라서 WebRTC의 가치(글래스-투-글래스 서브초 라이브
지연·패킷 손실 은닉·지터 버퍼·P2P)를 하나도 쓰지 않으면서 비용(TURN 서버
운영·시그널링 채널 별도 구축·SFU·재현 불가 디버깅·UDP 차단망의 TURN fallback
10~20%)만 지불하게 된다. 지표 예측: `first_audio_ms`·underrun margin은 transport
교체로 거의 불변(생성 지배)이고, SSE의 우위는 재접속 회복(`Last-Event-ID`
내장)·연결 실패율(미들박스 통과)·동시 연결 수(**턴 스코프 연결** — 통화 스코프가
아니라 연결 수명 10~30초, 배포 드레인·배터리 유리)·장애 MTTR(curl 재현)에서
난다. **WebRTC 트리거**: 미디어가 자산에서 **라이브 생성물**로 바뀔 때 — 실시간
립싱크 아바타를 서버가 렌더링해 흘리거나 서브초 왕복의 음성 대화가 제품이 될 때.

### 4.3 chat 내부 모듈 계약 (구 chat-svc 내부 API — 결정 3 재개정으로 재규정)

turn result DTO는 **chat 런타임 → 조합 모듈의 내부 계약**이다. 같은 배포 안의
함수 호출로 소비되지만, 계약의 엄격함은 서비스 분리 시와 동일하게 유지한다 —
조합 모듈은 이 DTO만 import하고 도메인 객체를 직접 만지지 않는다(결정 4).
조합 모듈을 후일 별도 서비스로 떼어낼 때 이 DTO가 그대로 HTTP API 스키마로
승격되고, 미래의 free chat 등 다른 기능 서비스는 read API(HTTP)로 같은 골격을
소비한다.

기존 POC HTTP 계약(`POST /v1/runs`, `GET /v1/runs/{id}`,
`POST /v1/runs/{id}/messages`, `GET /v1/carryover-options`)은 앱 표면(§4.2)과
read API로 승격되며, 변경점:

1. `X-User-Id` 필수화 + run 소유자 검증.
2. `clientMessageId` 멱등 구현(§4.1).
3. dialogue에 `emotion`·`sceneKey` 힌트 추가(emotion은 §4.5 선행 필요).
4. assessment는 인라인 실행에서 outbox 발행으로 교체(§6). 시점은 대사
   commit 직후 — 현행 "선커밋 + 원자 반환" 의미 유지.
5. **스트리밍 협상**: `Accept: text/event-stream`이면 `sentence{seq, text,
   emotion}` 이벤트 스트림 + 종결 `turn_result`(아래 DTO에서 `dialogue` 제외)를
   반환한다. 원자 JSON 응답 경로는 그대로 유지한다(폴백·테스트·비스트리밍
   소비자). 문장 파이프라인 규율은 §4.6.

턴 결과 DTO — 조합 모듈과 공유하는 인터페이스의 정본. POC `_dto`(전체 전사
포함)를 "이번 턴 결과" 중심으로 좁힌 형태다:

```jsonc
{
  "schemaVersion": "chat-turn-result-v1",
  "runId": "…",
  "characterId": "han-seoyun",
  "turn": { "turnNo": 3, "remaining": 12, "maximum": 15, "route": "NORMAL" },
  "dialogue": {
    "text": "…",
    "emotion": "NEUTRAL",              // §4.5 v2 스키마 전까지 NEUTRAL 고정
    "sceneKey": "CAFE_FIRST_MEETING"   // video-svc 클립 선택 입력(§4.4)
  },
  "chapter": { "status": "ACTIVE", "chapterId": "FIRST_MEETING_CAFE",
               "outcome": null, "nextChapterId": null },
  "relationship": {                    // 내부 전용 — 조합 모듈이 앱 응답에서 제거
    "stage": "STRANGER",
    "axes":   { "familiarity": 12, "trust": 11, "comfort": 12, "attraction": 10 },
    "deltas": { "familiarity": 1, "trust": 0, "comfort": 1, "attraction": 0 },
    "blockers": []
  },
  "settlement": null,                  // FINAL 턴에만: outcome·requiredCharacterAct·
                                       // reasonCodes·metrics·digest·nextChapterId
  "assessment": { "assessedThroughTurn": 2, "pendingTurns": [3] }  // 관측용
}
```

- 조합 모듈은 이 한 골격에서 tts-svc(`text`+`emotion`)와
  video-svc(`sceneKey`+`emotion`) fan-out에 필요한 입력을 전부 얻는다. 챕터
  템플릿·장면 지식을 조합 모듈에 두지 않으려고 `sceneKey`를 chat 런타임이
  실어 준다. 스트리밍에서는 같은 정보가 `turn_meta`(sceneKey)와 `sentence`
  이벤트(text·emotion)로 문장마다 앞당겨 온다.
- `GET /v1/runs/{id}`(read API)는 같은 골격에 `messages[]`(전체 전사,
  turnNo·role·text)를 더한 복원용 DTO다. 턴 결과에는 전사를 싣지 않는다 —
  매 턴 15행을 왕복하지 않기 위해서다.
- `relationship.axes/deltas`는 assessment가 비동기이므로 "이번 발화의 평가"가
  아니라 `assessedThroughTurn`까지 반영된 값이다. 소비자가 실시간 평가로
  오해하지 않도록 계약 문서에 명시한다.

**계약 공유 방식**: 인터페이스 정본은 chat 런타임이 소유한다. 1차에서는
pydantic 모델(코드)이 곧 계약이며 조합 모듈은 그 모델만 import한다. read
API·폴백 경로는 FastAPI가 생성하는 OpenAPI 문서(`/openapi.json`)로 발행하고,
타 기능 서비스는 응답 스키마 검증 계약 테스트로 고정한다. DTO 파괴 변경은
`schemaVersion` 범프 + `/v2` 경로로만 한다.

**DTO 인벤토리**: chat 런타임이 노출하는 응답 형태는 넷뿐이다.

| DTO | 반환 지점 | 골격 |
| --- | --- | --- |
| turn result (`chat-turn-result-v1`) | 턴 처리(모듈 계약 + 폴백 JSON) | 위 정의 |
| run snapshot | 세션 생성(dialogue 없음), 복원·read API(+`messages[]`) | turn result와 같은 골격의 상태 투영 |
| carryover options | `GET /carryover-options` | 이어하기 후보 목록 |
| error envelope | 전 endpoint 오류 | §4.1 |

NORMAL·beat·FINAL 턴이 전부 같은 turn result 골격을 쓴다 — beat 여부는 chat
런타임 내부 사정이고, FINAL은 `settlement`가 채워질 뿐이다. 핵심 형태가
하나라는 것은 의도된 강점이다: 계약 테스트 대상이 하나고, 소비자 분기가 없다.
**스트리밍에서는 turn result가 스트림의 종결 이벤트가 된다** — dialogue는
`sentence` 이벤트들로 앞서 전달되므로 종결 이벤트에서는 제외된다. DTO가
사라지는 게 아니라 전달 시점만 바뀐다.

**복원 시 미디어 한계**: chat 런타임은 audioUrl·clipId를 모르고 저장하지도
않는다(결정 4 — 도메인 계층은 tts/video의 존재를 모름). 따라서 복원 DTO의 과거
턴은 텍스트 전용이다. 복원 화면에서 과거 턴 오디오·클립 재생이 제품 요구가
되면 **조합 모듈 소유의 `turn_media`(callSessionId, turnNo, seq → audioUrl,
clipId) 테이블**을 같은 PostgreSQL에 **분리 테이블**로 신설한다 — "도메인
테이블에 미디어를 섞지 않는다"는 원칙을 DB 경계 대신 스키마 경계로 지키는
것이다. 기록은 턴 진행 중 best-effort append(실패해도 턴 무영향), 필요 여부는
§12 안건 4.

### 4.4 tts-svc / video-svc 계약 초안 (담당자 합의 시작점)

```text
POST tts-svc /v1/synthesize    {characterId, text, emotion?}          → {audioUrl, durationMs}
POST video-svc /v1/clips/select {characterId, sceneKey, emotion}      → {clipId}
```

- 캐릭터별 보이스 선택, 클립 자산·매핑 로직은 각 svc 내부 소유. 조합 모듈은
  결과 URL/ID만 중계한다.
- **tts는 문장당 1요청**이다(§4.6). 조합 모듈이 문장 `seq`를 붙여 호출을
  파이프라인으로 중첩시키고(문장 1 재생 중 문장 2 합성), 재생 순서는 앱이
  `seq`로 보장한다. 문장의 tts·clip 호출은 서로 **병렬**이다.
- **video는 2단**이다: ① 문장 emotion으로 즉시 select(위 계약) — 첫 음성과 함께
  송출. ② `dialogue_done` 시 전체 대사를 경량 모델로 정밀 매핑(refine)해 다음
  문장 경계에서 클립 교체. refine 로직·모델은 video-svc 내부 소유이며, 계약은
  select + optional refine 둘이다.
- video-svc의 `sceneKey` 입력은 `turn_meta`/`dialogue.sceneKey`에서 온다(§4.3).
  조합 모듈은 장면 지식을 갖지 않는다.
- idle·대기(listening) 영상은 앱이 캐싱해 재생하므로 서버 계약에 없다. 서버는
  발화 클립 선택만 관여한다.

**TTS 오디오 전달 사다리 A→B→C**(2026-08-11 — "청크 TTS = WebSocket 필요"라는
지름길 추론을 막기 위한 명시):

- **A. tts-svc 내부 조립(현행 계약)** — tts-svc가 provider의 청크 스트림을
  내부에서 받아 문장 파일로 조립·업로드 후 URL 반환. 청크 스트리밍은 tts-svc
  안에 은닉되고 조합 모듈·앱·계약 어디에도 보이지 않는다.
- **B. progressive URL(확장)** — tts-svc가 합성이 끝나기 전에 URL을 먼저
  반환하고, 그 URL이 chunked HTTP 응답으로 바이트를 흘린다. 앱은 지금처럼
  SSE로 URL을 받아 표준 플레이어의 progressive 재생으로 연다 — **바이트는
  tts→앱 직행(조합 모듈을 관통하지 않음), 제어면은 여전히 SSE**. 조합 모듈이
  합성 생명주기를 아는 방법은 **자기가 보낸 synthesize 요청의 응답을
  `accepted{url, estimatedDurationMs} → completed{durationMs}` 이벤트
  스트림으로 받는 것**이다(chat 스트리밍과 같은 패턴). tts-svc가 조합 모듈을
  역호출하는 **역방향 웹훅은 금지**한다 — 요청자가 연결을 잡고 있으면 별도
  채널이 필요 없다는 원칙(§4.2 barge-in 논의와 동일). 각주: progressive에서는
  `durationMs`가 응답 시점에 미확정이므로 underrun margin 계산(§10)은 추정치
  선반영 + `completed` 확정치 보정으로 한다 — 이 디테일은 §12 안건 2에 포함.
- **C. WS 통합** — 이벤트와 오디오 바이트를 한 WebSocket으로 합침(바이트가
  chat-svc를 관통, 앱은 커스텀 버퍼링). 음성 입력으로 어차피 duplex 채널이
  생길 때만 정당하다.

A→B 승격 판단은 감이 아니라 실측으로 한다 — `first_audio_ms` 분해(문장 합성
대기가 유의미한 병목인가)와 underrun margin(§10)이 근거 데이터다. B의 이득은
문장 합성(0.5~1.5초)의 앞부분을 당기는 수백 ms 수준이다.

### 4.5 emotion 태그 — 발견된 gap

현행 `character-dialogue-v1` 스키마는 `{schemaVersion, dialogue}`뿐이라 tts/video가
소비할 연출 힌트가 없다. 필요 작업:

1. `character-dialogue-v2` 스키마 발급(emotion enum 추가). versioned 자산 규칙에
   따라 v1은 불변 보존, prompt·validator·guard 재발급.
2. emotion 어휘는 chat·tts·video 3자가 합의한 **닫힌 enum**으로 시작한다(예:
   NEUTRAL, SHY_SMILE, LAUGH, SURPRISED, THINKING, SAD, ANGRY — 초안일 뿐,
   합의 대상). writer 산출이 enum 밖이면 validation failure + 1회 repair.
3. 합의 전까지 조합 모듈은 `emotion: "NEUTRAL"` 고정으로 배선 가능(강등 아님).

### 4.6 문장 스트리밍 파이프라인 규약

문장이 전송 계층의 단위다(저장 단위가 아니다 — commit은 여전히 완성 대사 전체).
문장 분리와 문장 단위 guard는 **chat 런타임 소유**다 — 선제 제안 차단 같은
guard는 도메인 지식이고, 문장을 방출하기 **전에** 검사해야 의미가 있기 때문이다.
조합 모듈은 문장 이벤트를 함수 호출로 받아 중계·fan-out만 한다.

**FINAL 턴 제외(결정 13)**: final proposal로 라우팅된 턴은 스트리밍하지 않고
원자 경로(전체 생성 → act 검증 → 1회 repair → 원자 반환)를 유지한다. act 모순
검증(P0a에서 실증된 실패 클래스)은 본질적으로 전문 의존이라 문장 단위 판정이
불가능하고("아쉽지만…"으로 시작해 승낙으로 끝나는 대사), 방출 후에는 repair가
불가능하기 때문이다. UX도 이를 지지한다 — 최종 제안 답변 직전의 침묵은
"뜸"이며, run당 1회라 지연 비용 총량도 무시할 수준이다.

**일반 턴 guard 3층**:

1. **방출 전 문장 guard(차단 가능)** — 선제 제안 lexical 패턴(ch1 강한 차단 /
   ch2+ `future_signal_required`) 그대로. **rolling window 2문장**(직전 방출
   문장 + 현재 문장)으로 검사해 "다음에 우리…"(문장 1) + "뮤지컬 보러
   가요"(문장 2) 같은 문장 경계 걸침 패턴을 잡는다.
2. **실패 시점별 처리** — 문장 1이 방출 전에 걸리면 현행과 동일: 전체 재생성
   1회 repair, 그것도 실패면 `turnUnchanged` 오류(아무것도 나가지 않았으므로).
   문장 k(>1)가 걸리면 **k−1까지 절단 + truncated commit**. 위반 문장만 버리고
   k+1을 이어가는 변형은 금지한다 — 위반 내용이 다음 문장으로 이어지는 경우가
   많고 문맥이 튄다. guard 적중은 희귀 사건이므로(Golden에서
   `character_proactive_offer_rate=0` 유지) 정교함보다 단순·안전을 우선한다.
3. **`dialogue_done` 후 전문 pass(관측 전용)** — 전체 텍스트에 guard 전체를 한
   번 더 돌린다. 이미 방출된 것은 무를 수 없으므로 차단이 아니라 trace 마킹 +
   회귀 fixture 수집이 목적이다. "문장 검사가 놓치고 전문 검사가 잡은" 사례가
   rolling window·규칙 개정의 근거가 되고, P1 사람 리뷰가 이 마킹을 소비한다.

**문장 분리기 규칙**:

- 분절 기준: 종결부호(`. ! ? … ~`) + 공백/종료. 한국어 예외 — 숫자("3.5"),
  "ㅎㅎ", 말줄임 연속 — 는 예외 규칙으로 처리한다.
- 4자 미만 조각("네.")은 다음 문장에 병합한다 — TTS 과분절로 인한 합성
  오버헤드·억양 끊김 방지.
- 종결부호 없이 ~80자를 넘으면 절 경계에서 강제 분절한다 — 만연체에서 첫
  오디오 지연이 스트리밍 이전 수준으로 퇴행하는 것을 방지.
- 문장 수 상한 M 초과 시 자연 종결로 절단한다(truncated commit 재사용) —
  writer 프롬프트 길이 규율의 하드 백스톱.

**중간 실패 commit 규약**: provider가 스트림 중간에 죽었을 때 — 1문장 이상
방출됐으면 그 시점까지를 유효한 턴으로 **truncated commit**한다(통화에서 말이
끊기는 것은 자연스럽다). 0문장이면 기존 `turnUnchanged` 재시도 경로다. 같은
메커니즘이 guard 절단(위 2층)과 추후 "생성 중 취소"(§4.2 barge-in 확장 ②)의
공통 기반이다.

- commit·outbox 트랜잭션은 스트림 종료 시점(`dialogue_done` 직후, `turn_result`
  방출 전)에 실행된다. assessment 파이프(§6)는 커밋된 턴을 소비하므로
  스트리밍과 무관하게 동일하다.
- SSE 끊김 복구는 `seq` 기반 재동기화로 한다 — 상세 규약은 앱 담당과
  합의한다(§12 안건 5).

**동등성 테스트 원칙**: 같은 대사에 대해 스트리밍 경로와 원자 경로의 guard
판정이 같아야 한다 — 원자 경로(기존 Golden replay가 도는 경로)가 oracle이다.
스트리밍 고유 fixture(문장 경계 걸침 패턴 등)만 추가한다.

### 4.7 지연 엔지니어링 규칙

이 구조가 추가하는 내부 홉은 합계 ~10ms로 첫 음성 예산 3,000ms의 0.3%다 —
지연 전쟁의 전장은 생성(LLM 첫 문장 1,000~2,500ms + TTS 문장 합성
500~1,500ms)과 인터넷 구간(앱↔게이트웨이 20~100ms, 미디어 fetch)이지
클러스터 내부 홉이 아니다. 단, 내부 홉이 1~5ms인 것은 아래를 지켰을 때다.
안 지키면 홉당 수십~수백 ms로 튀므로 규칙으로 명문화한다:

1. **내부 서비스 간 keep-alive 커넥션 풀 의무** — 콜마다 TCP+TLS 핸드셰이크를
   새로 하지 않는다. 문장당 tts 호출이 있는 구조라 특히 중요하다.
2. **동일 리전/AZ 배치** — 내부 왕복 1~2ms는 같은 AZ 전제다.
3. **게이트웨이 SSE 무버퍼링 + 이벤트 지연 0** — 버퍼링이 켜지면 스트리밍이
   통째로 죽는다(§1 가드레일 ③). 배포 체크리스트 항목.
4. **앱↔게이트웨이 HTTP/2 + TLS 세션 재사용** — 모바일 구간을 줄이는 곳은
   여기다. SSE 연결과 오디오 fetch가 커넥션을 다중화로 공유하게 한다.
5. **미디어 바이트는 CDN/직행** — 오디오·클립 바이트가 게이트웨이·chat-svc를
   관통하지 않는다(URL 참조 설계가 보장, 사다리 B에서는 tts→앱 직행).
6. **LLM/TTS provider 리전 선택** — provider 엔드포인트가 멀면 그것만으로 내부
   홉 전체보다 큰 지연이 생긴다. `first_sentence_ms`·`tts_ms`(§10)가 감시한다.

## 5. chat DB 스키마 (PostgreSQL, chat-svc 단독 소유)

CLAUDE.md P3의 테이블 계획을 승격하고 세션 계보 층(`quest_sessions`)과 objective
원장(`objective_events` — P3 목록에 없던 추가분, PASS completion 시퀀스 영속용)을
더한다.

공통 규약:

- 모든 id는 `uuid`(`gen_random_uuid()`), 모든 시각은 `timestamptz`(UTC).
- 상태값은 네이티브 ENUM 대신 `text + CHECK`(값 추가 마이그레이션 용이).
- `user_id`는 auth-svc가 발급하는 불투명 문자열 — chat-svc는 형식을 해석하지 않는다.
- JSONB 컬럼의 내용물은 해당 versioned 스키마(`turn-assessment-v1` 등)가 정의하며
  DB는 구조를 강제하지 않는다(원본 보존이 목적).

```sql
CREATE TABLE quest_sessions (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      text        NOT NULL,
    character_id text        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
-- (user_id, character_id) 비유니크: 같은 캐릭터 재도전 계보 허용
CREATE INDEX idx_quest_sessions_user ON quest_sessions (user_id, character_id);

CREATE TABLE chapter_runs (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    quest_session_id      uuid    NOT NULL REFERENCES quest_sessions(id),
    user_id               text    NOT NULL,  -- 소유자 질의용 복제(정본은 quest_sessions)
    chapter_id            text    NOT NULL,  -- 예: FIRST_MEETING_CAFE
    meeting_context       text,              -- 챕터 1 전용(소개팅/우연). 그 외 NULL
    status                text    NOT NULL DEFAULT 'ACTIVE'
                          CHECK (status IN ('ACTIVE','RESOLVING','COMPLETED','ABORTED')),
    current_turn_no       integer NOT NULL DEFAULT 0,
    assessed_through_turn integer NOT NULL DEFAULT 0,
    state_version         integer NOT NULL DEFAULT 0,
    -- 낙관 잠금: 모든 상태 전이 UPDATE는 WHERE state_version = :expected,
    -- 매칭 실패 시 409로 반환(§3 동시성)
    persona_revision      text    NOT NULL,  -- 예: r5
    prompt_versions       jsonb   NOT NULL,  -- 세 역할의 {version, hash}
    model_configs         jsonb   NOT NULL,  -- 세 역할의 model config id
    carryover_from_run_id uuid REFERENCES chapter_runs(id),
    started_at            timestamptz NOT NULL DEFAULT now(),
    completed_at          timestamptz
);
CREATE INDEX idx_chapter_runs_session ON chapter_runs (quest_session_id);
CREATE INDEX idx_chapter_runs_user    ON chapter_runs (user_id, status);
-- 한 계보에 비종결 run은 하나만
CREATE UNIQUE INDEX uq_chapter_runs_open ON chapter_runs (quest_session_id)
    WHERE status IN ('ACTIVE','RESOLVING');

CREATE TABLE dialogue_turns (
    run_id             uuid    NOT NULL REFERENCES chapter_runs(id),
    turn_no            integer NOT NULL,  -- 1부터, 사용자 턴 단위
    route              text    NOT NULL CHECK (route IN ('NORMAL','FINAL')),
    user_message       text    NOT NULL,
    character_dialogue text    NOT NULL,
    emotion            text,              -- character-dialogue-v2 발급 전까지 NULL
    beat_variant       text,              -- WITH_SELECTION/DEFAULT_PICK (beat 챕터만)
    client_message_id  text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, turn_no)
);
-- 멱등 재시도의 조회 경로(§4.1)
CREATE UNIQUE INDEX uq_dialogue_turns_client_msg
    ON dialogue_turns (run_id, client_message_id)
    WHERE client_message_id IS NOT NULL;

CREATE TABLE turn_assessments (
    run_id           uuid    NOT NULL REFERENCES chapter_runs(id),
    turn_no          integer NOT NULL,
    assessor_version text    NOT NULL,  -- 예: first-meeting-turn-assessor-v2
    payload          jsonb   NOT NULL,  -- turn-assessment-v1 산출 원본 그대로
    received_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, turn_no, assessor_version)
    -- 기존 멱등 키. 동일 키 재도착: byte 동일 → 무시, 상이 → reject(현행 규칙)
);

CREATE TABLE relationship_events (
    run_id   uuid    NOT NULL REFERENCES chapter_runs(id),
    turn_no  integer NOT NULL,
    seq      integer NOT NULL,  -- 턴 내 적용 순서
    kind     text    NOT NULL CHECK (kind IN ('IMPACT','FLAG','BLOCKER')),
    axis     text    CHECK (axis IN ('FAMILIARITY','TRUST','COMFORT','ATTRACTION')),
    delta    smallint,          -- 엔진이 실제 적용한 값(assessor 요청값 아님). IMPACT만
    reason   text,
    evidence text,              -- 사용자 발화의 정확한 부분문자열(현행 계약)
    payload  jsonb,             -- 공통 컬럼 밖 나머지
    PRIMARY KEY (run_id, turn_no, seq)
);

CREATE TABLE topic_events (
    run_id     uuid    NOT NULL REFERENCES chapter_runs(id),
    turn_no    integer NOT NULL,
    seq        integer NOT NULL,
    event_type text    NOT NULL,  -- 예: CHARACTER_PREFERENCE_DISCLOSED:MUSICAL
    evidence   text    NOT NULL,  -- 캐릭터 대사의 정확한 부분문자열(현행 계약)
    PRIMARY KEY (run_id, turn_no, seq)
);

CREATE TABLE objective_events (
    run_id     uuid    NOT NULL REFERENCES chapter_runs(id),
    seq        integer NOT NULL,
    event_type text    NOT NULL,
    -- PASS completion 시퀀스: USER/PROPOSE:MUSICAL →
    -- CHARACTER/ACCEPT_WITH_CONDITION:MUSICAL → NEXT_DATE_CONFIRMED:MUSICAL,
    -- 이어서 ADVANCE_TO_NEXT_CHAPTER
    payload    jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE chapter_run_aggregate (
    run_id                    uuid PRIMARY KEY REFERENCES chapter_runs(id),
    familiarity               smallint NOT NULL,
    trust                     smallint NOT NULL,
    comfort                   smallint NOT NULL,
    attraction                smallint NOT NULL,
    meaningful_count          integer  NOT NULL DEFAULT 0,
    distinct_positive_reasons jsonb    NOT NULL DEFAULT '[]',  -- reason 문자열 배열
    flags                     jsonb    NOT NULL DEFAULT '[]',
    blockers                  jsonb    NOT NULL DEFAULT '[]',  -- terminal 여부 포함
    assessed_through_turn     integer  NOT NULL DEFAULT 0,
    -- projector 낙관 잠금: UPDATE ... WHERE assessed_through_turn = :expected
    updated_at                timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE final_proposals (
    run_id           uuid PRIMARY KEY REFERENCES chapter_runs(id),
    proposal_turn_no integer NOT NULL,
    user_message     text    NOT NULL,
    router_evidence  text,             -- 라우터가 잡은 근거 표현
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE settlements (
    run_id          uuid PRIMARY KEY REFERENCES chapter_runs(id),
    outcome         text NOT NULL CHECK (outcome IN ('PASS','HOLD','FAIL')),
    character_act   text NOT NULL,  -- ACCEPT_WITH_CONDITION/DEFER/DECLINE/NO_ACT 등
    hold_reason     text,           -- 예: HOLD_NO_USER_PROPOSAL. 그 외 NULL
    axes_snapshot   jsonb NOT NULL, -- 정산 시점 4축
    decision_digest text  NOT NULL, -- 결정 근거 digest(관측·재현용)
    rules_version   text  NOT NULL, -- 예: first-meeting-settlement-rules-v2
    metrics_version text  NOT NULL, -- 예: first-meeting-success-metrics-v5
    settled_at      timestamptz NOT NULL DEFAULT now()
);
-- 15턴 무제안 HOLD는 settlements만 있고 final_proposals가 없는 상태로 표현된다.

CREATE TABLE assessment_jobs (
    run_id           uuid    NOT NULL REFERENCES chapter_runs(id),
    turn_no          integer NOT NULL,
    status           text    NOT NULL DEFAULT 'PENDING'
                     CHECK (status IN ('PENDING','RUNNING','DONE','FAILED')),
    attempts         integer NOT NULL DEFAULT 0,
    next_retry_at    timestamptz,
    lease_expires_at timestamptz,      -- RUNNING claim의 임대 만료(워커 사망 회수 기준)
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, turn_no)
);
-- 워커 claim 패턴(§6): 짧은 트랜잭션으로 PENDING→RUNNING + lease 기록 후 즉시 커밋.
--   UPDATE assessment_jobs SET status='RUNNING', lease_expires_at=now()+interval '2 minutes'
--   WHERE (run_id, turn_no) IN (
--     SELECT j.run_id, j.turn_no FROM assessment_jobs j
--     JOIN chapter_runs r ON r.id = j.run_id
--     WHERE j.status='PENDING' AND (j.next_retry_at IS NULL OR j.next_retry_at <= now())
--     ORDER BY (r.status = 'RESOLVING') DESC, j.created_at   -- barrier 대기 run 우선
--     LIMIT :batch FOR UPDATE SKIP LOCKED
--   ) RETURNING run_id, turn_no;
-- 워커 폴링·스윕 경로(§6): PENDING 집기 + lease 만료 RUNNING 회수
CREATE INDEX idx_assessment_jobs_sweep ON assessment_jobs (status, next_retry_at)
    WHERE status <> 'DONE';
```

원칙:

- **버전 pin의 영속화**: run 생성 시점의 persona·prompt·모델 config 버전을
  `chapter_runs`에 기록한다. 지금은 코드 기본값이 pin을 겸하지만, 프로덕션에서는
  "이 run이 어떤 버전으로 플레이됐나"가 DB에 남아야 과거 run 재해석이 가능하다.
- projector 규율은 현행 그대로: `assessed_through_turn + 1`이 존재할 때만 순서대로
  한 번씩 project. `chapter_run_aggregate` 갱신은 낙관 잠금.
- 전사·장부(`dialogue_turns`, `turn_assessments`, `relationship_events`,
  `topic_events`, `objective_events`, `final_proposals`, `settlements`)는
  **append-only**. UPDATE는 `chapter_runs`(상태 기계)·`chapter_run_aggregate`·
  `assessment_jobs`에만 허용한다.
- FK는 전부 RESTRICT(기본값) — 운영 경로에 DELETE는 없다. 단, 회원 탈퇴 등
  법적 삭제 요청은 append-only 원칙의 예외로, `user_id` 기준 일괄 삭제 절차를
  별도 운영 문서로 정의한다(대화 원문은 개인정보다).
- 마이그레이션은 도구 기반 버전 관리(Alembic 등)로 하고, 스키마 변경은 chat-svc
  담당자 단독 결정이되 API 계약(§4)에 영향이 있을 때만 소비자와 협의한다.
- turn_media(§4.3, §12 안건 4)가 확정되면 **조합 모듈 소유의 분리 테이블**로
  같은 DB에 추가한다 — 도메인 테이블과 섞지 않는다.

조회 패턴(조인 규율):

- **핫패스는 조인 없이 동작한다.** 턴 처리 시 repository가 `chapter_runs`(PK) +
  `dialogue_turns`(run_id 범위, ≤15행) + `chapter_run_aggregate`(PK)를 각각 키
  조회해 runtime snapshot을 조립한다. 워커는 `turn_assessments` UPSERT와
  aggregate 낙관 잠금 UPDATE만 수행하고, 정산은 aggregate 1행을 읽는다.
  `chapter_run_aggregate`가 존재하는 이유가 정확히 이것이다 — 정산 시점에
  이벤트 원장을 조인·재집계하지 않는다.
- `relationship_events`·`topic_events`·`objective_events`는 매 턴 읽는 테이블이
  아니라 재생(replay)·감사용 원장이다. aggregate를 재구축해야 할 때만 순서대로
  재생한다.
- 조인이 정당한 저빈도 경로: carryover 계보 조회(`quest_sessions` ⨝
  `chapter_runs`), 전사 복원 API, 정산 근거 감사(`settlements` ⨝
  `relationship_events`), 워커 claim의 RESOLVING 우선 정렬(`assessment_jobs` ⨝
  `chapter_runs` — PENDING 행 몇 개 대상의 경량 조인, §5 주석).

## 6. 비동기 assessment 파이프

```text
POST /call-sessions/{id}/turns
  → chat 런타임: 대사 생성 (스트리밍이면 문장 이벤트를 먼저 방출, §4.6 —
    조합 모듈의 tts ∥ clip 호출은 문장 도착마다 이미 진행 중)
  → 생성 종료 시 한 트랜잭션:
      dialogue_turns INSERT + chapter_runs 갱신 + assessment_jobs INSERT(PENDING)
  → turn_result 반환/방출
chat-worker 폴링(0.5~1초 주기, FOR UPDATE SKIP LOCKED)
  → claim: PENDING → RUNNING + lease_expires_at 기록(짧은 트랜잭션, 즉시 커밋)
  → assessor 호출(트랜잭션 밖) → turn_assessments UPSERT(멱등)
  → contiguous projector (assessed_through_turn 낙관 잠금) → jobs DONE
final proposal 턴
  → RESOLVING 전환(영속) → barrier: assessed_through_turn == proposalTurn-1 대기
  → FinalSettlementJudge → final dialogue → settlements 기록 → COMPLETED
```

- **outbox(`assessment_jobs`)가 진실원장이자 큐다.** 브로커는 없다(결정 9).
  잡은 대사와 한 트랜잭션으로 태어나므로 "대사는 저장됐는데 assessment가 영영
  안 도는" 상태가 구조적으로 불가능하고, `SKIP LOCKED` claim 덕에 워커를 몇 개
  띄워도 같은 잡을 두 워커가 집지 않는다. 중복 실행이 나더라도
  `(run_id, turn_no, assessor_version)` 멱등 키와 ordered projector가 흡수한다.
- **lease·스윕**: claim 시 `lease_expires_at`(예: 2분)을 기록하고, 워커가 처리
  중 죽으면 lease 만료된 `RUNNING` 잡을 스윕이 `PENDING`으로 되돌려 아무
  워커가 다시 집는다. 스윕은 별도 프로세스가 아니라 각 워커 루프가 유휴 시
  겸행한다(여러 워커가 동시에 해도 무해). 폴링 추가 지연은 평균 주기의
  절반(≤0.5초)으로 assessor LLM 호출(2~4초) 대비 무시 가능하다.
- **RESOLVING 우선 처리**: claim 쿼리의 `ORDER BY (r.status='RESOLVING') DESC`
  한 줄이다(§5 주석). 브로커였다면 이미 넣은 메시지의 우선순위를 바꿀 수 없어
  별도 우선순위 큐가 필요했을 요구다.
- **barrier 규율(CLAUDE.md §9.4의 기존 함정 유지)**: 대기 초과 시 추정 state로 PASS시키지
  않는다. chat-svc는 재시도 가능한 `FINAL_BARRIER_TIMEOUT`(turnUnchanged 아님 —
  RESOLVING은 유지됨)을 반환하고, 재요청 시 barrier 대기부터 재개한다(POC
  `_retry_final` 의미 승격).
- 워커 실패 처리: attempts 증가 + 지수 backoff(`next_retry_at`). 반복 실패
  (invalid reason-axis 등 기지 클래스)는 FAILED로 두고 운영 알람 — 이때 해당 run의
  정산은 barrier에서 멈추므로 조용한 오판정이 없다.

### 6.1 워커 실행·배포

- 워커는 chat-svc **같은 코드베이스·같은 이미지의 별도 엔트리포인트**
  (`chat_worker`)다. HTTP 서버가 없는 폴링 루프 프로세스로, 도메인·리포지토리
  코드를 API와 공유한다. "chat-svc를 배포한다" = "api + worker를 같은 태그로
  배포한다" — 둘은 같은 스키마·계약 버전으로 움직이는 한 몸이다.
- **워커 프로세스 수 × 프로세스당 concurrency = 전체 동시 assessor 호출 상한.**
  provider rate limit을 통제하는 유일한 손잡이다(§8). 초기값: 워커 1~2개 × 동시 4.
- 어떤 방식으로 죽여도 안전하다: graceful(SIGTERM: 새 claim 중단, 진행분만
  완료 후 종료)·강제 종료(lease 스윕이 회수 + 멱등이 중복 흡수) 모두. 잡은
  처음부터 DB에 있으므로 워커가 전멸해도 쌓일 뿐 사라지지 않는다 — 배포가
  "그냥 컨테이너 교체"가 된다.
- 헬스: 워커는 HTTP가 없으므로 프로세스 감독자의 재시작 + **"PENDING 잡 최고
  대기 시간" 알람**(§10)으로 감시한다 — 잡이 수 분 이상 안 집히면 워커 전멸 신호다.

### 6.2 MQ 전환 경로 (후일 처리량·이벤트 구독이 실증될 때)

MQ는 순수 추가로 도입한다. 요령: **메시지를 잡이 아니라 "깨우는 신호"로
취급한다** — 메시지에는 `(run_id, turn_no)` 참조만 싣고 claim은 여전히 DB에서
한다. 그러면 메시지 중복 → claim 실패 no-op, 메시지 유실 → 스윕(또는 저빈도
폴백 폴링)이 회수, RESOLVING 우선순위 → DB claim에 그대로 유지된다. 브로커의
전달 보장을 아무것도 신뢰할 필요가 없으므로 브로커 선택이 자유롭고, 폴링·MQ
병행의 무중단·가역 마이그레이션이 된다. 전환 시 불변: outbox, 워커 처리 로직,
멱등 키, projector, 재시도(잡 테이블 소유), lease 스윕.

전환을 불가능하게 만드는 **금지 함정 4개**:

1. 잡 상태·페이로드를 메시지에만 싣기 — 큐가 진실원장이 되는 순간 전환 불가.
2. 큐의 순서 보장에 기대는 로직.
3. exactly-once 가정.
4. 재시도 정책을 브로커 기능(DLQ 등)에 결합 — 재시도는 잡 테이블 소유 유지.

### 6.3 이벤트 스트림은 도입하지 않는다 (결정 14)

세 범주를 구분한다: **잡 전달**(assessment — 위 DB 폴링으로 해결), **도메인
이벤트**(챕터 완료 등 — 동시 1,000 통화에도 ~1-2건/초 저빈도), **분석 이벤트**
(클릭스트림 — 분석 SDK·파이프라인 영역, 자체 스트림 불필요). 턴 단위 이벤트는
전체로는 고빈도지만(동시 1,000 통화 ≈ 턴 20~30건/초) 소비자가 chat-svc
자신(projector)뿐인 내부 데이터라 스트림 대상이 아니다.

유저별 세션 격리가 구조적 이유다: 모든 run은 독립 상태 기계이고 순서 요구가
run 내부에만 존재하므로(전역 순서 0), 부하 증가의 해법은 스트림이 아니라 수평
분할(워커 증설, `run_id` 파티셔닝)이다. 그 규모에서 먼저 부딪히는 벽도 이벤트
전달이 아니라 LLM 호출량(비용·rate limit — §8)이다.

**도입 트리거**: 독립 소비자 2개 이상이 같은 도메인 이벤트를 소비해야 할 때
(후보: 푸시 알림, 프로필 갤러리 언락, free chat 선제 메시지 트리거, finder
개인화) → 1차 cursor 기반 이벤트 피드 API(`GET /v1/events?after=…`, Stripe
`/events` 패턴), 2차 경량 pub/sub(Redis Streams·SNS), 고빈도·재생 요구가
실증될 때만 Kafka류. append-only 원장(`settlements`·`objective_events`·
`topic_events`)이 이미 이벤트 원본이므로 어느 단계도 재설계가 아니라 발행
추가다.

### 6.4 다중 유저 동작 — 간섭 없음과 barrier 산수

assessment 지연이 유저에게 보이는 지점은 정산 barrier **한 곳뿐**이다(일반
턴에서 평가는 완전히 무대 뒤). 다중 유저에서도 문제가 없는 근거:

- **run별 격리**: 잡은 run별로 다른 행, projector 잠금도 run별이다. 유저 간에
  다투는 공유 자원이 DB 차원에는 없고, 같은 run의 잡은 30~60초 간격으로 와서
  경합 자체가 없다. 유일한 공유 자원은 LLM quota 풀이며 이는 용량 계획(§8)의
  문제지 유저 간 간섭이 아니다.
- **공정성**: claim은 `created_at` FIFO + RESOLVING 우선 — 특정 유저가 다른
  유저를 밀어낼 방법이 없다.
- **정상 흐름에서 barrier 대기 ≈ 0**: 턴 하나의 평가 완료가 ~4초(폴링 0.5초 +
  assessor 2~4초 + 반영)인데 유저의 다음 발화까지는 15~40초가 걸린다. 평가가
  항상 대화보다 몇 배 빠르게 따라붙으므로, 제안 도착 시점엔 밀린 것이 없는
  상태가 정상이다:

```text
t+0    유저 14번째 턴 발화 → 대사 방출 → 잡 등록
t+1    워커 claim (+0.5초 폴링)
t+4    평가 완료·반영 (assessed_through_turn = 14)
t+15~40  유저가 듣고, 생각하고, 최종 제안 타이핑
t+40   제안 도착 → barrier: 14까지 반영 완료 → 대기 0초
```

- **밀리는 시나리오는 설계된 동작이다**: quota 부족·provider 지연 시 잡이
  쌓이는 것은 §8의 "dialogue 우선, assessment는 탄력 버퍼" 원칙이 의도한
  결과다. 방어선은 셋 — `pending_max_age` 알람(§10), 워커 증설 즉효(무상태 +
  SKIP LOCKED), barrier의 추정 PASS 금지 규율. 유저 체감 여부는
  `settlement_barrier_wait_ms`(§10)가 직접 측정한다.

## 7. 동시성 모델 (결정 15)

chat-svc의 턴 처리는 CPU 관점에서 99%가 I/O 대기다(LLM 토큰 수신 수 초 +
tts/video 호출 수백 ms + DB I/O — CPU 작업은 regex guard·JSON 직렬화뿐).
따라서 동시성은 3층으로 구성한다:

| 층 | 메커니즘 | 늘리는 것 |
| --- | --- | --- |
| 1. asyncio | 이벤트 루프(주력) | 프로세스 하나의 동시 턴(수백) — 코루틴이 각자 await, SSE 연결도 코루틴 하나 |
| 2. 멀티프로세스 | uvicorn workers 또는 컨테이너당 1프로세스 × replicas(권장 — 자원 계량 단순) | CPU 코어 활용(GIL 우회) — JSON/TLS 직렬화가 CPU를 먹기 시작할 때 |
| 3. 수평 확장 | 인스턴스 추가 | 머신 한계 초과분 — 무상태(§3)라 LB 뒤에 늘리면 끝 |

- **멀티스레딩은 확장 전략이 아니다** — GIL 때문에 CPU 병렬화가 안 되고 I/O
  병렬화는 asyncio가 더 저렴하다. 스레드의 용도는 blocking SDK 탈출구
  (threadpool 위임)뿐이며, 정석은 async 클라이언트(httpx·asyncpg 계열)다.
- **전제: 영속화(§11 1단계) 전에는 멀티프로세스 불가.** 현행 POC의 in-memory
  store는 프로세스별로 갈라져 같은 run이 반쪽씩 다른 프로세스에 존재하는 즉시
  파탄이다(`--reload` 금지 경고와 같은 뿌리). "무상태 + DB 진실" 규율(§3)이
  곧 멀티프로세스·수평 확장의 면허다.
- SSE는 턴 동안 한 프로세스에 붙지만(긴 HTTP 요청 하나) 턴이 끝나면 아무
  프로세스나 다음 턴을 받는다 — sticky session 불필요.
- 보호 장치: 프로세스당 동시 턴 세마포어, 초과 시 재시도 가능한 429(공통
  envelope). 전역 상한은 어차피 LLM quota(§8)가 먼저 정한다.
- chat-worker도 동일 원리(프로세스 내 asyncio + 세마포어, 증설은 replicas — §6.1).
- 관측: **event loop lag**(§10)이 "CPU가 모자라기 시작했다"를 알려 2층(프로세스
  수)을 늘릴 타이밍을 데이터로 정한다.

## 8. 콜 예산·용량 계획 (결정 16)

### 병렬·배치에 대한 결론

- **병렬은 asyncio에 내장돼 있다** — 콜 하나 = 코루틴 하나이므로 "병렬로
  콜하는 코드"를 따로 만들 일이 없다. 챙길 것은 HTTP/2 커넥션 풀 재사용(§4.7
  규칙 1)뿐이다.
- **Batch API는 부적합** — 시간 단위(최대 24h) turnaround라 대화는 논외이고,
  assessment도 barrier 때문에 턴 흐름을 따라가야 해서 못 쓴다. 유일한 용처는
  오프라인 Golden 스윕의 비용 절감(각주). 프롬프트 병합도 불성립 — 유저마다
  persona 컨텍스트·히스토리·발화가 달라 공통분모가 없다(서버측 배칭은
  provider 내부의 일).

### 견적과 우선순위

동시 1,000 통화 기준: 턴 20~30건/초 → dialogue 1,200~1,800 RPM + assessment
동량, in-flight dialogue 60~120개. **quota 티어 역산이 용량 계획의 본체다.**

**역할별 우선순위 원칙**: dialogue는 유저가 기다리는 콜이라 버퍼가 없다 —
quota를 우선 배정한다. assessment는 **DB 잡 큐가 천연 탄력 버퍼**다 — 워커
수 × concurrency가 스로틀 밸브이고, 혼잡 시 잡이 쌓이는 것은 설계된
동작이다(§6.4). 필요 시 역할별 API 키/프로젝트로 quota 풀을 분리한다 —
dialogue/assessor가 이미 별도 model config라 자연스러운 절단선이다. 초과 시
동작: dialogue는 세마포어 짧은 대기 후 재시도 가능한 429, assessment는 아무것도
안 한다(쌓이는 게 올바른 동작, `pending_max_age`가 감시).

**context caching**: dialogue 프롬프트는 고정 prefix(persona·챕터 계약·장면
사실)가 크고 매 턴 동일하며 히스토리만 자란다. provider의 context caching으로
이 prefix를 캐싱하면 입력 토큰 비용과 TTFT가 줄어 `first_sentence_ms`를 직접
당긴다 — "콜을 묶는 것"보다 "매 콜의 반복 전송 제거"가 우리 케이스의 실효
손잡이다.

### 워커 용량 공식

**N ≥ λ × W** (N = 동시 처리 슬롯, λ = 잡 유입률, W = 평균 처리 시간).

- 근거는 두 층위다. ① **Little의 법칙**(대기행렬 이론, 1961) — 안정 상태에서
  L = λW이며 도착·처리 분포와 처리 순서에 무관하게 성립한다. ② 정리 없이도
  나오는 **흐름 보존**: 슬롯 하나의 처리율 = 1/W, N개의 총 처리율 = N/W,
  큐가 안 자라려면 N/W ≥ λ. 예시: λ=30/초, W=3초 → N ≥ 90. 슬롯이 89개면
  초당 0.33개씩 큐가 **발산**한다 — 조금 부족한 게 아니다.
- **λW는 발산을 막는 하한이지 운영값이 아니다.** 운영값은 피크 λ × 안전계수 —
  활용률 ρ = λW/N을 70~80% 이하로 유지한다(ρ→1에서 대기 시간이 비선형으로
  폭발하며, LLM 지연의 긴 꼬리가 이를 악화시킨다). 재시도 인플레이션(실패 잡
  재실행 — assessor 유효성 중단률의 실측 근거 있음)도 λ에 몇 % 얹는다.
- 입력값(λ·W)은 가정이 아니라 관측 지표에서 온다 — λ는 잡 유입률, W는
  `assess-character-turn` trace의 처리시간 분포. 론칭 후에는 실측값을 공식에
  다시 넣어 워커 수를 역산하고, 공식의 예측이 맞는지도 지표(ρ 상승 ⇒
  `pending_max_age` 상승)로 자기 검증한다.

## 9. 기능별 부착 방식

### 9.1 영상통화 (기능 1) — 이번 스펙의 주 대상

§4의 chat-svc 경로 전체. 앱 재생 규약: 유저 발화 전송 → 대기(listening) 클립
재생 → 첫 `sentence`+`audio` 도착(목표 2~3초) 시 발화 클립 + TTS 재생 시작 →
이후 문장 단위(`seq` 순서)로 이어 재생. 자막은 각 문장의 음성과 동기 표시
(선표시 금지 — 통화 환상 유지·대사 스포일러 방지). 입력창은 **재생 완료까지
비활성**이다(barge-in 1차 잠금, §4.2 — 생성 중은 서버 409, 재생 중은 앱 규약.
재생 중단·생성 중 취소는 추후 확장).

### 9.2 강등 규약

| 실패 지점 | 턴 성립 | 응답 | 앱 동작 |
| --- | --- | --- | --- |
| 대사 생성(첫 문장 방출 전) | ✗ | error + `turnUnchanged: true` | `clientMessageId`로 재시도 |
| 스트림 중간 실패(1문장 이상 방출) | ✓ (truncated commit, §4.6) | `turn_result`에 `degraded: true` + 사유 | 방출된 문장까지 재생 완료 후 턴 종료 |
| 문장 TTS 실패 | ✓ | 해당 `audio.status=FAILED`, `degraded: true` | 그 문장만 자막 단독 표시, 클립은 일반 발화 클립 |
| 클립 선택 실패 | ✓ | 해당 `clip.status=FAILED`, `degraded: true` | 대기 클립 유지 + 음성·자막 재생 |
| 정산 barrier 초과 | run은 RESOLVING 유지 | `FINAL_BARRIER_TIMEOUT`, retryable | 재시도(입력 잠금 유지) |

강등 턴에서도 대사는 commit돼 있으므로 관계 진행·정산 데이터는 무손실이다.

### 9.3 일반 채팅 (기능 2) — 범위 밖, 접점만

별도 엔진·별도 기능 서버·별도 스펙. 이 스펙이 보장하는 접점: `characterId`
네임스페이스 공유, chat-svc read API로 챕터 이력 조회 가능(계보·정산 결과).
캐릭터 선제 발화(사진 전송 등)는 챕터 런타임에 없는 개념이므로 chat 런타임에
역주입하지 않는다.

### 9.4 finder·프로필 (기능 3·4) — 접점만

캐릭터 카탈로그·쇼츠·갤러리는 해당 svc 소유. 앱은 finder/프로필에서 얻은
`characterId`+`chapterId`로 `POST /v1/call-sessions`를 호출해 진입한다.
챕터 진행 기반 기능(갤러리 언락 등)이 생기면 chat-svc read API 또는 이벤트
피드(§6.3 트리거)를 소비한다 — 역방향 호출·DB 직접 접근 금지(§1 가드레일 ②).

## 10. 관측

지표는 해결책이 아니라 **어느 손잡이(워커 증설·quota 재배분·프로세스 증설·
프롬프트 수정)를 언제 당길지 판단하는 계기판**이다.

### Trace 구조

- 턴 하나 = 분산 trace 하나. `X-Request-Id`가 상관관계 키이고 chat-svc(조합
  모듈)가 root를 소유한다. `environment=production`으로 기존 evaluation
  데이터와 분리하며, operation name(`generate-character-dialogue` 등)·prompt
  version/hash metadata는 현행 유지.
- **문장은 span이 아니라 metadata다** — chat 런타임의 generation observation
  하나에 `sentences[{seq, chars, emitted_at_ms}]` 타임라인과 guard 결과
  (`sentence_hits`·`fulltext_flags`)·`truncated_reason`을 싣는다. 문장마다
  observation을 만들면 턴당 관측 객체가 10개+로 불어 정작 봐야 할 신호가
  묻힌다. 반면 **tts/clip 호출은 실제 네트워크 왕복이므로 문장당 클라이언트
  측 span**이 맞다.
- tts/video 내부 계측은 각 담당자 소유다(경계 원칙의 관측판). 조합 모듈의
  클라이언트 측 span(네트워크 포함)과 각 svc의 서버 측 계측(처리만)의 차이가
  네트워크/큐잉이다 — "tts가 느리다" 분쟁을 이 대조로 감별한다.
- guard 3층의 전문 pass 결과와 truncated 턴은 **trace 태그**로 마킹해 조회
  가능한 클래스로 만든다 — P1 사람 리뷰(annotation queue)와 회귀 fixture
  수집의 입력이다.

### 메트릭

| 지표 | 정의 | 역할 |
| --- | --- | --- |
| `first_sentence_ms` | 유저 발화 → 첫 문장 방출 | LLM 파이프라인 건강. first_audio 악화 시 원인 감별(LLM vs TTS) |
| `first_audio_ms` | 유저 발화 → 첫 audio 이벤트 | **UX 헤드라인. 예산 p95 ≤ 3초** (턴 전체 p95 ≤ 8초) |
| `underrun_margin_ms{seq}` | (문장 1..k의 durationMs 합) − (audio k+1 준비 소요) | 음수 = 문장 사이 끊김 추정. **p5 감시** — 스트리밍이 약속한 "리듬"의 유일한 검증 지표. TTS 응답의 durationMs와 이벤트 타임스탬프만으로 서버 측 계산 가능 |
| `sentence_count` · `truncated_reason` | provider_failure / guard_cut / length_cap | 절단 클래스별 빈도 — 처방이 다르다(재시도 튜닝 / 프롬프트 회귀 / 만연체 점검) |
| `tts_ms{seq}` · `clip_ms{seq}` | 문장당 호출 지연 | 담당자별 SLA 대화의 근거 |
| `degraded_rate` | 강등 턴 비율 | 기존 계획 유지 |
| `guard_fulltext_flags` | 전문 pass가 잡은 위반 | 문장 검사의 구멍 실측 → rolling window·규칙 개정 근거 |
| `assessment_pending_max_age` | 가장 오래된 미처리 잡 나이 | **원인 지표.** 알람 3분 — 워커 전멸·적체 신호(워커의 사실상 헬스체크) |
| `settlement_barrier_wait_ms` | 정산 barrier 실제 대기 시간 | **결과 지표.** "밀림이 유저에게 보였는가" 직접 측정 |
| event loop lag | asyncio 루프 지연 | CPU 포화 감지 → 프로세스 증설 타이밍(§7) |

### 원인/결과 지표 짝 — 4분면 해석

`pending_max_age`(원인) × `barrier_wait_ms`(결과)를 반드시 짝으로 읽는다.
우리 설계는 의도적으로 "밀리되 안 보이게" 만들어져 있기 때문이다:

| pending_max_age | barrier_wait | 해석 | 행동 |
| --- | --- | --- | --- |
| 정상 | ≈0 | 설계 약속 이행 중 | 없음 |
| 상승 | ≈0 | 밀리지만 RESOLVING 우선이 정산을 지키는 중 — **계획된 탄력 동작** | 워커 증설 준비. 알람 소음 아님 |
| 상승 | 상승 | 버퍼 한계 초과, 유저 체감 시작 | 즉시 증설 or quota 재배분(§8) |
| 정상 | 상승 | 전역은 안 밀렸는데 정산만 대기 — 우선순위 로직 버그 or 개별 run의 assessment 반복 실패(FAILED) | 용량이 아니라 **버그/개별 run 진단** — 증설로 해결 안 됨 |

### 대시보드·알람

- 대시보드 1장: 상단 `first_audio_ms` p50/p95(예산선 3초) + underrun margin
  p5(0선) / 중단 `truncated_reason` 스택·`degraded_rate` / 하단
  `tts_ms`·`clip_ms` p95(담당자별)·`pending_max_age`(알람선 3분)·
  `barrier_wait_ms`.
- 알람 2개로 시작: `first_audio_ms` p95 > 3초 지속, `pending_max_age` > 3분.
- `.env`·토큰 등 비밀 값은 로그·trace·artifact에 출력하지 않는다(기존 규칙).

## 11. 승격 경로 (구현 순서 개요 — 상세는 별도 구현 계획)

1. **chat-svc 영속화**: repository port(기존 `ports/repository.py` 패턴) + PostgreSQL
   adapter, `PocRunStore` 상태를 §5 스키마로 이전. in-memory adapter는 테스트용 유지.
   §7·§8의 멀티프로세스·수평 확장은 이 단계 뒤에만 가능하다.
   (2026-08-12 구현 완료 — DDL 편차 D0~D7은 `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`가 정본)
2. **멱등·소유자**: `clientMessageId` 구현, `X-User-Id` 검증.
   (2026-08-12 구현 완료 — NORMAL·FINAL 양 경로 멱등, 소유자 불일치는 존재 은닉 404)
3. **outbox + 워커 분리**: assessment 인라인 호출 제거, chat-worker 엔트리포인트.
   (2026-08-12 구현 완료 — 단 인라인 호출 제거는 부분 이행: `RQC_ASSESSMENT_MODE=enqueue`가
   스펙 경로이고 인라인이 POC 기본값으로 잔존, 완전 제거는 아래 5단계)
4. **emotion 스키마 v2**: 3자 어휘 합의 후 발급(그 전까지 NEUTRAL 고정 배선).
5. **조합 모듈 + 앱 표면**: chat-svc 안에 조합 모듈 신설(내부 DTO 소비 규율,
   §4.3) — 문장 fan-out(tts/video는 계약 stub부터)·강등·장부 필터·계측,
   `/v1/call-sessions` 앱 표면 API.
6. **문장 스트리밍 경로**: 생성 어댑터의 증분 dialogue 파싱, 문장 분리 + 문장
   단위 guard 모듈, SSE endpoint(§4.2·§4.6). CLAUDE.md §9.2의 "클라이언트
   token relay 미구현" 제한을 해소하는 작업이다. 바뀌는 곳은 이 세 곳뿐이고
   도메인·정산·DB 스키마·outbox·워커는 바뀌지 않는다(문장은 전송 단위지 저장
   단위가 아니다 — commit은 여전히 완성 대사 전체).
7. 단계마다 기존 Golden replay·wire 테스트가 통과해야 한다. 도메인·정산 로직은
   이 스펙에서 변경하지 않는다.

## 12. 팀 토론 안건 (합의 필요)

1. emotion 태그 어휘 — chat·tts·video 3자 합의(§4.5).
2. tts-svc/video-svc 계약 초안(§4.4) — 각 담당자 승인. TTS 사다리 B(progressive
   URL)의 `accepted/completed` 생명주기 이벤트와 durationMs 확정 시점 각주 포함.
3. 앱 노출 상태 필드 범위 — 장부 은닉 수준(제품 결정, 로드맵 5단계).
4. 복원 화면에서 과거 턴 오디오·클립 재생 여부(제품) — 필요 시 조합 모듈
   소유 `turn_media` 분리 테이블 신설(§4.3·§5), 불필요하면 텍스트 전용 복원.
5. 앱 SSE 재동기화·이벤트 재전송 규약(앱 담당) — `Last-Event-ID`/`seq` 기반
   복구, 재생 중 턴의 재접속 처리(§4.2·§4.6).

(구 안건 "큐 브로커 선택"은 결정 9 개정(DB 폴링, §6)으로, 구 안건 "gateway
배치"는 결정 8 확정(독립 API 게이트웨이, §1·§2)으로 각각 해소됐다.)

## 13. 이 스펙이 바꾸지 않는 것

- split runtime의 도메인·정산 규칙, 챕터 계약, Golden·평가 체계 전부.
- versioned 자산 불변 규칙, Langfuse 기존 label·dataset.
- 일반 채팅 엔진 설계(별도 스펙), 플랫폼 안전 정책(팀 별도 논의).
