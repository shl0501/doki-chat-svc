# 프롬프트·코드 분리 구현 기록 (2026-08-19)

- 작업 브랜치: `worktree-prompt-code-separation` (worktree
  `.claude/worktrees/prompt-code-separation`), base `main ea8177e`
- 설계 정본: `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`
- 계획 정본: `docs/superpowers/plans/2026-08-19-prompt-code-separation.md`
- 협업자용 절차: `docs/content/prompt-authoring-guide.md`
- 이 문서는 Task 12(가이드 저작·CLAUDE.md 동기화·pg 리허설)의 실행 기록이다. Task 1~11(Phase
  A~E)은 이 worktree에서 이미 완료된 상태로 인계받았으며, 그 커밋 트레일과 pg 리허설
  결과(§4)만 이 문서가 새로 기록한다.

## 1. 요약

| 축 | 값 |
|---|---|
| 서빙 게이트(`scripts/gate_serving.sh`) | **1050 passed, 163 skipped**, ruff clean |
| 평가 게이트(`scripts/gate_evaluation.sh`) | **819 passed** |
| 이 사이클 직전 baseline(서빙) | 1008 passed / 161 skipped (main `ea8177e`) |
| 서빙 게이트 증가분 | +42 passed / +2 skipped(frame 파서·bump CLI·served-wire 스냅샷·번들 불변식·migration 0012 테스트) |
| 평가 게이트 | 819 passed, 불변(이 사이클이 eval 테스트를 추가하지 않음) |
| pg 리허설 | **DONE_WITH_CONCERNS** — migration/publish/verify는 통과, `-m pg`는 94 failed/72 passed. 원인은 §4.3 |
| 커밋(이 태스크) | 1개(`docs(prompt): ...`) — 코드 변경 없음, 문서만 |

**한 줄.** Task 1~11(Phase A~E)이 서빙 wire를 byte-동일하게 유지하며
`domain/prompting/split.py`에서 r5 한국어 프롬프트 산문을 제거하고 새 `prompt_frame` kind +
번들 v2(`frameRevision`) + `bump` CLI + 스냅샷 안전망으로 옮겼다. 이 태스크는 그 결과를
문서화(가이드·CLAUDE.md·spec 포인터)하고 실제 PostgreSQL에 처음으로 전체 체인을 걸어봤다 —
그 결과 migration 0012가 `content_pin_slots` 참조 테이블에 `prompt_frame` 행을 빠뜨려
**실 DB에서 v2 번들이 pin된 6챕터 전부가 새 run을 만들지 못하는** 배포-치명 결함을
발견했다(§4.3-A). 이 결함은 in-memory 리포지토리로 도는 서빙 게이트·평가 게이트에서는
드러나지 않는다 — `-m pg`가 skip되지 않는 실 DB에서만 보인다.

## 2. Phase별 커밋(Task 1~11, 인계 시점 기준)

```text
--- Phase A: 안전망 ---
91c7be5 docs(spec): 프롬프트·코드 분리 설계 스펙과 구현 계획
b0e64ae test(prompt): 서빙 wire 스냅샷 fixture 추가

--- Phase B: prompt_frame kind ---
d67f844 feat(prompt): prompt_frame 파서와 split-frame-r5-v1 저작
bdc3cbf test(prompt): frame v1 대조 테스트에 response_focus/normal_turn 라이브 검증 추가
97b01e6 feat(content): prompt_frame kind 등록 (소스·로더·pin·migration 0012)

--- Phase C: 컴파일러 주입 ---
b6f6220 feat(prompt): 번들 v2 frameRevision과 v1 암묵 frame 해석
125b58a refactor(prompt): SplitPromptCompiler에 prompt frame 필수 주입
a84c2bb refactor(prompt): r5 wire 고정 산문을 prompt frame에서 읽는다
2710780 fix(prompt): legacy compile_dialogue가 실제 번들 beat_instructions를 읽는다
ad9271e refactor(prompt): repair·ghostwriter 프롬프트를 컴파일러로 이동

--- Phase D: bump CLI ---
107d03c feat(content): relationship-quest-content bump 재발급 CLI
a1371ff feat(content): 6챕터 번들을 v2(frameRevision)로 재발급

--- Phase E: 이중 원천 제거 ---
f73bd54 test(prompt): 번들↔파이썬 byte-일치 요구 제거, 불변식은 pointer 파생·publish 검사로
ae39c6c test(content): pointer-derived pin 기대값을 원문 JSON에서 독립적으로 만든다

--- Phase F: 문서·pg 리허설 (이 태스크) ---
(커밋은 §5)
```

Phase A~E는 완료 시점에 `scripts/gate_serving.sh`·`tests/test_served_wire_snapshot.py`가
byte-동일을 고정한 상태로 인계됐다(6챕터 × 5해시 = 30개 `prompt_hash`, Phase A fixture와
Phase D 재발급 후 fixture가 동일 — v1 암묵 frame과 v2 명시 frame이 같은 wire를 낸다는
증거).

## 3. Phase F에서 한 일

1. `docs/content/prompt-authoring-guide.md` 신규 저작(외부 협업자용, 1페이지) — §1 3층
   지도, §2 절차(복사 → `bump` → 게이트 → 스냅샷 재생성 → PR → 머지 후 `alembic upgrade
   head` → `publish`), §3 PR 규칙, §4 가드·라우터 어휘 표(file:line 전부 직접 열어 검증).
   `domain/turn_proposal_validation.py`의 반말 어미 개수는 계획 문서가 "38개"로 적었으나
   실제 `_CASUAL_KOREAN_ENDING` 정규식 알터네이션을 세어 보니 **43개**라 가이드에는 실측치를
   썼다(§6-1 참고).
2. `CLAUDE.md` 동기화 — §2(서빙 wire = `split_prompt_bundle(v2)` + `prompt_frame`, kind
   설명), §5(`domain/prompting/frame.py`+`data/prompt_frames/`, `content_cli/bump.py`,
   `tests/support/served_wire.py`+`scripts/freeze_served_wire.py`+fixture,
   `tests/test_served_bundle_invariants.py`, `split.py` legacy/mirror 경고, 현행 6번들
   revision·quest revision 갱신), §6(게이트 카운트), §9(20번 개정 + 신규 23·24·25번), §8(신규
   "프롬프트·코드 분리 (2026-08-19 완료)" 절).
3. `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md` 머리말에
   개정 포인터 1줄 추가.
4. pg 리허설(스크래치 DB) — §4.

## 4. pg 리허설

### 4.1 준비

- `compose.local.yaml`의 `postgres` 서비스가 이미 기동 중이었다(컨테이너
  `relationship-quest-chat-postgres-1`, 포트 54329, 유저 `rqc`) — 이 인스턴스 위에 로컬
  `chat-api`/`chat-worker`/`chat-generation-worker`가 실서비스 `rqc` DB에 붙어 돌고
  있었으므로 **`rqc`는 절대 건드리지 않고** 별도 스크래치 DB만 만들어 썼다.
- 비밀번호는 `compose.local.yaml`의 로컬 전용 값이며 이 문서와 대화 어디에도 평문으로
  적지 않는다(`<local password from compose.local.yaml>`로만 지칭).

```bash
docker exec -i relationship-quest-chat-postgres-1 psql -U rqc -d postgres \
  -c "CREATE DATABASE rqc_pcs_rehearsal"
# CREATE DATABASE
```

### 4.2 migration → publish → verify (1차)

```bash
export RQC_DATABASE_URL="postgresql+psycopg://rqc:<local password from compose.local.yaml>@localhost:54329/rqc_pcs_rehearsal"
uv run alembic upgrade head
uv run alembic current
# 0012_prompt_frame_kind (head)
```

fresh 체인 0001→0012가 통과했다.

```bash
uv run relationship-quest-content publish --data-dir data
# {"releaseId": "release-2f7148ffac0e4acbae1e4fea6ae4e0f2", "created": 84, "unchanged": 0, "pointersUpdated": 5}

uv run relationship-quest-content verify --data-dir data
# {"driftCount": 0, "drift": []}
```

`created: 84`에는 `prompt_frame` 1개(`split-frame-r5-v1`)와 Phase D가 재발급한 6번들
(v2)·6 chapter_definition(v3)·2 quest(v4/v5)를 포함한 전체 콘텐츠 트리가 들어간다. pointer
5개(quest 2 + chapter_asset 3)가 갱신됐다. **migration·publish·verify 단계는 전부
통과했다** — `content_kinds` FK 문제(리스크 표 3행)는 발생하지 않았다.

### 4.3 `uv run pytest -q -m pg`

```text
94 failed, 72 passed, 1047 deselected, 1 warning in 15.79s
```

**결과: FAIL.** 세 가지 원인으로 갈린다.

**A. (배포 치명, 88건) migration `0012_prompt_frame_kind`가 `content_kinds`에만 쓰고
`content_pin_slots`에는 쓰지 않는다.** `run_content_pins` 테이블은
`fk_run_content_pins_slot` FK로 `content_pin_slots(slot, kind)`를 참조하는데, 이 참조
테이블은 migration `0004_content_integrity_v2.py`가 **파이썬 상수 `PIN_SLOTS`를 그 migration
파일에 얼려 넣어(migration 불변 규약)** 최초 12개 슬롯만 채운다. `domain/content/
run_pins.py::PIN_SLOT_KINDS`에는 `"prompt_frame": "prompt_frame"`이 Task 5에서 이미
추가됐지만, 대응하는 DB 행 `INSERT INTO content.content_pin_slots (slot, kind) VALUES
('prompt_frame', 'prompt_frame')`를 넣는 migration이 없다. 그 결과 v2 번들(6챕터 전부)을
pin하는 모든 새 run 생성이 FK 위반으로 실패한다.

```text
FAILED tests/test_poc_store_persistence.py::test_run_survives_store_restart[postgres]
...
E   DETAIL:  Key (slot, kind)=(prompt_frame, prompt_frame) is not present in table "content_pin_slots".
E   [SQL: INSERT INTO runtime.run_content_pins (run_id, release_id, slot, kind, revision) VALUES (...)]
...
relationship_quest_chat.ports.chapter_run_repository.ChapterRepositoryError:
    content pins cannot be stored: run_ecb611c5e646
```

영향받는 파일(88건, `content pins cannot be stored` 동일 시그니처):
`test_poc_store_persistence.py`(10), `test_poc_identity_idempotency.py`(8),
`test_split_run_repository_contract.py`(44), `test_split_run_repository_postgres.py`(5),
`test_turn_output_repository_contract.py`(13), `test_turn_output_repository_postgres.py`(2),
`test_chat_worker.py`(5), `test_run_content_pins_v2.py`(1). 이 목록은 in-memory
repository만 도는 서빙 게이트(§1)에서는 전혀 드러나지 않는다 — 실 postgres FK가 있어야
재현된다. **이대로 배포하면 `RQC_DATABASE_URL`이 설정된 환경에서 6챕터 전부가 새 run을
만들 수 없다.**

**B. (테스트 노후화, 5건) `tests/content_fixtures.py::build_fixture_data_tree`가 이제
`prompt_frame` fixture(`"prompt_frame": ("split-frame-r5-v1.json",)`, line 39)를 함께
만들어 fixture 트리의 kind 수가 12 → 13이 됐는데, 그 개수를 하드코딩한 assertion 5개가
갱신되지 않았다.**

```text
FAILED tests/test_content_publish.py::test_first_publish_creates_every_definition_and_pointer
  E   assert 13 == 12          # report.created
FAILED tests/test_content_publish.py::test_second_publish_is_idempotent
FAILED tests/test_content_publish.py::test_verify_reports_missing_rows
FAILED tests/test_content_cli_main.py::test_publish_then_verify_round_trip
FAILED tests/test_content_cli_main.py::test_verify_exits_one_when_nothing_is_published
  E   assert payload["driftCount"] == 12   # 실제 13
```

**C. (테스트 노후화, 1건) `tests/test_fresh_migration_path.py::test_fresh_head_stamps_
the_latest_revision`이 최신 alembic head를 `"0011_generation_tts_client_id"`로 하드코딩한
채 남아 있다** — migration 0012 추가 시 갱신되지 않았다.

```text
FAILED tests/test_fresh_migration_path.py::test_fresh_head_stamps_the_latest_revision
  E   AssertionError: assert '0012_prompt_frame_kind' == '0011_generation_tts_client_id'
```

88(A) + 5(B) + 1(C) = 94. 지시에 따라 **코드는 고치지 않았다** — 세 원인 모두 정확한 명령·
출력과 함께 이 문서와 report에 기록한다. A는 배포를 막는 문제이므로 병합 전 별도 fix
migration(예: `0013_prompt_frame_pin_slot`)이 필요하다. B·C는 저위험 테스트 부채다.

### 4.4 재발행과 최종 검증

`-m pg` 스위트 안의 `pg_content_clean` fixture는 요청한 테스트마다 앞뒤로 content 테이블을
truncate한다(CLAUDE.md §9-18의 알려진 함정과 정확히 일치하는 동작을 실측했다 — 진단용으로
콘텐츠 관련 4개 파일만 따로 돌렸을 때 실행 직후 `verify`가 `driftCount: 84`(전부
`missing_in_db`)를 보고했다). 지시받은 순서대로 재발행했다.

```bash
uv run relationship-quest-content publish --data-dir data
# {"releaseId": "release-...", "created": 0, "unchanged": 84, "pointersUpdated": 0}
uv run relationship-quest-content verify --data-dir data
# {"driftCount": 0, "drift": []}
```

**최종 상태: driftCount 0.**

### 4.5 정리

```bash
docker exec -i relationship-quest-chat-postgres-1 psql -U rqc -d postgres -c "DROP DATABASE rqc_pcs_rehearsal"
# DROP DATABASE
docker exec -i relationship-quest-chat-postgres-1 psql -U rqc -d postgres -tAc "select datname from pg_database;"
# postgres / rqc / template1 / template0   (rqc_pcs_rehearsal 없음, rqc 그대로)
```

로컬 `chat-api`/`chat-worker`/`chat-generation-worker` 컨테이너는 리허설 전후로 계속
`healthy`였다 — `rqc` DB에는 접근하지 않았다.

## 5. Task 12 커밋

```text
docs(prompt): 프롬프트 저작 가이드와 CLAUDE.md 동기화
```

코드 변경 없음(문서만): `docs/content/prompt-authoring-guide.md`(신규),
`CLAUDE.md`(§2·§5·§6·§8·§9), `docs/superpowers/specs/2026-08-12-content-definitions-db-
serving-design.md`(머리말 1줄), 이 작업일지(신규).

## 6. 알려진 제한

1. ~~`content_pin_slots`에 `prompt_frame` 행이 없다 — 배포 전 fix migration 필요
   (§4.3-A).~~ **Task 12b(§7)에서 migration 0012를 in-place 수정해 해결.**
2. ~~`test_content_publish.py`(3)·`test_content_cli_main.py`(2)의 fixture 개수 하드코딩(12)이
   `prompt_frame` fixture 추가(13) 이후로 갱신되지 않았다(§4.3-B).~~ **Task 12b(§7)에서 해결.**
3. ~~`test_fresh_migration_path.py::test_fresh_head_stamps_the_latest_revision`의 alembic
   head 하드코딩이 migration 0012 이후로 갱신되지 않았다(§4.3-C).~~ **Task 12b(§7)에서 해결.**
4. `SHOW_BEGINS_TURN_BLOCKS`(`domain/prompting/split.py`)는 v1 번들(legacy/eval)의
   fallback으로만 남아 있다 — v2 번들은 beat마다 `beatInstructions`에 `WITH_SELECTION`/
   `DEFAULT_PICK` 키가 없으면 컴파일 자체가 `ValueError`로 거절한다
   (`_dialogue_turn_block`, `allow_show_begins_fallback=False` 경로).
5. legacy(r3/r4) 컴파일 분기와 Langfuse mirror는 `split.py`에 그대로 남아 있다 — 옮기지
   않기로 확정한 범위(스펙 §2-8, §9). `_assessor_contract*`류를 고쳐도 서빙 wire는
   바뀌지 않는다.
6. 가드·라우터 어휘(정규식)는 여전히 코드에 있다(스펙 §2-9, 범위 밖). 프롬프트 문체가
   그 어휘와 어긋나면 게이트가 아니라 live에서만 드러난다 — 가이드 §3·§4에 명시.
7. 반말 어미 정규식(`_CASUAL_KOREAN_ENDING`)은 43개 알터네이션이다(계획 문서의 "38개"는
   실측과 다르다 — 이 문서 §3-1, 가이드는 실측치로 저작).

## 7. Task 12b — fix wave와 2차 pg 리허설(2026-08-19)

Task 12가 발견한 A/B/C 세 결함을 모두 수정하고 scratch DB에서 `-m pg` 스위트를 0 failed로
재확인했다.

### 7.1 수정 내용

**A (배포 치명).** `migrations/versions/0012_prompt_frame_kind.py`를 **in-place 수정**했다
(미배포 revision이므로 새 migration을 만들지 않았다 — 지시대로). `upgrade()`에
`INSERT INTO content.content_pin_slots (slot, kind) VALUES ('prompt_frame', 'prompt_frame')
ON CONFLICT DO NOTHING`을 추가했고, `downgrade()`에는 FK 순서를 지켜 `content_pin_slots` 행을
`content_kinds` 행보다 먼저 지우도록 추가했다(`content_pin_slots.kind`가
`content_kinds.kind`를 `ondelete="RESTRICT"`로 참조하므로 순서를 지키지 않으면 downgrade 자체가
FK 위반으로 실패한다). docstring에도 이 FK 관계와 배경을 남겼다.
`src/relationship_quest_chat/adapters/storage/postgres/content_schema.py`의
`content_pin_slots`는 DDL(테이블 shape)만 정의하고 파이썬 시드 상수가 없으며,
`tests/test_content_schema.py`도 컬럼·FK 구조만 검증하고 슬롯 목록을 하드코딩하지 않는다 —
seed는 오직 migration(0004의 `PIN_SLOTS` + 이번 0012 수정)에만 있으므로 그 외 파일은
건드릴 필요가 없었다. `-m pg` 스위트는 `tests/conftest.py`가 `alembic upgrade head`로
스키마를 만들기 때문에(`create_all` 경로 없음) migration 수정만으로 충분하다.

**B (fixture 개수 12→13 하드코딩).** `tests/content_fixtures.py`에
`FIXTURE_DEFINITION_COUNT = sum(len(names) for names in COPIED_FILES.values()) + 1`(quest
1개 포함, 현재 값 13)을 추가하고, `tests/test_content_publish.py`의 4개 리터럴
(`report.created`, `_counts()` 튜플, `report.unchanged`, `len(findings)`)과
`tests/test_content_cli_main.py`의 2개 리터럴(`created`, `driftCount`)을 전부 이 상수
참조로 바꿨다 — 다음에 kind가 하나 더 늘어도 이 assertion들이 다시 깨지지 않는다.

**C (alembic head 하드코딩).** `tests/test_fresh_migration_path.py::
test_fresh_head_stamps_the_latest_revision`을 `alembic.script.ScriptDirectory.from_config
(config).get_current_head()`로 기대값을 동적으로 구하도록 바꿨다(리터럴
`"0012_prompt_frame_kind"`로 바꾸는 대신, 다음 migration 추가 시 또 깨지지 않도록 파생시켰다).

### 7.2 2차 scratch DB 리허설 — 명령 로그(비밀 값 마스킹)

```bash
docker compose -f compose.yaml -f compose.local.yaml exec -T postgres \
  psql -U rqc -d postgres -c "CREATE DATABASE rqc_pcs_rehearsal2"
# CREATE DATABASE

export RQC_DATABASE_URL="postgresql+psycopg://rqc:<redacted>@localhost:54329/rqc_pcs_rehearsal2"

uv run alembic upgrade head        # exit 0
uv run alembic current             # 0012_prompt_frame_kind (head)

# 0012 round-trip 확인 (drop 전에 scratch DB에서)
uv run alembic downgrade -1        # exit 0 → current: 0011_generation_tts_client_id
uv run alembic upgrade head        # exit 0 → current: 0012_prompt_frame_kind (head)
# content.content_pin_slots에 (prompt_frame, prompt_frame) 행 재생성 확인(psql SELECT)

uv run relationship-quest-content publish --data-dir data
# {"releaseId": "release-b023...", "created": 84, "unchanged": 0, "pointersUpdated": 5}

uv run relationship-quest-content verify --data-dir data
# {"driftCount": 0, "drift": []}

uv run pytest -q -m pg
# 166 passed, 1047 deselected, 1 warning in 10.16s   <-- 0 failed (1차: 94 failed/72 passed)

uv run relationship-quest-content publish --data-dir data
# {"releaseId": "release-d940...", "created": 0, "unchanged": 84, "pointersUpdated": 0}

uv run relationship-quest-content verify --data-dir data
# {"driftCount": 0, "drift": []}

docker compose -f compose.yaml -f compose.local.yaml exec -T postgres \
  psql -U rqc -d postgres -c "DROP DATABASE rqc_pcs_rehearsal2"
# DROP DATABASE

docker compose -f compose.yaml -f compose.local.yaml exec -T postgres \
  psql -U rqc -d postgres -tAc "select datname from pg_database;"
# postgres / rqc / template1 / template0   (rqc_pcs_rehearsal2 없음, rqc 그대로)
```

로컬 `chat-api`/`chat-worker`/`chat-generation-worker`/`postgres` 컨테이너는 리허설 전후로
계속 `healthy`였다 — `rqc` DB에는 접근하지 않았다.

### 7.3 게이트

```text
uv run ruff check .          → All checks passed!
scripts/gate_serving.sh      → 1050 passed, 163 skipped (Task 12와 동일 — pg 마커 테스트는
                                 RQC_DATABASE_URL 없이 skip되므로 이 fix wave는 서빙 게이트
                                 카운트를 바꾸지 않는다)
scripts/gate_evaluation.sh   → 819 passed (변화 없음)
```

`CLAUDE.md` §6의 카운트는 변경 없음(서빙/평가 레인 숫자가 그대로이므로 갱신하지 않았다).

### 7.4 Task 12b 커밋

```text
fix(content): migration 0012에 prompt_frame pin slot 시드 추가, pg 스위트 stale 단언 정리
```

`migrations/versions/0012_prompt_frame_kind.py`(in-place),
`tests/content_fixtures.py`(`FIXTURE_DEFINITION_COUNT` 추가),
`tests/test_content_publish.py`(4곳), `tests/test_content_cli_main.py`(2곳),
`tests/test_fresh_migration_path.py`(동적 head 조회), 이 작업일지(§6 취소선 + §7 신규).
