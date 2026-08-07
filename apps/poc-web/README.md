# Relationship Quest — Frontend Pipeline POC

## 실행

```bash
# 터미널 1 — API (커널 + stub 대사, 포트 8010)
cd ../..
uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010

# 터미널 2 — Web
cd apps/poc-web
cp .env.example .env   # 필요 시
npm install
npm run dev
```

- UI: http://127.0.0.1:5173  
- API: http://127.0.0.1:8010/health  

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
