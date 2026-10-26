# Relationship Quest Chat — 작업 진입점

chat-svc(`relationship-quest-chat`)다. Platform API 뒤에서 도는 내부 서비스로, 챕터 대화 대사 생성·관계
정산·턴 출력을 맡는다. 브라우저가 직접 부르는 API가 아니다.

## 먼저 볼 것

- **현행 동작·제품 결정·파이프라인·함정: `docs/agents/current-state.md`**
- 결정 인덱스 — 무엇이 정본이고 무엇이 대체됐는지: `docs/superpowers/specs/README.md`
- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- 내부 API 계약: `docs/deployment/chat-svc-internal-api.md`
- 테스트 배치·게이트 규칙: `tests/README.md`

## 지키는 규칙

- versioned asset(persona·prompt frame·bundle·챕터 정의·model config·rule set)을 제자리에서 고치지
  않는다. revision을 새로 만든다.
- 콘텐츠 언어 revision은 ko만 무접미(기존 그대로), 다른 언어는 `<base>-<locale>-v<N>`/`-r<N>`의 새 revision으로 만든다.
- 프롬프트 체인 재발급은 `uv run python -m scripts.db_ops.content_release bump`로만 한다. 저작
  가이드는 `docs/content/prompt-authoring-guide.md`.
- 서빙 wire를 바꾸는 변경은 `uv run python scripts/freeze_served_wire.py` 재생성 diff를 포함한다.
- 릴리스 순서는 migrate → serve다. `uv run alembic upgrade head`(현행 head
  `0029_generation_text_fingerprint`) 뒤 API·worker를 올린다.
- PostgreSQL 테스트는 게이트가 만드는 disposable DB에서만 돌린다. dev/stage DB를 fixture에 연결하지
  않는다.
- 평가·judge·Golden은 Backoffice `eval-svc` 소유다. 이 저장소에서 찾지 않는다.
- `.env` 키를 로그·산출물·대화에 출력하지 않는다.
- destructive Git 명령을 쓰지 않고, commit/push는 명시 요청 시에만 한다.
- 문서는 한국어 산문 + English identifier로 쓴다(코드·경로·enum은 원형 유지). 커밋 메시지는
  `.gitmessage` 템플릿을 따르고 `[왜]`를 채운다.

## 실행

```bash
scripts/gate_all.sh          # 서빙 게이트: ruff + 결정론 canary + 비-PG 테스트
scripts/gate_postgres.sh     # 격리 rqc_test_* DB. RQC_PG_TEST_ADMIN_URL 필요
```

문서 읽기 순서와 함정 목록은 `docs/agents/current-state.md`에 있다. 이 파일과 `AGENTS.md`는 같은
진입점이며 내용이 바뀌면 함께 고친다.
