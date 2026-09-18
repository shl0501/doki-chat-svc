# 공략도 진행 Phase C 계획 — 점수의 원장을 api-svc로 옮긴다

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 챕터 공략도의 누적값을 회원×캐릭터 단위로 api-svc 원장에 세우고, 턴 칩과 게이지가 앱까지 도달하게 만든다. chat-svc는 그대로 판정자로 남는다.

**Architecture:** 새 구조를 만들지 않는다. chat-svc는 이미 매 턴의 점수와 칩(`assessment_ready`)을 durable 이벤트로 발행하고 있다(Phase B). 문제는 그 이벤트가 api-svc에서 세 곳에 걸려 버려진다는 것이다 — 중계 화이트리스트에 없어 프로토콜 오류가 되고, `attempt` 검증에서 죽고, terminal 뒤 프레임 거부 규칙과 `_relay_frames`의 조기 반환에 잘린다. Phase C는 그 세 곳을 열고, api-svc가 중계하면서 동시에 자기 원장(`member_character`)에 절대 점수를 반영하게 한다. 정산 경로도 `affinityScore`를 읽도록 넓힌다.

**Tech Stack:** Python 3.12, FastAPI/Starlette SSE, SQLAlchemy 2.x(async) + Core, Alembic, PostgreSQL 16, pytest, uv, httpx.

**Spec:** [SDD 09](../../specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md) §7·§10·§12. 관련 ADR: api-svc `llmwiki/decisions/ADR-0020-conversation-progression-ownership.md`(이 계획에서 개정), ADR-0017. 선행 계획은 [Phase A](2026-09-15-affinity-progression-phase-a.md), [턴 칩](2026-09-15-affinity-turn-chip.md), [잔여 작업](2026-09-16-affinity-remaining-work.md), [4축 은퇴](2026-09-16-retire-relationship-axes.md).

**이 계획이 대체하는 것:** SDD 09 §12의 "Phase C" 한 줄(캐릭터 계수 표 반영·api-svc 원장 교체·앱 게이지·칩). 그중 **캐릭터 계수 표 반영은 이 계획의 범위 밖이다** — 콘텐츠 팀 표가 아직 확정되지 않았고, 확정되면 콘텐츠 재발급 한 건으로 닫힌다. 나머지 둘이 이 계획의 본문이다.

---

## 사용자가 확정한 설계 (이 계획의 상위 제약)

이 다섯 줄은 협의로 확정된 것이고, 어떤 태스크도 이와 다르게 구현하지 않는다.

1. **api-svc가 점수의 원장이다.** 회원×캐릭터 누적 공략도의 정본은 `member_character`에 있다.
2. **판정은 chat-svc가 계속한다.** 어휘·규칙·카테고리·이유 코드는 api-svc가 알지 않는다.
3. **새 챕터 세션과 리트라이 모두 공략도 0점에서 시작한다.** 챕터를 넘어 이어지는 누적 게이지는 만들지 않는다. 화면에 보이는 게이지는 그 챕터의 점수이고, 누적값은 앱이 `offset + score`로 합쳐 쓴다.
4. **재전송 멱등성의 키는 `(runId, turnNo)`다.** 경계를 넘는 값은 **절대 점수(누적값)**이지 증감(±n)이 아니다. 증감을 보내면 키 기록과 적용 사이의 크래시 창에서 이중 계상이 생긴다. **api-svc에 증감 경로를 두지 않는다.**
5. **`turnNo` 단조 증가 가드 하나를 둔다.** 이미 반영한 턴보다 작거나 같은 칩은 버린다. "마지막 반영 턴"은 점수 컬럼 옆에 둔다.

## Repository Baseline

작업 디렉터리가 둘이다. **api-svc는 별도 워크트리에서만 작업한다** — 메인 체크아웃은 건드리지 않는다.

| 항목 | chat-svc | api-svc |
|---|---|---|
| 경로 | `/Users/johnhuh619/projects/relationship-quest-chat` | `/Users/johnhuh619/projects/api-svc/.worktrees/retire-axes` |
| 브랜치 | `codex/retire-session-head-shadow` | `codex/retire-relationship-axes` |
| HEAD | main 대비 43 커밋 앞, 0 뒤 | `8c33c0f`("은퇴한 축 컬럼과 그 기준값 배관을 지운다"), main 대비 11 앞 |
| 작업 트리 | 미커밋 2건 + untracked 다수 | 깨끗함 |
| 테스트 레인 | `.venv/bin/python -m pytest` (`uv run` 동작 안 함) | `uv run pytest` — 기준선 **1725 passed, 117 skipped**(약 175초) |
| 마이그레이션 | — | `alembic/versions/` 끝이 `080_retire_relationship_axes`. **다음은 081.** |
| 저장소 규칙 | — | `CLAUDE.md`: 작업 전 `llmwiki/index.md`의 Task Routing을 따른다. 변경 후 `python scripts/llmwiki validate`, `python scripts/sync-agent-skills --check` |

**건드리면 안 되는 미커밋 파일(chat-svc):** `docs/runbooks/agent-character-onboarding.md`, `docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md`. 둘 다 이 작업보다 앞서 수정됐고 무관하다. **어떤 태스크도 stage하지 않는다.** `outputs/`·`_workspace/`·`.DS_Store`도 마찬가지다.

**리비전 id 제약:** `tests/migrations/test_clean_rollout_chain.py`의 `test_every_revision_id_fits_the_alembic_version_column`이 `varchar(32)` 폭을 본다. 081의 id는 32자 이하여야 한다.

### 이미 있는 것 (새로 만들지 말 것)

**chat-svc에 Phase A·B에서 완료된 것:**

| 것 | 위치 | 모양 |
|---|---|---|
| 턴 점수 계산 | `application/run_support.py` `affinity_payload`(522행) | `{score, target, rulesVersion, categoryTotals, lastTurn}` |
| 칩 payload | `run_support.py` `assessment_ready_payload`(563행) | `{turnNo, affinity, reaction}` |
| 칩 발행 | `assessment_worker/loop.py` 446~456행 → `repository.publish_assessment_ready`(2677행) | 턴 단위 멱등. 같은 run·turnNo 기존 행이면 `None` |
| 칩 전송 | `adapters/http/generation_sse.py` `durable_generation_stream`(191행) | 종단 후 20초 유예(`ASSESSMENT_GRACE_SECONDS`) 동안 연결 유지 |
| run DTO | `application/run_query.py` 211행 | `"affinity": affinity_payload(snap)` |
| 정산 DTO | `run_query.py` 150~153행 | `affinityScore`·`affinityTarget`·`affinityCategoryTotals` (전부 `null` 가능) |
| 계약 문서 | `docs/deployment/chat-svc-internal-api.md` 841행, `platform-api-chat-contract.md` 220행 | `assessment_ready`는 종단이 아니다. Platform은 필드를 그대로 전달한다 |

**api-svc에 있는데 이 계획에서 쓰지 않는 것:** run-events 인박스(`run_event_consumer.py`·`run_event_application.py`·`chat_run_event_receipt`), `chat_run_events_enabled` 플래그(기본 false). 칩은 중계 경로로 처리한다(SDD 09 §10이 정한 프록시 방식).

### 8분을 내지 않는 PostgreSQL 반복 루프

api-svc의 `tests/migrations/` 시험은 폐기 DB를 요구한다. `tests/migrations/conftest.py`가 `MIGRATION_TEST_DATABASE_URL`을 읽고, **각 시험이 스스로 임시 DB를 만들어 `finally`에서 지운다** — 사람이 DB를 미리 만들 필요가 없다. 관리자 URL만 넘기면 된다.

**`-m pg` 마커는 이 저장소에 등록돼 있지 않다.** `pytest.ini`·`pyproject.toml`의 markers에 없으므로 `-m pg`는 아무 시험도 선택하지 않는다. PostgreSQL 시험은 **파일 경로로 직접** 돌린다. 계획서의 Task별 표에 `-m pg`라고 적힌 자리는 모두 "그 파일을 직접 지정"으로 읽는다.

**PostgreSQL 시험은 두 갈래이고 요구 환경변수와 스킴이 다르다.**

| 갈래 | 파일 | 환경변수 | 스킴 | 없을 때 |
|---|---|---|---|---|
| 마이그레이션 | `tests/migrations/*` | `MIGRATION_TEST_DATABASE_URL` | `postgresql://` | skip |
| 통합(동시성) | `tests/integration/*_postgres.py` | `FINALIZATION_TEST_DATABASE_URL` | `postgresql+psycopg://` | skip |

**스킴이 갈리는 이유는 읽는 주체가 다르기 때문이다.** 마이그레이션 시험은 `psycopg.connect`가 URL을 직접 파싱하고(`conftest.py` 24행), psycopg는 SQLAlchemy의 `+psycopg` 드라이버 접미사를 모른다(`missing "=" after ...`). 통합 시험은 `create_async_engine`이 읽으므로 접미사가 필요하다.

두 갈래 다 환경변수가 없으면 **skip**된다. `-q` 요약의 skip 수가 기준선(119)에서 늘면 PostgreSQL 레인을 건너뛴 것이므로 놓치지 않는다.

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/retire-axes

# 관리자 URL 하나면 충분하다. 시험이 자기 DB를 만들고 지운다.
export MIGRATION_TEST_DATABASE_URL='postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres'
# 통합 시험(동시성)은 자기 스키마를 만든다. SQLAlchemy가 읽으므로 접미사가 필요하다.
export FINALIZATION_TEST_DATABASE_URL='postgresql+psycopg://dokilabs:dokilabs-local@127.0.0.1:54329/postgres'

# 원하는 시험만 (수 초)
uv run pytest -q tests/migrations/test_member_character_affinity_migration.py

# 끝난 뒤 잔여 DB 확인 (비어 있어야 한다)
psql 'postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/postgres' \
  -c "SELECT datname FROM pg_database WHERE datname LIKE 'stream_attempt%'"
```

chat-svc 쪽 PostgreSQL 레인은 `scripts/gate_postgres.sh`이고 **약 8분** 걸린다. Phase C에서 chat-svc는 코드를 거의 만지지 않으므로 이 게이트는 마지막 문서 태스크에서 한 번만 돈다.

## Global Constraints

- **커밋은 그 태스크가 만진 파일만 stage한다.** 무관한 미커밋 문서·untracked는 건드리지 않는다.
- **push·배포는 이 계획에 없다.** api-svc 워크트리는 로컬 커밋으로만 남긴다.
- **api-svc에 증감(±n) 경로를 만들지 않는다.** 경계를 넘는 값은 절대 점수 하나다(§사용자 확정 설계 4).
- **chat-svc가 어휘·이유 코드·규칙 버전을 api-svc로 넘기지 않는다.** 넘어가는 키는 `score`·`target`·`categoryTotals`·`turnTotal`·`label`·`category`뿐이다.
- **`assessment_ready` 프레임의 중계 바이트는 키 순서까지 계약이다.** `_canonical_frame`은 `id:` → `event:` → `data: {json}` 순으로 직렬화한다. 새 키를 정규화 단계에서 추가할 때는 자리를 지킨다(일시 프레임 `sse.py` 291~300행의 선례를 따른다).
- **terminal 뒤에 오는 칩을 버리지 않는다.** `state.terminal`은 유지하되, `assessment_ready`만 예외로 흘린다. 다른 이벤트는 예전처럼 거부한다.
- **각 태스크는 실패하는 시험을 먼저 쓰고 통과시킨다**(superpowers:test-driven-development).
- **유료 provider 호출이 필요 없다.** 전부 가짜 provider와 기록된 원자료로 검증한다.
- **api-svc 문서 규칙:** llmwiki 문서는 영어 식별자를 유지하고 본문 서술은 한국어로 쓴다. 코드와 wiki가 충돌하면 조용히 고치지 말고 `> ⚠️ Contradiction:` 블록으로 표시한 뒤 사람 맥락을 요청한다(`llmwiki/policy.md`).

---

## 칩이 지금 어디서 잘리는가

이 절은 Task 3·4의 근거다. 다시 조사하지 않는다.

```
chat-svc assessment_worker
  └─ publish_assessment_ready (턴 단위 멱등)
       └─ GET /v1/runs/{runId}/events  (durable_generation_stream)
            ├─ 재생 묶음에 종단과 칩이 같이 있으면: 묶음을 끝까지 흘린 뒤 유예(20초) 대기
            └─ 종단 뒤에 칩이 저장되면: 유예 동안 폴링해 칩을 흘리고 그 칩에서 닫는다

api-svc POST /turns/{turnId}/messages:stream   ← accepted·draft·sentence·output_ready
api-svc GET  /turns/{turnId}/events            ← 같은 _relay_frames
  ├─ normalize_public_frame: _PUBLIC_EVENTS 밖이면 "unknown SSE event" 로 죽는다
  ├─ _normalize_event_data: assessment_ready 분기가 없어 attempt 를 요구하다 죽는다
  ├─ "event followed terminal": 종단 뒤 프레임을 거부한다
  └─ _relay_frames: normalized.terminal 이면 즉시 return — 뒤에 온 칩을 자른다
```

**POST 스트림에는 칩이 오지 않는다.** `InlineGenerationSession._events`(`application/inline_generation.py` 789~812행)는 `accepted` → 초안 → `output_ready`로 끝나고 저장소를 다시 읽지 않는다. 칩은 `durable_generation_stream`(GET 재생)에만 있다. 그래서 **수정 대상은 GET 경로지만 `_relay_frames`가 공용이라 POST 경로에도 같은 규칙이 적용된다** — 그게 맞다. POST는 어차피 `output_ready`에서 닫히고 칩이 없으므로 동작이 바뀌지 않는다.

## 미해결 충돌 — 계획 안에서 푸는 방법

**충돌 1: 칩 프레임에 `attempt`가 없다.**

chat-svc `_insert_generation_event`(`adapters/storage/postgres/repository.py` 2614행)는 `admission = event_type == "accepted" or (event_type == "output_ready" and payload.get("source") == "pinned")`일 때만 `payload["attempt"]`를 읽는다. `publish_assessment_ready`(2677행)는 `attempt`를 넣지 않는다. `generation_event_payload`(`generation_sse.py` 67행)도 `{generationJobId, runId, turnNo, **event.payload}`만 만든다. api-svc `_normalize_event_data`는 일시 프레임이 아닌 모든 이벤트에 `attempt`를 요구한다.

**해결: api-svc가 칩에 한해 `attempt` 검증을 건너뛰고 `state.attempt`를 채운다.** 일시 프레임이 `state.attempt`로 채우는 선례(`sse.py` 291~300행)가 이미 있다. chat-svc를 고치는 것보다 계약 변경이 작고, "칩은 지금 중계 중인 시도에 속한다"는 의미도 일시 프레임과 같다.

**충돌 2: `state.terminal` 뒤의 칩.**

`normalize_public_frame` 321행의 `if state.terminal: raise UpstreamProtocolError("event followed terminal")`은 다른 이벤트를 지키는 규칙이다. 칩은 종단 뒤에 정상적으로 온다(`docs/deployment/chat-svc-internal-api.md` 841행: "it may arrive before or after `output_ready`").

**해결: 그 거부 규칙에 `assessment_ready` 예외 하나를 둔다.** `state.terminal`은 그대로 유지한다 — 칩이 왔다고 종단이 무효가 되지 않는다.

**충돌 3: `_relay_frames`의 조기 반환.**

`conversation_stream.py` 604~609행(`first_frame.terminal`)과 619~624행(`normalized.terminal`)이 종단에서 `return`한다. 이 반환이 칩을 자른다.

**해결: 종단에서 곧바로 닫지 않고 유예 창을 연다.** 칩이 종단 뒤에 오는 구조이므로 `output_ready`를 흘린 뒤에도 짧게 연결을 붙들고 있어야 한다. 창의 길이는 설정값(`chat_stream_assessment_grace_seconds`, 기본 20초)으로 두되 **칩이 오면 즉시 닫는다.**

## 순서와 게이트

번호가 실행 순서다. Task 1~2는 원장, Task 3~5는 중계 경로, Task 6은 계약 문서, Task 7은 앱이 읽는 게이지다.

```
Task 1 (081 마이그레이션: affinity 컬럼)
  └─ Task 2 (정산이 affinityScore 를 읽는다) ── 원장이 실제로 오르는 것을 여기서 처음 확인
       └─ Task 3 (칩을 중계 화이트리스트·정규화에 넣는다) ─┐
            └─ Task 4 (종단 뒤 칩을 흘린다) ───────────────┘ 둘이 합쳐져야 앱까지 도달한다
                 └─ Task 5 (중계하면서 칩을 원장에 반영한다)
                      └─ Task 6 (계약 문서·ADR-0020 개정)
                           └─ Task 7 (characters.py 게이지 응답)
```

| Task | 저장소 | PostgreSQL | 마이그레이션 | 유료 호출 |
|---|---|---|---|---|
| 1 affinity 컬럼 | api-svc | 필요 | **있음, 081** | 아니오 |
| 2 정산이 affinityScore를 읽는다 | api-svc | 필요(`-m pg` 1건) | 없음 | 아니오 |
| 3 칩 화이트리스트·정규화 | api-svc | 아니오 | 없음 | 아니오 |
| 4 종단 뒤 칩 | api-svc | 아니오 | 없음 | 아니오 |
| 5 칩을 원장에 반영 | api-svc | 필요(`-m pg` 1건) | 없음 | 아니오 |
| 6 계약 문서·ADR 개정 | 양쪽 | 아니오 | 없음 | 아니오 |
| 7 게이지 응답 | api-svc | 필요(§8분 루프) | 없음 | 아니오 |

**의존 관계의 근거.** Task 2는 Task 1 없이 성립하지 않는다 — `apply_settlement`가 올릴 컬럼이 없기 때문이다. Task 5는 Task 3·4 없이 성립하지 않는다 — 칩이 `_relay_frames` 본문 루프에 도달하지 못하기 때문이다. Task 7은 Task 5 없이도 성립하지만, 그때 나오는 게이지는 정산으로만 오른 값이라 반쪽이다. 순서대로 간다.

---

## Task 1: `member_character`에 공략도 원장 컬럼을 세운다

**한 줄 가치:** 회원×캐릭터 누적 공략도를 담을 자리가 api-svc에 생긴다. 080이 4축을 지운 뒤로는 점수를 담을 컬럼이 하나도 없다.

**Files:**
- Add: `alembic/versions/081_member_character_affinity.py`
- Modify: `app/models/member/member_character.py`
- Add: `tests/migrations/test_member_character_affinity_migration.py`

**Interfaces:**
- Produces: `member_character.affinity_score`(SmallInteger, NOT NULL, default 0), `member_character.affinity_offset`(SmallInteger, NOT NULL, default 0), `member_character.affinity_stage_targets`(JSONB, nullable), `member_character.affinity_last_turn`(Integer, nullable), `member_character.affinity_run_id`(Text, nullable). `MemberCharacter`의 같은 이름 `Mapped[...]` 속성.
- Consumes: 없음.

**컬럼의 의미 (모델 주석에 그대로 옮긴다):**

| 컬럼 | 뜻 |
|---|---|
| `affinity_score` | 이번 챕터에서 모은 점수. **새 챕터 세션과 리트라이마다 0으로 되돌린다** |
| `affinity_offset` | 지금까지 통과한 챕터들의 목표 합. PASS 정산에서만 `+= target` |
| `affinity_stage_targets` | `{stage_uid: target}`. 통과한 챕터의 목표를 남긴다. offset을 다시 계산할 수 있게 하는 근거이지 정본은 아니다 |
| `affinity_last_turn` | 원장에 마지막으로 반영한 `turnNo`. 단조 증가 가드 |
| `affinity_run_id` | `affinity_score`·`affinity_last_turn`이 속한 run. 이 값이 다르면 **새 run이므로 score를 0에서 다시 센다** |

앱이 보는 게이지는 `affinity_offset + affinity_score`다(SDD 09 §10).

- [ ] **Step 1: 실패 시험 — 컬럼 모양과 체인**

`tests/migrations/test_member_character_affinity_migration.py`를 만든다. `tests/migrations/test_video_chatting_status_migration.py`가 쓰는 하니스를 그대로 따른다(`alembic upgrade` → `sa.inspect`로 컬럼 확인 → `downgrade` → 다시 확인). 확인할 것 다섯: 컬럼 다섯 개가 `member_character`에 있다, `affinity_score`와 `affinity_offset`이 `nullable=False`이고 server_default가 `0`이다, `affinity_stage_targets`가 JSONB다, `affinity_run_id`가 `String`이고 nullable이다, `down_revision`이 `080_retire_relationship_axes`다.

`test_clean_rollout_chain.py`의 폭 검사가 새 리비전을 자동으로 포함한다. **id를 32자 이하로 유지한다.**

- [ ] **Step 2: 마이그레이션 작성**

```python
revision = "081_member_character_affinity"
down_revision = "080_retire_relationship_axes"
```

`upgrade()`는 컬럼 다섯 개를 더한다. `affinity_score`·`affinity_offset`은 `nullable=False, server_default="0"`으로 만들고 **server_default를 떼지 않는다.** 027이 4축을 만들 때처럼 기존 행 채우기용 임시 default를 붙였다 떼는 방식은 쓰지 않는다 — 이 두 값은 앞으로도 0에서 시작하는 것이 맞고, default가 있으면 `INSERT`에서 값을 빼먹어도 안전하다. `affinity_stage_targets`는 `postgresql.JSONB`에 `nullable=True`, `affinity_last_turn`은 `Integer`에 `nullable=True`, `affinity_run_id`는 `sa.String(64)`에 `nullable=True`로 둔다.

`downgrade()`는 다섯 컬럼을 순서대로 지운다. 080의 `downgrade`처럼 **모양만 되돌리고 값은 복원하지 않는다**는 주석을 남긴다.

모듈 docstring에 080과의 관계를 적는다: 080이 4축과 `affinity_updated_at`을 지웠고, 이 리비전이 그 자리를 챕터 단위 원장으로 대체한다.

- [ ] **Step 3: 모델 갱신**

`app/models/member/member_character.py`의 `cleared_stage_count` 아래에 컬럼을 더한다. 각 컬럼 위에 한 줄 주석으로 뜻을 적고, `affinity_score` 주석에는 **"새 챕터 세션과 리트라이마다 0으로 되돌린다"**를 반드시 넣는다. `affinity_run_id` 주석에는 "이 값이 바뀌면 score를 0에서 다시 센다"를 넣는다. import에 `Integer`·`Text`와 `JSONB`(`postgresql` variant)를 더한다.

- [ ] **Step 4: 시험**

```bash
uv run pytest -q -m pg tests/migrations/test_member_character_affinity_migration.py
uv run pytest -q tests/migrations/test_clean_rollout_chain.py
uv run pytest -q -x   # 기준선 1725 passed, 117 skipped 에서 회귀 없음
```

- [ ] **Step 5: 커밋**

```
feat(affinity): 쌍 단위 공략도 원장 컬럼을 세운다

080 이 4축을 지운 뒤 member_character 에는 점수를 담을 자리가 없었다.
affinity_score(이번 챕터) · affinity_offset(통과 챕터 목표 합) ·
affinity_stage_targets(챕터별 목표) · affinity_last_turn(단조 가드) ·
affinity_run_id(점수가 속한 run)를 더한다.

새 챕터 세션과 리트라이는 score 를 0 으로 되돌린다 — 누적은 offset 이 든다.
```

---

## Task 2: 정산이 `affinityScore`를 읽어 원장을 올린다

**한 줄 가치:** 챕터를 깨면 누적 게이지가 실제로 오른다. 지금은 PASS 정산이 와도 api-svc에 기록할 곳이 없다.

**Files:**
- Modify: `app/services/character/relationship.py` (`apply_settlement`, 118행)
- Modify: `app/services/character/chat_svc.py` (`Settlement` dataclass 79행, `normalize_settlement` 105행)
- Modify: `app/services/conversation/finalization.py` (`ingest_settlement`, 583~613행)
- Modify: `app/services/conversation/finalization_types.py` (`StoredSettlement`, 15행)
- Test: `tests/services/test_apply_settlement.py` (기존 파일 확장)
- Test: `tests/services/test_chat_svc.py` (`normalize_settlement` 시험 확장)

**Interfaces:**
- Consumes: chat-svc 정산 DTO `body["settlement"]["affinityScore"]`·`affinityTarget`(`run_query.py` 150~151행), `body["chapterUid"]`(stage_uid).
- Produces: `Settlement.affinity_score: int | None`, `Settlement.affinity_target: int | None`; `apply_settlement(..., affinity_score=None, affinity_target=None)`.

**`axes`는 함께 정리한다.** 4축은 080에서 은퇴했다. `Settlement.axes`·`normalize_settlement`의 `axes` 파싱·`StoredSettlement.axes`·`apply_settlement`의 `axes` 인자를 이 태스크에서 **`affinity_score`·`affinity_target`으로 대체한다.** `member_stage_settlement.axes` 컬럼은 이력이라 남기되 새 행에는 `None`을 쓴다(과거 정산 기록이 그 값을 들고 있다).

- [ ] **Step 1: 실패 시험 — `normalize_settlement`**

`tests/services/test_chat_svc.py`에 시험을 더한다. 정산 body에 `"affinityScore": 42, "affinityTarget": 60`을 넣으면 `Settlement.affinity_score == 42`, `affinity_target == 60`이 나온다. 그 두 키가 아예 없는 body(축이 은퇴하기 전 모양)에서도 `None`으로 통과한다. `affinityScore`가 문자열이거나 `affinityTarget`이 음수면 `None`을 돌려준다 — 잘못된 점수를 원장에 쓰는 것보다 정산을 거부하는 편이 낫다.

- [ ] **Step 2: 실패 시험 — `apply_settlement`**

`tests/services/test_apply_settlement.py`에 시험을 더한다.

- PASS + `affinity_score=42` + `affinity_target=60`이면 `affinity_score`가 42, `affinity_offset`이 60이 된다.
- 같은 `run_id`로 다시 부르면 `False`를 돌려주고 값이 변하지 않는다(기존 멱등성 시험이 그대로 성립해야 한다).
- PASS인데 `affinity_target`이 `None`이면(옛 run의 정산) `affinity_offset`이 오르지 않고 `affinity_score`만 오른다. 단계 상승은 예전처럼 `stage_catalog.gated_index`로 계속된다.
- FAIL이면 `affinity_score`도 `affinity_offset`도 변하지 않는다.

- [ ] **Step 3: 구현**

`normalize_settlement`에서 `settlement.get("affinityScore")`·`settlement.get("affinityTarget")`를 읽고 `int` 검사(음수 거부, `bool` 제외)를 한 뒤 `Settlement`에 싣는다. `axes` 파싱은 지운다.

`apply_settlement`는 기존 멱등성 검사(`run_id` UNIQUE)를 **그대로 먼저** 통과한 뒤, 원장 행을 `populate_existing`으로 다시 읽어 값을 쓴다(`advance_stage` 78~83행의 선례를 따른다 — 세션에 남은 옛 인스턴스를 믿으면 낮은 값으로 덮어쓴다). PASS일 때 `affinity_score = affinity_score`(절대값), `affinity_offset += affinity_target`, `affinity_stage_targets[str(stage_uid)] = affinity_target`. **offset은 `max()`가 아니라 더하기지만 멱등성은 `run_id` UNIQUE가 보장한다** — 같은 run이 두 번 오면 두 번째는 함수 첫머리에서 `False`로 빠진다.

호출부 `ingest_settlement`(`finalization.py` 605행)의 `axes=remote.axes`를 `affinity_score=remote.affinity_score, affinity_target=remote.affinity_target`으로 바꾸고 `StoredSettlement`도 같은 필드로 바꾼다. `StoredSettlement.to_json`은 `asdict`를 쓰므로 필드 이름만 바꾸면 따라온다. **`rg 'StoredSettlement' app/ tests/`로 읽는 곳을 먼저 확인한다.**

**`axes`가 사라지면 위치 인자로 넘기던 호출부가 조용히 깨진다.** `Settlement`의 두 번째 필드가 `axes`에서 `affinity_score`로 바뀌므로, 위치 인자로 dict를 넘기던 자리는 그 dict가 점수 자리로 들어간다. `rg 'Settlement\(' app/ tests/`와 `rg 'StoredSettlement\(' app/ tests/`로 전부 찾아 키워드 인자로 바꾼다. Task 2 실행 중 실제로 넷이 나왔다 — `finalization_lifecycle.py`의 SETTLED 분기와 시험 셋이다.

**라이프사이클 정산 경로는 점수를 원장에 쓰지 않는다.** `finalization_lifecycle.py`의 SETTLED 이벤트에는 `affinityScore`가 없다(chat-svc strict 계약). 새 점수는 `/finalize` 응답으로만 오므로, 그 자리에서 `result.axes`를 점수 자리에 매핑하지 않는다. 대신 **Task 5의 칩 경로가 그 자리를 채운다** — 라이프사이클로만 끝나는 호출도 그 턴의 칩이 중계되면서 점수가 원장에 들어간다. 이것이 Task 5가 선택이 아니라 필수인 이유다.

- [ ] **Step 4: 시험**

```bash
uv run pytest -q tests/services/test_apply_settlement.py tests/services/test_chat_svc.py tests/services/test_call_finalization.py
uv run pytest -q -m pg tests/integration/test_call_finalization_postgres.py
```

- [ ] **Step 5: 커밋**

```
feat(affinity): 정산이 챕터 점수를 원장에 반영한다

apply_settlement 가 axes 대신 settlement.affinityScore · affinityTarget 을 읽는다.
PASS 면 affinity_score 를 절대값으로 쓰고 affinity_offset 에 target 을 더한다.
멱등성은 member_stage_settlement.run_id UNIQUE 가 그대로 보장한다.

4축은 080 에서 은퇴했으므로 Settlement · StoredSettlement 의 axes 필드를 지운다.
member_stage_settlement.axes 컬럼은 과거 기록이라 남긴다.
```

---

## Task 3: 칩을 중계 화이트리스트와 정규화에 넣는다

**한 줄 가치:** api-svc가 `assessment_ready`를 프로토콜 위반으로 죽이지 않고 앱 쪽으로 흘린다.

**Files:**
- Modify: `app/services/chat_stream/sse.py` (`_DURABLE_EVENTS` 18행, `_normalize_event_data` 497행)
- Test: `tests/test_chat_stream_sse.py` (기존 파일 확장)

**Interfaces:**
- Consumes: chat-svc `assessment_ready` 프레임 `data: {generationJobId, runId, turnNo, affinity, reaction}`.
- Produces: `normalize_public_frame`이 `assessment_ready`를 `NormalizedStreamFrame`으로 돌려준다. `data`의 키 순서는 `generationJobId, turnNo, attempt, affinity, reaction`.

- [ ] **Step 1: 실패 시험**

`tests/test_chat_stream_sse.py`에 시험을 더한다. chat-svc가 실제로 보내는 프레임 문자열을 그대로 넣는다:

```
id: 91
event: assessment_ready
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":3,"affinity":{"score":42,"target":60},"reaction":{"polarity":"POSITIVE","category":"EXPRESSION","turnTotal":5,"label":"표현이 통했어요"}}
```

기대: `normalize_public_frame`이 `UpstreamProtocolError`를 올리지 않는다. `frame.attempt == state.attempt`다(프레임에 `attempt`가 없어도). `frame.terminal is False`다. `frame.data`의 키 순서가 `generationJobId, turnNo, attempt, affinity, reaction`이다. `affinity`·`reaction` 딕셔너리는 **손대지 않고 그대로** 통과한다 — api-svc는 그 안을 해석하지 않는다.

**`reaction`이 `null`인 프레임도 시험한다.** chat-svc `reaction`은 게이트가 있는 계약에서도 `category`가 `None`일 수 있다. `reaction` 자체가 `null`로 와도 그대로 통과시킨다.

- [ ] **Step 2: 구현**

`_DURABLE_EVENTS`에 `"assessment_ready"`를 더한다. `_PUBLIC_EVENTS`는 합집합이라 자동으로 포함된다. durable이므로 SSE `id`가 필수라는 기존 검사가 그대로 적용된다 — chat-svc는 `event_id=str(event.event_id)`로 보내므로 맞는다.

`_normalize_event_data`에 분기를 더한다. **`common["attempt"]`를 요구하는 줄보다 먼저 처리해야 한다.** 일시 프레임(`draft_delta`·`draft_reset`)이 `_EPHEMERAL_EVENTS`로 빠지는 자리와 같은 층위다. 칩은 durable이지만 `attempt`를 들고 오지 않는다는 점이 다르다:

```python
if event not in _EPHEMERAL_EVENTS and event != "assessment_ready":
    common["attempt"] = _required_positive_int(source, "attempt")
```

그리고 분기에서:

```python
elif event == "assessment_ready":
    # 칩은 attempt 를 들고 오지 않는다(chat-svc 계약). 지금 중계 중인 시도에
    # 속하므로 일시 프레임과 같은 규칙으로 채운다. affinity · reaction 은 우리가
    # 해석하지 않는다 — 점수 계산은 chat-svc 의 몫이다(SDD 09 §10).
    common["affinity"] = _required_mapping(source, "affinity")
    if "reaction" in source:
        common["reaction"] = source["reaction"]
```

`_required_mapping`은 새 도우미다. `source.get(key)`가 `dict`가 아니면 `UpstreamProtocolError`를 올린다. `reaction`은 `None`을 허용하므로 `_required_mapping`을 쓰지 않고 있을 때만 그대로 넘긴다.

`attempt` 채우기와 키 순서는 `normalize_public_frame`의 일시 프레임 블록(`sse.py` 291~300행)과 같은 자리에서 처리한다. **키 순서 계약을 지킨다:** `generationJobId` → `turnNo` → `attempt` → 나머지(원래 순서 유지). 일시 프레임 블록을 그대로 재사용할 수 있으면 그렇게 한다 — 조건을 `event in _EPHEMERAL_EVENTS or event == "assessment_ready"`로 넓히고, 칩일 때는 `draftId` 대신 `affinity`·`reaction`이 실린다.

- [ ] **Step 3: 시험**

```bash
uv run pytest -q tests/test_chat_stream_sse.py tests/test_opening_stream.py
uv run pytest -q -x
```

- [ ] **Step 4: 커밋**

```
feat(chat-stream): 칩을 공개 이벤트로 받는다

assessment_ready 를 _DURABLE_EVENTS 에 넣고 정규화 분기를 더한다. 칩은
attempt 를 들고 오지 않으므로 일시 프레임과 같은 규칙으로 state.attempt 를
채운다. affinity · reaction 은 해석하지 않고 그대로 흘린다 — 점수 계산은
chat-svc 의 몫이다(SDD 09 §10).
```

---

## Task 4: 종단 뒤에 오는 칩을 자르지 않는다

**한 줄 가치:** 대사가 끝난 뒤 도착하는 칩이 실제로 앱에 도달한다. 지금은 terminal 규칙 두 곳이 그 프레임을 잘라낸다.

**Files:**
- Modify: `app/services/chat_stream/sse.py` (321행의 `"event followed terminal"` 거부)
- Modify: `app/api/routes/conversation_stream.py` (`_relay_frames` 604~624행)
- Modify: `app/config.py` (`chat_stream_assessment_grace_seconds`)
- Test: `tests/test_opening_stream.py` (기존 파일 확장)
- Test: `tests/test_conversation_stream_api.py` (terminal 뒤 칩 시나리오)

**Interfaces:**
- Produces: `Settings.chat_stream_assessment_grace_seconds: float`(기본 `20.0`, `gt=0`). chat-svc `ASSESSMENT_GRACE_SECONDS`와 같은 값이어야 한다 — 저쪽이 20초 동안 붙들고 있으므로 이쪽이 그보다 짧으면 칩을 놓친다.

- [ ] **Step 1: 실패 시험 — 정규화**

`tests/test_opening_stream.py`에 시험을 더한다. `state.terminal`이 이미 `True`인 상태에서 `assessment_ready` 프레임을 넣으면 통과한다. 같은 상태에서 `sentence` 프레임을 넣으면 예전처럼 `"event followed terminal"`로 죽는다. **이 두 시험이 한 쌍이다** — 예외를 넓히지 않았다는 증거다.

- [ ] **Step 2: 실패 시험 — 중계**

`tests/test_conversation_stream_api.py`에 시험을 더한다. 업스트림이 `accepted` → `sentence` → `output_ready` → `assessment_ready` 순으로 보내면 중계된 바이트에 칩 프레임이 들어 있다. 그리고 `output_ready` 뒤에 `sentence`가 오면 그 전에 끊긴다.

**유예 창 시험을 따로 쓴다.** 칩이 종단보다 늦게 오는 경우(업스트림이 `output_ready`를 보낸 뒤 잠시 멈췄다가 칩을 보내는 경우)에 칩이 도달한다. 그리고 유예가 지나면 연결이 닫힌다 — `chat_stream_assessment_grace_seconds`를 작게(0.1초) 설정해 시험 시간을 줄인다.

- [ ] **Step 3: 구현 — `sse.py`**

`normalize_public_frame` 321행을 고친다:

```python
if state.terminal and event != "assessment_ready":
    raise UpstreamProtocolError("event followed terminal")
```

`state.terminal`은 그대로 둔다. 칩이 왔다고 종단이 무효가 되면 안 된다.

- [ ] **Step 4: 구현 — `_relay_frames`**

종단에서 즉시 `return`하지 않고, **종단을 흘린 뒤 유예 창 동안 계속 읽는다.** 칩이 오면 그 프레임을 흘리고 닫는다. 유예가 지나면 닫는다. `first_frame`이 terminal인 경우(준비된 오프닝)는 그대로 즉시 닫는다 — 오프닝에는 칩이 없다(턴이 아니다).

형태는 이렇게 된다:

```python
async for frame in frames:
    normalized = normalize_public_frame(frame, relay_state.contract)
    if normalized.ignored:
        continue
    if normalized.event == "output_ready":
        normalized = await resolve_frame_audio(normalized, audio_resolver, turn_id=turn_id)
    if normalized.terminal:
        if not await _reconcile_terminal(normalized):
            return
        _log_terminal(normalized)
        yield normalized.raw
        # 종단 뒤에도 칩이 온다. 유예 동안만 더 읽는다 — 칩을 만나면 그 자리에서 닫는다.
        async for late in _drain_late_chip(frames, relay_state=relay_state, turn_id=turn_id):
            yield late
        return
    yield normalized.raw
```

`_drain_late_chip`은 새 제너레이터다. `asyncio.timeout(grace)` 안에서 프레임을 읽고, `assessment_ready`면 `normalized.raw`를 yield한 뒤 return한다. 다른 이벤트가 오면 `normalize_public_frame`이 `"event followed terminal"`로 죽고, 그 예외는 기존 `except (UpstreamProtocolError, ValueError)` 블록이 삼킨다 — 로그만 남고 연결이 닫힌다. **그 동작이 맞다.** 그 뒤에 오는 프레임은 계약 위반이다.

`chat_stream_assessment_grace_seconds`를 `config.py`에 더한다. `chat_stream_relay_send_timeout_seconds`(174행) 옆이 제자리다. `_drain_late_chip`은 이 값을 `get_settings()`에서 읽는다.

- [ ] **Step 5: 시험**

```bash
uv run pytest -q tests/test_opening_stream.py tests/test_conversation_stream_api.py tests/test_chat_stream_sse.py
uv run pytest -q -x
```

- [ ] **Step 6: 커밋**

```
feat(chat-stream): 종단 뒤에 오는 칩을 흘린다

assessment_ready 는 output_ready 뒤에 정상적으로 온다(chat-svc 계약). 그런데
normalize_public_frame 의 "event followed terminal" 거부와 _relay_frames 의
조기 반환 두 곳이 그 프레임을 잘라내고 있었다.

칩만 예외로 두고, 종단을 흘린 뒤 유예(기본 20초) 동안 더 읽는다. 칩을 만나면
그 자리에서 닫는다. 다른 이벤트는 예전처럼 계약 위반이다.
```

---

## Task 5: 중계하면서 칩을 원장에 반영한다

**한 줄 가치:** 앱이 보는 게이지와 칩이 api-svc 원장에서 나온다. 이 태스크가 "api-svc가 점수의 원장"이라는 확정 설계를 코드로 만든다.

**Files:**
- Add: `app/services/character/affinity_ledger.py`
- Modify: `app/api/routes/conversation_stream.py` (`_relay_frames`·`_drain_late_chip`에서 반영 호출)
- Test: `tests/services/test_affinity_ledger.py` (신규)
- Test: `tests/test_conversation_stream_api.py` (반영 경로)
- Test: `tests/integration/` (필요하면 `-m pg` 1건)

**Interfaces:**
- Produces: `apply_turn_chip(db, *, member_id, character_id, run_id, turn_no, score, target) -> bool`. 반영했으면 `True`, 이미 반영된 턴이라 버렸으면 `False`.
- Consumes: Task 1의 네 컬럼, `app/services/conversation/finalization.py`의 `lock_pair`.

- [ ] **Step 1: 실패 시험 — 원장 함수**

`tests/services/test_affinity_ledger.py`를 만든다.

- `(run_id, turn_no=3, score=42)`를 반영하면 `affinity_score == 42`, `affinity_last_turn == 3`이 된다.
- 같은 `turn_no`로 다시 부르면 `False`를 돌려주고 값이 변하지 않는다. **이것이 멱등성의 핵심 시험이다.**
- `turn_no=2`(더 작은 값)를 부르면 `False`이고 값이 변하지 않는다. 늦게 도착한 옛 칩이 새 점수를 덮어쓰면 안 된다.
- `turn_no=4`를 부르면 반영된다. 점수는 **절대값으로 덮어쓴다** — `score=50`을 보내면 `affinity_score`가 50이지 92가 아니다.
- `run_id`가 바뀌면 `affinity_score`가 **0으로 리셋되고** `affinity_last_turn`도 새 run 기준으로 다시 센다. 새 챕터 세션·리트라이가 0점에서 시작한다는 확정 설계를 코드로 만드는 자리다.
- `affinity_offset`은 이 함수가 건드리지 않는다.

- [ ] **Step 2: 실패 시험 — 중계 경로**

`tests/test_conversation_stream_api.py`에 시험을 더한다. 중계가 칩을 흘리면 그 시점에 `member_character` 행의 `affinity_score`가 갱신된다. 반영이 실패해도 **중계는 계속된다** — 원장 쓰기 실패가 앱의 칩 수신을 막으면 안 된다. 실패는 로그로만 남긴다.

- [ ] **Step 3: 구현 — `apply_turn_chip`**

`app/services/character/affinity_ledger.py`에 함수 하나를 둔다. `relationship.apply_settlement`와 같은 모양으로 쓴다: `lock_pair`를 먼저 잡고, 행을 `populate_existing`으로 읽고, `affinity_last_turn`과 `run_id`를 비교해 가드를 통과하면 값을 쓴다.

**run_id 비교를 위해 "마지막 run"을 어디에 두는지 결정해야 한다.** 선택지는 둘이다. (a) `affinity_last_turn` 옆에 `affinity_run_id`(Text, nullable)를 더한다 — 081에 함께 넣는다. (b) `member_stage_settlement`처럼 별도 표를 둔다. **(a)로 간다.** 칩 하나 반영에 표를 하나 더 두면 조인이 붙고, 이 값은 점수와 같은 트랜잭션 안에서만 움직이므로 같은 행에 있는 것이 맞다. Task 1의 081과 모델에 `affinity_run_id`를 함께 넣는다.

가드 순서는 이렇다. `row.affinity_run_id != run_id`면 **새 run이므로 `affinity_score = score`, `affinity_last_turn = turn_no`, `affinity_run_id = run_id`로 리셋한다.** 같으면 `turn_no <= row.affinity_last_turn`일 때 `False`, 아니면 `affinity_score = score`와 `affinity_last_turn = turn_no`만 쓴다.

**절대값을 쓴다.** 증감을 더하지 않는다(§사용자 확정 설계 4). 늦게 도착한 칩이 있으면 그 칩의 점수로 덮어쓰는 것이 아니라 **버린다** — 위 가드가 그 일을 한다.

**`affinity_last_turn`이 `None`인 경우를 반드시 처리한다.** Task 2의 정산은 `affinity_score`를 쓰면서 `affinity_last_turn`은 건드리지 않는다. 평가 워커가 한 번도 돌지 않은 run은 정산만 있고 칩이 없어 `affinity_last_turn`이 `None`이다. 그 상태에서 늦은 칩이 오면 `turn_no <= None`이 되어 파이썬에서 `TypeError`가 난다. 비교는 `row.affinity_last_turn is not None and turn_no <= row.affinity_last_turn`으로 쓴다.

**정산도 `affinity_run_id`를 찍게 한다.** Task 2의 `_record_affinity`는 점수와 offset만 쓰고 run 신원은 남기지 않는다. 그대로 두면 "이 점수가 어느 run의 것인가"가 원장에서 사라져, 정산이 쓴 점수를 새 run의 칩이 덮는 경로가 우연에 기대게 된다. **이 태스크에서 `_record_affinity`에 `row.affinity_run_id = run_id` 한 줄을 더한다.** 그러면 새 챕터 세션의 첫 칩이 `affinity_run_id != run_id`로 걸려 점수를 0에서 다시 세고, 정산이 늦게 도착해도 다음 칩이 절대값으로 바로잡는다.

- [ ] **Step 4: 구현 — 중계에서 호출**

`_relay_frames`의 본문 루프와 `_drain_late_chip`에서 `normalized.event == "assessment_ready"`일 때 `apply_turn_chip`을 부른다. 필요한 값은 `relay_state.member_id`·`relay_state.character_id`·`relay_state.run_id`(이미 `_RelayState` 90행에 있다)와 프레임의 `turnNo`·`affinity.score`다. `member_id`가 `None`이면(비로그인) 반영하지 않고 그냥 흘린다.

DB 세션은 `_reconcile_terminal`이 쓰는 것과 같은 `_session(AsyncSessionLocal)` 패턴을 쓴다. **중계를 막지 않도록 짧은 트랜잭션 하나로 끝내고, 예외는 삼켜 로그만 남긴다.**

- [ ] **Step 5: 시험**

```bash
uv run pytest -q tests/services/test_affinity_ledger.py tests/test_conversation_stream_api.py
uv run pytest -q -m pg tests/integration/
uv run pytest -q -x
```

- [ ] **Step 6: 커밋**

```
feat(affinity): 중계가 칩을 원장에 반영한다

칩이 흐르는 자리에서 member_character 의 affinity_score 를 갱신한다.
경계를 넘는 값은 절대 점수다 — 증감을 더하지 않는다. 멱등성은
(run_id, turnNo) 와 affinity_last_turn 단조 가드가 지킨다. 새 run 이 오면
score 를 0 에서 다시 시작한다(새 챕터 세션·리트라이).

원장 쓰기 실패는 중계를 막지 않는다. 칩은 앱까지 가고 실패는 로그로 남는다.
```

## Task 6: 계약 문서와 ADR-0020의 모순을 닫는다

**한 줄 가치:** 지금 코드가 하는 일과 문서가 주장하는 일이 어긋난 곳을 없앤다. 다음 사람이 이 저장소를 읽을 때 4축 누적을 다시 살려야 한다고 오해하지 않게 한다.

**Files:**

- Modify: `docs/deployment/platform-api-chat-contract.md` (chat-svc)
- Modify: `llmwiki/decisions/ADR-0020-conversation-progression-ownership.md` (api-svc 워크트리)
- Modify: `docs/deployment/chat-svc-internal-api.md` (chat-svc, 841행 부근 `assessment_ready` 계약)

**Interfaces:**

- Consumes: Task 3~5가 만든 중계 계약(칩 화이트리스트, 종단 뒤 유예, 원장 반영)
- Produces: 문서만. 코드는 바뀌지 않는다.

**왜 문서가 코드 뒤에 오는가:** 칩이 어디서 잘리고 어디서 흐르는지는 Task 3~5가 정한다. 문서를 먼저 고치면 실물과 어긋난 문서가 한 태스크 동안 남는다. 반대 순서로 두면 문서가 코드를 그대로 옮겨 적는다.

- [ ] **Step 1: chat-svc 계약 문서에 칩 중계 절을 더한다**

`docs/deployment/platform-api-chat-contract.md`에 `assessment_ready` 중계를 적는다. 적을 것은 넷이다. (a) 이 프레임은 POST 스트림이 아니라 저장소 재생(GET `/v1/runs/{run_id}/events`)에만 실린다. (b) api-svc는 이 이벤트를 화이트리스트에 넣어 정규화하고 앱으로 흘린다. (c) 종단 프레임 뒤에도 `chat_stream_assessment_grace_seconds`(기본 20초, chat-svc `ASSESSMENT_GRACE_SECONDS`와 같은 값) 동안 칩을 기다린다. (d) 이 프레임에는 `attempt`가 없다 — api-svc가 중계 상태의 값을 채운다.

`docs/deployment/chat-svc-internal-api.md`의 `assessment_ready` 계약 절(841행 부근)에는 "이 프레임은 `attempt`를 싣지 않는다. 중계자가 자기 상태로 채운다"를 한 줄 더한다. 이미 적혀 있으면 그대로 둔다.

- [ ] **Step 2: ADR-0020의 모순 블록을 닫는다**

`llmwiki/decisions/ADR-0020-conversation-progression-ownership.md`의 254행 부근 `⚠️ Contradiction` 블록을 지우고, 그 자리에 최종 결정을 적는다. 결정은 이렇다.

관계 진행의 원장은 `member_character.affinity_score` 하나다. 4축(`affinity_{axis}`)은 080에서 삭제되었고 되살리지 않는다. 판정은 chat-svc가 하고(단계 통과 여부와 게이지 증감을 정한다), 점수의 원장은 api-svc다. 경계를 넘는 값은 `(runId, turnNo)` 멱등키가 붙은 **절대 점수**이며 증감이 아니다. 새 챕터 세션과 리트라이는 점수를 0에서 시작한다.

원래 문단의 "각 run에 저장된 기준값으로 델타를 계산한다"는 문장은 이 결정과 어긋나므로 함께 고친다. `affinity_base` 기준 델타 계산은 더 이상 하지 않는다고 명시한다.

- [ ] **Step 3: 검증**

```bash
cd /Users/johnhuh619/projects/api-svc/.worktrees/retire-axes
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```

**`llmwiki validate`는 Task 1 시점에 이미 실패한다.** 원인은 `llmwiki/raw/2026-09-18-retire-relationship-axes.md`(앞선 080 작업 커밋 `8c33c0f`가 넣은 파일)이고, 실패 사유는 frontmatter 필수 필드 여섯의 누락(`owners`·`tags`·`related_docs`·`verification`·`event_type`·`sensitivity`)과 `status`가 `archived`가 아닌 것, `synthesis_status`·`ingested_into` 누락, 그리고 34행 이후의 영어 본문이다. **이 태스크에서 그 파일도 함께 고친다** — 4축 은퇴를 적은 원자료이므로 ADR-0020 개정과 같은 사안이고, 남겨 두면 게이트가 영영 빨간 채로 남는다. 본문은 한국어로 다시 쓰고, frontmatter는 같은 디렉터리의 다른 raw 문서를 본떠 채운다.

`WARNING` 줄 셋(`CONTRACT-0001`·`ADR-0008`·`ADR-0009`의 "source path is newer than document")은 이 태스크가 만든 것이 아니고 게이트를 실패시키지 않는다. 그대로 둔다.

- [ ] **Step 4: 커밋**

api-svc 워크트리:

```
docs(adr): 호감도 원장을 member_character.affinity_score 하나로 확정한다

4축 은퇴가 최종 결정임을 ADR-0020에 반영하고 contradiction 블록을 지운다.
경계를 넘는 값은 (runId, turnNo) 멱등키가 붙은 절대 점수이며, 새 챕터
세션과 리트라이는 0에서 시작한다는 것을 명시한다.
```

chat-svc:

```
docs(contract): 칩 중계 계약과 종단 뒤 유예를 적는다

assessment_ready 가 재생 스트림에만 실리고, attempt 없이 오며, 종단 뒤
유예 동안 중계된다는 것을 계약 문서에 남긴다.
```

## Task 7: 캐릭터 응답의 게이지를 실제 값으로 채운다

**한 줄 가치:** 앱이 캐릭터 화면을 열 때 보는 `affinity`가 빈 사전이 아니라 `offset + score`가 된다. 지금은 이 필드가 자리표시자라 앱이 게이지를 그릴 값을 캐릭터 응답에서 받지 못한다.

**Files:**

- Modify: `app/api/routes/characters.py` (api-svc 워크트리, 238행 `affinity={}`)
- Modify: `app/api/schemas/character.py` (api-svc 워크트리, 81행 주석)
- Modify: `app/services/character/relationship.py` 또는 새 조회 도우미 (api-svc 워크트리)
- Test: `tests/` (api-svc 워크트리, 캐릭터 상세 응답 시험)

**Interfaces:**

- Consumes: Task 1의 `affinity_score`·`affinity_offset` 컬럼
- Produces: `affinity: dict[str, int]` — SDD 09 §10이 정한 `offset + score` 형태

**SDD 09와의 관계:** SDD 09의 223~225행은 이 값을 `offset + score`로 정의한다. 080으로 4축이 사라졌으므로 키를 무엇으로 둘지가 남는다. **`{"total": offset + score}` 하나로 간다.** 앱은 게이지 하나만 그리면 되고, 챕터별 내역은 `affinity_stage_targets`가 이미 들고 있다. 키를 여러 개 두면 앱이 어느 것을 그릴지 다시 정해야 한다.

- [ ] **Step 1: 실패 시험**

캐릭터 상세 응답의 `affinity`가 비어 있지 않고 `offset + score`와 같은지 확인하는 시험을 더한다. 회원이 `affinity_score=30`, `affinity_offset=100`이면 `{"total": 130}`이 나와야 한다. 비로그인이면 `{}`를 유지한다 — 지금 계약을 깨지 않는다.

- [ ] **Step 2: 구현**

`characters.py`의 `affinity={}` 자리에서 `affinity={"total": row.affinity_offset + row.affinity_score}`로 바꾼다. 값을 읽는 자리는 이미 `member_character` 행을 읽고 있으므로 추가 조회가 붙지 않는다. 비로그인 경로에서는 행이 없으므로 빈 사전을 유지한다.

`app/api/schemas/character.py`의 81행 주석을 고친다. "누적 호감도 4축"은 더 이상 사실이 아니다. 새 주석은 "이 회원×캐릭터의 게이지 위치. `offset`(지나온 챕터 목표 합)과 `score`(이번 챕터 점수)의 합이다. 비로그인이면 빈 사전"으로 쓴다.

- [ ] **Step 3: 시험**

```bash
uv run pytest -q tests/ -k "character"
uv run pytest -q -x
```

- [ ] **Step 4: 커밋**

```
feat(characters): 캐릭터 응답의 게이지를 offset + score 로 채운다

4축 은퇴로 비어 있던 affinity 자리표시자를 실제 값으로 바꾼다. 앱은
total 하나로 게이지를 그린다. 비로그인은 빈 사전을 유지한다.
```

---

## 범위 밖

이 계획은 아래를 **하지 않는다.** 실행 중 이것들이 필요해 보이면 그것은 범위가 샌 것이다.

| 무엇 | 왜 밖인가 |
|---|---|
| 캐릭터별 계수 표 반영 | 콘텐츠 팀의 계수 표가 아직 확정되지 않았다. 지금 넣으면 나중에 값을 다시 고쳐야 하고, 그때는 이미 원장에 반영된 점수와 어긋난다. |
| SDD 09 §3의 "챕터 넘어 이어지는 누적 게이지" 문구 | 사용자가 "새 챕터 세션은 0점 시작, 누적은 앱이 `offset + score`로 합침"으로 확정했다. SDD 문구가 그와 다르면 SDD 쪽을 고칠 일이지만, 이 계획의 어느 태스크도 SDD 본문을 다시 쓰지 않는다. Task 7이 `offset + score`를 구현하는 것으로 갈음한다. |
| api-svc 비스트리밍 경로(`send_turn` 202 폴링 503) | 별개의 문제다. 이 계획은 스트리밍 경로의 칩만 다룬다. |
| Phase B Task 4~6(admission 시점 발행) 재계획 | 평가 워커가 발화 생성 요청과 동시에 잡을 받는 일은 Phase B에서 이미 정리됐다. 이 계획은 그 결과를 전제로만 쓴다. |
| 레거시 워커 경로의 SYSTEM 병합 문제 | 레거시 경로는 이미 삭제됐다. 되살리지 않는다. |
| 스트리밍 중간 청크의 safety 등급 | 칩과 무관하다. |
| 부정 코드 7종의 발행 경로 검증 | 사용자 지시가 "마이그레이션 완료 이후에 검증"이다. Task 1~7이 끝난 뒤의 일이다. |
| 앱 UI(게이지 렌더링, 칩 표시) | 이 저장소 밖이다. Task 7은 앱이 읽을 값을 응답에 실어 줄 뿐이다. |

---

## 품질 기준

태스크마다 아래 둘을 모두 만족해야 닫힌다.

1. **독립으로 검증 가능한 산출물.** 각 태스크의 마지막 스텝은 명령 하나와 기대 출력이다. 앞뒤 태스크 없이 그 명령만으로 성패가 갈려야 한다. Task 1·2·5·7은 api-svc 시험으로, Task 3·4는 chat-svc 시험으로 갈린다. Task 6은 문서만 바꾸므로 `llmwiki validate`가 그 몫을 한다.
2. **사용자가 알아볼 한 줄 가치.** 각 태스크 머리의 "한 줄 가치"가 그것이다. 구현 용어 없이 무엇이 달라지는지 말할 수 없으면 그 태스크는 아직 범위가 덜 잡힌 것이다.

태스크가 닫히는 조건은 셋이다. (a) 그 태스크의 시험 명령이 통과한다. (b) diff를 컨트롤러가 읽고 범위를 넘지 않았음을 확인한다. (c) 커밋이 남는다. 커밋이 없는 태스크는 다음 태스크가 그 위에 서지 않는다.
