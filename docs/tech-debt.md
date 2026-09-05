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
| `tests/test_chat_svc_contract_docs.py:2326-2327` | `assert "RQC_VOD_BASE_URL" not in deploy`, `assert "external TTS" in deploy` | 미착수 |
| `tests/test_admin_deployment_contract.py:189-190` | `isdisjoint` 집합에서 `RQC_VOD_*` 2항목 삭제 | 미착수 |
| `tests/test_chat_generation_worker.py:310-312` | 가짜 Settings 의 `vod_*` 3속성 삭제 (`test_runtime_config.py:452` 가 이미 `RuntimeSettings` 에 `vod_base_url` 없음을 단언) | 미착수 |
| `tests/test_outbound_internal_tts.py::test_outbound_doc_matches_the_code_catalog` (439행 뒤) | 드리프트 가드 추가: `assert "/v1/render" not in text and "RQC_VOD" not in text`, `for api in OUTBOUND_INTERNAL_APIS: assert f"| {api.service} | {api.operation} |" in text`. 이게 있었으면 카탈로그 행 드리프트를 잡았다 | 미착수 |

건드리지 않는다: `chat-svc-docker.md:195-212`, `chat-svc-deploy-rollback.md:604-640` 의 presentation 워커 제거 절차 — `test_operator_docs_pin_presentation_worker_retirement_order` 가 pin 한 전환 문서다.

후속(같이 고칠 때만): `docs/deployment/chat-svc-internal-api.md:612,732` + `.html:122,140`, `platform-api-chat-contract.md:276`, `chat-svc-admin-content-api.md:29` 의 "VOD 예산/자격 불필요" — 참이지만 퇴역 서비스명. md·html 을 함께 고쳐야 한다.

### B2. `.env.chat.example` 정합

파일은 "production-shaped" 라 주장하지만 `compose.yaml` 이 배선하고 `config.py:186-256` 이 읽는 admin·content publish·turn-result-delivery 변수 13개가 빠져 있다. 이 파일을 읽거나 compose 와 대조하는 테스트는 없다.

근거: `config.py:275-283` production 런타임 검증(`RQC_TEXT_ONLY_BETA` 강제 true), `:326-348` terminal-delivery(`RQC_API_SVC_BASE_URL` 필수), `:350-399` admin(admin+content DSN, `RQC_ADMIN_AUTH_TOKEN`≠internal, `RQC_CONTENT_ARTIFACT_ROOT`, `RQC_DEPLOY_ENV`), `:258-262`(`RQC_CONTENT_CONTROL_TOKEN`≠internal).

| 위치 | 추가/수정 | 상태 |
|---|---|---|
| 1행 헤더 | "production-shaped configuration **for compose.yaml**. AWS deploys use per-role SSM env profiles (`deploy/roles.yaml`)" | 미착수 |
| 31행 뒤 | `RQC_TEXT_ONLY_BETA=true` + production 에서 강제되는 이유 주석 | 미착수 |
| 44행 뒤 | `# RQC_CONTENT_CONTROL_TOKEN=`(선택, internal 과 달라야 함) · `RQC_CONTENT_ARTIFACT_ROOT` 는 compose 가 컨테이너 경로로 고정하므로 주석만 · `RQC_CONTENT_SOURCE_COMMIT`/`RQC_CONTENT_PUBLISHED_BY`(publish job) · admin 블록 `RQC_ADMIN_AUTH_TOKEN`, `RQC_DEPLOY_ENV=production`, `RQC_ADMIN_BOOTSTRAP_OWNER_ID`(첫 부팅만), host/port 는 compose 고정이라 주석 | 미착수 |
| 파일 끝 | turn-result-delivery 블록: `RQC_API_SVC_BASE_URL=http://api:8000`, `# RQC_API_SVC_INTERNAL_TOKEN=`, `RQC_API_SVC_TIMEOUT_SECONDS=10`, `RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT=4`, `RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS=60` | 미착수 |
| 73행 | "Optional outbound TTS" 주석에 "chat-api 와 retained generation-worker 가 읽는다" 한 줄 | 미착수 |

메모: 로컬 `.env`(untracked) 의 `RQC_ASSESSMENT_MODE=inline` 은 코드가 읽지 않는 죽은 키다. `RQC_LOCAL_USER_ID` 는 `adapters/http/app.py:548,610` 이 `RuntimeSettings` 를 거치지 않고 `os.environ` 을 직독한다.

### B3. 어긋난 참조

| 대상 | 수정 | 상태 |
|---|---|---|
| `apps/poc-web/tsconfig.app.json:26-30` | 주석 + `exclude` 삭제. vitest ^4.1.10 이 devDependency 에 있고 `test` 스크립트가 있다. 세 테스트 파일 모두 `from 'vitest'` 명시 import 라 `types` 추가 불필요 | 미착수 |
| `CLAUDE.md:916-918` (§9-19) | "poc-web 에 테스트 러너가 없다" → vitest 있음, `npm test` 가 돈다, CI 배선은 아직(별도 작업) | 미착수 |
| `CLAUDE.md:392` | `migrations/versions/0001_chat_schema.py` → `0001_initial_schema.py` | 미착수 |
| `README.md:540-542` | 현행 pin 기준: `first-meeting-cafe-han-musical-v8.json` 을 고치지 말고 `…-v9` 를 만든 뒤 새 `han-seoyun-quest-v11` 이 pin (현재 `han-seoyun-quest-v10.json:14` 가 v8 pin) | 미착수 |
| `tests/conftest.py:132-134` | "until 0005 moves them" — 0005 는 없다. 사실만 남긴다 | 미착수 |
| `tests/test_poc_chapter_catalog.py:4` | `tests/test_content_runtime_definitions.py` 참조 삭제(파일 없음) | 미착수 |
| `tests/test_split_chapter_runtime.py:626` | `tests/test_first_date_replay.py` → `packages/relationship-quest-eval/tests/test_first_date_replay.py` | 미착수 |
| `tests/test_poc_live_generation.py:8` | `tests/test_poc_generation.py` 참조 문장 삭제(파일 없음) | 미착수 |
| `tests/test_poc_live_play_acceptance.py:5` | `tests/test_split_chapter_live.py` → `packages/relationship-quest-eval/tests/test_split_chapter_live.py` | 미착수 |

## C. 구조 개선 — 동작 불변, 소규모

| # | 대상 | 내용 | 상태 |
|---|---|---|---|
| C1 | `_now()` 3중복 (`adapters/http/admin_main.py:48`, `adapters/outbound/api_svc.py:151`, `application/admin/drafts.py:48`), `_id()` 2중복 (`admin_main.py:51`, `drafts.py:51`) | 하나로 모은다. `terminal_delivery_worker/loop.py:44` 의 주입 가능한 기본값 패턴이 더 낫다 | 미착수 |
| C2 | 저장소 루트 `Path(__file__).resolve().parents[4]` 3곳 (`adapters/http/service.py:53`, `adapters/llm/role_clients.py:33`, `adapters/content/chapter_files.py:15`) | 마커 스캔 헬퍼 1개. eval 의 `packages/relationship-quest-eval/src/relationship_quest_eval/paths.py:29-46` 이 모범이지만 서빙은 eval 을 import 못 하므로 서빙 쪽에 새로 둔다 | 미착수 |
| C3 | `tests/` 루트의 비-`test_` 헬퍼 4개 (`chapter_unlock.py`, `content_contracts.py`(importer 39), `content_fixtures.py`, `free_chat_contracts.py`) | `tests/support/` 로 이동, importer 58개 경로 갱신 | 미착수 |
| C4 | `pyproject.toml [tool.pytest.ini_options]` | `addopts = "--strict-markers"` 추가. 지금은 오타 마커가 조용히 no-op | 미착수 |
| C5 | `scripts/gate_serving.sh` 두 번째 pytest | `-m "not pg"` 추가. pg 스위트가 CI 에서 두 번 수집된다(serving 에서 skip, postgres 게이트에서 실행) | 미착수 |
| C6 | `.gitmessage` | `git config commit.template` 미설정, 참조 0. README 셋업 절에 한 줄 넣거나 삭제 | 미착수 |
| C7 | `pyproject.toml [project.scripts]` | `relationship-quest-poc-api` 는 `relationship-quest-chat-api` 와 같은 진입점. `relationship-quest-terminal-delivery-worker` 는 `turn-result-delivery-worker` 의 rename 브리지(`f803bf0`) — 배포 레포가 어느 이름을 쓰는지 확인 뒤 정리 | 미착수 |
| C8 | `uv.lock` | 2026-08-27 이후 `pyproject.toml` 변경은 `[project.scripts]` 뿐이라 의존성 차이 없음. 진입점 바꿀 때 lock 을 재생성하지 않는 습관만 기록 | 참고 |

## D. 제품 판단 필요 — 결정 뒤 실행

| # | 대상 | 선택지 | 상태 |
|---|---|---|---|
| D1 | `application/chapter_progression.py`(107줄), `domain/chapter/module_registry.py`(~125줄) | 서빙 미사용, 테스트만 import (`test_cross_chapter_carryover.py`, `test_chapter_module_registry.py`, `test_split_serde.py`, `test_wang_pack_runtime.py`). `ChapterProgressionStore` 는 `application/assembly.py:29-37` 에 배선되지 않음. CLAUDE.md:454 가 module_registry 를 2026-08-15 퇴역으로 명시 → 모듈+테스트 삭제 or 유지 | 미결 |
| D2 | `domain/chapter/judge.py` `ChapterJudge`(347줄) | 서빙 호출자 0. eval 의 `chapter_live.py:436`, `legacy/replay.py:78` 만 사용. `domain/chapter/__init__.py:3,15` re-export → eval 로 이동 or 공유 커널로 유지 | 미결 |
| D3 | `outputs/*.md` 9개 | `tests/test_chat_svc_contract_docs.py:2319` 가 `track-a-limited-beta-readiness-20260824.md` 를 evidence 로 읽음 → pin 경로 갱신 후 `docs/evaluations/` 로 이동 or 유지 | 미결 |
| D4 | `docs/superpowers/` 133개 | SDD 프로세스 산출물. test pin 1개(`specs/2026-08-24-limited-beta-readiness-track-a-design.md`) 빼고 아카이브 → `docs/archive/` or 유지 | 미결 |
| D5 | `apps/poc-web` | CI·compose·uv workspace 어디에도 배선 없음. vitest 테스트 3개가 한 번도 CI 에서 안 돌았다 → `backend.yml` 에 npm job 추가 or `_workspace/` 격하 or 유지 | 미결 |
| D6 | `scripts/gate_evaluation.sh` | CI 미호출 → eval 패키지 테스트 70개(약 20,000줄)가 rot 에 무방비. 수동 레인으로 둘 거면 `backend.yml` 에 주석으로 명시 | 미결 |
| D7 | `scripts/scaffold_character.py` | 파일명 참조 0. README `### 캐릭터 만들기` 는 절차를 손으로 서술 → 배선 or 삭제 | 미결 |
| D8 | `domain/chapter/snapshot.py:65` `template: CoreChapterTemplate` | `adapters/storage/chapter_serde.py:161` 이 항상 `bootstrap()` 만 허용 → 필드 제거는 `chapter_runtime.py:55`, `judge.py`, `settlement.py:291` 을 건드리는 별도 작업 | 미결 |
| D9 | `RQC_TEXT_ONLY_BETA` | `config.py:282` 가 production 에서 true 강제 → `adapters/outbound/tts.py`(180줄), `application/voice_dispatch.py`, `RQC_TTS_*` 가 production 에서 실행 불가. 동시에 `deploy/roles.yaml:44` 는 api 역할에 `RQC_TTS_BASE_URL` 을 주입하고 `operations/canary.py:927` 은 그게 있으면 거부한다 — 베타 종료 설계 때 함께 푼다 | 미결 |

## E. 테스트 검증력 — 스키마 형태 조회를 동작 검증으로

조사일 2026-09-06, HEAD `5ca7654`. 계기: `tests/test_fresh_migration_path.py` 를 읽다가 "마이그레이션에 X 라고 쓰고
테스트에도 X 라고 쓴" 형태 대조 테스트가 다수임을 확인했다. 이런 테스트는 작성자가 같은 값을 두 번 적을 뿐이라
새 결함을 발견하지 못하고, 스키마를 정당하게 바꿀 때 세 곳(마이그레이션·`schema.py`·테스트)을 고치는 마찰만 남긴다.

**원칙.** 테스트는 "무엇을 실행해서 어떤 결과가 나오는가"를 본다. 스키마 제약은 그 제약을 **위반하는 행을 넣어 거부되는지**로
검증한다. 마이그레이션과 `schema.py` 의 드리프트는 `alembic.autogenerate.compare_metadata` 1개로 자동 감지한다.
제약 **이름**은 코드가 그 이름에 의존할 때만 단언한다(현재 `adapters/storage/postgres/repository.py:101`
`OPEN_RUN_CONSTRAINT = "uq_chapter_runs_open"` 하나뿐).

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
| E1 | `tests/` 전체 전수조사 | 파일별로 `동작/형태/정책` 건수와 처리안을 이 표에 추가한다. 도구: grep 후보(위) + 파일 통독. 서빙 레인은 `_now`·상수·문서 pin 류의 "값 재진술" 을 같은 기준으로 본다. 완료 조건: `tests/*.py` 전 파일이 표에 1행씩 있거나 "해당 없음" 목록에 있다 | 미착수 |
| E2 | `tests/test_fresh_migration_path.py` (9개, 612줄) | `형태` 5: `test_upgrade_head_creates_only_the_aggregate_content_shape`, `..._has_canonical_runtime_identity_and_lineage`, `..._installs_release_lookup_and_snapshot_membership_keys`, `..._stamps_the_current_head_revision`, `..._installs_ordered_terminal_delivery_constraints` → **`compare_metadata` 1개로 대체**(빈 DB→head 뒤 `schema.py`+`admin_schema.py` 메타데이터와 diff 가 빈 리스트; 같은 테스트에 `ScriptDirectory.get_current_head()` 단일 head 단언 1줄 흡수). `동작` 2 유지: `..._reject_mixed_release_versions`(FK 위반 INSERT 거부, 제약 이름까지 — 4번), `..._normalizes_legacy_rows_and_downgrades`(0003 정규화 + downgrade 역연산). `정책` 2 유지: `..._downgrade_base_removes_all_owned_schemas`, `..._has_no_schema_downgrade_past_free_chat`. **승격 1 추가**: `uq_terminal_delivery_running_user`(partial unique `WHERE status='RUNNING'`) 를 같은 user 에 RUNNING 2건 INSERT → IntegrityError 로. 현재 이 규칙은 형태 조회로만 커버되고 `test_ordered_terminal_delivery_postgres.py` 는 IntegrityError 를 한 번도 기대하지 않는다(5번 삭제 시 커버리지 0) | 미착수 |
| E3 | `tests/test_chat_schema_migration.py` (8개, 172줄) | `형태` 후보 5: `test_migration_creates_all_tables`, `test_open_run_partial_unique_index_exists`, `test_runtime_identity_columns_are_native_non_null_uuids`, `test_relationship_events_kind_check_includes_turn_envelope`, `test_chapter_runs_status_check_matches_domain_enum`(CHECK 정의 문자열을 도메인 enum 과 대조 — enum 값 INSERT 전수 + 비-enum 1건 거부로 승격 가능). `동작` 3 유지: `test_open_run_uniqueness_is_scoped_to_owner_and_character`, `test_postgres_accepts_abandoned_and_rejects_aborted`, `test_settlements_schema_is_binary`(정의 조회라 재분류 필요). E2 의 `compare_metadata` 가 `형태` 5 를 흡수한다 | 미착수 |
| E4 | `tests/test_admin_schema_migration.py` (7개, 242줄) | `형태` 후보 3: `test_admin_migration_creates_exact_table_set`, `test_admin_migration_installs_fixed_vocabularies`(고정 어휘는 값 INSERT 거부로 승격), `test_admin_migration_uses_restricted_principal_foreign_keys`. `동작` 4 유지: `..._enforces_active_role_and_terminal_review_uniqueness`, `..._enforces_lowercase_sha256`, `..._bounds_persisted_identifiers_and_codes`, `test_single_baseline_downgrade_and_reupgrade_restores_admin_schema`. `compare_metadata` 에 `admin_schema.admin_metadata` 포함 | 미착수 |
| E5 | `tests/test_inline_generation_migration_postgres.py` (1개, 17줄) | 순수 `형태`(generation_jobs 컬럼·인덱스 이름, presentation_jobs 테이블 존재) → `compare_metadata` 흡수 후 파일 삭제. presentation 워커는 퇴역(A1)이므로 `presentation_jobs` 테이블 존재 단언은 오히려 퇴역 방향과 충돌 | 미착수 |
| E6 | `tests/test_split_run_repository_postgres.py:622` | `pg_get_indexdef` 로 인덱스 정의 문자열 1건 대조 → 해당 인덱스가 지키는 규칙을 위반 INSERT 로 승격 or `compare_metadata` 흡수 | 미착수 |
| E7 | 제약 이름 리터럴 정리 | 테스트에 제약 이름 리터럴 40종(예: `uq_terminal_delivery_running_user` 6회, `uq_chapter_runs_open` 5회, `pk_*` 10종 각 1회). 코드가 이름에 의존하는 것은 `uq_chapter_runs_open` 하나 → 그것만 `diag.constraint_name` 단언 유지, 나머지는 `compare_metadata` 가 이름을 포함해 대조하므로 개별 단언 삭제 | 미착수 |

**검증 명령.** E 처리 뒤 `scripts/gate_postgres.sh` 가 skip 0 으로 통과하고, 의도적 드리프트(예: `schema.py` 인덱스 컬럼 순서
하나 바꾸기)를 넣었을 때 `compare_metadata` 테스트 **하나만** 실패하는지 확인한다. 승격한 동작 테스트는 제약을 마이그레이션에서
잠시 제거했을 때 실패해야 한다(뮤테이션 확인).

## 건드리지 않는 것 (조사에서 확인)

- `data/` 13개 하위 디렉터리 전부 — 모두 로드되고 `docker/chat-svc.Dockerfile:46` 이 이미지에 COPY 한다. 옛 revision 파일은 "제자리 수정 금지" 규칙의 결과다.
- `docs/character-authoring/` — `tests/support/character_pack_template.py` 와 `test_wang_dagyeong_r2_*` 4개가 읽는다.
- `packages/relationship-quest-eval/.../legacy/` — CLAUDE.md:397-419 의도적 보존.
- `tests/test_legacy_path_retired.py` — import 그래프 가드.
- `chat_generation_worker/`(1,899줄) — `deploy/roles.yaml:25-27` 이 부활 계약을 문서화한 휴면 코드.
- `tests/test_admin_publication_adapter.py:48-51`, `tests/test_content_cli_main.py:60-63` 의 `RQC_*_MODEL_CONFIG_VERSION` setenv — env override 가 authored 기본값을 이기지 못한다는 의도적 부정 증명.
- `docs/runbooks/agent-character-onboarding.md:85` 의 `docs/runbooks/character-onboarding.md` — backoffice 레포 경로라 정상.

## 검증 명령

```bash
uv run ruff check .
uv run pytest tests/test_chat_svc_contract_docs.py tests/test_admin_deployment_contract.py \
  tests/test_outbound_internal_tts.py tests/test_chat_generation_worker.py \
  tests/test_runtime_config.py tests/test_hexagonal_boundaries.py tests/test_legacy_path_retired.py -q
scripts/gate_all.sh
```

- A9 뒤 `grep -rn "_workspace/persona-voice-test" docs` 가 0건.
- B3 tsconfig 뒤 `npx tsc -b -p apps/poc-web/tsconfig.app.json` 이 테스트 파일 포함해 통과.
- A5 뒤 `git ls-files -i -c --exclude-standard` 가 빈 출력.
- 문서를 고칠 때는 pin 테스트(`test_chat_svc_contract_docs.py`, `test_admin_deployment_contract.py`)를 같은 커밋에서 갱신한다.
