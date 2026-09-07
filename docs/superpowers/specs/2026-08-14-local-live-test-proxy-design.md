# 로컬 Live LLM 테스트 프록시 설계

- 날짜: 2026-08-14
- 상태: 구현 완료. 예시 경로는 `2026-08-31-character-chapter-uid-canonical-identity-design.md` 이전 슬러그 기준(2026-09-07 인덱스 감사).

## 목표

개발자가 브라우저에서 POC 프런트를 열어 Docker `chat-api`와 `chat-worker`, 실제 Gemini provider를
한 흐름으로 검증할 수 있게 한다. 운영의 internal-service 인증 경계를 약화하거나 internal token을
브라우저 번들에 노출하지 않는다.

## 범위

- 개발 서버 전용 Vite `/api` reverse proxy
- 프록시가 붙이는 로컬 테스트 신원과 internal token
- 실제 API를 쓰는 `npm run dev:live` 명령
- 실 Gemini key가 Docker API와 worker에 전달됐는지 확인하는 로컬 실행 문서
- 프록시 설정과 프런트 API base URL의 자동화 검증

운영 Compose, production auth, Platform API/OAuth proxy, mock handler의 제품 행동은 범위 밖이다.

## 아키텍처

```text
Browser (127.0.0.1:5173)
  │  fetch /api/v1/*
  ▼
Vite dev server
  │  rewrites /api → / and injects development-only headers
  │  X-User-Id: local-live-user
  │  X-RQC-Internal-Token: RQC_INTERNAL_AUTH_TOKEN
  ▼
Docker chat-api (127.0.0.1:8010)
  │  enqueue assessment job
  ▼
PostgreSQL ← chat-worker → Gemini
```

`RQC_INTERNAL_AUTH_TOKEN`은 Vite config를 실행하는 Node process의 환경변수에서만 읽는다. 이 값은
`VITE_` 접두사를 쓰지 않으며, 프런트 소스/브라우저 번들/Debug panel에 포함되지 않는다.

## 구성

### Docker

기존 `compose.local.yaml`은 development의 `trusted-header` auth와 `enqueue` assessment mode를 유지한다.
`GEMINI_API_KEY`는 셸 환경에서 Docker Compose에 전달한다. 키가 없으면 Compose의 기존 placeholder가
들어가고, 실제 generation은 provider authentication failure로 끝난다.

`RQC_INTERNAL_AUTH_TOKEN`은 Compose와 Vite 모두 같은 셸 환경에서 읽는다. 로컬 기본값
`local-chat-token`은 개발 전용이며 production 설정으로 사용하지 않는다.

### Frontend

새 `dev:live` script는 다음 환경으로 Vite를 실행한다.

```text
VITE_API_MODE=live
VITE_API_BASE_URL=/api
```

Vite config는 `VITE_API_BASE_URL=/api`일 때만 `/api` proxy를 활성화한다. proxy target은
`RQC_LOCAL_API_PROXY_TARGET` 또는 `http://127.0.0.1:8010`이고 `/api` prefix를 제거한다. Proxy는
`RQC_LOCAL_LIVE_USER_ID` 또는 `local-live-user`와 `RQC_INTERNAL_AUTH_TOKEN` 또는
`local-chat-token`을 headers에 추가한다.

기존 `dev`는 현재처럼 caller가 제공한 `VITE_*` 값을 사용한다. `VITE_API_MODE=mock`은 proxy 없이
in-memory mock handler를 사용한다.

## 성공 기준

1. `GEMINI_API_KEY`와 선택적 `RQC_INTERNAL_AUTH_TOKEN`을 export한 뒤 Docker API/worker를 올린다.
2. `npm run dev:live`가 `http://127.0.0.1:5173`에서 실행된다.
3. Browser request `/api/v1/characters`가 CORS preflight 없이 local identity와 internal token을 붙여
   API에서 200을 받는다.
4. 챕터 session 생성, 메시지 한 턴, worker assessment 처리, finalize가 실제 Gemini 호출을 거쳐
   완료된다.
5. Vite의 public module output에 `RQC_INTERNAL_AUTH_TOKEN` 값이 나타나지 않는다.
6. production Compose/API auth behavior는 변경하지 않는다.

## 오류 처리

- Docker API가 없으면 Vite proxy는 browser에 5xx를 반환하며, 프런트의 기존 error banner가 표시한다.
- Gemini key가 누락되거나 invalid이면 API/worker의 기존 provider failure/retry 정책을 사용한다.
- `RQC_INTERNAL_AUTH_TOKEN`이 Vite와 Docker에서 다르면 API는 401을 반환한다. 실행 문서에 두 process가
  같은 환경변수를 공유하도록 명시한다.

## 검증

- Vite config unit test: `/api` base에서 prefix rewrite와 두 internal headers를 검증한다.
- Vite config unit test: mock mode 또는 non-`/api` base에서는 proxy가 활성화되지 않음을 검증한다.
- `npm run build`, frontend lint, backend relevant API/auth tests를 실행한다.
- Docker health 확인 후 browser 또는 curl을 통해 `/api/v1/characters`와 session 생성까지 확인한다.
- 실제 provider call은 사용자가 제공한 key로 한 번의 메시지와 worker job 완료를 확인한다.
