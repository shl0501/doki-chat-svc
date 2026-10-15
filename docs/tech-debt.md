# chat-svc 기술 부채 대장

조사일 2026-09-05, HEAD `e5db34c`. 소스·저장소 위생·테스트/마이그레이션/툴링 세 갈래로 전체를 훑은 결과다.
코드 자체는 깨끗하다 — TODO/FIXME 0건, `__all__` 전부 유효, Alembic 체인 단일 head, `__pycache__`
추적 0건. 남은 것은 리팩터(hex 정렬·프롬프트 분리·playthrough 걷어내기·presentation 워커/VOD 퇴역·
turn 0 오프닝 이관) 뒤의 잔재다. 항목마다 근거 경로를 적었으니 처리할 때 다시 조사하지 않아도 된다.

상태는 `미착수` / `진행` / `완료(커밋)` 으로 갱신한다. 처리한 항목은 지우지 말고 완료 표시만 한다 —
같은 판단을 두 번 하지 않기 위해서다.

## A. 안전 삭제 — 참조 0건 확인됨

| # | 대상 | 조치 | 근거 | 상태 |
|---|---|---|---|---|
| A1 | `src/relationship_quest_chat/presentation_worker/` | 디렉터리 삭제 (git 미추적, `__pycache__` 만 남음) | `.py` 0개 | 미착수 |
| A2 | `src/relationship_quest_chat/adapters/llm/role_clients.py:39` `USER_FINAL_MODEL_CONFIG_VERSION` | 한 줄 삭제. 35-38 형제 3개는 `application/run_support.py:12-14` 와 eval 이 쓰므로 유지 | 저장소 전체 소비자 0 | 미착수 |
| A3 | `src/relationship_quest_chat/ports/author.py:60-71` `StreamingStructuredAuthorClient` | 클래스 삭제 | 저장소 전체에서 정의 1회뿐. `TextStreamingAuthorClient` 와 혼동 주의(그쪽은 살아있음) | 미착수 |
| A4 | `outputs/019fe2e4-8cbd-7a40-bef6-dcd179d03174/` | `git rm -r` (xlsx 576KB + `workbook-build/*.mjs`) | 참조 0. 에이전트 세션 산출물 | 미착수 |
| A5 | `.superpowers/sdd/**` 6개 | `git rm -r --cached .superpowers` | `.gitignore:31` 이 ignore 하는데 index 에 남아 있음 (`git ls-files -i -c --exclude-standard`) | 미착수 |
| A6 | `scripts/build_meeting_context_golden_v4.py` | `git rm` | 참조 0 (`docs/evaluations/meeting-context-golden-v4-plan.md` 도 이름을 안 부름) | 미착수 |
| A7 | `apps/poc-web/src/assets/{react.svg,vite.svg,hero.png}`, `apps/poc-web/public/icons.svg` | `git rm` | ts/tsx/css/html 참조 0. `public/favicon.svg` 만 `index.html:5` 가 씀 → 유지 | 미착수 |
| A8 | `.gitignore` 죽은 규칙 | `dist/`, `build/`, `evaluation-runs/`, `_workspace/pdf-five-character-live-*/` 4줄 삭제. `tmp/`·`docs/research/`·worktree 2줄은 주석에 의도(제3자 자료·사고 방지)가 있는 예방 규칙 → 유지 | 매칭 경로 없음 | 미착수 |
| A9 | `_workspace/persona-voice-test/` (추적 32개) | **이동**: `git mv` → `docs/character-authoring/persona-voice-test-20260825/`. 이동본의 `live_voice_test.py` 는 `moon-haewon-integration-validation/scripts/live_voice_test.py` 와 바이트 동일 → 삭제. `pyproject.toml [tool.ruff] extend-exclude` 에 새 경로 추가. 그 뒤 `.gitignore` 에 `_workspace/` 추가 | 삭제 불가 이유: `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/first-date-live-report-r8.md:48`, `docs/character-authoring/moon-haewon-integration-validation/README.md:34` 가 이 JSON 을 원자료로 가리킴. `_workspace` 디렉터리 관례 자체는 `compose.yaml:169` 와 `docs/runbooks/local-admin-api.md:83-200` 이 `_workspace/artifacts` 로 쓰므로 살린다 | 미착수 |

## B. 문서·설정 드리프트 — 제자리 수정

### B1. VOD 퇴역 잔재

코드·`compose.yaml`·`deploy/roles.yaml`·`scripts/` 에는 VOD 가 0건이다 (퇴역 커밋 `62e9654`). 문서와 그 문서를 pin 한 테스트만 남았다.

| 파일 | 수정 | 상태 |
|---|---|---|
| `docs/deployment/chat-svc-outbound-internal-api.md` | 3-4 audience 의 "video-svc" → api-svc; 7-15 intro "TTS and VOD" → TTS 만, 끝에 "turn-result-delivery-worker 가 api-svc 를 부르는 유일한 프로세스" 추가; 27행 `{RQC_VOD_BASE_URL}/v1/render` 제거; 35-36 bullet 의 vod-svc 인증을 api-svc 인증(`X-RQC-Internal-Token` = `RQC_API_SVC_INTERNAL_TOKEN`, fallback `RQC_INTERNAL_AUTH_TOKEN`)으로 대체; 44행 `vod-svc | render` 카탈로그 행 삭제(`adapters/outbound/catalog.py:90` `OUTBOUND_INTERNAL_APIS` 는 TTS·api-svc 2개뿐); 173-196 `## POST /v1/render` 절 삭제; 259-261 `RQC_VOD_*` 3행 삭제; 268-271 마무리 문단의 VOD 문장 제거 | 미착수 |
| `docs/deployment/chat-svc-docker.md:108` | `` `RQC_TTS_BASE_URL`, `RQC_VOD_BASE_URL`을 `` → `` `RQC_TTS_BASE_URL`을 `` | 미착수 |
| `docs/runbooks/chat-svc-deploy-rollback.md:40,54` | `/RQC_VOD_BASE_URL`·"TTS/VOD" → TTS 만. 54행 끝 "TTS/media를 검증 범위…" 는 유지(테스트는 `"TTS/media 0"` 리터럴만 금지) | 미착수 |
| `src/relationship_quest_chat/adapters/outbound/__init__.py:1` | "(TTS / VOD)" → tts-svc·api-svc | 미착수 |
| `src/relationship_quest_chat/config.py:330` | "VOD 자격" → "LLM·TTS 자격" | 미착수 |
| `tests/operations/test_contract_docs.py`(옛 2326-2327행) | `assert "RQC_VOD_BASE_URL" not in deploy`, `assert "external TTS" in deploy` | 미착수 |
| `tests/test_admin_deployment_contract.py:189-190` | `isdisjoint` 집합에서 `RQC_VOD_*` 2항목 삭제 | 미착수 |
| `tests/integration/worker/test_chat_generation_worker.py`(옛 310-312행) | 가짜 Settings 의 `vod_*` 3속성 삭제 (`test_runtime_config.py:452` 가 이미 `RuntimeSettings` 에 `vod_base_url` 없음을 단언) | 미착수 |
| `tests/adapters/outbound/test_internal_tts.py` (문서 대조 테스트는 `7d224df2` 에서 삭제됨 — 가드를 넣을 자리가 없어졌으니 코드 카탈로그 쪽 검사로 다시 설계) | 드리프트 가드 추가: `assert "/v1/render" not in text and "RQC_VOD" not in text`, `for api in OUTBOUND_INTERNAL_APIS: assert f"| {api.service} | {api.operation} |" in text`. 이게 있었으면 카탈로그 행 드리프트를 잡았다 | 미착수 |

건드리지 않는다: `chat-svc-docker.md:195-212`, `chat-svc-deploy-rollback.md:604-640` 의 presentation 워커 제거 절차 — `test_operator_docs_pin_presentation_worker_retirement_order` 가 pin 한 전환 문서다.

후속(같이 고칠 때만): `docs/deployment/chat-svc-internal-api.md:612,732` + `.html:122,140`, `platform-api-chat-contract.md:276`, `chat-svc-admin-content-api.md:29` 의 "VOD 예산/자격 불필요" — 참이지만 퇴역 서비스명. md·html 을 함께 고쳐야 한다.

### B2. `.env.chat.example` 정합

파일은 "production-shaped" 라 주장하지만 `compose.yaml` 이 배선하고 `config.py:186-256` 이 읽는 admin·content publish·turn-result-delivery 변수 13개가 빠져 있다. 이 파일을 읽거나 compose 와 대조하는 테스트는 없다.

근거: `config.py` `_validate_deployed_runtime`/`validate_api`(prod·dev 공통 필수 입력 검사), `:326-348` terminal-delivery(`RQC_API_SVC_BASE_URL` 필수), `:350-399` admin(admin+content DSN, `RQC_ADMIN_AUTH_TOKEN`≠internal, `RQC_CONTENT_ARTIFACT_ROOT`, `RQC_DEPLOY_ENV`), `:258-262`(`RQC_CONTENT_CONTROL_TOKEN`≠internal).

| 위치 | 추가/수정 | 상태 |
|---|---|---|
| 1행 헤더 | "production-shaped configuration **for compose.yaml**. AWS deploys use per-role SSM env profiles (`deploy/roles.yaml`)" | 미착수 |
| 31행 뒤 | ~~`RQC_TEXT_ONLY_BETA=true` + production 에서 강제되는 이유 주석~~ — 2026-10-15 강제 폐지, 기본 false 인 독립 스위치라 적을 것 없음 | 해당 없음 |
| 44행 뒤 | `# RQC_CONTENT_CONTROL_TOKEN=`(선택, internal 과 달라야 함) · `RQC_CONTENT_ARTIFACT_ROOT` 는 compose 가 컨테이너 경로로 고정하므로 주석만 · `RQC_CONTENT_SOURCE_COMMIT`/`RQC_CONTENT_PUBLISHED_BY`(publish job) · admin 블록 `RQC_ADMIN_AUTH_TOKEN`, `RQC_DEPLOY_ENV=production`, `RQC_ADMIN_BOOTSTRAP_OWNER_ID`(첫 부팅만), host/port 는 compose 고정이라 주석 | 미착수 |
| 파일 끝 | turn-result-delivery 블록: `RQC_API_SVC_BASE_URL=http://api:8000`, `# RQC_API_SVC_INTERNAL_TOKEN=`, `RQC_API_SVC_TIMEOUT_SECONDS=10`, `RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT=4`, `RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS=60` | 미착수 |
| 73행 | "Optional outbound TTS" 주석에 "chat-api 와 retained generation-worker 가 읽는다" 한 줄 | 미착수 |

메모: 로컬 `.env`(untracked) 의 `RQC_ASSESSMENT_MODE=inline` 은 코드가 읽지 않는 죽은 키다. `RQC_LOCAL_USER_ID` 는 `adapters/http/app.py:548,610` 이 `RuntimeSettings` 를 거치지 않고 `os.environ` 을 직독한다.

### B3. 어긋난 참조

| 대상 | 수정 | 상태 |
|---|---|---|
| `apps/poc-web/tsconfig.app.json:26-30` | 주석 + `exclude` 삭제. vitest ^4.1.10 이 devDependency 에 있고 `test` 스크립트가 있다. 세 테스트 파일 모두 `from 'vitest'` 명시 import 라 `types` 추가 불필요 | 미착수 |
| (구) `CLAUDE.md` §9-19 | "poc-web 에 테스트 러너가 없다" → vitest 있음, `npm test` 가 돈다, CI 배선은 아직(별도 작업) | 완료(2026-09-07 현행화; 2026-09-18 CLAUDE.md 개편으로 구 §소멸) |
| (구) `CLAUDE.md` | `migrations/versions/0001_chat_schema.py` → `0001_initial_schema.py` | 완료(2026-09-07 현행화; 2026-09-18 CLAUDE.md 개편으로 구 §소멸) |
| `README.md:540-542` | 현행 pin 기준: `first-meeting-cafe-han-musical-v8.json` 을 고치지 말고 `…-v9` 를 만든 뒤 새 `han-seoyun-quest-v11` 이 pin (현재 `han-seoyun-quest-v10.json:14` 가 v8 pin) | 미착수 |
| `tests/conftest.py:132-134` | "until 0005 moves them" — 0005 는 없다. 사실만 남긴다 | 미착수 |
| `tests/integration/journey/test_chapter_catalog.py:4` | `tests/test_content_runtime_definitions.py` 참조 삭제(파일 없음) | 완료(`6eede861`) |
| `tests/application/test_chapter_runtime.py`(옛 626행) | `tests/test_first_date_replay.py` → `packages/relationship-quest-eval/tests/test_first_date_replay.py` | 미착수 |
| `tests/integration/journey/test_live_generation.py:8` | `tests/test_poc_generation.py` 참조 문장 삭제(파일 없음) | 미착수 |
| `tests/integration/journey/test_live_play_acceptance.py:5` | `tests/test_split_chapter_live.py` → `packages/relationship-quest-eval/tests/test_split_chapter_live.py` | 미착수 |
| `CLAUDE.md` | 95KB 현행 문서 → 39줄 진입점. 현행 동작·함정은 `docs/agents/current-state.md`, 역사 서술은 결정 인덱스로 이동 | 완료(2026-09-18, 미커밋) |

## C. 구조 개선 — 동작 불변, 소규모

| # | 대상 | 내용 | 상태 |
|---|---|---|---|
| C1 | `_now()` 3중복 (`adapters/http/admin_main.py:48`, `adapters/outbound/api_svc.py:151`, `application/admin/drafts.py:48`), `_id()` 2중복 (`admin_main.py:51`, `drafts.py:51`) | 하나로 모은다. `terminal_delivery_worker/loop.py:44` 의 주입 가능한 기본값 패턴이 더 낫다 | 미착수 |
| C2 | 저장소 루트 `Path(__file__).resolve().parents[4]` 3곳 (`adapters/http/service.py:53`, `adapters/llm/role_clients.py:33`, `adapters/content/chapter_files.py:15`) | 마커 스캔 헬퍼 1개. eval 의 `packages/relationship-quest-eval/src/relationship_quest_eval/paths.py:29-46` 이 모범이지만 서빙은 eval 을 import 못 하므로 서빙 쪽에 새로 둔다 | 미착수 |
| C3 | `tests/` 루트의 비-`test_` 헬퍼 4개 (`chapter_unlock.py`, `content_contracts.py`(importer 51), `content_fixtures.py`, `free_chat_contracts.py`) | `tests/support/` 로 이동, importer 경로 갱신 | 완료(`286f449a`) |
| C4 | `pyproject.toml [tool.pytest.ini_options]` | `addopts = "--strict-markers"` 추가. 지금은 오타 마커가 조용히 no-op | 완료(`286f449a`) |
| C5 | `scripts/gate_serving.sh` 두 번째 pytest | `-m "not pg"` 추가. pg 스위트가 CI 에서 두 번 수집된다(serving 에서 skip, postgres 게이트에서 실행) | 완료(`be000200`) |
| C6 | `.gitmessage` | `git config commit.template` 미설정, 참조 0. README 셋업 절에 한 줄 넣거나 삭제 | 미착수 |
| C7 | `pyproject.toml [project.scripts]` | `relationship-quest-poc-api` 는 `relationship-quest-chat-api` 와 같은 진입점. `relationship-quest-terminal-delivery-worker` 는 `turn-result-delivery-worker` 의 rename 브리지(`f803bf0`) — 배포 레포가 어느 이름을 쓰는지 확인 뒤 정리 | 미착수 |
| C8 | `uv.lock` | 2026-08-27 이후 `pyproject.toml` 변경은 `[project.scripts]` 뿐이라 의존성 차이 없음. 진입점 바꿀 때 lock 을 재생성하지 않는 습관만 기록 | 참고 |

## D. 제품 판단 필요 — 결정 뒤 실행

| # | 대상 | 선택지 | 상태 |
|---|---|---|---|
| D1 | `domain/chapter/module_registry.py`(~125줄), `domain/chapter/contract.py` 의 `first_meeting_contract()`·`first_date_contract()`·`some_date_contract()` 빌더 | `application/chapter_progression.py` 는 `dd608f7d` 에서 이미 삭제됨. 남은 registry·빌더는 `src/` 호출자 0(주석 2줄뿐, 2026-09-10 재확인). 테스트 12개 파일이 빌더를 `ChapterContract` 공급원으로 쓰는데, 아카이브 한서윤 정의(`tests.content_contracts.chapter_contract(ARCHIVED_HAN_QUEST_REVISION, key)`)가 게이트 값·초기 상태·자산 리비전까지 동일하므로 그것으로 교체 가능 | **결정: 삭제**(2026-09-10, 테스트 리팩터 1단계) |
| D2 | `domain/chapter/judge.py` `ChapterJudge`(347줄) | 서빙 호출자 0. eval 의 `chapter_live.py:436`, `legacy/replay.py:78` 만 사용. `domain/chapter/__init__.py:3,15` re-export → eval 로 이동 or 공유 커널로 유지 | 미결 |
| D3 | `outputs/*.md` 9개 | `tests/operations/test_contract_docs.py`(옛 2319행) 가 `track-a-limited-beta-readiness-20260824.md` 를 evidence 로 읽음 → pin 경로 갱신 후 `docs/evaluations/` 로 이동 or 유지 | 미결 |
| D4 | `docs/superpowers/` 133개 | SDD 프로세스 산출물. test pin 1개(`specs/2026-08-24-limited-beta-readiness-track-a-design.md`) 빼고 아카이브 → `docs/archive/` or 유지 | 미결 |
| D5 | `apps/poc-web` | CI·compose·uv workspace 어디에도 배선 없음. vitest 테스트 3개가 한 번도 CI 에서 안 돌았다 → `backend.yml` 에 npm job 추가 or `_workspace/` 격하 or 유지 | 미결 |
| D6 | `scripts/gate_evaluation.sh` | CI 미호출 → eval 패키지 테스트 70개(약 20,000줄)가 rot 에 무방비. 수동 레인으로 둘 거면 `backend.yml` 에 주석으로 명시 | 소멸(`4b3a84ed` 평가 소유권 Backoffice 이전으로 스크립트·패키지 삭제) |
| D7 | `scripts/scaffold_character.py` | 파일명 참조 0. README `### 캐릭터 만들기` 는 절차를 손으로 서술 → 배선 or 삭제 | 미결 |
| D8 | `domain/chapter/snapshot.py:65` `template: CoreChapterTemplate` | `adapters/storage/chapter_serde.py:161` 이 항상 `bootstrap()` 만 허용 → 필드 제거는 `chapter_runtime.py:55`, `judge.py`, `settlement.py:291` 을 건드리는 별도 작업 | 미결 |
| D9 | `RQC_TEXT_ONLY_BETA` | ~~`config.py` 가 production 에서 true 강제 → TTS 경로가 production 에서 실행 불가, canary 는 `RQC_TTS_BASE_URL` 이 있으면 거부~~ — **2026-10-15 해결**: `RQC_ENV` 가 다른 설정을 강제하는 규칙을 전부 뗐다(text-only·auth mode·CORS). 스위치는 기본 false 인 독립 설정, 배포 환경 API 는 `RQC_TTS_BASE_URL` 을 필수 입력으로 요구, canary 의 두 거부 삭제. 계기: prod 첫 배포에서 통화 턴 전부 `422 TTS_DISABLED` | 해결 |

## E. 테스트 검증력 — 스키마 형태 조회를 동작 검증으로

조사일 2026-09-06, HEAD `5ca7654`. 계기: `tests/test_fresh_migration_path.py` 를 읽다가 "마이그레이션에 X 라고 쓰고
테스트에도 X 라고 쓴" 형태 대조 테스트가 다수임을 확인했다. 이런 테스트는 작성자가 같은 값을 두 번 적을 뿐이라
새 결함을 발견하지 못하고, 스키마를 정당하게 바꿀 때 세 곳(마이그레이션·`schema.py`·테스트)을 고치는 마찰만 남긴다.

**원칙.** 테스트는 "무엇을 실행해서 어떤 결과가 나오는가"를 본다. 스키마 제약은 그 제약을 **위반하는 행을 넣어 거부되는지**로
검증한다. 마이그레이션과 `schema.py` 의 드리프트는 `alembic.autogenerate.compare_metadata` 1개로 자동 감지한다.
제약 **이름**은 코드가 그 이름에 의존할 때만 단언한다(현재 `adapters/storage/postgres/repository.py:101`
`OPEN_RUN_CONSTRAINT = "uq_chapter_runs_open"` 하나뿐). 예외 하나: 동작 테스트가 **어느 제약이 발화했는지 식별**하려고
`diag.constraint_name` 을 보는 것(한 표에 CHECK 가 여럿일 때, FK 위반이 어느 FK 인지)은 형태가 아니라 규칙 식별이라 남긴다.

**compare_metadata 가 보지 못하는 것(2026-09-06 뮤테이션으로 확인).** CHECK 제약, FK `ondelete`, partial index 의
`postgresql_where` 술어. 인덱스 컬럼 순서는 잡는다. 따라서 술어·CHECK 가 규칙인 곳(`uq_chapter_runs_open`,
`uq_terminal_delivery_running_user`, `uq_admin_role_bindings_active`, admin CHECK 가족)만 위반 행 테스트로 따로 든다.

**범위.** pg 레인만이 아니라 **`tests/` 전체(서빙 1060여 개 + pg) 를 전수조사**한다. 아래 후보는 inspector·카탈로그
조회(`sa.inspect`, `get_indexes`, `pg_get_indexdef`, `information_schema`, `alembic_version`) grep 으로 잡힌 것이라 상한이
아니다 — 문서 리터럴 pin(`test_chat_svc_contract_docs.py` 68개, 2,308줄), 상수 값 재진술, dict 모양 대조 같은 비-DB
"고정값 복사" 테스트도 같은 기준으로 분류한다. 조사 결과는 이 절에 파일별 행으로 추가하고, 그 전에는 리팩터를 시작하지 않는다.

**분류 기준.** 테스트 하나마다 셋 중 하나로 표시한다.
- `동작`: 입력을 넣고 결과·거부·변환을 본다 → 유지.
- `형태`: 존재·이름·컬럼 순서·타입을 읽어 리터럴과 대조한다 → `compare_metadata` 로 흡수 or 동작 테스트로 승격 or 삭제.
- `정책`: 특정 경로가 막혀 있음을 본다(예: 0002 아래 downgrade 금지) → 유지.

| # | 대상 | 조사 결과·처리안 | 상태 |
|---|---|---|---|
| E1 | `tests/` 전체 전수조사 | 2026-09-10 조사·실행 완료 — 결과는 아래 "E1 조사 결과" 절. 커밋: D1 삭제 `6eede861`, support 프렙 `286f449a`, 헬퍼 승격 `49ceaf79`, fake 통합 `ee6a4c0c`, 하드코딩 `7d74f320`, 삭제 `7d224df2`, 트리 이동 `d13a946d`, 테스트 레이어 가드 `a65e9977`. 절 안의 옛 경로는 이동 전 이름이다 | 완료(2026-09-10) |
| E2 | `tests/test_fresh_migration_path.py` | `형태` 5 삭제(`..._creates_only_the_aggregate_content_shape`, `..._has_canonical_runtime_identity_and_lineage`, `..._installs_release_lookup_and_snapshot_membership_keys`, `..._stamps_the_current_head_revision`, `..._installs_ordered_terminal_delivery_constraints`) → **`test_head_schema_matches_metadata_and_is_the_single_head` 1개**(빈 DB→head 뒤 세 MetaData 를 `Table.to_metadata` 로 합쳐 `compare_metadata` diff 가 빈 리스트 + 단일 head stamp 단언). 세 MetaData 를 합치는 이유: `run_content_snapshots` 가 `content.release_*` 를 문자열 FK 로 가리켜 다른 MetaData 면 Alembic FK 서명이 `NoReferencedTableError`. `pg_engine` 은 `search_path` 리스너 탓에 default schema 가 `runtime` 이 되어 못 쓴다 → `fresh_database`. `동작` 2·`정책` 2 유지. 승격 1: `uq_terminal_delivery_running_user` → `test_ordered_terminal_delivery_postgres.py::test_database_allows_one_running_delivery_per_user`. 유지한 `..._normalizes_legacy_rows_and_downgrades` 안에 0003 인덱스·CHECK 존재/부재를 inspector 로 보는 블록이 남아 있다(왕복 역연산의 일부라 이번엔 두었다) | 완료 2026-09-06 |
| E3 | `tests/test_chat_schema_migration.py` | `형태` 7 삭제(원래 `동작` 으로 적었던 `test_open_run_uniqueness_is_scoped_to_owner_and_character`·`test_settlements_schema_is_binary` 도 행을 쓰지 않는 inspector 조회라 형태였다). `동작` 1 유지(`..._accepts_abandoned_and_rejects_aborted`) + 승격 1: `test_one_open_run_per_owner_and_character_including_resolving`(RESOLVING run 위에 같은 소유자×캐릭터 INSERT 거부, 다른 캐릭터 허용, COMPLETED 뒤 재개; `OPEN_RUN_CONSTRAINT` 이름 단언은 코드 의존이라 유지). TURN/PASS/RESOLVING 값은 postgres 계약 스위트가 실제로 쓴다. 수용한 손실: `ck_settlements_outcome` 의 HOLD 거부(도메인 enum 에 HOLD 없음) | 완료 2026-09-06 |
| E4 | `tests/test_admin_schema_migration.py` | **파일 삭제**. 7개 중 6개가 형태였다(원래 `동작` 으로 적었던 `..._enforces_active_role_and_terminal_review_uniqueness`·`..._enforces_lowercase_sha256`·`..._bounds_persisted_identifiers_and_codes` 도 `pg_get_constraintdef` 부분 문자열 대조). 마지막 `..._single_baseline_downgrade_and_reupgrade_restores_admin_schema` 는 세션 공유 DB 의 리비전을 건드리는 유일한 테스트였고 0006 뒤 `stamp(0001)→downgrade(base)` 가 죽으면서 뒤 6개 테스트를 무너뜨렸다(CI run 33987519155) — 같은 정책은 E2 의 `fresh_database` 테스트 2개가 격리해서 본다. 승격(`test_admin_postgres_repository.py`): CHECK 가족별 표본 5건(`test_admin_check_constraints_reject_violating_rows` — 고정 어휘 2·식별자 길이·소문자 sha256·상관 id 길이, `CheckViolation` + 이름), `..._principal_with_bindings_cannot_be_deleted`(`ondelete=RESTRICT` → `ForeignKeyViolation`), `..._role_binding_uniqueness_applies_only_while_active`(partial unique 술어). `uq_admin_draft_reviews_version` 은 `..._enforces_one_terminal_review_per_version` 이 이미 동작으로 본다. 수용한 손실: CHECK 23건 중 표본 외 18건(API·도메인 검증 뒤의 방어층, 마이그레이션은 append-only) | 완료 2026-09-06 |
| E5 | `tests/test_inline_generation_migration_postgres.py` | **파일 삭제**. compare_metadata 흡수. `execution_mode=INLINE` 은 `test_inline_generation_postgres_integration.py` 가 실제로 쓴다 | 완료 2026-09-06 |
| E6 | `tests/test_split_run_repository_postgres.py` | `test_open_run_index_predicate_pins_active_and_resolving` 삭제 → E3 승격 테스트가 술어를 위반 행으로 본다. repository 경로(`create_run`→`OpenRunExists`)는 `test_split_run_repository_contract.py::test_a_resolving_run_also_blocks_a_new_run_in_the_session`(postgres 파라미터)이 이미 덮는다 | 완료 2026-09-06 |
| E7 | 제약 이름 리터럴 정리 | pg 레인: 삭제 파일과 함께 소멸. 남은 것은 (a) 규칙 식별용 `diag.constraint_name`(원칙의 예외: `OPEN_RUN_CONSTRAINT`, `fk_run_content_snapshots_*_membership`, admin CHECK 표본 5), (b) E2 가 남긴 `..._normalizes_legacy_rows_and_downgrades` 안의 0003 인덱스·CHECK 이름 9회. 서빙 레인 `tests/test_content_schema.py`(6개) 는 `content_schema.py` 메타데이터의 pk/uq/fk/ck 이름 40여 개를 리터럴로 재진술하는 순수 형태 — `be000200` 이 파일째 삭제했다 | 완료(pg 2026-09-06 `861e4d8`, 서빙 `be000200`) |

### E1 조사 결과 (2026-09-10, HEAD `be000200`)

`tests/` 205개 `test_*.py`(62,974줄) + `support/` 16 + `capacity/` 20 + 루트 헬퍼 4개를 import 집계·AST·grep 으로 전수 조사했다.
`be000200` 이 스키마·문서 문구 재진술 129개를 이미 지운 뒤라, 남은 **형태·부재·문구 pin** 은 아래가 전부다. 실행은 9단계 커밋으로
나눈다(D1 삭제 → 프렙 → support 승격 → fake 통합 → 하드코딩 → 삭제 → `git mv` → 테스트 레이어 가드 → 문서). 각 단계 커밋이 이 절의 상태를 갱신한다.

**삭제(형태·부재·문구 pin, 또는 프로덕션 호출자 0 코드의 전용 테스트)**

| 대상 | 분류 | 근거 |
|---|---|---|
| `tests/test_chapter_module_registry.py` 전체, `tests/test_chapter_contract.py` 의 빌더 검증 6개, `tests/test_poc_api_service.py::test_chapter_uids_match_the_live_contracts` | D1 전용 | registry·빌더 `src/` 호출자 0. 66/111행의 "정의 JSON 리터럴 대조" 는 형태 |
| `tests/test_wang_*` 7파일(17개, 694줄) | 형태 | `RETIRED` 퀘스트의 불변 리비전 문구·수치 재생. `data/`·`docs/character-authoring/` 은 유지 |
| `tests/test_hexagonal_boundaries.py` 부재·이름 가드 13개(`*_is_gone`·`*_left_the_serving_tree`·`ALIAS_*`·`LEGACY_*_NAMES`·`test_application_service_tests_do_not_import_http_adapter`) | 부재 | 이미 끝난 이관의 경로 12개·옛 이름 43개 — 다시 실패할 경로가 없음. 마지막 것은 새 테스트 레이어 가드가 대체 |
| `tests/test_application_boundaries_exports.py`(4) | 스모크 | `callable(...)`·`is not` 단언 + `find_spec` 부재 2줄 |
| `tests/test_admin_surface_retired.py`(7) | 문구 | 완료(`7d224df2`). pyproject·roles.yaml·Dockerfile·smoke 스크립트·SQL 주석의 문구 대조였다 |
| `find_spec(...) is None` 부재 단언 6개(`test_chapter_snapshot`, `test_split_generation`, `test_split_run_repository_contract`, `test_chat_worker`, `test_outbound_internal_tts`, `test_legacy_path_retired::test_retired_runtime_modules_are_absent`) | 부재 | 위와 같음 |
| `tests/test_outbound_internal_tts.py::test_outbound_doc_matches_the_code_catalog`·`::test_deployment_docs_describe_the_tts_dispatch_mode_variable`, `tests/test_db_ops_content_release.py::test_console_script_is_retired_in_favour_of_repository_module` | 문구 | 문서 본문·pyproject 부재 대조 |
| 죽은 헬퍼 9개: `support/content_artifacts.py` 의 `CompleteCharacterArtifact`·`write_complete_character_artifact`·`write_member_archive`·`write_data_archive`, `support/active_content.py::active_profile_revisions`, `content_contracts.py` 의 `archived_predecessor_keys`·`model_pipeline`·`published_prompt_versions`·`published_model_config_versions` | 참조 0 | grep 전수 |

**유지(조사에서 삭제 후보로 보였으나 동작·정책)**

- `tests/fixtures/router_scenarios/*.jsonl` 과 `test_confess_router`·`test_mutual_interest_router`: 라우터는 `application/turn_intake.py:29,32,393-408` 의 **현행 서빙 경로**. "15턴"·`eleven` 은 데이터셋의 종결 발화 개수이지 턴 예산이 아니다.
- `test_chat_generation_worker*.py`: 휴면 워커의 부활 계약(`deploy/roles.yaml:25-27`).
- `audioRef`·`voice_set`·`hold*` 필드 거부 테스트: 컷오버 가드(옛 이름을 거부/무시함을 검증).
- `test_X.py` ↔ `test_X_postgres.py` 4쌍: in-memory 계약 vs pg 고유 동작으로 보완 관계. 모범은 `test_split_run_repository_contract.py:163` 의 memory/postgres 파라미터화.
- `test_chat_svc_contract_docs.py`(8): 런북 bash 블록·스크립트를 fake 로 **실행**한다(동작). `test_backend_ci_contract.py` 도 스크립트 실행.
- `test_hexagonal_boundaries.py` 의 import 방향 규칙 10개 + `test_application_holds_no_prompt_prose`·`test_application_depends_on_the_prompt_compiler_port`·`test_chat_environment_does_not_install_evaluation_distribution`(의존성 재유입 방지)·`test_domain_does_not_define_load_chapter_assets`·`test_domain_has_no_file_backed_local_registries`(도메인 파일 IO 금지).
- `test_chat_svc_compose_contract.py`: 타 작업자 변경 중이라 이번 범위에서 제외.

**구조 조사(같은 리팩터에서 처리)**

- 헬퍼 3중 분산: `support/`(16) · 루트 4개(`content_contracts.py` importer 51) · **테스트 모듈 28개를 68개 파일이 import**(`test_split_run_repository_contract` 38, `test_poc_live_generation` 30, `test_chat_worker` 9). 역방향 import: support→루트 2, `tests.conftest` 6곳. → `tests/support/` 만 헬퍼 위치, fixture 는 conftest.
- HTTP 테스트 12파일이 `app.py` 모듈 전역(`_store`·`_draft_stream_hub`·`_inline_generation`·`_inline_calls`)을 40회+ monkeypatch. `_inline_generation` 이 import 시점 `_store._repository` 를 잡고 있어 `_store` 만 바꾸면 반쪽 상태. → `support/http_app.py::installed_app` 하나로 감싼다(`app.py` 는 이번에 불변, `create_app()` 은 보류).
- 중복 fake 18종 45개(LLM `FakeClient`×4, DB `_FakeConnection`×4, inline `_Lease`/`_Calls`×3, voice `_RecordingTts`×3 …). 이름만 같고 동작이 다른 `_RacingRepository`·`_LocalFactory`·`_Response` 는 통합하지 않고 개명.
- 하드코딩: 이서연 UUID `c6fca6ba-…` 21파일 34회(정본 `content_contracts.ACTIVE_CHARACTER_UID` 존재), `han-seoyun-quest-v10` 74회(전부 아카이브 donor 고정 — 상수화만), 개수 재진술(20 번들·5 캐릭터·13 reason code 를 정본에서 파생), capacity 가짜 DSN 포트 제각각. DB 접속은 `RQC_DATABASE_URL`+conftest 가드로 건전.
- 디렉터리: 평면 205개, lane 판별은 `pg` 마커뿐(파일명 `*_postgres` 와 불일치 31+3). → src 헥사고날을 미러하는 `architecture/ domain/ application/ adapters/{http,storage,llm,content,outbound,draft_stream} content_cli/ workers/ operations/ integration/<feature>/` 로 `git mv`, 테스트 쪽 import 방향 가드(`tests/architecture/test_test_layers.py`) 추가.

**검증 명령.** E 처리 뒤 `scripts/gate_postgres.sh` 가 skip 0 으로 통과하고, 의도적 드리프트(예: `schema.py` 인덱스 컬럼 순서
하나 바꾸기)를 넣었을 때 `compare_metadata` 테스트 **하나만** 실패하는지 확인한다. 승격한 동작 테스트는 제약을 마이그레이션에서
잠시 제거했을 때 실패해야 한다(뮤테이션 확인). 2026-09-06 결과: `idx_chapter_runs_owner` 컬럼 순서 교환 → 드리프트 테스트만
실패(`op.drop_index`/`op.create_index` 렌더). 0003 의 `uq_terminal_delivery_running_user` 술어를 `'DONE'` 으로 → 드리프트 테스트는
통과(술어 미비교), 승격 테스트 `DID NOT RAISE`. 0001 의 `ck_admin_principals_status` 제거 → 표본 테스트 해당 케이스만 `DID NOT RAISE`.

## 건드리지 않는 것 (조사에서 확인)

- `data/` 13개 하위 디렉터리 전부 — 모두 로드되고 `docker/chat-svc.Dockerfile:46` 이 이미지에 COPY 한다. 옛 revision 파일은 "제자리 수정 금지" 규칙의 결과다.
- `docs/character-authoring/` — `tests/support/character_pack_template.py` 와 `tests/domain/content/test_character_pack_templates.py` 가 읽는다(`test_wang_dagyeong_r2_*` 는 `7d224df2` 에서 삭제).
- `packages/relationship-quest-eval/` — git 미추적 잔재(`legacy/`·`observability/`·`testing/` 빈 디렉터리 골격). 구 CLAUDE.md의 보존 지시는 2026-09-18 개편으로 소멸했고, 현행 서술은 `docs/agents/current-state.md` 함정 3.
- `tests/architecture/test_legacy_path_retired.py` — import 그래프 가드.
- `chat_generation_worker/`(1,899줄) — `deploy/roles.yaml:25-27` 이 부활 계약을 문서화한 휴면 코드.
- (파일 없음 — `c4ddc61f` 에서 삭제) `tests/test_admin_publication_adapter.py:48-51`, `tests/test_content_cli_main.py:60-63` 의 `RQC_*_MODEL_CONFIG_VERSION` setenv — env override 가 authored 기본값을 이기지 못한다는 의도적 부정 증명.
- `docs/runbooks/agent-character-onboarding.md:85` 의 `docs/runbooks/character-onboarding.md` — backoffice 레포 경로라 정상.

## 검증 명령

```bash
uv run ruff check .
uv run pytest tests/operations/test_contract_docs.py tests/adapters/outbound/test_internal_tts.py \
  tests/integration/worker/test_chat_generation_worker.py tests/operations/test_runtime_config.py \
  tests/architecture -q
scripts/gate_all.sh
```

- A9 뒤 `grep -rn "_workspace/persona-voice-test" docs` 가 0건.
- B3 tsconfig 뒤 `npx tsc -b -p apps/poc-web/tsconfig.app.json` 이 테스트 파일 포함해 통과.
- A5 뒤 `git ls-files -i -c --exclude-standard` 가 빈 출력.
- 문서를 고칠 때는 pin 테스트(`test_chat_svc_contract_docs.py`; `test_admin_deployment_contract.py` 는 `c4ddc61f` 에서 삭제됨)를 같은 커밋에서 갱신한다.
