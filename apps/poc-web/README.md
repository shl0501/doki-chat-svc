# Relationship Quest — Frontend Pipeline POC

## 실행

```bash
# 터미널 1 — API (커널 + stub 대사, 포트 8010)
cd ../..
uv run uvicorn relationship_quest_chat.adapters.http.app:app --port 8010

# 터미널 2 — Web
cd apps/poc-web
cp .env.example .env   # 필요 시
npm install
npm run dev
```

- UI: http://127.0.0.1:5173  
- API: http://127.0.0.1:8010/health  

## 로컬 실서비스 LLM 검증

`dev:live`는 브라우저에서 `/api`만 사용하고, Vite 개발 서버가 로컬
`chat-api`로 요청을 프록시합니다. 인증 헤더는 Vite의 Node 프로세스에서만
추가되므로 브라우저 번들에 포함되지 않습니다.

```bash
export GEMINI_API_KEY='set-in-your-shell'
export RQC_INTERNAL_AUTH_TOKEN=local-chat-token
docker compose -f compose.yaml -f compose.local.yaml up -d --force-recreate chat-api chat-worker
cd apps/poc-web && npm run dev:live
curl --fail http://127.0.0.1:5173/api/v1/characters
```

`GEMINI_API_KEY`와 `RQC_INTERNAL_AUTH_TOKEN`은 셸에서만 export하고 `.env`에
복사하지 않습니다. 공개 클라이언트 환경값은 아래 값만 사용합니다.

```dotenv
VITE_API_MODE=live
VITE_API_BASE_URL=/api
RQC_LOCAL_API_PROXY_TARGET=http://127.0.0.1:8010
RQC_LOCAL_LIVE_USER_ID=local-live-user
```

반복 가능한 E2E 점검 목록:

1. `docker compose -f compose.yaml -f compose.local.yaml ps`에서 세 컨테이너가 모두 healthy인지 확인합니다.
2. 위 `curl`로 character catalog가 Vite를 거쳐 반환되는지 확인합니다.
3. 브라우저에서 실제 메시지 하나를 보내고 worker job이 `DONE`에 도달하는지 확인합니다.
4. 여정을 finalize하여 terminal outcome이 반환되는지 확인합니다.
5. 빌드 산출물과 브라우저 공개 환경에 `local-chat-token`이 없는지 확인합니다.

## 모드

| `VITE_API_MODE` | 설명 |
|-----------------|------|
| `live` (기본) | POC API → `SplitChapterRuntime` + 합성 assessment |
| `mock` | 브라우저 내 mock (API 불필요) |

## 빠른 PASS 테스트 (ch1)

4턴 정도 대화 후:

```text
다음 주 일요일 낮에 같이 뮤지컬 보러 가실래요?
```

또는 mock 모드에서 `/pass` `/hold` `/fail`.

## 문서

- `docs/product/poc-frontend-pipeline-prd.md`
- `docs/product/poc-frontend-implementation-spec.md`
