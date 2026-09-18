# 공략도 잔여 작업 통합 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (\`- [ ]\`) syntax for tracking.

**Goal:** 공략도 작업 가지를 main·generation-worker 제거와 합쳐 하나의 배포 가능한 줄기로 만들고, 그 위에 남은 다섯 가지 — 응답 메타데이터 기록, Phase A 버전 문자열, 죽은 경로 제거, \`PAST_CHAPTER\` 경계 복구, 그리고 데이터로 게이트된 평가 잡 발행 시점 이동 — 을 각각 독립으로 검증 가능한 태스크로 닫는다.

**Architecture:** 새 구조를 만들지 않는다. 다섯 태스크 중 넷은 이미 있는 경로에서 빠진 것을 채우거나(어댑터가 버리는 필드, 정의가 안 올린 버전 문자열, 병합이 지운 구분자) 남은 것을 걷어낸다(워커가 사라진 뒤의 죽은 입구). 유일한 구조 변경인 평가 잡 발행 시점 이동은 git 히스토리에 이미 한 번 쓰였다가 revert된 세 커밋을 되살리는 일이고, 그것도 실 트래픽 지연 분포가 값을 증명한 뒤에만 연다.

**Tech Stack:** Python 3.12, FastAPI/Starlette SSE, SQLAlchemy Core, Alembic, PostgreSQL 16, pytest, uv, Langfuse(OTel), google-genai.

**Spec:** [SDD 09](../../specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md) §7·§8·§11·§12, [SDD 06](../../specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md) §6, PRD \`docs/product/relationship-quest-character-chat-prd.md\` 확정 v0.21 항목 23(§9.1.2 Metric Catalog v6·§9.1.3 PASS/FAIL). 선행 계획은 [Phase A](2026-09-15-affinity-progression-phase-a.md)와 [턴 칩](2026-09-15-affinity-turn-chip.md).

**이 계획이 대체하는 것:** [2026-09-15 턴 칩 계획](2026-09-15-affinity-turn-chip.md). 그 계획의 Task 1(칩 전달)과 Task 3(지연 프로브)은 끝나 커밋됐고, Task 2(발행 시점 이동)는 시작되지 않았다. Task 2는 이 계획의 Task 6으로 옮겨 오되 **판단 근거와 시작 방식이 둘 다 바뀐다**(§Task 6 머리말). 그 계획의 나머지 서술은 이 문서가 대신한다.

---

## Repository Baseline

| 항목 | 값 |
|---|---|
| 저장소 | \`/Users/johnhuh619/projects/relationship-quest-chat\` |
| 작업 브랜치 | \`codex/retire-session-head-shadow\`, HEAD \`f8719ff3\` |
| 분기점 | \`cfcd13f0\`. 작업 브랜치는 분기점 기준 **31 커밋 앞**(\`git rev-list --count cfcd13f0..codex/retire-session-head-shadow\`), \`main\`은 **74 커밋 앞**, 현재 \`main\` 끝은 \`462a979d\`. |
| 두 변경 집합의 겹침 | 6개 파일뿐이다. \`src/relationship_quest_chat/adapters/storage/postgres/repository.py\`, \`tests/adapters/storage/test_turn_output_repository_contract.py\`, \`tests/adapters/storage/test_turn_output_repository_postgres.py\`, \`tests/application/test_chapter_runtime.py\`, \`tests/architecture/test_test_layers.py\`, \`tests/workers/test_assessment_scheduler.py\`. |
| generation-worker 제거 | \`codex/retire-generation-worker\`의 단일 커밋 \`14799764\`. 48 files changed, 240 insertions, **5,801 deletions**. 두 시험 레인 모두 전후 확인됨. 어디에도 병합돼 있지 않다. |
| 그 가지의 기반 | \`git merge-base codex/retire-generation-worker main\` = \`462a979d\` = **현재 main 끝**. 즉 그 가지는 main 위 1커밋이고 main으로의 fast-forward다. 이것이 Task 1의 순서 결정 근거다. |
| 건드리면 안 되는 미커밋 파일 | \`docs/runbooks/agent-character-onboarding.md\`, \`docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md\`. 둘 다 이 작업보다 앞서 수정됐고 이 작업과 무관하다. **어떤 태스크도 stage하지 않는다.** |
| 비 PostgreSQL 기준선 | \`uv run pytest -q -p no:cacheprovider\` → **3 failed / 3,495 passed / 551 skipped**. 3건은 환경 문제이며 이 계획의 대상이 아니다: \`tests/capacity/test_reconciliation_fault.py\` 2건(폐기용 DB 가드 없음), \`tests/architecture/test_hexagonal_boundaries.py\` 1건(로컬 venv에 eval 배포판이 설치돼 있음). |
| PostgreSQL 레인 | \`RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh\`. **시험 선택 인자를 받지 않고 약 8분** 걸린다. 이 기계에서는 PATH에 \`pg_dump\`가 없어 \`test_head_schema_matches_metadata_and_reviewed_ddl\`이 그 이유만으로 한 건 더 실패한다. 같은 시험의 \`compare_metadata\` 단계는 통과한다. |
| 실 지연 원자료 | \`outputs/dialogue-latency-100-20260916/analysis.json\`(대사 100회), \`outputs/affinity-chip-latency-20260915/report.md\`(칩 도착 20턴), \`outputs/size-ladder-20260916/\`·\`outputs/cache-vs-size-20260916/\`·\`outputs/safety-hypothesis-20260916/\`(§닫힌 조사). |

### 8분을 내지 않는 PostgreSQL 반복 루프

\`scripts/postgres_gate.py\`는 폐기 DB를 만든 뒤 자식 프로세스에 \`RQC_PG_TEST_DATABASE\`와 네 개의 URL을 같은 값으로 넘기고, \`tests/support/postgres.py:require_disposable_postgres_identity\`는 그 다섯 값이 서로 맞고 이름이 \`rqc_test_*\`인지만 본다. 같은 환경을 손으로 한 번 만들어 두면 이후에는 시험만 골라 돌릴 수 있다.

\`\`\`bash
# 한 번만: 폐기 DB를 만들고 스키마·콘텐츠를 채운다 (약 90초)
export RQC_AFFINITY_PG_DB="rqc_test_$(python -c 'import secrets;print(secrets.token_hex(6))')"
export RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres'
psql "postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres" -c "CREATE DATABASE \"$RQC_AFFINITY_PG_DB\""
export RQC_PG_TEST_DATABASE="$RQC_AFFINITY_PG_DB"
export RQC_DATABASE_URL="postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/$RQC_AFFINITY_PG_DB"
export RQC_MIGRATION_DATABASE_URL="$RQC_DATABASE_URL"
export RQC_CONTENT_DATABASE_URL="$RQC_DATABASE_URL"
export RQC_ADMIN_DATABASE_URL="$RQC_DATABASE_URL"
uv run alembic upgrade head
uv run python -m scripts.db_ops.content_release publish

# 반복: 원하는 시험만 (수 초)
uv run pytest -q -m pg tests/adapters/storage/test_turn_output_repository_postgres.py

# 끝나면
psql "postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres" -c "DROP DATABASE \"$RQC_AFFINITY_PG_DB\""
\`\`\`

이 루프는 반복용이다. 태스크를 닫기 전에는 \`scripts/gate_postgres.sh\`를 한 번 온전히 돌린다.

## Global Constraints

- **커밋은 태스크가 만진 파일만 stage한다.** \`outputs/\`·\`_workspace/\`·무관한 untracked는 건드리지 않고, 위 Baseline이 지목한 미커밋 문서 두 건은 어떤 경우에도 stage하지 않는다.
- **push·배포는 이 계획에 없다.** \`main\`으로의 통합은 Task 1에서 한 번만 하고 그 근거를 커밋 메시지에 남긴다.
- \`RelationshipEngine\`·4축·\`novelty_basis_points\`(100/60/25/0)·\`TurnEvidenceRecord\`의 필드는 바꾸지 않는다.
- \`GateTable.affinity is None\`인 계약(아카이브 정의·자유 통화)의 정산 결과와 digest는 바이트 동일해야 한다.
- 콘텐츠 재발급은 \`uv run python -m scripts.db_ops.content_release bump\`로만 한다(CLAUDE.md 25).
- wire가 바뀌는 태스크는 \`uv run python scripts/freeze_served_wire.py\`를 돌리고 diff를 커밋에 포함한다. 그 태스크가 의도한 역할 외의 wire 해시가 바뀌면 안 된다.
- 각 태스크는 실패하는 시험을 먼저 쓰고 통과시킨다(superpowers:test-driven-development).
- **유료 provider 호출은 이 계획의 어느 태스크에도 필요하지 않다.** §닫힌 조사가 그 예산을 이미 다 썼고, 남은 검증은 전부 가짜 provider와 기록된 원자료로 된다.
- 사용자에게 보이는 것을 설계할 때 **대사 지연 8초는 최악이 아니라 흔한 경우로 잡는다**(§닫힌 조사).

---

## 닫힌 조사 — 대화 지연은 우리가 통제하는 변수가 아니다

**이 절은 재조사를 막기 위해 있다. 아래 가설은 전부 유료 호출 96회로 반증됐다. 다시 열지 않는다.**

문제는 이것이었다: 대사 지연이 역사적으로 p50 약 2.4초였는데 어떤 때는 8초 근처에 앉는다. "우리 요청이 지연을 정한다"고 전제한 가설은 **하나도 남김없이 실패했다.**

- **우리 파이프라인이 원인이 아니다.** \`POST\` 접수부터 \`output_ready\`까지의 **99.0%가 provider 왕복**이고 나머지 전부가 76 ms다. \`PREPARING_TURN_OUTPUT\` 구간은 100 ms 미만이다.
- **프롬프트 크기가 원인이 아니다.** Langfuse에서 입력 토큰 중앙값이 3주에 걸쳐 970 → 10,489으로 늘었는데 지연은 평평했다(상관 0.12). 이를 겨냥해 만든 8단 사다리(8.3k → 11.5k 토큰, \`outputs/size-ladder-20260916/ladder.jsonl\`)의 Spearman rho는 **-0.07**이었다.
- **암묵 캐싱이 원인이 아니다.** 같은 세션에서 캐시되지 않은 11.4k 토큰 호출이 1,569~1,810 ms인 동안, 캐시되지 않은 8.3k 토큰 호출은 5,143 ms와 7,498 ms였다(\`outputs/cache-vs-size-20260916/results.jsonl\`).
- **thinking 토큰이 원인이 아니다.** 모든 호출에서 \`thoughts_token_count\`가 null이고, \`reasoningEffort\` MINIMAL이 \`thinkingConfig.thinking_level\`로 실제 전선까지 닿는 것을 확인했다.
- **프롬프트 내용과 안전 분류가 원인이 아니다.** 모든 호출에서 \`safety_ratings\`·\`prompt_feedback\`·\`block_reason\`이 null이고 \`finish_reason\`은 항상 \`STOP\`이다(\`outputs/safety-hypothesis-20260916/\`).
- **모델을 바꿔도 낫지 않는다.** \`gemini-3.8-flash-native-medium\`은 더 느렸고 호출당 thinking 토큰을 약 900 태웠다.

**실제로 보이는 것:** 지연은 **이봉분포**다. 2초 근처의 봉우리와 5~8초 근처의 봉우리가 따로 있다. 그리고 **밴드 소속이 세션 안에서는 끈적하되 세션을 넘으면 유지되지 않는다.** 바이트 동일한 프롬프트가 한 세션에서 4/4 느렸다가 다음 세션에서는 빨랐다. 변수는 provider 쪽에 있고 우리는 그것을 관측할 수도 통제할 수도 없다.

**측정된 분포**(\`outputs/dialogue-latency-100-20260916/analysis.json\`, 100회, 11.8분):

| 지표 | 전체 | TTFT |
|---|---:|---:|
| p50 | 3.20 s | 2.87 s |
| p75 | 5.33 s | 5.13 s |
| p90 | 6.47 s | 6.20 s |
| p95 | 7.03 s | 6.67 s |
| max | 7.86 s | 7.52 s |
| 4초 초과 | 43 / 100 | 39 / 100 |
| 5초 초과 | 34 / 100 | 29 / 100 |

**운영상의 결론:** 100턴 중 34턴이 5초를 넘었다. 사용자에게 보이는 무엇이든 설계할 때 **8초를 흔한 경우로 가정한다.** 로딩 표시, 타임아웃, 칩 도착 시각, 다음 턴 입력 가능 시점이 전부 이 가정 위에 서야 한다. "보통 2.4초인데 가끔 느리다"로 설계하면 세 턴 중 한 턴에서 틀린다.

---

## 순서와 게이트

번호가 실행 순서다.

\`\`\`
Task 1 (줄기 합치기)
  └─ Task 2 (죽은 경로) ── 워커 제거가 만든 잔해. app.py가 아직 머리에 있을 때 닫는다.
  └─ Task 3 (응답 메타데이터) ── 독립. 다음 조사의 비용을 미리 내려놓는다.
  └─ Task 4 (PAST_CHAPTER 경계) ─┐ 둘 다 wire/콘텐츠를 다시 굽는다.
  └─ Task 5 (버전 문자열)  ──────┘ 붙여서 한 번의 재발급으로 끝낸다.
  └─ Task 6 (평가 잡 발행 시점) ── 실 트래픽 지연 분포가 문턱을 넘을 때만 연다.
\`\`\`

| Task | PostgreSQL | 유료 호출 | 마이그레이션 |
|---|---|---|---|
| 1 줄기 합치기 | **필요** (겹친 6파일 중 3개가 pg 시험) | 아니오 | 없음 |
| 2 죽은 경로 제거 | 아니오 | 아니오 | 없음 |
| 3 응답 메타데이터 기록 | 아니오 | 아니오 | 없음 |
| 4 \`PAST_CHAPTER\` 경계 복구 | 아니오 | 아니오 | 없음 |
| 5 버전 문자열 갭 | **필요** (\`content_release publish\`·\`verify\`) | 아니오 | 없음 |
| 6 평가 잡 발행 시점 이동 | **필요** (트리거 회계가 plpgsql 안에 있다) | 아니오 | **있음, 1건** |

### Task 6의 게이트 — 가정이 아니라 데이터로 연다

지금 있는 숫자는 실 트래픽이 아니다. \`outputs/affinity-chip-latency-20260915/report.md\`의 20턴 프로브는 \`output_ready\` → \`assessment_ready\` 간격을 **p50 7.76 s / p95 13.35 s**로 쟀고, 이는 턴 칩 계획이 정한 세 밴드("3초 미만 하지 않음 / 3~8초 보류 / 8초 이상 연다") 중 **보류 밴드의 맨 위 가장자리**다. 20턴 표본으로 마이그레이션 한 건을 정당화할 수 없다.

Langfuse 추적은 \`d297aabb\`에서 막 고쳤다 — 서비스에서 한 번도 켜진 적이 없었고, 그래서 이력이 2026-09-14에서 끊겨 있다. 이제부터 실 트래픽이 쌓인다.

**게이트 조건.** 추적이 켜진 뒤 **달력 3일 이상**, **실 사용자 턴 200건 이상**이 쌓이면 Langfuse에서 사용자 발화 접수부터 \`assessment_ready\` 발행까지의 **절대 시각**을 뽑는다(\`output_ready\`까지의 구간이 아니라 사용자가 보내고 칩을 볼 때까지 전부). 그 분포로 판단한다.

- **p50 < 8초 → 열지 않는다.** 칩이 대사를 읽는 시간 안에 붙는다. 마이그레이션 한 건과 회계 경로 재작업의 값이 나오지 않는다. 이 결론을 \`outputs/\`의 보고서에 한 줄로 적고 태스크를 닫는다.
- **8초 ≤ p50 < 12초 → 보류한다.** Phase C의 앱이 칩을 어떻게 띄우는지(대사 옆 인라인인지, 별도 애니메이션인지) 보고 다시 판단한다.
- **p50 ≥ 12초 또는 p90 ≥ 20초 → 연다.** 그때는 사용자가 다음 턴을 이미 치기 시작한 뒤에 칩이 오므로 피드백이 턴에 붙지 않고, 칩은 "이 말이 통했다"는 신호이길 그만둔다.

**이 문턱이 이 숫자인 이유:** Task 6이 사는 것은 **assessor 왕복 한 번**뿐이고, §닫힌 조사가 보인 대로 그 한 번은 2초일 수도 8초일 수도 있다. 즉 이득의 기댓값이 곧 대사 지연 분포와 같은 모양이다. 절대 도착 시각이 8초 미만이면 아낄 것이 이미 대사 하나 분량뿐이고, 12초를 넘으면 아끼는 한 번이 전체의 절반 이상이다.

**게이트를 통과하지 못해도 Task 1~5는 전부 독립으로 성립한다.** Task 6은 이 계획의 유일한 조건부 항목이다.

---

## Task 1: 작업 브랜치를 하나의 배포 가능한 줄기로 합친다

**한 줄 가치:** 공략도 작업이 지금 배포되는 코드 위에서 돈다 — 74커밋 뒤처진 옛 바탕 위가 아니라.

**Files:**
- Modify(병합 해소): \`src/relationship_quest_chat/adapters/storage/postgres/repository.py\`, \`tests/adapters/storage/test_turn_output_repository_contract.py\`, \`tests/adapters/storage/test_turn_output_repository_postgres.py\`, \`tests/application/test_chapter_runtime.py\`, \`tests/architecture/test_test_layers.py\`, \`tests/workers/test_assessment_scheduler.py\`
- 충돌 없이 들어오지만 반드시 읽어야 할 파일: \`src/relationship_quest_chat/adapters/http/app.py\`(제거 커밋이 200행 고침), \`src/relationship_quest_chat/adapters/http/generation_sse.py\`(작업 브랜치가 \`+45/-2\`로 최근에 고침)
- Test: 위 6개 파일 전부 + 아래 명시한 두 레인

**Interfaces:**
- Consumes: 없다. 이 태스크가 나머지 전부의 바탕이다.
- Produces: \`main\`에 병합된 \`codex/retire-generation-worker\`와, 그 \`main\`을 병합한 \`codex/retire-session-head-shadow\`. 이후 모든 태스크는 이 브랜치 위에서 시작한다. 이 태스크 뒤에는 \`src/relationship_quest_chat/chat_generation_worker/\` 패키지가 존재하지 않는다.

### 순서 결정 — 제거를 main에 먼저 올린다

**\`codex/retire-generation-worker\`를 \`main\`에 먼저 올리고, 그 다음 작업 브랜치가 \`main\`을 한 번 병합한다.** 직접 병합하지 않는다.

근거는 두 가지이고 둘 다 확인된 사실이다.

1. \`git merge-base codex/retire-generation-worker main\`이 \`462a979d\`이고 이것이 **현재 main의 끝**이다. 즉 그 가지는 main 위 1커밋이며 **fast-forward**다. main에 올리는 데 병합 해소가 0건 든다.
2. 직접 병합하면 작업 브랜치는 서로 다른 두 바탕(74커밋짜리 main과 1커밋짜리 제거)을 각각 한 번씩, 총 두 번 병합해야 하고 겹친 6파일을 두 번 해소한다. main에 먼저 올리면 병합이 한 번이고 해소도 한 번이다.

덧붙여 제거는 5,801행을 지우는 변경이라 **오래 미병합으로 두면 그 자체가 빚**이다. main에 올려 두면 다른 가지들이 이미 없는 코드를 고치는 일이 그 시점에 멈춘다.

- [ ] **Step 1: 병합 전 기준선을 두 레인 모두에서 찍는다**

\`\`\`bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git status --porcelain > /tmp/rqc_pre_merge_status.txt
uv run pytest -q -p no:cacheprovider 2>&1 | tail -5
\`\`\`

Expected: \`3 failed, 3495 passed, 551 skipped\`. \`/tmp/rqc_pre_merge_status.txt\`에 \`docs/runbooks/agent-character-onboarding.md\`와 \`docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md\`가 \` M\`으로 들어 있어야 한다 — Step 8에서 이 파일과 대조해 두 건이 그대로 미커밋인지 확인한다.

- [ ] **Step 2: 제거를 main에 fast-forward로 올린다**

\`\`\`bash
git checkout main
git merge --ff-only codex/retire-generation-worker
git log --oneline -1
\`\`\`

Expected: \`14799764 refactor(generation): generation-worker 를 제거하고 생성은 inline 만 남긴다\`. \`--ff-only\`가 거부하면 그 사이에 main이 움직인 것이므로 멈추고 \`git merge-base\`를 다시 본다 — 이 계획의 전제가 깨진 것이다.

- [ ] **Step 3: main 위에서 두 레인을 확인한다**

\`\`\`bash
uv run pytest -q -p no:cacheprovider 2>&1 | tail -5
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh 2>&1 | tail -20
\`\`\`

Expected: 비 pg 레인은 환경 3건만 실패. pg 레인은 \`pg_dump\` 부재로 인한 \`test_head_schema_matches_metadata_and_reviewed_ddl\` 1건만 실패, 약 8분. 제거 커밋은 두 레인 전후 확인을 이미 거쳤으므로 여기서 다른 실패가 나오면 그것은 이 기계의 환경 차이다.

- [ ] **Step 4: 작업 브랜치로 돌아와 main을 병합한다**

\`\`\`bash
git checkout codex/retire-session-head-shadow
git merge main
\`\`\`

Expected: 위 6개 파일에서 충돌. 충돌이 그보다 많으면 멈추고 목록을 다시 센다.

- [ ] **Step 5: 겹친 6파일을 해소한다 — 규칙은 하나다**

해소 규칙: **삭제는 삭제를 이긴다.** 제거 커밋이 지운 것(워커 loop·draft_stream·rollout fence와 그 시험)은 지운 채로 둔다. 작업 브랜치가 더한 것(\`assessment_ready\` 발행 경로와 그 시험)은 더한 채로 둔다. 두 변경이 같은 줄을 만진 곳은 아래 셋뿐이다.

| 파일 | 무엇이 부딪히는가 | 어떻게 |
|---|---|---|
| \`adapters/storage/postgres/repository.py\` | 작업 브랜치의 \`assessment_ready\` durable event 발행(\`9f7f8d5d\`)과 제거 커밋의 워커 경로 정리 | 발행 코드를 남기고 워커 경로 참조만 지운다 |
| \`tests/architecture/test_test_layers.py\` | 제거 커밋이 \`tests/workers/\` 계층 목록에서 워커 시험을 뺌 | 제거 커밋 쪽을 취한다 |
| \`tests/workers/test_assessment_scheduler.py\` | 제거 커밋의 import 정리 | 제거 커밋 쪽을 취하되 작업 브랜치가 더한 시험 함수는 남긴다 |

나머지 세 시험 파일(\`test_turn_output_repository_contract.py\`, \`test_turn_output_repository_postgres.py\`, \`test_chapter_runtime.py\`)은 양쪽이 서로 다른 시험 함수를 더한 것이라 **두 쪽을 다 남긴다.**

- [ ] **Step 6: 충돌하지 않은 두 파일을 눈으로 읽는다**

\`\`\`bash
git diff HEAD -- src/relationship_quest_chat/adapters/http/app.py
git diff HEAD -- src/relationship_quest_chat/adapters/http/generation_sse.py
\`\`\`

git은 이 둘을 자동 병합했지만 **의미상 위험한 곳이 정확히 여기다.** 제거 커밋이 \`app.py\`에서 200행을 고쳤고, 작업 브랜치는 \`generation_sse.py\`를 \`+45/-2\`로 최근에 고쳤다. \`app.py\`가 \`generation_sse\`에서 import하는 이름이 전부 아직 존재하는지, 그리고 작업 브랜치가 더한 SSE 경로가 워커를 전제하지 않는지 확인한다. Task 2가 여기서 남은 죽은 입구를 다룬다 — 이 스텝에서는 **import가 깨지지 않았다는 것만** 본다.

\`\`\`bash
uv run python -c "import relationship_quest_chat.adapters.http.app"
\`\`\`

Expected: 오류 없음.

- [ ] **Step 7: 두 레인을 다시 돌린다**

\`\`\`bash
uv run pytest -q -p no:cacheprovider 2>&1 | tail -5
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh 2>&1 | tail -20
\`\`\`

Expected: 비 pg 레인은 환경 3건 외 실패 없음. 통과 수는 제거 커밋이 워커 시험을 지웠으므로 3,495보다 **줄어드는 것이 정상**이다 — 줄어든 만큼이 지워진 시험 수와 맞는지 본다. pg 레인은 \`pg_dump\` 1건 외 실패 없음.

- [ ] **Step 8: 병합을 커밋하고 무관한 두 파일이 그대로인지 확인한다**

\`\`\`bash
git status --porcelain > /tmp/rqc_post_merge_status.txt
diff <(grep '^ M' /tmp/rqc_pre_merge_status.txt) <(grep '^ M' /tmp/rqc_post_merge_status.txt)
\`\`\`

Expected: 차이 없음. \`docs/runbooks/agent-character-onboarding.md\`와 \`docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md\`가 여전히 \` M\`이어야 한다. 차이가 있으면 병합이 그 파일을 만진 것이므로 되돌린다.

\`\`\`bash
git commit -m "merge: main(generation-worker 제거 포함)을 공략도 가지에 반입하라

codex/retire-generation-worker(14799764)는 main 끝 462a979d 위 1커밋이므로
main에 fast-forward로 먼저 올렸다. 그래야 작업 브랜치가 겹친 6파일을
두 번이 아니라 한 번만 해소한다.

해소 규칙: 삭제는 삭제를 이긴다. 워커 경로는 지운 채 두고
assessment_ready 발행 경로는 남긴다."
\`\`\`

---

## Task 2: 워커가 사라진 뒤 남은 죽은 입구를 걷어낸다

**한 줄 가치:** 아무것도 실행하지 않는 입구에 요청을 보내고 응답을 기다리는 일이 없어진다.

Task 1 직후에 하는 이유는 \`app.py\`의 병합 결과가 아직 머리에 있기 때문이다. 세 가지는 전부 워커 제거가 만든 잔해이고, 각각 **확인된 사실**이다.

| 죽은 것 | 확인 방법과 결과 |
|---|---|
| \`POST /v1/runs/{run_id}/messages\`가 만드는 generation 잡 | 그 잡을 집는 프로세스가 \`14799764\`에서 통째로 지워졌다. 행만 쌓이고 아무도 읽지 않는다. |
| draft hub의 \`listenerReady\` | 제거 후 \`app.py\`에 \`_draft_stream_hub.stop()\`(163행)과 \`_build_draft_stream_hub()\`(305행)는 있는데 **\`start()\` 호출이 한 곳도 없다.** \`listenerReady\`(1236행)는 영구히 false다. |
| \`generation_sse.live_generation_stream\` | 제거 전 \`app.py\` 1193·1292행이 불렀다. 제거 후 \`app.py\`에서 호출이 **0건**이다. |

**Files:**
- Modify: \`src/relationship_quest_chat/adapters/http/app.py\`, \`src/relationship_quest_chat/adapters/http/generation_sse.py\`
- Test: \`tests/adapters/http/test_poc_app.py\`, \`tests/architecture/test_legacy_path_retired.py\`

**Interfaces:**
- Consumes: Task 1이 합친 줄기.
- Produces: \`live_generation_stream\`이라는 이름이 더 이상 존재하지 않는다. \`app.py\`의 헬스/진단 payload에서 \`listenerReady\` 키가 사라진다. \`POST /messages\`는 잡을 만들지 않는다.

- [ ] **Step 1: 세 가지가 정말 죽었는지 시험으로 고정한다(실패하는 시험)**

\`tests/architecture/test_legacy_path_retired.py\`에 붙인다.

\`\`\`python
def test_no_caller_for_live_generation_stream():
    """워커가 사라진 뒤 이 스트림을 부르는 곳이 없다 — 이름째 없어야 한다."""
    from relationship_quest_chat.adapters.http import generation_sse

    assert not hasattr(generation_sse, "live_generation_stream")


def test_draft_hub_is_not_advertised_when_it_never_starts():
    """시작되지 않는 허브의 준비 상태를 밖에 알리지 않는다."""
    import inspect

    from relationship_quest_chat.adapters.http import app as app_module

    source = inspect.getsource(app_module)
    assert "listenerReady" not in source
    assert "_draft_stream_hub" not in source
\`\`\`

- [ ] **Step 2: 시험이 실패하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/architecture/test_legacy_path_retired.py -k "live_generation_stream or draft_hub" -v\`
Expected: 2건 FAIL. 각각 \`assert not True\`와 \`assert 'listenerReady' not in source\`.

- [ ] **Step 3: \`live_generation_stream\`과 draft hub를 지운다**

\`generation_sse.py\`에서 \`live_generation_stream\` 함수 정의(302행부터)를 통째로 지우고, \`app.py\`의 import 목록(56행 근처)에서 그 이름을 뺀다. \`app.py\`에서 \`_build_draft_stream_hub\`·\`_draft_stream_hub\`·\`await _draft_stream_hub.stop()\`·\`"listenerReady": _draft_stream_hub.ready\`를 모두 지운다. 지운 뒤 \`DraftSubscriberHub\` import가 남아 있으면 그것도 뺀다.

- [ ] **Step 4: \`POST /messages\`가 잡을 만들지 않게 한다 — 실패하는 시험 먼저**

\`tests/adapters/http/test_poc_app.py\`에 붙인다.

\`\`\`python
def test_send_message_does_not_create_a_generation_job(poc_client, seeded_run):
    """집을 프로세스가 없는 잡을 만들지 않는다."""
    response = poc_client.post(
        f"/v1/runs/{seeded_run.run_id}/messages",
        json={"clientMessageId": "cm-no-job", "text": "안녕"},
        headers={"X-User-Id": seeded_run.user_id},
    )

    assert response.status_code == 202
    assert poc_client.app.state.repository.generation_jobs_for(seeded_run.run_id) == ()
\`\`\`

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/http/test_poc_app.py::test_send_message_does_not_create_a_generation_job -v\`
Expected: FAIL — 반환된 튜플이 비어 있지 않다.

> \`generation_jobs_for\`가 인메모리 어댑터에 없으면 이 스텝에서 먼저 더한다: \`adapters/storage/in_memory.py\`에 \`def generation_jobs_for(self, run_id: str) -> tuple[GenerationJobRecord, ...]\`를 두고 저장된 잡 목록을 그대로 돌려준다. 시험 전용 조회이므로 포트에는 넣지 않는다.

- [ ] **Step 5: 접수 경로에서 잡 생성을 뺀다**

\`app.py\`의 \`_accept_message\`에서 generation 잡을 INSERT하는 호출을 지운다. 접수 응답의 202와 \`clientMessageId\` 에코는 그대로 둔다 — 인라인 스트리밍 경로(\`POST /messages:stream\`)가 쓰는 계약이고 그쪽은 살아 있다.

- [ ] **Step 6: 두 시험 묶음을 돌린다**

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/http tests/architecture\`
Expected: 전부 통과(환경 실패 1건 \`test_hexagonal_boundaries.py\` 제외).

- [ ] **Step 7: 전체 비 pg 레인**

Run: \`uv run pytest -q -p no:cacheprovider\`
Expected: 환경 3건 외 실패 없음.

- [ ] **Step 8: 커밋**

\`\`\`bash
git add src/relationship_quest_chat/adapters/http/app.py src/relationship_quest_chat/adapters/http/generation_sse.py src/relationship_quest_chat/adapters/storage/in_memory.py tests/adapters/http/test_poc_app.py tests/architecture/test_legacy_path_retired.py
git commit -m "refactor(http): 워커 제거 뒤 남은 죽은 입구를 걷어내라"
\`\`\`

---

## Task 3: 네이티브 어댑터가 버리는 응답 메타데이터를 기록한다

**한 줄 가치:** "그때 provider가 뭐라고 했는지"를 유료 호출을 다시 사지 않고 기록에서 읽을 수 있다.

§닫힌 조사의 96회 중 상당수는 **이미 응답에 들어 있었으나 우리가 읽지 않은 값**을 알아내려고 쓴 것이다. \`adapters/llm/gemini_native.py\`는 \`usage_metadata\`만 읽는다. \`safety_ratings\`·\`prompt_feedback\`·\`model_version\`·\`response_id\`·\`create_time\`·\`avg_logprobs\`·\`citation_metadata\`·\`finish_message\`는 **어디에서도 읽지 않고**, \`finish_reason\`은 \`_require_normal_finish\`의 가드(686행)에서 한 번 보고 버린다.

**Files:**
- Modify: \`src/relationship_quest_chat/adapters/llm/gemini_native.py\`
- Test: \`tests/adapters/llm/test_gemini_native.py\`

**Interfaces:**
- Consumes: Task 1이 합친 줄기. 기존 \`_usage_metadata(usage) -> dict[str, object]\`와 \`_completion_metadata(completion) -> dict[str, object]\`.
- Produces: 새 모듈 수준 함수
  \`_response_metadata(response: object, candidate: object | None) -> dict[str, object]\`
  — 아래 아홉 키를 OTel 속성으로 안전한 평면 dict으로 돌려준다. \`_completion_metadata\`가 이것을 펼쳐 담으므로 호출자 쪽 계약은 바뀌지 않는다.
- Produces: 완료 dataclass 두 개에 새 필드 \`response_metadata: Mapping[str, object] | None = None\` (\`StructuredAuthorCompletion\`, \`TextAuthorCompletion\`).

### 기록 규칙 — 기존 관례를 그대로 잇는다

\`_usage_metadata\`가 이미 정한 규칙이 있고 주석이 그 이유를 적어 뒀다: **OTel은 null 속성을 ingestion에서 버리므로, "provider가 아무것도 보고하지 않았다"는 그 자체로 값을 가져야 한다.** 그래서 값마다 \`<name>Reported\` 불리언을 함께 낸다. 새 필드도 같은 규칙을 따른다. 이 규칙이 없으면 "읽지 않았다"와 "읽었는데 null이었다"가 구별되지 않고, **그 모호함이 바로 이번에 유료 호출을 산 것이다.**

| 키 | 출처 | 형태 |
|---|---|---|
| \`modelVersion\` | \`response.model_version\` | str |
| \`responseId\` | \`response.response_id\` | str |
| \`createTime\` | \`response.create_time\` | str(ISO8601) |
| \`finishReason\` | \`candidate.finish_reason\` | str |
| \`finishMessage\` | \`candidate.finish_message\` | str |
| \`avgLogprobs\` | \`candidate.avg_logprobs\` | float |
| \`safetyRatings\` | \`candidate.safety_ratings\` | \`"HARM_CATEGORY_X:PROBABILITY"\` 를 \`,\`로 이은 str |
| \`promptBlockReason\` | \`response.prompt_feedback.block_reason\` | str |
| \`citationCount\` | \`len(candidate.citation_metadata.citations)\` | int |

\`safety_ratings\`와 \`citation_metadata\`는 중첩 구조라 그대로는 OTel 속성이 못 된다. 위 표의 평탄화가 이 태스크의 실제 일이다.

- [ ] **Step 1: 실패하는 시험을 쓴다**

\`\`\`python
class _FakeRating:
    def __init__(self, category: str, probability: str) -> None:
        self.category = category
        self.probability = probability


class _FakeCandidate:
    finish_reason = "STOP"
    finish_message = None
    avg_logprobs = -0.37
    citation_metadata = None

    def __init__(self) -> None:
        self.safety_ratings = [
            _FakeRating("HARM_CATEGORY_HARASSMENT", "NEGLIGIBLE"),
            _FakeRating("HARM_CATEGORY_SEXUALLY_EXPLICIT", "LOW"),
        ]


class _FakeResponse:
    model_version = "gemini-3.6-flash-001"
    response_id = "resp-abc123"
    create_time = "2026-09-16T02:12:02Z"
    prompt_feedback = None


def test_response_metadata_flattens_safety_ratings():
    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    metadata = _response_metadata(_FakeResponse(), _FakeCandidate())

    assert metadata["modelVersion"] == "gemini-3.6-flash-001"
    assert metadata["responseId"] == "resp-abc123"
    assert metadata["createTime"] == "2026-09-16T02:12:02Z"
    assert metadata["finishReason"] == "STOP"
    assert metadata["avgLogprobs"] == -0.37
    assert metadata["safetyRatings"] == (
        "HARM_CATEGORY_HARASSMENT:NEGLIGIBLE,HARM_CATEGORY_SEXUALLY_EXPLICIT:LOW"
    )


def test_response_metadata_marks_absent_fields_as_not_reported():
    """null과 '읽지 않음'을 구별한다 — 이 구별이 없어 유료 호출을 샀다."""
    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    metadata = _response_metadata(_FakeResponse(), _FakeCandidate())

    assert metadata["promptBlockReasonReported"] is False
    assert "promptBlockReason" not in metadata
    assert metadata["finishMessageReported"] is False
    assert metadata["citationCountReported"] is False
    assert metadata["safetyRatingsReported"] is True


def test_response_metadata_tolerates_a_missing_candidate():
    """스트림이 후보 없이 끝나도 기록 경로가 죽지 않는다."""
    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    metadata = _response_metadata(_FakeResponse(), None)

    assert metadata["modelVersion"] == "gemini-3.6-flash-001"
    assert metadata["finishReasonReported"] is False
\`\`\`

- [ ] **Step 2: 시험이 실패하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/llm/test_gemini_native.py -k response_metadata -v\`
Expected: 3건 FAIL, \`ImportError: cannot import name '_response_metadata'\`.

- [ ] **Step 3: \`_response_metadata\`를 구현한다**

\`_usage_metadata\` 바로 아래에 둔다.

\`\`\`python
def _response_metadata(response: object, candidate: object | None) -> dict[str, object]:
    """Record what the provider said, so the next investigation reads instead of pays."""

    values: dict[str, object | None] = {
        "modelVersion": getattr(response, "model_version", None),
        "responseId": getattr(response, "response_id", None),
        "createTime": _as_text(getattr(response, "create_time", None)),
        "finishReason": _as_text(getattr(candidate, "finish_reason", None)),
        "finishMessage": getattr(candidate, "finish_message", None),
        "avgLogprobs": getattr(candidate, "avg_logprobs", None),
        "safetyRatings": _joined_safety_ratings(getattr(candidate, "safety_ratings", None)),
        "promptBlockReason": _as_text(
            getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
        ),
        "citationCount": _citation_count(getattr(candidate, "citation_metadata", None)),
    }
    metadata: dict[str, object] = {}
    for name, value in values.items():
        # Same rule as _usage_metadata: OTel drops null attributes, so
        # "the provider reported nothing" needs a value of its own.
        metadata[f"{name}Reported"] = value is not None
        if value is not None:
            metadata[name] = value
    return metadata


def _as_text(value: object | None) -> str | None:
    if value is None:
        return None
    return getattr(value, "name", None) or str(value)


def _joined_safety_ratings(ratings: object | None) -> str | None:
    if not ratings:
        return None
    parts = [
        f"{_as_text(getattr(rating, 'category', None))}:{_as_text(getattr(rating, 'probability', None))}"
        for rating in ratings
    ]
    return ",".join(parts) or None


def _citation_count(citation_metadata: object | None) -> int | None:
    if citation_metadata is None:
        return None
    citations = getattr(citation_metadata, "citations", None)
    if citations is None:
        return None
    return len(citations)
\`\`\`

- [ ] **Step 4: 시험이 통과하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/llm/test_gemini_native.py -k response_metadata -v\`
Expected: 3 PASS.

- [ ] **Step 5: 호출 지점을 잇는다 — 응답과 후보를 완료 객체까지 들려 보낸다**

\`gemini_native.py\`의 두 스트리밍 경로(328~373행 구조화 출력, 486~514행 텍스트)는 이미 루프 안에서 \`candidate\`와 \`chunk\`를 들고 있고 \`finish_reason\`만 뽑아 쓴다. 같은 자리에서 마지막 chunk와 마지막 candidate를 각각 \`last_response\`·\`last_candidate\`로 보관하고, 완료 객체를 만들 때 \`_response_metadata(last_response, last_candidate)\`의 결과를 \`response_metadata=\`로 실어 보낸다.

\`\`\`python
def _completion_metadata(
    completion: StructuredAuthorCompletion | TextAuthorCompletion,
) -> dict[str, object]:
    return {
        "streamed": completion.streamed,
        "chunkCount": completion.chunk_count,
        "timeToFirstTokenMs": completion.time_to_first_token_ms,
        "providerLatencyMs": completion.provider_latency_ms,
        **_usage_metadata(completion.usage),
        **(completion.response_metadata or {}),
    }
\`\`\`

\`StructuredAuthorCompletion\`·\`TextAuthorCompletion\`에 \`response_metadata: Mapping[str, object] | None = None\` 필드를 더한다. 기본값이 \`None\`이므로 이 필드를 채우지 않는 다른 어댑터는 그대로 돈다. \`_structured_from_text\`(649행 근처)가 완료 객체를 다시 만드는 곳에서도 \`response_metadata=completion.response_metadata\`를 이어 준다 — **여기를 빠뜨리면 구조화 출력 경로에서만 조용히 사라진다.**

- [ ] **Step 6: 가짜 provider로 끝에서 끝까지 확인하는 시험을 더한다**

\`\`\`python
def test_streamed_completion_carries_response_metadata(fake_native_client):
    """스트림을 통과한 뒤에도 메타데이터가 완료 객체에 남아 있다."""
    adapter = _adapter_with(fake_native_client)

    completion = adapter.complete_text(_a_prompt())

    metadata = _completion_metadata(completion)
    assert metadata["finishReason"] == "STOP"
    assert metadata["modelVersionReported"] is True
\`\`\`

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/llm/test_gemini_native.py -v\`
Expected: 전부 PASS.

- [ ] **Step 7: 전체 비 pg 레인**

Run: \`uv run pytest -q -p no:cacheprovider\`
Expected: 환경 3건 외 실패 없음.

- [ ] **Step 8: 커밋**

\`\`\`bash
git add src/relationship_quest_chat/adapters/llm/gemini_native.py tests/adapters/llm/test_gemini_native.py
git commit -m "feat(llm): 네이티브 어댑터가 provider 응답 메타데이터를 남기게 하라

safety_ratings·prompt_feedback·model_version·response_id·create_time·
avg_logprobs·citation_metadata·finish_message는 지금까지 어디에서도
읽히지 않았고, finish_reason은 가드에서 한 번 보고 버려졌다.
2026-09-16 지연 조사가 이 값들을 알아내려고 유료 호출을 샀다.
usage_metadata와 같은 <name>Reported 규칙을 따라 null과 '읽지 않음'을
구별한다."
\`\`\`

---

## Task 4: \`PAST_CHAPTER\` 경계를 다시 세운다

**한 줄 가치:** 2·3챕터의 캐릭터가 이전 챕터 기록을 "지난 챕터"로 읽는다 — 지금 대화의 연장이 아니라.

\`domain/prompting/modular_frames.py\`는 아카이브된 챕터마다 앞뒤로 위치 구분자를 낸다(286·293행).

\`\`\`python
f"PAST_CHAPTER_START: {archive.chapter_uid}"
...
f"PAST_CHAPTER_END: {archive.chapter_uid}"
\`\`\`

그런데 \`adapters/llm/chat_messages.py\`가 SYSTEM 블록을 \`"\\n\\n"\`으로 이어 하나로 합치면서(17·21·25행) 그 구분자가 페르소나·관계 맥락과 같은 덩어리에 섞인다. 결과적으로 **2·3챕터는 선행 챕터 아카이브를 경계 없이 읽는다.** 이 병합 자체는 필요하다 — Google OpenAI 호환 엔드포인트가 마지막 system 메시지만 쓰기 때문에 넣은 것이고(Phase A Task 0 커밋 1), 되돌리면 \`prompt_tokens\`가 4018에서 27로 떨어지는 회귀가 돌아온다.

**그러므로 병합을 되돌리지 않고, 병합이 경계를 보존하게 고친다.**

**이 태스크는 final 역할의 wire 해시를 바꾼다.** Task 5가 어차피 콘텐츠를 다시 굽으므로 **Task 4 → Task 5 순서로 붙여서** 재발급을 한 번에 끝낸다.

**Files:**
- Modify: \`src/relationship_quest_chat/adapters/llm/chat_messages.py\`
- Test: \`tests/adapters/llm/test_chat_messages.py\`, \`tests/application/test_modular_split_prompting.py\`
- Regenerate: served-wire fixture(\`scripts/freeze_served_wire.py\`의 출력)

**Interfaces:**
- Consumes: Task 1이 합친 줄기. 기존 상수 \`SYSTEM_BLOCK_SEPARATOR = "\\n\\n"\`와 함수 \`chat_completions_messages(messages) -> list[dict[str, str]]\`.
- Produces: 같은 함수, 같은 서명. 달라지는 것은 합쳐진 SYSTEM 문자열 안의 구분자뿐이다. 새 모듈 상수 \`ARCHIVE_BOUNDARY_PREFIXES: tuple[str, ...] = ("PAST_CHAPTER_START:", "PAST_CHAPTER_END:")\`와 내부 함수 \`_merged_system(blocks: list[str]) -> str\`.

- [ ] **Step 1: 실패하는 시험을 쓴다**

\`\`\`python
from relationship_quest_chat.adapters.llm.chat_messages import chat_completions_messages
from relationship_quest_chat.domain.prompting.messages import ChatMessage, ChatRole


def test_merged_system_keeps_the_archive_boundary_visible():
    """병합이 지난 챕터의 경계를 지우면 2·3챕터가 선행 기록을 현재로 읽는다."""
    messages = (
        ChatMessage(role=ChatRole.SYSTEM, content="페르소나 블록"),
        ChatMessage(role=ChatRole.SYSTEM, content="PAST_CHAPTER_START: lee-seoyeon-first-meeting-cafe"),
        ChatMessage(role=ChatRole.SYSTEM, content="지난 챕터 대화 기록"),
        ChatMessage(role=ChatRole.SYSTEM, content="PAST_CHAPTER_END: lee-seoyeon-first-meeting-cafe"),
        ChatMessage(role=ChatRole.SYSTEM, content="현재 챕터 지시"),
        ChatMessage(role=ChatRole.USER, content="안녕"),
    )

    wire = chat_completions_messages(messages)

    merged = wire[0]["content"]
    start = merged.index("PAST_CHAPTER_START:")
    end = merged.index("PAST_CHAPTER_END:")
    persona = merged.index("페르소나 블록")
    current = merged.index("현재 챕터 지시")
    assert persona < start < end < current
    # 경계 줄은 제 줄을 갖는다 — 앞뒤 블록과 같은 문단에 섞이지 않는다.
    assert "\\n\\nPAST_CHAPTER_START: lee-seoyeon-first-meeting-cafe\\n\\n" in merged
    assert "\\n\\nPAST_CHAPTER_END: lee-seoyeon-first-meeting-cafe\\n\\n" in merged


def test_merged_system_is_unchanged_without_archives():
    """아카이브가 없는 프롬프트의 wire는 한 바이트도 바뀌지 않는다."""
    messages = (
        ChatMessage(role=ChatRole.SYSTEM, content="A"),
        ChatMessage(role=ChatRole.SYSTEM, content="B"),
        ChatMessage(role=ChatRole.USER, content="안녕"),
    )

    wire = chat_completions_messages(messages)

    assert wire[0]["content"] == "A\\n\\nB"
\`\`\`

- [ ] **Step 2: 시험이 실패하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/llm/test_chat_messages.py -k merged_system -v\`
Expected: \`test_merged_system_keeps_the_archive_boundary_visible\`가 FAIL — 경계 줄이 앞 블록과 같은 문단에 붙어 있다. \`test_merged_system_is_unchanged_without_archives\`는 이미 PASS여야 한다(회귀 보호용).

- [ ] **Step 3: 병합이 경계를 보존하게 고친다**

\`\`\`python
SYSTEM_BLOCK_SEPARATOR = "\\n\\n"
ARCHIVE_BOUNDARY_PREFIXES: tuple[str, ...] = ("PAST_CHAPTER_START:", "PAST_CHAPTER_END:")


def _merged_system(blocks: list[str]) -> str:
    """Keep the positional delimiters on their own line inside the merged block.

    Merging is required — Google's OpenAI-compatible endpoint reads only the
    last system message — but a delimiter that lands mid-paragraph stops
    marking a boundary, and chapters 2 and 3 then read the predecessor
    archive as if it were the current conversation.
    """
    rendered: list[str] = []
    for block in blocks:
        if block.startswith(ARCHIVE_BOUNDARY_PREFIXES):
            rendered.append(block.strip())
        else:
            rendered.append(block)
    return SYSTEM_BLOCK_SEPARATOR.join(rendered)
\`\`\`

\`chat_completions_messages\`의 21~25행이 \`SYSTEM_BLOCK_SEPARATOR.join(system_blocks)\` 대신 \`_merged_system(system_blocks)\`를 부르게 한다.

> 구분자는 이미 제 SYSTEM 블록 하나를 통째로 차지하므로, \`_merged_system\`이 하는 일은 그 블록의 **앞뒤 공백을 벗겨** 경계 줄이 정확히 한 줄이 되게 하는 것이다. 아카이브가 없으면 \`startswith\`가 한 번도 참이 아니므로 결과는 기존 \`join\`과 바이트 동일하다 — 두 번째 시험이 그것을 잡는다.

- [ ] **Step 4: 시험이 통과하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/llm/test_chat_messages.py tests/application/test_modular_split_prompting.py -v\`
Expected: 전부 PASS.

- [ ] **Step 5: wire를 다시 굽고 무엇이 바뀌었는지 확인한다**

\`\`\`bash
uv run python scripts/freeze_served_wire.py
git diff --stat -- tests/fixtures
\`\`\`

Expected: 아카이브를 싣는 역할(final)의 해시만 바뀐다. **writer·assessor 역할의 해시가 바뀌면 멈춘다** — 아카이브 없는 프롬프트를 건드렸다는 뜻이고 Step 3의 \`startswith\` 가드가 새는 것이다.

- [ ] **Step 6: 전체 비 pg 레인**

Run: \`uv run pytest -q -p no:cacheprovider\`
Expected: 환경 3건 외 실패 없음.

- [ ] **Step 7: 커밋**

\`\`\`bash
git add src/relationship_quest_chat/adapters/llm/chat_messages.py tests/adapters/llm/test_chat_messages.py tests/application/test_modular_split_prompting.py tests/fixtures
git commit -m "fix(llm): system 블록 병합이 PAST_CHAPTER 경계를 지우지 않게 하라

modular_frames가 아카이브 앞뒤에 내는 위치 구분자가 병합 뒤 페르소나·
관계 맥락과 같은 덩어리에 섞여, 2·3챕터가 선행 챕터 기록을 경계 없이
읽었다. 병합은 유지한다 — Google OpenAI 호환 엔드포인트가 마지막
system 메시지만 쓰기 때문이다. final 역할 wire 해시가 바뀐다."
\`\`\`

---

## Task 5: Phase A의 버전 문자열 갭을 닫는다

**한 줄 가치:** 챕터 정의가 자기가 실제로 쓰는 판정 규칙의 버전을 말한다 — 두 판 전의 버전이 아니라.

### 무엇이 어긋나 있는가

활성 15개 챕터 정의가 전부 이렇다(확인: 15개 파일 모두 \`runtime.gate.affinity\`를 갖고 있고, 15개 모두 아래 두 문자열이 같다).

\`\`\`json
"runtime": {
  "gate": { "affinity": { "rulesVersion": "affinity-rules-v1", "...": "..." } },
  "settlementRuleSetVersion": "first-meeting-settlement-rules-v2",
  "metricCatalogVersion": "first-meeting-success-metrics-v5"
}
\`\`\`

게이트는 **공략도 점수로 판정하는데**(\`affinity-rules-v1\`) 정의가 선언한 규칙 집합과 메트릭 카탈로그는 **개수 판정 시절의 v2·v5**다. \`src/relationship_quest_chat/domain/chapter/settlement.py\`의 기본값 \`FINAL_SETTLEMENT_RULE_SET_VERSION\`·\`FINAL_SETTLEMENT_METRIC_CATALOG_VERSION\`도 같은 값이다.

PRD 확정 v0.21 항목 23이 정한 규칙은 **metric catalog version·judge rule set version·golden version이 함께 올라간다**이다. 셋 중 둘은 이 저장소가 올릴 수 있다. 셋째는 아니다.

### 이 저장소 밖에서 일어나야 하는 일

**Golden v6.0.0 재고정 발행은 별도 저장소 \`eval-svc\`에 있다.** 이 저장소는 golden 데이터셋을 갖고 있지 않고 만들 수도 없다. 그러므로 이 태스크는 **정의 리비전을 발행하고 요청을 기록하는 데까지**다.

| 어디서 | 무엇을 |
|---|---|
| 이 저장소(이 태스크) | \`first-meeting-settlement-rules-v3\`·\`first-meeting-success-metrics-v6\`로 15개 정의 재발급, \`settlement.py\` 기본값 상향, PRD §9.1.2 표 갱신, 요청 기록 |
| \`eval-svc\`(이 태스크 밖) | Golden v6.0.0 재고정 발행, 그 골든으로 15챕터 회귀 |

**크기:** 이 저장소 몫은 문자열 두 개와 그에 딸린 \`content_release bump\` 한 번이다. 코드 로직은 바뀌지 않는다 — 게이트 해석기는 이미 \`affinity\` 슬롯을 보고 동작하고 있고, 이 문자열들은 **판정에 쓰이지 않고 기록·회귀 짝짓기에만 쓰인다.** 그래서 작고, 그래서 지금까지 미뤄졌고, 그래서 지금 닫는다.

**Files:**
- Modify: \`src/relationship_quest_chat/domain/chapter/settlement.py\`
- Modify(재발급 산출물): \`data/chapter_definitions/\`의 활성 15개와 그에 딸린 번들·퀘스트·포인터
- Modify: \`docs/product/relationship-quest-character-chat-prd.md\`(§9.1.2 표)
- Create: \`docs/evaluations/golden-v6-repin-request.md\`
- Test: \`tests/domain/chapter/test_settlement.py\`, \`tests/adapters/storage/test_chapter_serde.py\`, \`tests/content_cli/\`

**Interfaces:**
- Consumes: Task 4가 다시 구운 wire. (Task 4를 건너뛰었다면 그대로도 성립한다 — 두 태스크는 다른 파일을 만진다.)
- Produces: 상수 \`FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v3"\`, \`FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v6"\`. 정의 JSON의 \`runtime.settlementRuleSetVersion\`·\`runtime.metricCatalogVersion\`이 같은 값.

- [ ] **Step 1: 실패하는 시험을 쓴다**

\`tests/domain/chapter/test_settlement.py\`에 붙인다.

\`\`\`python
import glob
import json


def test_affinity_gated_contracts_declare_the_matching_rule_versions():
    """공략도로 판정하는 계약이 개수 판정 시절의 버전을 선언하면 회귀가 짝이 안 맞는다."""
    mismatched = []
    for path in sorted(glob.glob("data/chapter_definitions/*.json")):
        with open(path, encoding="utf-8") as handle:
            definition = json.load(handle)
        runtime = definition.get("runtime", {})
        if not runtime.get("gate", {}).get("affinity"):
            continue
        if (
            runtime.get("settlementRuleSetVersion") != "first-meeting-settlement-rules-v3"
            or runtime.get("metricCatalogVersion") != "first-meeting-success-metrics-v6"
        ):
            mismatched.append(path)

    assert mismatched == []


def test_definitions_without_an_affinity_gate_keep_the_old_versions():
    """아카이브 계약은 바이트 동일해야 한다 — 버전도 v2·v5 그대로다."""
    for path in sorted(glob.glob("data/chapter_definitions/*.json")):
        with open(path, encoding="utf-8") as handle:
            definition = json.load(handle)
        runtime = definition.get("runtime", {})
        if runtime.get("gate", {}).get("affinity"):
            continue
        if runtime.get("settlementRuleSetVersion") is None:
            continue
        assert runtime["settlementRuleSetVersion"] != "first-meeting-settlement-rules-v3"
\`\`\`

- [ ] **Step 2: 시험이 실패하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/domain/chapter/test_settlement.py -k rule_versions -v\`
Expected: 첫 시험 FAIL — \`mismatched\`에 활성 15개 경로가 전부 들어 있다. 둘째는 PASS.

- [ ] **Step 3: \`settlement.py\` 기본값을 올린다**

\`\`\`python
FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v3"
FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v6"
\`\`\`

\`tests/adapters/storage/test_chapter_serde.py\`에 옛 문자열이 고정돼 있으면 **아카이브 계약 쪽 고정은 v2·v5 그대로 두고** 공략도 계약 쪽만 새 값으로 바꾼다. 아카이브가 옛 값을 유지하는 것이 Global Constraints의 바이트 동일 요구다.

- [ ] **Step 4: 활성 15개를 재발급한다**

\`\`\`bash
uv run python -m scripts.db_ops.content_release bump
git status --porcelain data/ | head -40
\`\`\`

Expected: 활성 15개 정의의 새 리비전 파일과 그에 딸린 번들·퀘스트·포인터 갱신. 아카이브 정의 파일이 목록에 나타나면 멈춘다.

- [ ] **Step 5: 시험이 통과하는지 확인한다**

Run: \`uv run pytest -q -p no:cacheprovider tests/domain/chapter tests/adapters/storage/test_chapter_serde.py tests/content_cli -v\`
Expected: 전부 PASS.

- [ ] **Step 6: 저장소 밖에 남은 일을 문서로 못 박는다**

\`docs/evaluations/golden-v6-repin-request.md\`를 만든다. 아래 내용을 그대로 쓴다.

\`\`\`markdown
# Golden v6.0.0 재고정 요청 (eval-svc)

**요청 일자:** 2026-09-16
**요청 근거:** PRD 확정 v0.21 항목 23 — metric catalog version·judge rule set
version·golden version은 함께 올린다.

## chat-svc 쪽에서 이미 올린 것

- first-meeting-settlement-rules-v2 → first-meeting-settlement-rules-v3
- first-meeting-success-metrics-v5 → first-meeting-success-metrics-v6
- 적용 범위: runtime.gate.affinity를 가진 활성 15개 챕터 정의. 아카이브
  계약(자유 통화·한서윤·왕다경)은 v2·v5를 바이트 동일하게 유지한다.

## eval-svc 쪽에 남은 것

1. Golden v5.1.0을 v6.0.0으로 재고정 발행한다. 판정 계약이 개수(긍정 4턴·
   이유 2종)에서 공략도 점수(≥ 챕터 목표)로 바뀌었으므로, 기대 PASS/FAIL이
   같더라도 그 근거 필드가 달라진다.
2. v6.0.0으로 활성 15챕터 회귀를 돌리고 PASS 집합이 v5.1.0과 같은지 본다.
   달라지면 그것이 공략도 목표값 보정의 첫 신호다.

## 이 요청이 닫히기 전까지 성립하는 것

chat-svc의 판정은 이미 공략도로 돌고 있고 이 요청과 무관하게 정확하다.
막혀 있는 것은 회귀 짝짓기뿐이다 — v6 계약을 v5 골든으로 재는 동안
골든이 재는 것은 판정 결과이지 판정 근거가 아니다.
\`\`\`

PRD \`docs/product/relationship-quest-character-chat-prd.md\`의 §9.1.2 동반 상향 표에서 \`metric_catalog_version\`·\`settlement_rule_set_version\` 두 줄의 "재고정 발행 남음"을 실제 값으로 바꾸고, Golden v6.0.0 줄에는 위 문서 경로를 건다.

- [ ] **Step 7: 두 레인을 돌린다**

\`\`\`bash
uv run pytest -q -p no:cacheprovider 2>&1 | tail -5
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh 2>&1 | tail -20
\`\`\`

Expected: 비 pg는 환경 3건 외 실패 없음. **pg 레인이 필요한 이유는 재발급된 콘텐츠가 \`content_release publish\`와 \`verify\`를 통과해야 하기 때문이다** — 이 레인만이 정의·번들·포인터의 정합을 실제로 검사한다. \`pg_dump\` 1건 외 실패 없음.

- [ ] **Step 8: 커밋**

\`\`\`bash
git add src/relationship_quest_chat/domain/chapter/settlement.py data/ docs/product/relationship-quest-character-chat-prd.md docs/evaluations/golden-v6-repin-request.md tests/domain/chapter/test_settlement.py tests/adapters/storage/test_chapter_serde.py
git commit -m "feat(content): 공략도 계약의 규칙·메트릭 버전을 v3·v6으로 올려라

활성 15개 정의가 affinity-rules-v1로 판정하면서 개수 판정 시절의
settlement-rules-v2·success-metrics-v5를 선언하고 있었다.
PRD 확정 v0.21 항목 23은 셋을 함께 올리라고 정한다.
Golden v6.0.0 재고정은 eval-svc 저장소 몫이라 요청 문서로 남긴다.
게이트가 없는 아카이브 계약은 v2·v5를 그대로 둔다."
\`\`\`

---

## Task 6 (게이트됨): 사용자 메시지 접수 시점에 평가 잡을 만든다

**한 줄 가치:** 같은 칩이 assessor 왕복 한 번만큼 일찍 뜬다.

**이 태스크의 기본값은 "하지 않는다"이다.** §순서와 게이트의 조건을 실 트래픽 데이터가 넘길 때만 연다.

### 앞선 계획에서 무엇이 바뀌었는가

두 가지가 바뀌었고 둘 다 중요하다.

1. **판단 근거.** 턴 칩 계획은 20턴 프로브의 \`output_ready\` → \`assessment_ready\` 간격으로 판단하라고 했다. 그 값은 p50 7.76 s로 보류 밴드의 맨 위에 걸렸고, 표본이 20턴이었으며, 실 사용자 트래픽이 아니었다. 이제 Langfuse가 켜졌으므로 **실 트래픽의 절대 도착 시각**으로 판단한다(§순서와 게이트).
2. **시작 방식.** 턴 칩 계획은 "revert를 되돌리지 말고 읽은 뒤 새로 쓴다"고 했다. **이 계획은 그 지시를 뒤집는다 — revert를 되돌리는 것으로 시작한다.** 이유는 아래에 있다.

### 백지에서 시작하지 않는다 — 이미 쓰인 코드가 git에 있다

이 작업은 한 번 완성됐다가 되돌려졌다.

| 원 커밋 | 내용 | 되돌린 커밋 |
|---|---|---|
| \`600a8a12\` | \`migrations/sql/0022_parallel_assessment.sql\`(111행)·\`0022_parallel_assessment.py\`(86행), 스키마, postgres-schema fixture, 마이그레이션 시험 195행 | \`7b4c525d\` |
| \`e1956a65\` | 0022 백필이 잠금을 오래 쥐지 않게, 시험 90행 추가 | \`76aebdc3\` |
| \`46273bb5\` | 저장소 발행·claim·결합·고아 처리 네 경로, 인메모리 어댑터 같은 네 메서드, 포트 확장, 시험 약 400행 | \`e68c4924\` |

세 커밋 합쳐 **약 1,300행**이고 시험이 그중 절반이다. 그 코드는 한 번 돌았다. 다시 도출하면 같은 설계를 다시 발견하는 데 시간을 쓰고, 그러면서 이미 해결한 세부(아래 네 가지)를 놓칠 위험이 실제 값보다 크다.

**그러므로 Step 1이 \`git revert\`의 \`git revert\`다.**

### 마이그레이션이 왜 반드시 필요한가 — plpgsql 안에 박혀 있다

파이썬에서 우회할 수 없다. 근거가 전부 SQL 본문 안에 있다.

- \`migrations/sql/0011_assessment_admission.sql\`의 크레딧 이전은 \`runtime.assessment_jobs\`의 **AFTER INSERT** 트리거다(79~81행, 99~100행). 잡 행이 나타나는 순간 크레딧이 \`RESERVED\`에서 \`ASSESSMENT\`로 간다. 즉 **"잡이 생기는 시점 = 대사가 커밋된 시점"이 회계의 전제로 SQL에 박혀 있다.**
- 같은 파일의 생성 실패 해제는 \`state='RESERVED'\`인 행만 UPDATE한다(60행). 잡이 대사보다 먼저 태어나면 크레딧이 이미 \`ASSESSMENT\`라 생성이 실패해도 풀리지 않는다 — **용량이 샌다.**
- \`migrations/sql/0020_assessment_counters.sql\`의 per-run 눈금은 \`ASSESSMENT\` 상태 크레딧만 센다(16·21행, \`assessment_state:ASSESSMENT\` 스코프 30·41행). 이전이 한 턴 앞당겨지면 눈금도 한 턴 일찍 차서 \`ASSESSMENT_BACKLOG\`가 **사용자의 다음 턴을 막는다**(128행).

\`600a8a12\`가 내린 결론은 옳았다: 이전의 방아쇠를 잡의 \`status\`가 아니라 전용 컬럼 \`dialogue_committed_at\`으로 옮긴다. \`status\`로는 안 되는 이유는 워커가 커밋 전 잡을 집으면서 \`status\`를 \`RUNNING\`으로 덮기 때문이다.

**되돌린 코드를 되살릴 때 반드시 확인할 네 가지:**

1. \`track_assessment_admission\` 교체 본문은 **0011이 아니라 0020의 판을 베껴야 한다.** 0011을 베끼면 0020이 넣은 크레딧 행 잠금이 조용히 사라져 회계가 경합으로 돌아간다.
2. 롤링 배포 중 옛 바이너리가 \`(run_id, turn_no)\`만 INSERT할 때 그 행의 \`dialogue_committed_at\`을 채우는 BEFORE INSERT 트리거. 없으면 \`dialogue_committed_at IS NULL\`이 두 가지 뜻을 갖는다.
3. 결합 시 fingerprint 해제. 커밋 뒤 입력에는 캐릭터 대사가 더해져 정당하게 달라지므로, 풀지 않으면 재시도가 드리프트 검사에 영구히 막힌다.
4. 마이그레이션 번호. \`0022\`는 그때의 번호다. 되살릴 때 현재 head + 1로 **파일명과 \`down_revision\`을 함께** 고친다.

**Files:**
- Create: \`migrations/sql/00NN_parallel_assessment.sql\`, \`migrations/versions/00NN_parallel_assessment.py\` (\`00NN\`은 그때의 head + 1)
- Modify: \`src/relationship_quest_chat/adapters/storage/postgres/schema.py\`, \`.../postgres/repository.py\`, \`.../in_memory.py\`, \`src/relationship_quest_chat/ports/chapter_run_repository.py\`, \`src/relationship_quest_chat/application/turn_intake.py\`, \`src/relationship_quest_chat/assessment_worker/loop.py\`
- Modify: \`tests/fixtures/postgres-schema.sql\`, \`scripts/db_ops/canary_reset.py\`, \`scripts/chat_restore_smoke.sh\`, \`docs/runbooks/character-chapter-uid-cutover.md\`, \`docs/deployment/chat-svc-schema.md\`
- Test: \`tests/adapters/storage/test_parallel_assessment_migration.py\`, \`tests/adapters/storage/test_parallel_assessment_postgres.py\`, \`tests/adapters/storage/test_in_memory_parallel_assessment.py\`, \`tests/support/assessment_seed.py\`

**Interfaces:**
- Consumes: Task 1이 합친 줄기. Task 2가 \`POST /messages\`의 generation 잡 생성을 지웠으므로, **접수 시점에 만드는 것은 assessment 잡뿐이다** — 되돌린 커밋이 쓰였을 때와 다른 조건이고, 되살릴 때 접수 경로에서 이 차이를 확인한다.
- Produces: \`assessment_jobs.dialogue_committed_at: datetime | None\`, \`assessment_jobs.client_message_id: str | None\`, \`assessment_results.client_message_id: str | None\`. 잡 상태에 \`PENDING_DIALOGUE\`·\`ORPHANED\` 추가.
- Produces: 포트 \`ChapterRunRepository\`의 네 메서드. 이름과 서명은 \`46273bb5\`의 것을 그대로 되살린다 — 뒤 스텝의 시험 코드가 이 이름을 부른다.
  - \`publish_pending_dialogue_assessment(run_id: str, client_message_id: str) -> AssessmentJobRecord\` — 접수 시점 발행. \`dialogue_committed_at\`이 \`None\`인 행을 만든다.
  - \`claim_assessment_job(worker_id: str, lease_seconds: int) -> AssessmentJobRecord | None\` — \`PENDING_DIALOGUE\` 잡도 집는다.
  - \`record_assessment_result(job_id: str, result: AssessmentResult) -> None\` — 대사 커밋 전에 도착한 결과를 보관한다.
  - \`orphan_assessment_job(job_id: str, reason: str) -> None\` — 대사가 끝내 커밋되지 않은 잡을 \`ORPHANED\`로 내린다.

- [ ] **Step 0: 게이트를 통과했는지 확인하고 그 숫자를 적는다**

Langfuse에서 3일 이상·200턴 이상의 실 트래픽으로 사용자 발화 접수 → \`assessment_ready\` 절대 시각의 p50·p90을 뽑는다. §순서와 게이트의 문턱과 대조하고 **결론 한 줄을 \`outputs/\`의 보고서 맨 위에 적는다.** 문턱을 넘지 않으면 여기서 태스크를 닫는다 — 그것도 결과다.

- [ ] **Step 1: revert를 되돌린다**

\`\`\`bash
git revert --no-commit 7b4c525d
git revert --no-commit 76aebdc3
git revert --no-commit e68c4924
git status --porcelain
\`\`\`

Expected: \`600a8a12\`·\`e1956a65\`·\`46273bb5\`의 변경이 작업 트리에 되살아난다. 순서가 중요하다 — 원 커밋의 역순으로 되돌려야 패치가 맞는다. 충돌이 나면 Task 1이 들여온 main 74커밋이 같은 파일을 만진 것이므로, 충돌 파일마다 되살아난 쪽을 취하고 main이 바꾼 인접 코드에 맞춘다.

- [ ] **Step 2: 마이그레이션 번호를 현재 head에 맞춘다**

\`\`\`bash
uv run alembic heads
ls migrations/versions | sort | tail -3
\`\`\`

되살아난 \`0022_parallel_assessment\` 두 파일의 이름과 \`down_revision\`을 현재 head + 1로 고친다. \`migrations/sql/\`의 파일명도 같이 고친다.

- [ ] **Step 3: 인메모리 시험으로 되살린 코드가 온전한지 본다**

Run: \`uv run pytest -q -p no:cacheprovider tests/adapters/storage/test_in_memory_parallel_assessment.py -v\`
Expected: 되살아난 인메모리 시험이 전부 PASS. 통과하지 않으면 Step 1의 충돌 해소가 코드를 부순 것이므로 여기서 고친다.

- [ ] **Step 4: 위 "네 가지"를 코드에서 하나씩 확인한다**

\`\`\`bash
git diff --cached -- migrations/sql/ | rg -n 'track_assessment_admission' -A 30
\`\`\`

\`track_assessment_admission\` 교체 본문에 **크레딧 행 잠금(\`FOR UPDATE\`)이 있는지** 눈으로 확인한다. 없으면 0011 판을 베낀 것이므로 0020의 본문에서 다시 가져온다. 나머지 셋(BEFORE INSERT 표식 트리거, fingerprint 해제, 마이그레이션 번호)도 같은 방식으로 확인한다.

- [ ] **Step 5: pg 시험을 반복 루프에서 돌린다**

§Repository Baseline의 반복 루프로 환경을 만든 뒤:

\`\`\`bash
uv run pytest -q -m pg tests/adapters/storage/test_parallel_assessment_postgres.py tests/adapters/storage/test_parallel_assessment_migration.py -v
\`\`\`

되살아난 시험에 더해 아래 다섯을 확인한다. 없으면 더한다.

- \`test_credit_stays_reserved_until_dialogue_commits\` — 커밋 전 잡을 INSERT해도 \`assessment_admission_credits.state\`가 \`RESERVED\`이고 \`assessment_run:<run_id>\` 눈금이 오르지 않는다.
- \`test_generation_failure_releases_a_precommit_job_credit\` — 커밋 전 잡이 있는 상태에서 생성이 영구 실패하면 크레딧이 \`RELEASED\`가 된다.
- \`test_next_turn_is_not_blocked_one_turn_early\` — 연속 세 턴을 커밋 전 잡과 함께 진행해도 \`ASSESSMENT_BACKLOG\`가 나지 않는다.
- \`test_finalize_barrier_excludes_pending_dialogue_jobs\` — 정산 배리어가 커밋 전 잡을 기다리지 않는다(SDD 09 §11).
- \`test_rolling_deploy_insert_without_marker_is_stamped_committed\` — \`(run_id, turn_no)\`만 INSERT한 행의 \`dialogue_committed_at\`이 채워진다.

- [ ] **Step 6: \`output_ready\`가 이미 도착한 평가를 함께 싣게 한다**

평가가 대사보다 먼저 끝날 수 있게 되므로 SDD 09 §7의 선택 조항이 비로소 의미를 갖는다. \`commit_turn\` 경로에서 결합된 결과가 있으면 \`assessment_ready_payload\`를 불러 \`output_ready\` payload에 더하고, 아래 시험으로 고정한다.

\`\`\`python
def test_output_ready_carries_the_chip_when_the_assessment_already_landed(pg_repository, seeded_run):
    """접수 시점 발행의 실제 이득 — 칩이 대사와 같은 프레임에 붙는다."""
    job = pg_repository.publish_pending_dialogue_assessment(seeded_run.run_id, "cm-1")
    pg_repository.record_assessment_result(job.job_id, _an_assessment_result())

    events = pg_repository.commit_turn(seeded_run.run_id, _a_turn(client_message_id="cm-1"))

    output_ready = next(e for e in events if e.event_type == "output_ready")
    assert output_ready.payload["affinity"]["score"] is not None
\`\`\`

- [ ] **Step 7: head가 올라간 것을 따라가는 곳을 전부 고친다**

\`tests/fixtures/postgres-schema.sql\` 재생성, \`scripts/db_ops/canary_reset.py\`·\`scripts/chat_restore_smoke.sh\`의 고정 head, \`docs/runbooks/character-chapter-uid-cutover.md\`·\`docs/deployment/chat-svc-schema.md\`의 head 표기.

- [ ] **Step 8: 두 레인을 온전히 돌린다**

\`\`\`bash
uv run pytest -q -p no:cacheprovider 2>&1 | tail -5
RQC_PG_TEST_ADMIN_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' scripts/gate_postgres.sh 2>&1 | tail -20
\`\`\`

Expected: 환경 실패 외 없음. **반복 루프만으로 이 태스크를 닫지 않는다** — 되돌려진 시도가 회귀를 놓친 곳이 정확히 전체 pg 레인이다.

- [ ] **Step 9: 이득을 다시 잰다**

Step 0과 같은 방법으로 Langfuse에서 절대 도착 시각을 다시 뽑는다.
Expected: p50이 assessor 왕복 한 번(2~8초) 줄어든다. 줄지 않으면 이 태스크는 값을 내지 못한 것이므로 그 사실을 보고서에 적고 되돌릴지 논의한다.

- [ ] **Step 10: 커밋**

\`\`\`bash
git add migrations/ src/relationship_quest_chat/ tests/ scripts/db_ops/canary_reset.py scripts/chat_restore_smoke.sh docs/runbooks/character-chapter-uid-cutover.md docs/deployment/chat-svc-schema.md
git commit -m "feat(assessment): 대사 커밋 전에 평가 잡을 만들어라

600a8a12·e1956a65·46273bb5을 되돌린 7b4c525d·76aebdc3·e68c4924을
다시 되돌려 시작했다. 백지에서 다시 도출하지 않는다 —
회계 설계와 결합 경로가 이미 그 세 커밋 안에 있다.

이전의 방아쇠를 잡 status가 아니라 dialogue_committed_at 컬럼으로
옮긴다. status로는 안 되는 이유는 워커가 커밋 전 잡을 집으면서
status를 RUNNING으로 덮기 때문이다."
\`\`\`

---

## 범위 밖

이 계획은 아래를 **하지 않는다.** 실행 중 이것들이 필요해 보이면 그것은 범위가 샌 것이다.

| 무엇 | 왜 밖인가 |
|---|---|
| 캐릭터 계수 표 | Phase C. 공략도 가중치를 캐릭터별로 나누는 일은 Phase B의 전달이 실 사용자에게 검증된 뒤에 의미가 있다. |
| api-svc 원장 교체 | Phase C. 별도 저장소이고 이 계획의 어느 태스크도 그 경계를 건너지 않는다. |
| 앱 UI | Phase C. 칩을 **어떻게 띄우는가**는 Task 6의 보류 밴드 판단에 입력이 되지만, 그 작업 자체는 이 저장소 밖이다. |
| provider 지연 추가 조사 | **닫혔다.** §닫힌 조사가 96회 유료 호출로 반증한 목록이 있다. 새 가설이 그 목록에 이미 있으면 다시 사지 않는다. |
| SDD 09 §8.4 personaSlice 실험 | 이 계획의 어느 태스크도 프롬프트 구성을 실험하지 않는다. Task 4는 이미 있는 구분자를 보존할 뿐 내용을 바꾸지 않는다. |

---

## 품질 기준

태스크마다 아래 둘을 모두 만족해야 닫힌다.

1. **독립으로 검증 가능한 산출물.** 각 태스크의 마지막 스텝은 명령 하나와 기대 출력이다. 앞뒤 태스크 없이 그 명령만으로 성패가 갈려야 한다.
2. **사용자가 알아볼 한 줄 가치.** 각 태스크 머리의 "한 줄 가치"가 그것이다. 구현 용어 없이 무엇이 달라지는지 말할 수 없으면 그 태스크는 아직 범위가 덜 잡힌 것이다.
