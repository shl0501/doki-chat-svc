# 콘텐츠 정의 DB 서빙 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 모든 JSON 콘텐츠 정의(persona·관계 프로필·quest·챕터 자산·모델 설정)를 DB에서 서빙해,
캐릭터를 챕터에 연결하는 일이 코드 변경 없이 "quest JSON 1개 저작 + publish 실행"이 되게 한다.

**Architecture:** 3층 분해다. 챕터 **모듈**(구조·게이트·정산 규칙)은 코드가 소유하고,
**바인딩·시퀀스**(누가 어떤 내용으로, 어떤 순서로)는 versioned 콘텐츠 정의가 소유하며,
**런타임 상태**는 기존 DB가 소유한다. 저작 정본은 계속 git `data/`의 JSON이고, publish CLI가
그것을 `content_definitions`(불변 revision 본문) + `content_pointers`(현재 서빙본)에 밀어 넣는다.
서빙 서버는 `data/`를 읽지 않고, 평가·테스트는 파일 adapter를 계속 쓴다.

**Tech Stack:** Python 3.12, uv, FastAPI, SQLAlchemy Core 2.x, alembic, psycopg 3, pytest, ruff,
React + Vite + TypeScript(`apps/poc-web`).

**설계 정본:** `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`
(Draft v1.1). 이 계획의 `§` 참조는 전부 그 문서를 가리킨다. 설계 결정을 재논의하지 않는다 —
막히면 스펙을 읽고, 스펙에도 없으면 사용자에게 묻는다.

## Global Constraints

모든 태스크의 요구사항에 이 절이 암묵적으로 포함된다.

- **기존 3개 chapterId·Golden·런타임 거동은 불변이다.** `FIRST_MEETING_CAFE` /
  `FIRST_DATE_MUSICAL` / `SOME_DATE_YAJANG`, 계약 값, 정산 규칙 버전, run DTO의 사용자 노출
  문자열이 바뀌면 회귀다.
- **versioned 자산을 제자리 수정하지 않는다.** `data/` 아래 persona·프로필·챕터 자산·모델 설정
  파일의 내용을 바꾸지 않는다(이 계획이 추가하는 것은 `data/quests/` 2개뿐이다). publish의
  hash 강제가 이 규율을 기계적으로 검사한다(§7.2-4a).
- **로더 생성자 시그니처를 바꾸지 않는다.** `Local(Persona|RelationshipProfile|ModelConfig|
  Prompt)Registry.__init__(directory)` 호출이 src 55 / tests 74, 총 129곳이다(§8.1).
- **`content_hash`는 publish 시점 파일 raw bytes의 sha256이고 다시 계산하지 않는다**(§14-1).
  저장 형식은 JSONB가 아니라 TEXT다 — 재직렬화하면 Golden·Langfuse parity가 전량 깨진다(§5.2).
- **import 방향**: `poc_api` / `evaluation` / `adapters/storage` → `domain` / `ports` /
  `adapters/content`. 역방향 금지(§8.4).
- **에러 메시지 문자열을 바꾸지 않는다.** `tests/test_modular_persona.py`(12건)·
  `tests/test_relationship_profiles.py`(13건)이 `match=`로 고정한다.
- **게이트는 pg를 포함한 전체 실행이다.** 기본 `uv run pytest -q`는 `pg` 마커 74건을 조용히
  skip하므로 DB 작업을 전혀 검증하지 못한다(§12.1). 각 페이즈 종료 게이트는 반드시
  `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q`로 본다
  (`docker compose up -d postgres` 선행).
- **lint**: `uv run ruff check .`. 설계 시점 기존 오류 1건
  (`docs/character-authoring/modern-women-100-v1/validate_portfolio.py:308` `I001`)은 이 작업과
  무관한 untracked 파일이므로 고치지 않는다. **새 오류 0건**이 게이트다.
- **커밋은 태스크 단위로 한다.** 커밋 메시지 본문은 저장소 템플릿(`[왜]`/`[무엇을]`/`[영향]`)을
  따른다. `git add -A`를 쓰지 않는다 — 워킹 트리에 병행 세션 소유의 미커밋 변경이 다수 있다.
- **untracked 대상 파일은 두 커밋으로 나눈다.** 이 저장소에는 git에 없는 이전 세션의 미커밋
  작업이 많고, 그중 일부를 이 계획이 수정 대상으로 삼는다. 그런 파일을 건드릴 때는 (1) 먼저
  손대지 않은 상태 그대로 `chore: track <파일>` 커밋으로 편입하고, (2) 그다음 태스크의 실제
  변경을 별도 커밋으로 올린다. 한 커밋에 섞으면 리뷰어가 수백 줄의 남의 코드 속에서 몇 줄을
  찾아야 하고, 무엇이 편입됐는지도 기록에 남지 않는다.
  현재 남은 untracked 대상: `apps/poc-web/src/state/{progress.ts,useProgress.ts,progress.test.ts}`,
  `apps/poc-web/src/api/mock/handlers.test.ts` (전부 Phase 4).
  (Phase 1 Task 5는 이 규칙이 생기기 전에 실행돼 `chapter_progression.py`와
  `tests/test_cross_chapter_carryover.py`를 한 커밋에 편입했다 — 사용자 승인 후 그대로 둔다.)
- **`.env`의 키를 로그·artifact·커밋에 출력하지 않는다.**
- **워킹 트리를 되돌리는 git 명령을 쓰지 않는다.** `git stash`(push/pop 모두), `git checkout --`,
  `git restore`, `git clean`, `git reset --hard`는 전부 금지다. 이 저장소에는 병행 세션의
  미커밋 변경 70여 건과 **다른 브랜치에서 만든 오래된 stash**가 있어서, 이 명령들은 남의
  작업을 조용히 덮어쓰거나 엉뚱한 stash를 꺼낸다. (2026-08-12 Phase 2 Task 2에서 실제로
  발생했다 — 구현자가 이미 커밋된 파일에 `git stash push`를 걸었고 "저장할 변경 없음"으로
  아무것도 쌓이지 않은 상태에서 `git stash pop`을 실행해, 2026-08-09 `codex/persona-r5-carryover`
  브랜치의 stash를 꺼내려다 병행 세션 파일과 충돌해 거부됐다. 다행히 적용 전 거부라 피해는
  없었다.) 실패 테스트(RED)를 재현하려고 파일을 일시적으로 치워야 하면 `mv`로 옮겼다가
  되돌린다.

## 발행한 콘텐츠와 pg 테스트는 같은 네임스페이스를 쓴다 (2026-08-13 실측)

`relationship-quest-content publish`로 실 `data/` 트리를 발행해 두어도, **`pg` 마커 테스트를
DB URL과 함께 실행하면 `pg_content_clean` 픽스처가 콘텐츠 테이블을 비워 발행분이 사라진다.**
Phase 2 Batch B에서 실제로 두 번 발생했다.

- 기본 `uv run pytest -q`(게이트 스크립트 포함)는 `RQC_DATABASE_URL`이 없어 pg 테스트를 skip
  하므로 발행분을 지우지 않는다. 지우는 것은 DB URL을 준 pg 실행뿐이다.
- **따라서 Phase 3·4의 테스트는 발행해 둔 실 콘텐츠에 의존하면 안 된다.** 필요한 콘텐츠는
  테스트가 스스로 픽스처로 발행한다(픽스처 revision에는 `fixture-` 접두사를 붙인다).
- 수동 확인·데모용으로 실 콘텐츠가 필요하면 pg 실행 **뒤에** `publish`를 다시 돌린다.
- 근본 해법(테스트 전용 스키마 분리, 또는 `fixture-` 접두사만 지우는 정리)은 최종 리뷰에서
  판단한다 — 지금 범위를 늘리지 않는다.

## 태스크 번호 규약

태스크 번호는 **페이즈 안에서만** 유효하다(Phase 1의 Task 3과 Phase 2의 Task 3은 다른 태스크다).
태스크 본문의 "Task N" 참조는 같은 페이즈 안을 가리킨다. 페이즈는 순서대로 실행한다 — 앞
페이즈의 종료 게이트를 통과하기 전에 다음 페이즈를 시작하지 않는다.

## 파일 구조

이 계획이 만들거나 크게 바꾸는 파일과 각자의 책임이다.

**신설 — 콘텐츠 정의 계층**

| 파일 | 책임 |
| --- | --- |
| `src/relationship_quest_chat/domain/chapter/module_registry.py` | chapterId → 계약 빌더·시작 관계 정본·표시 메타. 챕터 카탈로그의 단일 정본 |
| `src/relationship_quest_chat/domain/quest/models.py` | `QuestSpec`/`QuestChapterBinding`/`parse_quest` — 캐릭터별 챕터 시퀀스와 revision pin |
| `src/relationship_quest_chat/domain/content/resolvers.py` | source 중립 타입별 해석 함수(persona/profile/asset/model config/quest) |
| `src/relationship_quest_chat/ports/content_registry.py` | `ContentDefinitionSource` Protocol과 에러 타입 |
| `src/relationship_quest_chat/adapters/content/file_source.py` | `data/` 디렉토리 구현(평가·테스트용) |
| `src/relationship_quest_chat/adapters/content/pg_source.py` | PostgreSQL 구현(서빙용). revision 캐시 + pointer 매 조회 |
| `src/relationship_quest_chat/adapters/storage/postgres/content_schema.py` | 콘텐츠 테이블 2개. **chat metadata와 분리된 별도 MetaData** |
| `src/relationship_quest_chat/content_cli/loader.py` | `data/` 트리 로드·인코딩 검증·revision 도출·교차 참조 검증 |
| `src/relationship_quest_chat/content_cli/publish.py` | 단일 트랜잭션 발행과 드리프트 verify |
| `src/relationship_quest_chat/content_cli/__main__.py` | `relationship-quest-content` 콘솔 스크립트 |
| `migrations/versions/0002_content_definitions.py` | 콘텐츠 테이블 2개 + `chapter_runs.content_revisions` |
| `data/quests/{han-seoyun,wang-dagyeong}-quest-v1.json` | 캐릭터↔챕터 바인딩 정본 |
| `apps/poc-web/src/api/catalog.ts` | 카탈로그 API 클라이언트 |

**크게 바뀌는 기존 파일**

| 파일 | 변경 |
| --- | --- |
| `domain/chapter/contract.py` | 계약 빌더 3종에 `assets` 키워드 옵션 |
| `domain/chapter/template_assets.py` | 순수 파서 `parse_chapter_assets` 공개 |
| `domain/prompting/registry.py`, `relationship_profiles.py`, `domain/model_config.py` | IO/파싱 분리(생성자 시그니처 불변) |
| `poc_api/generation.py` | `R5_CHARACTER_PINS` 삭제, revision 키 lazy 해석, `apiKeyEnv` 키 배선 |
| `poc_api/service.py` | quest 기반 run 생성, 자산 주입, pin 기록, `list_characters()` |
| `poc_api/chapters.py` | module registry 위임 |
| `adapters/storage/split_serde.py` | `poc_api` 역방향 import 해소, 자산 주입 매개변수 |
| `adapters/storage/postgres/{schema,repository}.py`, `split_in_memory.py`, `ports/split_run_repository.py` | `content_revisions` pin 쓰기·읽기 |
| `chat_worker/{loop,__main__}.py` | pin 기반 콘텐츠 해석 |
| `apps/poc-web/src/config/catalog.ts` | **삭제**(API로 대체) |

---

## Phase 0 — 베이스라인 재측정

**Files:** 없음(측정 전용)

**Interfaces:**
- Consumes: 없음
- Produces: 이후 모든 페이즈 게이트의 판정 기준이 되는 통과/skip 수치

설계 §12.1이 기록한 값(1204 passed / 74 skipped, ruff 기존 오류 1건)은 **설계 시점 참고치**다.
워킹 트리가 dirty하고 병행 세션의 미커밋 변경이 있으므로, 실제 게이트는 지금 측정한 값이다.

- [ ] **Step 1: 브랜치 확인**

```bash
git rev-parse --abbrev-ref HEAD
git log --oneline -1
```

Expected: `feat/content-definitions-db-serving`, 최신 커밋이 설계 문서 커밋

- [ ] **Step 2: DB 없는 전량 실행**

Run: `uv run pytest -q`

기록: passed 수, skipped 수. (설계 시점 값은 1204 / 74였다.)

- [ ] **Step 3: DB 포함 전량 실행**

```bash
docker compose up -d postgres
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q
```

기록: passed 수. **skipped가 0이어야 한다** — 0이 아니면 DB 연결이 안 된 것이므로 원인을 먼저
해결한다(계획 전체의 게이트가 무의미해진다).

- [ ] **Step 4: lint 기준선**

Run: `uv run ruff check .`

기록: 오류 목록. 설계 시점에는 `validate_portfolio.py:308 I001` 1건이었다.

- [ ] **Step 5: 측정값을 이 파일에 적는다**

이 절 아래에 `측정 결과(YYYY-MM-DD)` 소제목으로 세 수치를 적고 커밋한다.

### 측정 결과 (2026-08-12, 커밋 `9007d85`)

| 실행 | 결과 |
| --- | --- |
| `uv run pytest -q` | **2 failed, 1299 passed, 74 skipped** |
| `RQC_DATABASE_URL=… uv run pytest -q` | **2 failed, 1373 passed, 0 skipped** |
| `uv run ruff check .` | 오류 1건 (`docs/character-authoring/modern-women-100-v1/validate_portfolio.py:308` `I001`) |

DB는 병행 세션이 띄운 컨테이너 `chat-db-persistence-postgres-1`(localhost:54329)을 그대로
쓴다. `alembic_version = 0001_chat_schema`, `chapter_runs` 0행이다.

**⚠️ 베이스라인이 red다. 이 2건은 이 계획과 무관한 병행 세션의 미커밋 작업이다.**

```text
tests/test_causal_challenge_execution.py::test_completed_subset_manifest_records_pinned_and_observed_judge_identity
tests/test_causal_challenge_execution.py::test_subset_execution_keeps_quality_and_infrastructure_failure_semantics[failure0-FAIL-1.0-quality_failure]
tests/test_causal_challenge_execution.py::test_subset_execution_keeps_quality_and_infrastructure_failure_semantics[failure1-INCOMPLETE-0.0-infrastructure_error]
tests/test_causal_challenge_execution.py::test_execution_requires_zero_temperature_from_the_judge_model_policy
```

(파라미터화 때문에 실패 노드는 4개로 보이지만 pytest 집계는 2 failed다.)

원인: untracked `tests/test_causal_challenge_execution.py`(2026-08-12 21:53 생성)가 요구하는
evaluator 모델 정책 `temperature == 0.0`을 `data/models/assessor-openai-gpt-5-6-luna-low-v1.json`이
만족하지 않는다(`temperature`가 `None`). 둘 다 이 계획의 범위 밖이다.

**따라서 이 계획의 모든 페이즈 게이트는 다음과 같이 판정한다.**

- `pytest`: 위 2건 **외에** 실패가 없으면 통과. passed 수는 위 기준값 + 해당 페이즈의 신규
  테스트 수여야 한다.
- 병행 세션이 그 작업을 커밋해 green이 되면 기준값을 갱신하고 이 표에 각주를 남긴다.
- **`tests/test_causal_challenge_execution.py`와 `src/relationship_quest_chat/evaluation/causal_challenge_*.py`,
  `data/models/assessor-*.json`을 고치지 않는다.** 병행 세션 소유다. 이 파일들이 실패한다는
  이유로 손대면 남의 작업을 덮어쓴다.
- 워킹 트리에 병행 세션의 미커밋 변경 66건이 있다. **`git add -A`·`git commit -a`를 쓰지 않고**
  각 태스크가 실제로 만든 파일만 이름으로 스테이징한다.

```bash
git add docs/superpowers/plans/2026-08-12-content-definitions-db-serving.md
git commit -m "docs(plan): record the pre-implementation baseline"
```

---

## Phase 1 — 챕터 모듈 registry 수렴

설계 정본: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md` §9.1, §8.4, §13 Phase 1.

이 페이즈는 **순수 리팩터**다. 파일 경로를 그대로 쓰고 DB를 도입하지 않으며, 런타임 거동·계약 값·Golden pin·DTO 문자열이 하나도 바뀌지 않는다. 산출물은 `domain/chapter/module_registry.py` 하나와, 그것을 읽도록 바뀐 호출처 3곳(`poc_api/chapters.py`, `application/chapter_progression.py`, `adapters/storage/split_serde.py`)이다.

측정된 현행 사실(계획 작성 시점 워킹 트리에서 직접 확인):

- `poc_api/chapters.py`의 `initial_state` 수치 — ch1 `RelationshipState()` 기본값(STRANGER/10/10/10/5), ch2 `ACQUAINTANCE/35/30/35/30`, ch3 `FLIRTING/55/50/55/50`. 뒤 두 개는 `data/evaluation/core-first-date-golden-v0.2.0`·`core-some-date-golden-v0.2.0`의 `initialRelationshipState`와 일치한다.
- `chapter_spec`/`PocChapterSpec`/`CHAPTERS` 참조는 src 9곳(`split_serde.py` 2 + import 1, `generation.py` 2 + import 1, `service.py` 3 + import 1)과 tests 3개 파일이다.
- 계약 빌더 3종의 참조는 src/tests 합계 298행에 흩어져 있다 — 그래서 `assets`는 **키워드 옵션**이고 필수 인자로 승격하지 않는다(§9.2).

---

### Task 1: 계약 빌더 3종에 `assets` 키워드 옵션 추가

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py:6`, `:74`, `:119-126`, `:174-197`
- Test: `tests/test_chapter_contract.py`

**Interfaces:**
- Consumes: `ChapterPromptAssets`(`domain/chapter/template_assets.py:30`), `load_chapter_assets(chapter_id, *, directory=...)`(`:49`)
- Produces:
  - `first_meeting_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract` (자산 미사용, 인자 무시)
  - `first_date_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract`
  - `some_date_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract`

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_chapter_contract.py` 맨 끝에 추가하고, 상단 import를 `ChapterPromptAssets`까지 넓힌다.

`tests/test_chapter_contract.py:20`의 import를 다음으로 교체:

```python
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    load_chapter_assets,
)
```

파일 끝에 추가:

```python
def _injected_assets() -> ChapterPromptAssets:
    """서빙 경로가 콘텐츠 source에서 해석해 넘길 자산의 대역."""

    return ChapterPromptAssets(
        chapter_asset_id="injected-context-v1",
        chapter_id="INJECTED_CHAPTER",
        scene_facts=("주입된 장면 사실",),
        relationship_canon=("주입된 관계 정본",),
        activity_candidates=(),
    )


def test_contract_builders_accept_an_injected_assets_keyword() -> None:
    """세 빌더가 같은 시그니처를 갖는다 — 모듈 registry의 `contract_factory`가 챕터를
    분기하지 않으려면 이것이 전제다(설계 §9.1·§9.2).

    ch1은 계약에 자산을 싣지 않으므로 주입값을 무시하고, ch2·ch3는 주입된
    `relationship_canon`을 그대로 싣는다.
    """

    injected = _injected_assets()

    assert first_meeting_contract(assets=injected) == first_meeting_contract()
    assert first_date_contract(assets=injected).starting_relationship_canon == (
        "주입된 관계 정본",
    )
    assert some_date_contract(assets=injected).starting_relationship_canon == (
        "주입된 관계 정본",
    )


def test_contract_builders_without_assets_still_read_the_asset_files() -> None:
    """기존 무인자 호출(src/tests 298행)은 파일 로더 경로를 그대로 탄다 — 거동 불변."""

    assert (
        first_date_contract().starting_relationship_canon
        == load_chapter_assets("FIRST_DATE_MUSICAL").relationship_canon
    )
    assert (
        some_date_contract().starting_relationship_canon
        == load_chapter_assets("SOME_DATE_YAJANG").relationship_canon
    )
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_chapter_contract.py::test_contract_builders_accept_an_injected_assets_keyword -v`

Expected: FAIL — `TypeError: first_meeting_contract() got an unexpected keyword argument 'assets'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/domain/chapter/contract.py:6`의 import 교체:

```python
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    load_chapter_assets,
)
```

`:74` 교체:

```python
def first_meeting_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract:
    """Chapter 1 — `FIRST_MEETING_CAFE`.

    `assets`는 서빙 경로가 콘텐츠 source에서 해석한 자산을 주입하는 seam이다(설계 §9.2).
    이 챕터의 계약은 자산에서 아무 값도 읽지 않으므로 인자를 받기만 하고 쓰지 않는다 —
    세 빌더의 시그니처를 같게 두어 `ChapterModule.contract_factory`가 챕터를 분기하지
    않게 하려는 것이다.
    """
```

`:119-120` 교체:

```python
def first_date_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract:
    chapter_assets = assets if assets is not None else load_chapter_assets("FIRST_DATE_MUSICAL")
```

`:126`의 `starting_relationship_canon=assets.relationship_canon,` → `starting_relationship_canon=chapter_assets.relationship_canon,`

`:174` 교체(docstring 본문은 그대로 둔다):

```python
def some_date_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract:
```

`:191` 교체:

```python
    chapter_assets = assets if assets is not None else load_chapter_assets("SOME_DATE_YAJANG")
```

`:197`의 `starting_relationship_canon=assets.relationship_canon,` → `starting_relationship_canon=chapter_assets.relationship_canon,`

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_chapter_contract.py -v`

Expected: PASS (신규 2개 포함 전량)

- [ ] **Step 5: 회귀 확인 — 298행의 기존 호출이 안 깨졌는지**

Run: `uv run pytest -q && uv run ruff check .`

Expected: PASS — Phase 0에서 기록한 베이스라인과 같은 통과 수 + 신규 2건, ruff 신규 오류 0

- [ ] **Step 6: 커밋**

```bash
git add src/relationship_quest_chat/domain/chapter/contract.py tests/test_chapter_contract.py
git commit -m "feat(chapter): add optional assets keyword to the three contract builders"
```

---

### Task 2: `template_assets.py`에 순수 파서 `parse_chapter_assets` 공개

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/template_assets.py:91-106`, `:125-129`
- Test: `tests/test_chapter_template_assets.py`

**Interfaces:**
- Consumes: `_parse_chapter_assets(payload)`(`template_assets.py:91`)
- Produces: `parse_chapter_assets(key: str, payload: dict[str, Any], digest: str) -> ChapterPromptAssets` — `key == payload["chapterAssetId"]`를 검증한다. `digest`는 시그니처 통일용으로 받되 스펙에 싣지 않는다(§5.2). Phase 2의 `resolve_chapter_assets`가 이 함수를 파일/DB 양쪽에서 재사용한다.

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_chapter_template_assets.py` 상단 import에 `parse_chapter_assets`를 추가하고 파일 끝에 3개를 붙인다.

`tests/test_chapter_template_assets.py:8` 교체:

```python
from relationship_quest_chat.domain.chapter.template_assets import (
    load_chapter_assets,
    parse_chapter_assets,
)

REPO = Path(__file__).resolve().parents[1]
_UNUSED_DIGEST = "0" * 64
```

파일 끝에 추가:

```python
def test_parse_chapter_assets_matches_the_file_loader_for_every_shipped_asset() -> None:
    """파일 IO를 벗긴 순수 파서가 로더와 같은 스펙을 만든다 — Phase 2의 pg adapter가
    같은 함수를 재사용해도 `data/`와 byte 동일한 결과를 내는 근거다(설계 §8.1)."""

    paths = sorted((REPO / "data" / "chapters").glob("*.json"))
    assert len(paths) == 3
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        parsed = parse_chapter_assets(payload["chapterAssetId"], payload, _UNUSED_DIGEST)
        assert parsed == load_chapter_assets(payload["chapterId"])


def test_parse_chapter_assets_rejects_a_key_that_is_not_the_chapter_asset_id() -> None:
    """`chapterAssetId`는 이 설계에서 처음으로 revision 식별자가 된다 — 오타를 잡는
    방어선이 이 검사뿐이다(설계 §5.3·§14-4)."""

    payload = {
        "chapterAssetId": "first-date-musical-context-v1",
        "chapterId": "FIRST_DATE_MUSICAL",
        "sceneFacts": ["장면 사실"],
        "relationshipCanon": ["관계 정본"],
        "activityCandidates": [],
    }

    with pytest.raises(ValueError, match="chapter asset key"):
        parse_chapter_assets("first-date-musical-context-v2", payload, _UNUSED_DIGEST)


def test_parse_chapter_assets_still_enforces_the_exact_field_set() -> None:
    payload = {
        "chapterAssetId": "synthetic-context-v1",
        "chapterId": "SYNTHETIC",
        "sceneFacts": ["장면 사실"],
        "relationshipCanon": [],
        "activityCandidates": [],
        "unexpectedField": 1,
    }

    with pytest.raises(ValueError, match="chapter asset fields differ"):
        parse_chapter_assets("synthetic-context-v1", payload, _UNUSED_DIGEST)
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_chapter_template_assets.py -v`

Expected: FAIL(수집 단계) — `ImportError: cannot import name 'parse_chapter_assets' from 'relationship_quest_chat.domain.chapter.template_assets'`

- [ ] **Step 3: 최소 구현** — `template_assets.py:89`(빈 줄)과 `:91`의 `_parse_chapter_assets` 사이에 삽입:

```python
def parse_chapter_assets(
    key: str, payload: dict[str, Any], digest: str
) -> ChapterPromptAssets:
    """`(key, payload, digest)` 순수 파서 — 파일 source든 DB source든 같은 스펙을 만든다.

    `key`는 파일 adapter에서는 payload의 `chapterAssetId`, DB adapter에서는
    `(kind, revision)`의 revision이다. 둘의 일치를 여기서 검증하는 이유는 이것이 DB
    경로에서 revision 오타를 잡는 유일한 방어선이기 때문이다(설계 §8.1·§14-4).

    `digest`는 다른 kind의 파서와 시그니처를 맞추기 위해 받되 스펙에 싣지 않는다 —
    `ChapterPromptAssets`에 `source_digest` 필드가 없고, 이 kind의 digest 동일성은
    포트 반환값 레벨에서만 비교한다(설계 §5.2).
    """

    assets = _parse_chapter_assets(payload)
    if key != assets.chapter_asset_id:
        raise ValueError(
            f"chapter asset key {key!r} differs from chapterAssetId "
            f"{assets.chapter_asset_id!r}"
        )
    return assets
```

`:125-129`의 `__all__` 교체:

```python
__all__ = [
    "ActivityCandidate",
    "ChapterPromptAssets",
    "load_chapter_assets",
    "parse_chapter_assets",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_chapter_template_assets.py -v`

Expected: PASS (기존 4개 + 신규 3개)

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/chapter/template_assets.py tests/test_chapter_template_assets.py
git commit -m "feat(chapter): expose parse_chapter_assets as a pure (key, payload, digest) parser"
```

---

### Task 3: `domain/chapter/module_registry.py` 신설

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/module_registry.py`
- Test: `tests/test_chapter_module_registry.py` (신규)

**Interfaces:**
- Consumes: Task 1의 세 빌더 `(*, assets=None) -> ChapterContract`, `RelationshipState`/`Stage`(`domain/relationship/models.py:81`/`:29`), Task 2의 `ChapterPromptAssets`
- Produces:
  - `class UnknownChapterModule(ValueError)`
  - `@dataclass(frozen=True, slots=True) class ChapterModule` — `chapter_id, contract_factory, initial_state, title, goal_summary, turn_limit, entry_stage, kernel_ready`
  - `chapter_module(chapter_id: str) -> ChapterModule`
  - `chapter_module_ids() -> tuple[str, ...]` — 등록 순서 `("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG")`

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_chapter_module_registry.py` 신규 생성

```python
"""챕터 모듈 registry — 흩어진 챕터 dict의 유일한 정본.

`poc_api/chapters.py:CHAPTERS`와 `application/chapter_progression.py:_CONTRACT_BUILDERS`가
같은 사실을 두 벌 들고 있던 것을 여기로 수렴한다(설계 §9.1). 시작 상태 수치의 Golden pin
대조는 원래 `tests/test_poc_chapter_catalog.py`가 갖고 있었고, 정본이 옮겨왔으므로 단언도
함께 옮겨왔다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.chapter.module_registry import (
    ChapterModule,
    UnknownChapterModule,
    chapter_module,
    chapter_module_ids,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.relationship.models import Stage

REPO = Path(__file__).resolve().parents[1]


def _pinned_initial(dataset_dir: str) -> dict:
    line = (
        (REPO / "data" / "evaluation" / dataset_dir / "scenarios.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    return json.loads(line)["initialRelationshipState"]


def test_registry_order_is_the_authored_chapter_order() -> None:
    assert chapter_module_ids() == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_every_module_builds_its_own_contract() -> None:
    for chapter_id in chapter_module_ids():
        module = chapter_module(chapter_id)
        assert isinstance(module, ChapterModule)
        assert module.chapter_id == chapter_id
        assert module.contract_factory().chapter_id == chapter_id


def test_turn_limit_and_entry_stage_literals_match_the_contract() -> None:
    """리터럴로 소유하는 대가는 드리프트 위험이다 — 그 위험을 이 테스트가 없앤다.

    카탈로그 응답이 계약을 만들면 ch2·ch3 빌더가 매 요청 `load_chapter_assets()`로
    파일(나중엔 DB)을 읽으므로 리터럴을 둔다(설계 §9.1).
    """

    for chapter_id in chapter_module_ids():
        module = chapter_module(chapter_id)
        contract = module.contract_factory()
        assert module.turn_limit == contract.turn_limit
        assert module.entry_stage is contract.entry_stage


def test_initial_state_stage_matches_the_entry_stage() -> None:
    for chapter_id in chapter_module_ids():
        module = chapter_module(chapter_id)
        assert module.initial_state.stage is module.entry_stage


def test_ch1_initial_state_is_the_default_stranger_state() -> None:
    state = chapter_module("FIRST_MEETING_CAFE").initial_state
    assert state.stage is Stage.STRANGER
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        10,
        10,
        10,
        5,
    )


def test_ch2_initial_state_matches_pinned_golden() -> None:
    pinned = _pinned_initial("core-first-date-golden-v0.2.0")
    state = chapter_module("FIRST_DATE_MUSICAL").initial_state
    assert state.stage is Stage.ACQUAINTANCE
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"],
        pinned["trust"],
        pinned["comfort"],
        pinned["attraction"],
    )


def test_ch3_initial_state_matches_pinned_golden() -> None:
    pinned = _pinned_initial("core-some-date-golden-v0.2.0")
    state = chapter_module("SOME_DATE_YAJANG").initial_state
    assert state.stage is Stage.FLIRTING
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"],
        pinned["trust"],
        pinned["comfort"],
        pinned["attraction"],
    )


def test_display_meta_is_byte_identical_to_the_current_catalog_strings() -> None:
    """D5(기존 거동 불변): run DTO의 `chapter.title`/`goalSummary`가 이 값들이다."""

    assert chapter_module("FIRST_MEETING_CAFE").title == "카페 첫 만남"
    assert chapter_module("FIRST_MEETING_CAFE").goal_summary == (
        "사용자가 뮤지컬 애프터를 신청하고 수락받는다"
    )
    assert chapter_module("FIRST_DATE_MUSICAL").title == "뮤지컬 첫 데이트"
    assert chapter_module("FIRST_DATE_MUSICAL").goal_summary == (
        "상호 호감을 확인하고 썸 단계로 진입한다"
    )
    assert chapter_module("SOME_DATE_YAJANG").title == "야장 술자리"
    assert chapter_module("SOME_DATE_YAJANG").goal_summary == "고백으로 연인 관계를 확정한다"


def test_all_three_modules_are_kernel_ready() -> None:
    assert [chapter_module(cid).kernel_ready for cid in chapter_module_ids()] == [
        True,
        True,
        True,
    ]


def test_contract_factory_accepts_the_assets_keyword_for_every_module() -> None:
    """`contract_factory`가 챕터 분기 없이 자산을 주입받는다 — Phase 3의 주입 seam 전제."""

    injected = ChapterPromptAssets(
        chapter_asset_id="injected-context-v1",
        chapter_id="INJECTED_CHAPTER",
        scene_facts=("주입된 장면 사실",),
        relationship_canon=("주입된 관계 정본",),
        activity_candidates=(),
    )

    for chapter_id in chapter_module_ids():
        contract = chapter_module(chapter_id).contract_factory(assets=injected)
        assert contract.chapter_id == chapter_id


def test_unknown_chapter_id_raises_unknown_chapter_module() -> None:
    with pytest.raises(UnknownChapterModule, match="unknown chapterId: UNKNOWN"):
        chapter_module("UNKNOWN")


def test_unknown_chapter_module_is_a_value_error() -> None:
    """`poc_api/service.py:516`과 `_resolve_carryover`가 `ValueError`를 잡는다 —
    예외 타입을 좁히면 그 호출처의 거동이 바뀐다."""

    assert issubclass(UnknownChapterModule, ValueError)
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_chapter_module_registry.py -v`

Expected: FAIL(수집 단계) — `ModuleNotFoundError: No module named 'relationship_quest_chat.domain.chapter.module_registry'`

- [ ] **Step 3: 최소 구현** — `src/relationship_quest_chat/domain/chapter/module_registry.py` 신규 생성

```python
"""챕터 모듈 registry — chapterId 하나로 계약·시작 상태·표시 메타를 조회한다.

정본: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md` §9.1.

모듈은 **구조**만 소유한다 — 계약 골격, 시작 관계 정본 수치, 표시 문구, 턴 예산, 진입
스테이지. "누가 어떤 내용으로"(persona·관계 프로필·quest)는 콘텐츠 정의가, "무슨 일이
있었는가"는 런타임 상태가 소유한다.

`turn_limit`/`entry_stage`를 계약에서 파생시키지 않고 리터럴로 갖는 이유: ch2·ch3의
계약 빌더는 `load_chapter_assets()`를 호출하므로, 카탈로그 API가 계약을 만들면 매 요청
파일시스템(나중엔 DB)을 읽는다. 리터럴과 계약 값의 일치는
`tests/test_chapter_module_registry.py`가 고정한다.

`number`는 여기 없다 — 챕터 번호는 캐릭터 quest의 `chapters` 배열 1-기반 인덱스이며,
같은 챕터가 캐릭터마다 다른 번호를 가질 수 있다.

수렴 대상이 **아닌 것**: `domain/chapter/models.py:CoreChapterTemplate.bootstrap()`은
보존된 레거시 결합형 core 런타임 전용이며 split runtime이 쓰지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage


class UnknownChapterModule(ValueError):
    """등록되지 않은 chapterId를 조회했을 때.

    `ValueError`를 상속하는 것은 호환 요구다 — `poc_api/service.py`의 unknown chapterId
    경로와 `_resolve_carryover`가 `ValueError`로 잡는다.
    """


@dataclass(frozen=True, slots=True)
class ChapterModule:
    """한 챕터가 코드로 소유하는 전부."""

    chapter_id: str
    # `(*, assets: ChapterPromptAssets | None = None) -> ChapterContract`.
    # 세 빌더가 같은 시그니처라 호출부가 챕터를 분기하지 않는다.
    contract_factory: Callable[..., ChapterContract]
    initial_state: RelationshipState
    title: str
    goal_summary: str
    turn_limit: int
    entry_stage: Stage
    # 저작은 됐지만 런타임이 검증되지 않은 챕터를 프론트가 잠그는 데 쓴다.
    kernel_ready: bool


# 시작 상태 수치는 현행 Golden pin(ch2 v0.2.0 / ch3 v0.2.0)의 시나리오 정본과 일치해야
# 하며 tests/test_chapter_module_registry.py가 이를 고정한다. dict 삽입 순서가 곧
# `chapter_module_ids()`의 정본 순서다.
_MODULES: dict[str, ChapterModule] = {
    "FIRST_MEETING_CAFE": ChapterModule(
        chapter_id="FIRST_MEETING_CAFE",
        contract_factory=first_meeting_contract,
        initial_state=RelationshipState(),
        title="카페 첫 만남",
        goal_summary="사용자가 뮤지컬 애프터를 신청하고 수락받는다",
        turn_limit=15,
        entry_stage=Stage.STRANGER,
        kernel_ready=True,
    ),
    "FIRST_DATE_MUSICAL": ChapterModule(
        chapter_id="FIRST_DATE_MUSICAL",
        contract_factory=first_date_contract,
        initial_state=RelationshipState(
            stage=Stage.ACQUAINTANCE, familiarity=35, trust=30, comfort=35, attraction=30
        ),
        title="뮤지컬 첫 데이트",
        goal_summary="상호 호감을 확인하고 썸 단계로 진입한다",
        turn_limit=15,
        entry_stage=Stage.ACQUAINTANCE,
        kernel_ready=True,
    ),
    "SOME_DATE_YAJANG": ChapterModule(
        chapter_id="SOME_DATE_YAJANG",
        contract_factory=some_date_contract,
        initial_state=RelationshipState(
            stage=Stage.FLIRTING, familiarity=55, trust=50, comfort=55, attraction=50
        ),
        title="야장 술자리",
        goal_summary="고백으로 연인 관계를 확정한다",
        turn_limit=15,
        entry_stage=Stage.FLIRTING,
        kernel_ready=True,
    ),
}


def chapter_module(chapter_id: str) -> ChapterModule:
    """chapterId로 챕터 모듈을 조회한다."""

    try:
        return _MODULES[chapter_id]
    except KeyError as exc:
        raise UnknownChapterModule(f"unknown chapterId: {chapter_id}") from exc


def chapter_module_ids() -> tuple[str, ...]:
    """등록 순서(챕터 1, 2, 3)."""

    return tuple(_MODULES)


__all__ = [
    "ChapterModule",
    "UnknownChapterModule",
    "chapter_module",
    "chapter_module_ids",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_chapter_module_registry.py -v`

Expected: PASS (12개)

- [ ] **Step 5: lint 확인**

Run: `uv run ruff check src/relationship_quest_chat/domain/chapter/module_registry.py tests/test_chapter_module_registry.py`

Expected: `All checks passed!`

- [ ] **Step 6: 커밋**

```bash
git add src/relationship_quest_chat/domain/chapter/module_registry.py tests/test_chapter_module_registry.py
git commit -m "feat(chapter): add chapter module registry as the single chapter catalog source"
```

---

### Task 4: `poc_api/chapters.py`를 module registry 위임으로 축소

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/chapters.py:1-61` (전량 교체)
- Test: `tests/test_poc_chapter_catalog.py` (전량 교체)

**Interfaces:**
- Consumes: `chapter_module`, `chapter_module_ids`, `ChapterModule`(Task 3)
- Produces: 기존 이름 3개를 그대로 유지 — `PocChapterSpec = ChapterModule`(별칭), `CHAPTERS: dict[str, ChapterModule]`, `chapter_spec(chapter_id) -> ChapterModule`. 현행 호출 9곳(`service.py:362,516,1333`, `generation.py:177,221,231`, 테스트 3파일)이 손대지 않고 계속 동작한다 — 필드 5개(`chapter_id`/`contract_factory`/`initial_state`/`title`/`goal_summary`)가 `ChapterModule`의 부분집합이기 때문이다.

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_poc_chapter_catalog.py`를 다음으로 전량 교체(시작 상태 Golden pin 단언은 Task 3의 `tests/test_chapter_module_registry.py`로 이관됐다)

```python
"""`poc_api.chapters`는 이제 모듈 registry 위임 층이다 — 위임만 고정한다.

시작 상태의 Golden pin 대조와 계약 값 일치는 `tests/test_chapter_module_registry.py`가
소유한다. 정본이 옮겨갔으므로 단언도 함께 옮겼고, 여기서 두 벌로 유지하면 이 태스크가
없애려는 중복이 그대로 남는다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.chapter.module_registry import (
    ChapterModule,
    chapter_module,
    chapter_module_ids,
)
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.poc_api.chapters import CHAPTERS, PocChapterSpec, chapter_spec


def test_poc_chapter_spec_is_the_chapter_module_type() -> None:
    """별도 dataclass를 두면 두 정본이 갈라진다 — 별칭으로 붙여 그 여지를 없앤다."""

    assert PocChapterSpec is ChapterModule


def test_catalog_delegates_to_the_module_registry() -> None:
    assert tuple(CHAPTERS) == chapter_module_ids()
    for chapter_id, spec in CHAPTERS.items():
        assert spec is chapter_module(chapter_id)
        assert spec.contract_factory().chapter_id == chapter_id


def test_chapter_spec_returns_the_registry_object() -> None:
    assert chapter_spec("SOME_DATE_YAJANG") is chapter_module("SOME_DATE_YAJANG")


def test_chapter_spec_still_exposes_the_five_fields_its_callers_read() -> None:
    """`service.py`의 `create`/`_dto`와 `generation.py`의 `make`가 읽는 필드들."""

    spec = chapter_spec("SOME_DATE_YAJANG")
    assert spec.chapter_id == "SOME_DATE_YAJANG"
    assert spec.title == "야장 술자리"
    assert spec.goal_summary == "고백으로 연인 관계를 확정한다"
    assert spec.initial_state.stage is Stage.FLIRTING
    assert spec.contract_factory().chapter_id == "SOME_DATE_YAJANG"


def test_unknown_chapter_rejected() -> None:
    with pytest.raises(ValueError, match="unknown chapterId: UNKNOWN"):
        chapter_spec("UNKNOWN")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_chapter_catalog.py::test_poc_chapter_spec_is_the_chapter_module_type -v`

Expected: FAIL — `AssertionError: assert <class 'relationship_quest_chat.poc_api.chapters.PocChapterSpec'> is <class 'relationship_quest_chat.domain.chapter.module_registry.ChapterModule'>`

- [ ] **Step 3: 최소 구현** — `src/relationship_quest_chat/poc_api/chapters.py`를 다음으로 전량 교체

```python
"""POC 챕터 카탈로그 — `domain.chapter.module_registry`로 위임하는 얇은 호환 층.

정본은 `domain/chapter/module_registry.py`다(설계 §9.1). 이 모듈은 기존 호출처
(`poc_api/service.py`, `poc_api/generation.py`, 테스트)가 쓰는 이름 세 개만 남긴다.
`PocChapterSpec`이 갖던 다섯 필드는 `ChapterModule`의 부분집합이라 별도 dataclass를
유지하면 같은 사실의 두 번째 정본이 된다 — 그래서 별칭으로 붙인다.

페이즈 4에서 `GET /v1/characters`가 모듈 registry를 직접 읽게 되면 이 파일은 사라진다.
"""

from __future__ import annotations

from relationship_quest_chat.domain.chapter.module_registry import (
    ChapterModule,
    chapter_module,
    chapter_module_ids,
)

PocChapterSpec = ChapterModule

CHAPTERS: dict[str, ChapterModule] = {
    chapter_id: chapter_module(chapter_id) for chapter_id in chapter_module_ids()
}


def chapter_spec(chapter_id: str) -> ChapterModule:
    """`chapter_module`의 별칭. 미등록 chapterId는 `UnknownChapterModule`(=`ValueError`)."""

    return chapter_module(chapter_id)


__all__ = ["CHAPTERS", "PocChapterSpec", "chapter_spec"]
```

- [ ] **Step 4: 통과 확인 — 신규 테스트와 기존 호출처 전부**

Run: `uv run pytest tests/test_poc_chapter_catalog.py tests/test_poc_api_service.py tests/test_poc_generation.py tests/test_split_serde.py -v`

Expected: PASS — 특히 `test_poc_api_service.py::test_dto_chapter_title_and_goal_summary_come_from_the_catalog`가 통과해야 한다(DTO 문자열 불변 = D5)

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/poc_api/chapters.py tests/test_poc_chapter_catalog.py
git commit -m "refactor(poc-api): delegate the chapter catalog to the chapter module registry"
```

---

### Task 5: `chapter_progression.py`의 `_CONTRACT_BUILDERS` 제거

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_progression.py:1-31`, `:63`, `:101`, `:124`
- Test: `tests/test_cross_chapter_carryover.py`

**Interfaces:**
- Consumes: `chapter_module`, `chapter_module_ids`, `UnknownChapterModule`(Task 3)
- Produces: 없음(내부 정리). `ChapterProgressionStore`의 공개 API와 예외 문구는 그대로다.

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_cross_chapter_carryover.py` 끝에 추가하고, 상단 import에 두 줄을 더한다.

`tests/test_cross_chapter_carryover.py`의 import 블록에 추가:

```python
from relationship_quest_chat.application import chapter_progression
from relationship_quest_chat.domain.chapter.module_registry import chapter_module_ids
```

파일 끝에 추가:

```python
def test_progression_reads_supported_chapters_from_the_module_registry() -> None:
    """진행 가능 챕터 집합의 정본은 모듈 registry 하나다(설계 §9.1).

    `_CONTRACT_BUILDERS`는 `poc_api/chapters.py:CHAPTERS`와 같은 사실의 두 번째 사본이었고,
    한쪽에만 챕터를 추가하면 "카탈로그에는 있는데 진행이 안 되는" 상태가 조용히 생겼다.
    """

    store = ChapterProgressionStore()

    # 첫 챕터는 선행이 없으므로, 등록돼 있기만 하면 빈 튜플이 나온다.
    assert store.archive_for_next_chapter("quest_registry_1", chapter_module_ids()[0]) == ()

    with pytest.raises(
        ChapterProgressionViolation, match="unsupported chapter progression target"
    ):
        store.archive_for_next_chapter("quest_registry_1", "UNKNOWN_CHAPTER")

    assert not hasattr(chapter_progression, "_CONTRACT_BUILDERS")
```

(`ChapterProgressionStore`·`ChapterProgressionViolation`·`pytest`는 이 파일이 이미 import하고 있다.)

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_cross_chapter_carryover.py::test_progression_reads_supported_chapters_from_the_module_registry -v`

Expected: FAIL — `AssertionError: assert not True` (`hasattr(chapter_progression, "_CONTRACT_BUILDERS")`가 아직 True)

- [ ] **Step 3: 최소 구현**

`chapter_progression.py:1-31`을 다음으로 교체:

```python
from __future__ import annotations

from typing import TYPE_CHECKING

from relationship_quest_chat.domain.chapter.module_registry import (
    UnknownChapterModule,
    chapter_module,
)
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
    build_successful_chapter_archive,
    required_predecessor_chapter_ids,
)

if TYPE_CHECKING:
    from relationship_quest_chat.application.split_runtime import SplitChapterSnapshot


class ChapterProgressionViolation(ValueError):
    """Raised when canonical chapter archives would become ambiguous or unordered."""


```

`:63` 교체:

```python
        contract = chapter_module(archive.chapter_id).contract_factory()
```

`:100-104`의 `_require_supported_chapter` 앞부분 교체:

```python
    @staticmethod
    def _require_supported_chapter(chapter_id: str) -> None:
        try:
            chapter_module(chapter_id)
        except UnknownChapterModule as exc:
            raise ChapterProgressionViolation(
                f"unsupported chapter progression target: {chapter_id}"
            ) from exc
```

`:124` 교체:

```python
            entry_stage = chapter_module(following_chapter_id).contract_factory().entry_stage
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_cross_chapter_carryover.py tests/test_poc_carryover_lineage.py tests/test_cross_chapter_journey.py -v`

Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/application/chapter_progression.py tests/test_cross_chapter_carryover.py
git commit -m "refactor(progression): read supported chapters from the module registry"
```

---

### Task 6: `split_serde.py`의 `poc_api` 역방향 import 해소

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/split_serde.py:12-17`(모듈 docstring), `:92`(import), `:165`, `:512`
- Test: `tests/test_split_serde.py`

**Interfaces:**
- Consumes: `chapter_module`(Task 3)
- Produces: `adapters/storage` → `domain` 단방향 import. Phase 3이 `snapshot_from_rows(*, run_id, chapter_id, rows, assets=None)`를 여기 위에 얹는다.

- [ ] **Step 1: 실패 테스트 작성** — `tests/test_split_serde.py`

상단 import 블록(`import json` 근처)에 추가:

```python
import ast
from pathlib import Path
```

`from relationship_quest_chat.poc_api.chapters import chapter_spec`(`:55`)을 교체:

```python
from relationship_quest_chat.adapters.storage import split_serde as split_serde_module
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
```

`_start` 헬퍼(`:68-77`)를 교체:

```python
def _start(run_id: str, chapter_id: str) -> tuple[SplitChapterRuntime, SplitChapterSnapshot]:
    """`chapter_module` 경로로 시작 — 재수화가 쓰는 것과 같은 contract/초기상태."""

    module = chapter_module(chapter_id)
    runtime = SplitChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=module.contract_factory(),
        initial_state=module.initial_state,
    )
    return runtime, snapshot
```

`:891`의 docstring 첫 줄 `"""`chapter_spec(chapter_id)`만으로 ...`을 다음으로 교체:

```python
    """`chapter_module(chapter_id)`만으로 contract/assets/stage가 복원된다.
```

파일 끝에 추가:

```python
def test_split_serde_does_not_import_the_poc_api_layer() -> None:
    """`adapters/storage`는 `poc_api`를 import하지 않는다(설계 §8.4의 방향 규약).

    챕터 카탈로그가 `poc_api`에 있던 시절의 역방향 결합이었고, 모듈 registry가 domain으로
    옮겨오면서 해소됐다. 다시 생기면 여기서 잡는다 — 서빙 어댑터가 HTTP 계층을 끌어오면
    Phase 2의 콘텐츠 adapter도 같은 방향으로 오염된다.
    """

    tree = ast.parse(Path(split_serde_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)

    assert [name for name in sorted(imported) if "poc_api" in name] == []
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_split_serde.py::test_split_serde_does_not_import_the_poc_api_layer -v`

Expected: FAIL — `AssertionError: assert ['relationship_quest_chat.poc_api.chapters'] == []`

- [ ] **Step 3: 최소 구현**

`split_serde.py:92` 교체:

```python
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
```

(import 정렬상 이 줄은 `domain.*` import 블록으로 옮겨야 한다 — ruff `I001`이 잡으므로 Step 5에서 `ruff check --fix`로 정리하거나 `domain.chapter.*` 그룹에 손으로 배치한다.)

`:165` 교체:

```python
    module = chapter_module(contract.chapter_id)
```

이어지는 `:172`의 `if snapshot.state.stage is not spec.initial_state.stage:`를 다음으로 교체:

```python
    if snapshot.state.stage is not module.initial_state.stage:
```

`:509-517`의 `snapshot_from_rows` 앞부분 교체:

```python
def snapshot_from_rows(
    *, run_id: str, chapter_id: str, rows: RunRows
) -> SplitChapterSnapshot:
    module = chapter_module(chapter_id)
    base = SplitChapterRuntime().start(
        run_id,
        contract=module.contract_factory(),
        initial_state=module.initial_state,
    )
```

**같은 함수 뒤쪽(`:543`)에 남아 있는 `spec` 참조도 함께 바꾼다.** 이 줄을 빼먹으면
`snapshot_from_rows`가 `NameError: name 'spec' is not defined`로 죽고, `load_run`을 쓰는
모든 pg 테스트가 한꺼번에 빨개진다:

```python
        state=_state_from_aggregate(rows.aggregate, stage=module.initial_state.stage),
```

교체 후 확인 — 이 파일에 `spec` 참조가 하나도 남지 않아야 한다:

```bash
grep -n "chapter_spec\|\bspec\b" src/relationship_quest_chat/adapters/storage/split_serde.py
```

Expected: 출력 없음

모듈 docstring `:12-17`의 "**재수화 요령**" 문단 교체:

```
**재수화 요령**: `snapshot_from_rows`는 `chapter_module(chapter_id)`로
`SplitChapterRuntime().start(...)`를 한 번 돌려 빈 스냅샷을 만든 뒤 `dataclasses.replace`로
덮는다. 그래서 `template`/`contract`/`assets`는 저장하지 않고 생성 경로와 같은 값으로
재파생된다. 재수화 입력은 `run_id`와 `chapter_id`뿐이다 — `meeting_context`는 프롬프트
입력이지 런타임 상태가 아니다. `chapter_module`은 `domain/chapter/module_registry.py`의
챕터 카탈로그 정본이다(설계 §9.1). 이전에는 같은 값을 `poc_api.chapters`에서 읽었는데,
그것이 `adapters/storage → poc_api` 역방향 결합이라 §8.4의 방향 규약에 따라 끊었다.
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_split_serde.py -v`

Expected: PASS (신규 1건 포함 전량)

- [ ] **Step 5: lint 정리와 확인**

```bash
uv run ruff check --fix src/relationship_quest_chat/adapters/storage/split_serde.py tests/test_split_serde.py
uv run ruff check src/relationship_quest_chat/adapters/storage/split_serde.py tests/test_split_serde.py
```

Expected: `All checks passed!`

- [ ] **Step 6: 커밋**

```bash
git add src/relationship_quest_chat/adapters/storage/split_serde.py tests/test_split_serde.py
git commit -m "refactor(storage): drop the poc_api reverse import from split_serde"
```

---

### Task 7: Phase 1 게이트 — 거동 불변 확인

**Files:**
- Modify: 없음(검증 전용)
- Test: 전체 스위트

**Interfaces:**
- Consumes: Task 1~6의 산출물 전부
- Produces: Phase 2가 올라탈 baseline — `chapter_module`/`chapter_module_ids`/`ChapterModule`/`UnknownChapterModule`, `parse_chapter_assets`, `assets` 키워드를 받는 계약 빌더 3종

- [ ] **Step 1: DB 없는 전량 실행**

Run: `uv run pytest -q`

Expected: PASS — Phase 0에서 기록한 통과 수 + 신규 테스트 수(Task 1의 2 + Task 2의 3 + Task 3의 12 + Task 4의 순증 + Task 5의 1 + Task 6의 1). skip 수는 Phase 0 값과 같아야 한다(`pg` 마커).

- [ ] **Step 2: pg 갈래 포함 전량 실행** — 콘텐츠 테이블은 아직 없지만, `split_serde` 변경이 저장 왕복 경로를 건드리므로 pg 마커 테스트가 반드시 실행돼야 한다.

```bash
docker compose up -d postgres
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q -m pg
```

Expected: PASS — skip 0. `tests/test_split_run_repository_contract.py`·`tests/test_poc_store_persistence.py`가 실제로 돈다.

- [ ] **Step 3: lint**

Run: `uv run ruff check .`

Expected: Phase 0에서 기록한 기존 오류(설계 §12.1 기준 `docs/character-authoring/modern-women-100-v1/validate_portfolio.py:308` `I001` 1건) 외 **신규 0건**

- [ ] **Step 4: 거동 불변 스팟 체크 — 계약·DTO 문자열이 안 바뀌었는지**

```bash
git stash list >/dev/null
uv run python -c "
from relationship_quest_chat.domain.chapter.module_registry import chapter_module, chapter_module_ids
for cid in chapter_module_ids():
    m = chapter_module(cid)
    c = m.contract_factory()
    print(cid, m.turn_limit, m.entry_stage.value, m.kernel_ready, repr(m.title), repr(m.goal_summary))
    print('   canon:', c.starting_relationship_canon[:1], '| rules:', c.settlement_rule_set_version)
"
```

Expected: 세 줄이 각각 `FIRST_MEETING_CAFE 15 STRANGER True '카페 첫 만남' '사용자가 뮤지컬 애프터를 신청하고 수락받는다'`, `FIRST_DATE_MUSICAL 15 ACQUAINTANCE True '뮤지컬 첫 데이트' '상호 호감을 확인하고 썸 단계로 진입한다'`, `SOME_DATE_YAJANG 15 FLIRTING True '야장 술자리' '고백으로 연인 관계를 확정한다'`이고, `settlement_rule_set_version`은 각각 `first-meeting-settlement-rules-v2` / `first-date-settlement-rules-v1` / `some-date-settlement-rules-v1`

- [ ] **Step 5: 게이트 결과 기록**

Phase 1 게이트 판정(통과 수·skip 수·ruff 결과)을 계획 문서의 Phase 1 절에 적는다. Phase 2는 이 수치를 baseline으로 쓴다.

---

## Phase 2 — 콘텐츠 저장소와 publish CLI

> 정본 스펙: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md` §5, §6.2, §7, §8, §11.
> 이 페이즈는 **서빙 배선을 바꾸지 않는다** — `poc_api/`·`evaluation/`·`adapters/storage/split_serde.py`는 한 줄도 건드리지 않는다.
> Phase 1 산출물(`domain/chapter/module_registry.py`, `template_assets.parse_chapter_assets`, `*_contract(*, assets=None)`)을 전제한다.
> quest **JSON 저작은 Phase 3**이다. 여기서 quest를 다루는 테스트는 전부 `tmp_path` 픽스처로 만들고 `data/`에 커밋하지 않는다.

**공통 전제**

- pg 테스트는 `docker compose up -d postgres` 후 `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc`가 필요하다. 미설정이면 `pg` 마커 테스트가 조용히 skip된다(§12.1, 함정 8) — 이 페이즈의 게이트는 **URL을 설정한 상태의 전체 실행**이다.
- lint 게이트: `uv run ruff check .` (line-length 100, `select = ["E","F","I","UP","B"]`). 기존 오류 1건(`docs/character-authoring/modern-women-100-v1/validate_portfolio.py` I001)은 병행 세션 소유이므로 **수정 금지**, 새 오류 0건이 게이트다.
- 새 파일은 전부 `from __future__ import annotations` + frozen/slots dataclass + 한국어 docstring 스타일을 따른다.

---

### Task 1: 콘텐츠 스키마(별도 MetaData) + alembic 0002

**Files:**
- Create: `src/relationship_quest_chat/adapters/storage/postgres/content_schema.py`
- Create: `migrations/versions/0002_content_definitions.py`
- Modify: `migrations/env.py:14-17`
- Test: `tests/test_content_schema.py`, `tests/test_content_schema_migration.py`

**Interfaces:**
- Consumes: `relationship_quest_chat.adapters.storage.postgres.schema.metadata` (chat metadata, 0001이 `create_all` 하는 그것)
- Produces: `content_metadata: sa.MetaData`, `content_definitions: sa.Table`, `content_pointers: sa.Table`, alembic revision `"0002_content_definitions"`(down_revision `"0001_chat_schema"`), `chapter_runs.content_revisions` nullable JSONB 컬럼

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_schema.py` (DB 불필요 — §11.1 함정의 회귀 가드):

```python
"""0001 함정 회귀 가드 (설계 §11.1).

`migrations/versions/0001_chat_schema.py:37`은 **호출 시점의 살아있는 chat metadata**를
`create_all` 한다. 콘텐츠 테이블을 chat metadata에 등록하면 새 DB에서 0001이 그 테이블까지
만들어 버리고 뒤이은 0002의 `op.create_table`이 DuplicateTable로 죽는다 — 기존 DB는 0002가,
새 DB는 0001이 만드는 갈래가 생긴다. 이 테스트가 그 갈래를 코드 레벨에서 막는다.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_metadata,
    content_pointers,
)
from relationship_quest_chat.adapters.storage.postgres.schema import metadata as chat_metadata


def test_content_tables_are_not_registered_in_chat_metadata() -> None:
    assert "content_definitions" not in chat_metadata.tables
    assert "content_pointers" not in chat_metadata.tables


def test_content_metadata_holds_exactly_the_two_content_tables() -> None:
    assert set(content_metadata.tables) == {"content_definitions", "content_pointers"}


def test_content_definitions_primary_key_is_kind_and_revision() -> None:
    assert [column.name for column in content_definitions.primary_key] == ["kind", "revision"]
    assert content_definitions.c.content.type.python_type is str
    assert content_definitions.c.content_hash.nullable is False


def test_content_pointers_primary_key_is_kind_and_key() -> None:
    assert [column.name for column in content_pointers.primary_key] == ["kind", "key"]
    target = {
        f"{fk.column.table.name}.{fk.column.name}"
        for constraint in content_pointers.foreign_key_constraints
        for fk in constraint.elements
    }
    assert target == {"content_definitions.kind", "content_definitions.revision"}
```

`tests/test_content_schema_migration.py` (pg):

```python
from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_migration_creates_content_tables(pg_engine) -> None:
    names = set(sa.inspect(pg_engine).get_table_names())

    assert {"content_definitions", "content_pointers"} <= names


def test_chapter_runs_gains_nullable_content_revisions(pg_engine) -> None:
    columns = {
        column["name"]: column for column in sa.inspect(pg_engine).get_columns("chapter_runs")
    }

    assert "content_revisions" in columns
    assert columns["content_revisions"]["nullable"] is True


def test_content_pointers_foreign_key_targets_definitions(pg_engine) -> None:
    keys = sa.inspect(pg_engine).get_foreign_keys("content_pointers")

    assert [key["referred_table"] for key in keys] == ["content_definitions"]
    assert keys[0]["constrained_columns"] == ["kind", "revision"]


def test_pointer_insert_without_a_definition_is_rejected(pg_engine) -> None:
    with pytest.raises(sa.exc.IntegrityError):  # noqa: PT012 - FK는 flush 시점에 터진다
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO content_pointers (kind, key, revision) "
                    "VALUES ('quest', 'fixture-orphan', 'fixture-orphan-quest-v1')"
                )
            )
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_content_schema.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.adapters.storage.postgres.content_schema'` (수집 단계에서 4건 모두 error)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_schema_migration.py -v -m pg`
Expected: FAIL — `test_migration_creates_content_tables`에서 `AssertionError: {'content_definitions', 'content_pointers'} <= names` (테이블 없음), `test_chapter_runs_gains_nullable_content_revisions`에서 `AssertionError: 'content_revisions' in columns`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/adapters/storage/postgres/content_schema.py`:

```python
"""콘텐츠 저장소 스키마 (SQLAlchemy Core) — 설계 §5.1 DDL의 단일 정본.

**chat metadata(`schema.py`)와 분리된 별도 `MetaData`다.** 0001이 chat metadata를
`create_all` 하기 때문이다(§11.1) — 여기 두 테이블을 chat metadata에 얹으면 새 DB에서 0001이
먼저 만들어 버리고 0002의 `op.create_table`이 DuplicateTable로 죽는다. 별도 metadata면 새 DB든
기존 DB든 콘텐츠 테이블을 만드는 것은 언제나 0002 하나뿐이다.

`content`는 JSONB가 아니라 TEXT다(§5.2). 세 로더가 `sha256(파일 raw bytes)`를 `source_digest`로
스펙에 싣고 그 값이 Langfuse managed prompt 메타데이터의 `personaDigest`/
`relationshipProfileDigest`로 나가 왕복 검증에 쓰인다. JSONB는 키 순서와 공백을 보존하지 않아
재직렬화하면 정상 데이터에서도 digest가 달라진다.
"""

from __future__ import annotations

import sqlalchemy as sa

content_metadata = sa.MetaData()

content_definitions = sa.Table(
    "content_definitions",
    content_metadata,
    # persona | relationship_profile | quest | chapter_asset | model_config
    sa.Column("kind", sa.Text, primary_key=True),
    sa.Column("revision", sa.Text, primary_key=True),
    # 원본 파일 바이트를 UTF-8 텍스트 그대로. BOM/CRLF/NUL은 publish가 막는다(§5.2).
    sa.Column("content", sa.Text, nullable=False),
    # sha256(원본 파일 raw bytes). publish 시점에 한 번 계산하고 다시 계산하지 않는다(§14-1).
    sa.Column("content_hash", sa.Text, nullable=False),
    sa.Column(
        "published_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
)

# "현재 서빙본" 지시자. revision을 직접 알지 못하는 조회에만 존재한다 — persona·프로필·모델
# 설정은 quest와 run pin이 revision으로 정확히 지목하므로 pointer가 없다(§5.1).
content_pointers = sa.Table(
    "content_pointers",
    content_metadata,
    sa.Column("kind", sa.Text, primary_key=True),  # quest | chapter_asset
    # quest: characterId, chapter_asset: chapterId
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.ForeignKeyConstraint(
        ["kind", "revision"],
        ["content_definitions.kind", "content_definitions.revision"],
        name="fk_content_pointers_definition",
    ),
)

__all__ = ["content_definitions", "content_metadata", "content_pointers"]
```

`migrations/env.py` — 14~17행을 다음으로 교체:

```python
from relationship_quest_chat.adapters.storage.postgres.content_schema import content_metadata
from relationship_quest_chat.adapters.storage.postgres.schema import metadata

config = context.config
# 두 MetaData를 모두 넘긴다(§11.2-1). 콘텐츠 metadata를 빼면 이후 누군가
# `alembic revision --autogenerate`를 돌릴 때 콘텐츠 테이블 DROP이 리비전에 찍힌다.
# 0001의 `create_all`은 여전히 chat metadata만 물질화한다 — 이 목록은 autogenerate 비교
# 대상일 뿐 마이그레이션 실행에 관여하지 않는다.
target_metadata = [metadata, content_metadata]
```

`migrations/versions/0002_content_definitions.py`:

```python
"""content definitions/pointers + chapter_runs.content_revisions (설계 §5.1, §9.3)

Revision ID: 0002_content_definitions
Revises: 0001_chat_schema
Create Date: 2026-08-12

콘텐츠 테이블은 **명시적 `op.create_table`**로 만든다. 0001처럼 `create_all`에 얹지 않는
이유는 §11.1이다 — 콘텐츠 테이블은 별도 metadata(`content_schema.py`)에 있어 0001이 건드리지
않으므로, 새 DB와 기존 DB가 똑같이 이 리비전 하나로 테이블을 얻는다.

`chapter_runs.content_revisions`는 chat metadata에 속하는 컬럼이라 그 방법을 쓸 수 없다.
Phase 3이 `schema.py`의 `chapter_runs`에 이 컬럼을 추가하는 순간, 새 DB에서는 0001의
`create_all`이 컬럼까지 만들어 버려 여기 `op.add_column`이 DuplicateColumn으로 죽는다. 그래서
`sa.inspect`로 존재를 확인한 뒤 없을 때만 추가한다(§11.2-2). NULL 허용으로 두고 백필하지
않는다 — `content_revisions`가 NULL인 run은 rehydration 때 현행 pointer로 해석한다(§9.3).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_content_definitions"
down_revision = "0001_chat_schema"
branch_labels = None
depends_on = None


def _chapter_run_columns(bind: sa.Connection) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns("chapter_runs")}


def upgrade() -> None:
    op.create_table(
        "content_definitions",
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("revision", sa.Text, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("content_hash", sa.Text, nullable=False),
        sa.Column(
            "published_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("kind", "revision"),
    )
    op.create_table(
        "content_pointers",
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("key", sa.Text, nullable=False),
        sa.Column("revision", sa.Text, nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("kind", "key"),
        sa.ForeignKeyConstraint(
            ["kind", "revision"],
            ["content_definitions.kind", "content_definitions.revision"],
            name="fk_content_pointers_definition",
        ),
    )
    bind = op.get_bind()
    if "content_revisions" not in _chapter_run_columns(bind):
        op.add_column("chapter_runs", sa.Column("content_revisions", JSONB, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "content_revisions" in _chapter_run_columns(bind):
        op.drop_column("chapter_runs", "content_revisions")
    op.drop_table("content_pointers")
    op.drop_table("content_definitions")
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_content_schema.py -v`
Expected: PASS (4 passed)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_schema_migration.py tests/test_chat_schema_migration.py -v -m pg`
Expected: PASS — 0002가 head에 적용되고, 기존 `tests/test_chat_schema_migration.py`의 `EXPECTED_TABLES <= set(...)` 부분집합 단언도 그대로 통과한다

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/adapters/storage/postgres/content_schema.py \
        migrations/env.py migrations/versions/0002_content_definitions.py \
        tests/test_content_schema.py tests/test_content_schema_migration.py
git commit -m "feat(storage): add content definition tables on a separate metadata"
```

---

### Task 2: fresh-path 마이그레이션 테스트 (별도 스키마, function-scope 엔진)

**Files:**
- Test: `tests/test_fresh_migration_path.py`

**Interfaces:**
- Consumes: `migrations/versions/0001_chat_schema.py`, `migrations/versions/0002_content_definitions.py`, `tests/conftest.py:_REPO_ROOT`
- Produces: (없음 — 회귀 안전망)

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_fresh_migration_path.py`:

```python
"""빈 스키마에서 `upgrade head`가 성공하는가 — 0001/0002 갈래 회귀 (설계 §11.2-3).

**공유 `pg_engine`(session scope)을 쓰지 않는다.** 이 검증은 처음부터 마이그레이션을 돌려야
하는데, 공유 엔진에 `downgrade base`를 걸면 같은 세션의 나머지 pg 테스트 74건이 실행 순서에
따라 빈 DB를 보고 깨진다. 그래서 매 테스트가 새 스키마를 만들고 `search_path`를 그 스키마로
고정한 function-scope 연결 위에서 돌린 뒤 스키마째 버린다.

**URL에 `%`를 넣지 마라.** `migrations/env.py:31`의 `config.set_main_option`은 configparser
보간을 타므로 `?options=-csearch_path%3Dfoo`는 `ValueError: invalid interpolation syntax`로
죽는다. `parse_qsl`이 첫 `=`만 분리하므로 `?options=-csearch_path=foo`를 인코딩 없이 그대로
쓴다(실측 확인).
"""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.conftest import _REPO_ROOT

pytestmark = pytest.mark.pg

EXPECTED_FRESH_TABLES = {
    "alembic_version",
    "chapter_runs",
    "content_definitions",
    "content_pointers",
}


@pytest.fixture()
def fresh_schema(monkeypatch):
    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    admin = sa.create_engine(url, future=True)
    try:
        with admin.connect():
            pass
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        admin.dispose()
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    schema = f"fresh_{uuid.uuid4().hex[:8]}"
    with admin.begin() as conn:
        conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
    # 이 테스트는 `pg_engine`을 요청하지 않으므로, monkeypatch가 살아 있는 동안 세션 fixture가
    # 이 스코프 URL로 만들어질 일은 없다(다른 테스트의 setup 시점에는 이미 복원돼 있다).
    monkeypatch.setenv("RQC_DATABASE_URL", f"{url}?options=-csearch_path={schema}")
    try:
        yield admin, schema
    finally:
        with admin.begin() as conn:
            conn.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def _names(admin: sa.Engine, schema: str, query: str, **params: str) -> set[str]:
    with admin.connect() as conn:
        return set(conn.execute(sa.text(query), {"schema": schema, **params}).scalars())


def test_upgrade_head_succeeds_on_an_empty_schema(fresh_schema) -> None:
    admin, schema = fresh_schema

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    names = _names(
        admin,
        schema,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = :schema",
    )
    assert EXPECTED_FRESH_TABLES <= names


def test_fresh_head_has_the_content_revisions_column(fresh_schema) -> None:
    admin, schema = fresh_schema

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    columns = _names(
        admin,
        schema,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = :schema AND table_name = 'chapter_runs'",
    )
    assert "content_revisions" in columns


def test_fresh_head_stamps_the_latest_revision(fresh_schema) -> None:
    admin, schema = fresh_schema

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    with admin.connect() as conn:
        stamped = conn.execute(
            sa.text(f'SELECT version_num FROM "{schema}".alembic_version')
        ).scalar_one()
    assert stamped == "0002_content_definitions"
```

- [ ] **Step 2: 실패 확인**

Task 1을 되돌리지 않고 이 테스트만 먼저 쓰면 통과해 버린다. 실패를 실제로 보려면 임시로 0002를 우회한 상태에서 돌린다.

Run: `git stash push migrations/versions/0002_content_definitions.py && RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_fresh_migration_path.py -v -m pg; git stash pop`
Expected: FAIL — `test_upgrade_head_succeeds_on_an_empty_schema`가 `AssertionError` (`content_definitions`/`content_pointers` 없음), `test_fresh_head_stamps_the_latest_revision`가 `AssertionError: assert '0001_chat_schema' == '0002_content_definitions'`

- [ ] **Step 3: 최소 구현**

구현 없음 — Task 1의 0002가 이 테스트의 구현이다. 대신 fixture가 **공유 엔진을 오염시키지 않는지**를 눈으로 확인한다.

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_fresh_migration_path.py tests/test_split_run_repository_contract.py -v -m pg`
Expected: 두 파일이 같은 세션에서 섞여 돌아도 전부 PASS (fresh 스키마가 `public`의 chat 테이블과 무관함을 증명)

- [ ] **Step 4: 통과 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_fresh_migration_path.py -v -m pg`
Expected: PASS (3 passed)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run python -c "import sqlalchemy as sa, os; e=sa.create_engine(os.environ['RQC_DATABASE_URL']); print(sorted(n for n in sa.inspect(e).get_schema_names() if n.startswith('fresh_')))"`
Expected: `[]` — 임시 스키마가 남지 않는다

- [ ] **Step 5: 커밋**

```bash
git add tests/test_fresh_migration_path.py
git commit -m "test(migrations): pin the fresh-database upgrade path on an isolated schema"
```

---

### Task 3: `pg_content_clean` fixture

**Files:**
- Modify: `tests/conftest.py:202-213` (뒤에 추가)
- Test: `tests/test_pg_content_fixture.py`

**Interfaces:**
- Consumes: `pg_engine` fixture (`tests/conftest.py:175`)
- Produces: `pg_content_clean` fixture, `truncate_content_tables(engine) -> None`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_pg_content_fixture.py`:

```python
"""콘텐츠 전용 정리 fixture (설계 §11.3).

`pg_clean`은 chat `metadata.sorted_tables`만 TRUNCATE하고 콘텐츠 테이블은 **별도 metadata**라
자동으로 제외된다. 아무도 비우지 않으면 서로 다른 픽스처가 같은 revision을 쓸 때 두 번째
테스트가 §7.2-4a의 hash 불일치로 죽고, "빈 DB에서 빈 목록" 계열은 실행 순서에 따라 결과가
갈린다. 삭제 순서는 FK 방향(pointer → definition)이고, 이 테스트가 그 순서가 우연이 아님을
고정한다.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.conftest import truncate_content_tables

pytestmark = pytest.mark.pg

FIXTURE_REVISION = "fixture-pg-clean-quest-v1"
FIXTURE_KEY = "fixture-pg-clean-character"


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES ('quest', :revision, '{}', 'deadbeef')"
            ),
            {"revision": FIXTURE_REVISION},
        )
        conn.execute(
            sa.text(
                "INSERT INTO content_pointers (kind, key, revision) "
                "VALUES ('quest', :key, :revision)"
            ),
            {"key": FIXTURE_KEY, "revision": FIXTURE_REVISION},
        )


def _counts(engine) -> tuple[int, int]:
    with engine.connect() as conn:
        pointers = conn.execute(sa.text("SELECT count(*) FROM content_pointers")).scalar_one()
        definitions = conn.execute(
            sa.text("SELECT count(*) FROM content_definitions")
        ).scalar_one()
    return pointers, definitions


def test_fixture_starts_from_an_empty_content_store(pg_content_clean) -> None:
    assert _counts(pg_content_clean) == (0, 0)


def test_deleting_definitions_first_violates_the_foreign_key(pg_content_clean) -> None:
    _seed(pg_content_clean)

    with pytest.raises(sa.exc.IntegrityError):  # noqa: PT012 - DELETE 자체가 터진다
        with pg_content_clean.begin() as conn:
            conn.execute(sa.text("DELETE FROM content_definitions"))

    assert _counts(pg_content_clean) == (1, 1)


def test_truncate_helper_empties_both_tables(pg_content_clean) -> None:
    _seed(pg_content_clean)

    truncate_content_tables(pg_content_clean)

    assert _counts(pg_content_clean) == (0, 0)


def test_chat_tables_are_untouched_by_the_content_cleanup(pg_clean, pg_content_clean) -> None:
    # 두 fixture는 서로 다른 metadata를 담당한다 — 함께 요청해도 충돌하지 않는다.
    with pg_content_clean.connect() as conn:
        runs = conn.execute(sa.text("SELECT count(*) FROM chapter_runs")).scalar_one()
    assert runs == 0
```

- [ ] **Step 2: 실패 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_pg_content_fixture.py -v -m pg`
Expected: FAIL — 수집 단계에서 `ImportError: cannot import name 'truncate_content_tables' from 'tests.conftest'`

- [ ] **Step 3: 최소 구현**

`tests/conftest.py` 끝(213행 뒤)에 추가:

```python
def truncate_content_tables(engine) -> None:
    """콘텐츠 저장소만 비운다 — `content_pointers` → `content_definitions`(FK 방향).

    설계 §5.1의 "UPDATE·DELETE 없음"은 **애플리케이션과 publish 경로의 규약**이며 테스트
    하네스에는 적용되지 않는다(§11.3).
    """

    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM content_pointers"))
        conn.execute(sa.text("DELETE FROM content_definitions"))


@pytest.fixture()
def pg_content_clean(pg_engine):
    """`pg_engine` with the content store emptied before the test body runs.

    `pg_clean`(chat metadata)과 담당이 겹치지 않으므로 함께 요청해도 된다.
    """

    truncate_content_tables(pg_engine)
    return pg_engine
```

- [ ] **Step 4: 통과 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_pg_content_fixture.py -v -m pg`
Expected: PASS (4 passed)

Run: `uv run ruff check tests/conftest.py tests/test_pg_content_fixture.py`
Expected: All checks passed

- [ ] **Step 5: 커밋**

```bash
git add tests/conftest.py tests/test_pg_content_fixture.py
git commit -m "test(content): add a content-only cleanup fixture with FK-safe ordering"
```

---

### Task 4: 콘텐츠 조회 포트

**Files:**
- Create: `src/relationship_quest_chat/ports/content_registry.py`
- Test: `tests/test_content_registry_port.py`

**Interfaces:**
- Consumes: (없음)
- Produces: `CONTENT_KINDS: tuple[str, ...]`, `POINTER_KINDS: tuple[str, ...]`, `ContentSourceError(RuntimeError)`, `UnknownContentRevision`, `UnknownContentPointer`, `ContentDefinitionSource` Protocol (`raw`/`pointer`/`list_pointers`)

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_registry_port.py`:

```python
from __future__ import annotations

from typing import Any, get_type_hints

from relationship_quest_chat.ports.content_registry import (
    CONTENT_KINDS,
    POINTER_KINDS,
    ContentDefinitionSource,
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)


def test_content_kinds_are_the_five_publishable_kinds() -> None:
    assert CONTENT_KINDS == (
        "persona",
        "relationship_profile",
        "quest",
        "chapter_asset",
        "model_config",
    )


def test_pointer_kinds_are_a_subset_of_content_kinds() -> None:
    # persona/relationship_profile/model_config는 quest와 run pin이 revision으로 정확히
    # 지목하므로 pointer가 없다(설계 §5.1).
    assert POINTER_KINDS == ("quest", "chapter_asset")
    assert set(POINTER_KINDS) < set(CONTENT_KINDS)


def test_errors_share_one_runtime_error_root() -> None:
    assert issubclass(ContentSourceError, RuntimeError)
    assert issubclass(UnknownContentRevision, ContentSourceError)
    assert issubclass(UnknownContentPointer, ContentSourceError)


def test_protocol_declares_the_three_reads() -> None:
    assert set(ContentDefinitionSource.__protocol_attrs__) == {
        "raw",
        "pointer",
        "list_pointers",
    }
    hints = get_type_hints(ContentDefinitionSource.raw)
    assert hints["return"] == tuple[dict[str, Any], str]
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_content_registry_port.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.ports.content_registry'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/ports/content_registry.py`:

```python
"""콘텐츠 정의 조회 포트 (설계 §8.2).

`data/` 파일 트리와 `content_definitions` 두 저장소가 **같은 의미를 갖게 하는 유일한 경계**다.
평가·테스트는 파일 구현을, 서빙은 pg 구현을 쓴다(D6/D1). 두 구현이 같은 revision에 같은 스펙을
돌려주는지는 `tests/test_content_registry_contract.py`가 고정한다.

`raw()`의 두 번째 반환값은 **파일 raw bytes의 sha256**이다. pg 구현은 publish 시점에 저장해 둔
`content_hash`를 그대로 돌려준다 — 저장된 텍스트를 재직렬화해 다시 계산하면 Langfuse
managed prompt 왕복 검증이 정상 데이터에서도 전량 깨진다(§5.2, §14-1).
"""

from __future__ import annotations

from typing import Any, Protocol

CONTENT_KINDS: tuple[str, ...] = (
    "persona",
    "relationship_profile",
    "quest",
    "chapter_asset",
    "model_config",
)

# pointer를 갖는 kind. quest는 characterId, chapter_asset은 chapterId가 key다(§5.1).
POINTER_KINDS: tuple[str, ...] = ("quest", "chapter_asset")


class ContentSourceError(RuntimeError):
    """콘텐츠 저장소 조회 실패의 기본 타입."""


class UnknownContentRevision(ContentSourceError):
    """`(kind, revision)` 정의가 저장소에 없다."""


class UnknownContentPointer(ContentSourceError):
    """`(kind, key)` pointer가 저장소에 없다 — 아직 publish되지 않았을 수 있다."""


class ContentDefinitionSource(Protocol):
    """저장소 중립 조회 3종. 파싱·검증은 이 위의 resolver가 한다."""

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        """`(payload, digest)`. 없으면 `UnknownContentRevision`."""
        ...

    def pointer(self, kind: str, key: str) -> str:
        """현재 서빙 revision. 없으면 `UnknownContentPointer`."""
        ...

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        """`key` 오름차순 `(key, revision)` 목록. 비어 있으면 빈 튜플."""
        ...


__all__ = [
    "CONTENT_KINDS",
    "POINTER_KINDS",
    "ContentDefinitionSource",
    "ContentSourceError",
    "UnknownContentPointer",
    "UnknownContentRevision",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_content_registry_port.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/ports/content_registry.py tests/test_content_registry_port.py
git commit -m "feat(ports): add the content definition source port"
```

---

### Task 5: 기존 3개 로더의 파싱/IO 분리

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/registry.py:178-471`
- Modify: `src/relationship_quest_chat/domain/prompting/relationship_profiles.py:114-160`
- Modify: `src/relationship_quest_chat/domain/model_config.py:33-141`
- Test: `tests/test_content_parsers.py`

**Interfaces:**
- Consumes: (없음)
- Produces: `parse_persona(key, payload, digest) -> PersonaSpec | PersonaSpecV5`, `parse_relationship_profile(key, payload, digest) -> ChapterRelationshipProfileSpec`, `parse_model_config(key, payload, digest) -> WriterModelConfig`

**불변 조건 (반드시 지킨다)**

- `Local(Persona|RelationshipProfile|ModelConfig)Registry.__init__(directory)` **생성자 시그니처를 바꾸지 않는다** — 호출이 src 55 / tests 74, 총 129곳이다(§8.1).
- in-process digest 가드(`self._digests`)는 **IO 래퍼에 남긴다**. 순서는 `load → parse → pin`으로 바꾼다. 파싱이 먼저 터지므로 "잘못된 파일이 digest를 pin하는" 기존 문제가 오히려 사라지고, 기존 immutability 테스트 3종은 전부 **유효한 payload를 변형**하므로 결과가 같다.
- 에러 메시지 문자열을 **한 글자도 바꾸지 않는다**. `tests/test_modular_persona.py`(12건)·`tests/test_relationship_profiles.py`(13건)이 `match=`로 고정하고 있다.
- 파일명 == revision 검사는 **파싱 함수 안에 남긴다**(§8.1) — DB 경로에서도 §14-4의 오타 클래스를 막는 유일한 방어선이다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_parsers.py`:

```python
"""IO 없이 payload만으로 스펙을 만드는 순수 파서 (설계 §8.1).

파일 adapter는 파일 stem을, pg adapter는 `(kind, revision)`의 revision을 `key`로 넘긴다.
두 경로가 **같은 함수**를 타야 legacy persona 필드 집합 판별(`_LEGACY_FIELD_SETS`)과
"파일명 == revision" 검사가 양쪽에서 동일하게 동작한다.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.model_config import parse_model_config
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import (
    LocalPersonaRegistry,
    parse_persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    LocalRelationshipProfileRegistry,
    parse_relationship_profile,
)

DATA = Path(__file__).parents[1] / "data"
R5 = DATA / "personas" / "han-seoyun-musical-r5.json"
R4 = DATA / "personas" / "han-seoyun-musical-r4.json"
PROFILE = DATA / "relationship_profiles" / "han-seoyun-first-meeting-r1.json"
MODEL = DATA / "models" / "dialogue-gemini-3-6-flash-minimal-v1.json"


def _payload_and_digest(path: Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def test_parse_persona_v5_matches_the_file_registry() -> None:
    payload, digest = _payload_and_digest(R5)

    parsed = parse_persona("han-seoyun-musical-r5", payload, digest)

    assert isinstance(parsed, PersonaSpecV5)
    assert parsed == LocalPersonaRegistry(DATA / "personas").resolve("han-seoyun-musical-r5")
    assert parsed.source_digest == digest


def test_parse_persona_still_accepts_legacy_flat_revisions() -> None:
    payload, digest = _payload_and_digest(R4)

    parsed = parse_persona("han-seoyun-musical-r4", payload, digest)

    assert not isinstance(parsed, PersonaSpecV5)
    assert parsed.revision == "han-seoyun-musical-r4"


def test_parse_persona_rejects_a_key_that_differs_from_the_payload_revision() -> None:
    payload, digest = _payload_and_digest(R5)

    with pytest.raises(ValueError, match="file name and revision differ"):
        parse_persona("han-seoyun-musical-r5-typo", payload, digest)


def test_parse_relationship_profile_matches_the_file_registry() -> None:
    payload, digest = _payload_and_digest(PROFILE)

    parsed = parse_relationship_profile("han-seoyun-first-meeting-r1", payload, digest)

    assert parsed == LocalRelationshipProfileRegistry(
        DATA / "relationship_profiles"
    ).resolve("han-seoyun-first-meeting-r1")
    assert parsed.source_digest == digest


def test_parse_relationship_profile_rejects_a_mismatched_key() -> None:
    payload, digest = _payload_and_digest(PROFILE)

    with pytest.raises(ValueError, match="file name and revision differ"):
        parse_relationship_profile("han-seoyun-first-meeting-r2", payload, digest)


def test_parse_model_config_matches_the_file_registry() -> None:
    from relationship_quest_chat.domain.model_config import LocalModelConfigRegistry

    payload, digest = _payload_and_digest(MODEL)

    parsed = parse_model_config("dialogue-gemini-3-6-flash-minimal-v1", payload, digest)

    assert parsed == LocalModelConfigRegistry(DATA / "models").resolve(
        "dialogue-gemini-3-6-flash-minimal-v1"
    )
    assert parsed.api_key_env == "GEMINI_API_KEY"
    assert parsed.source_digest == digest


def test_parse_model_config_rejects_a_mismatched_key() -> None:
    payload, digest = _payload_and_digest(MODEL)

    with pytest.raises(ValueError, match="file name and configVersion differ"):
        parse_model_config("dialogue-gemini-3-6-flash-minimal-v2", payload, digest)
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_content_parsers.py -v`
Expected: FAIL — `ImportError: cannot import name 'parse_persona' from 'relationship_quest_chat.domain.prompting.registry'`

- [ ] **Step 3: 최소 구현**

(a) `registry.py` — `LocalPersonaRegistry.resolve`(182-233)를 다음으로 교체하고, `_resolve_v5`(235)를 `_parse_v5`로 이름만 바꾸며 `self` → `cls` + `@classmethod`로 승격한다. 같은 승격을 `_referenced_text_tuple`(330), `_behavior_loop_tuple`(348), `_expression_pattern_tuple`(395), `_reaction_rule`(443), `_stage_bullet_map`(456), `_stage_reaction_rule_map`(463)에도 적용한다(전부 인스턴스 상태를 쓰지 않는 순수 함수이고, 저장소 어디에서도 외부 호출이 없다 — grep 확인).

```python
    def resolve(self, revision: str) -> PersonaSpec | PersonaSpecV5:
        payload, digest = _load_json(self._directory / f"{revision}.json")
        spec = self.parse(revision, payload, digest)
        self._pin_digest(revision, digest)
        return spec

    def _pin_digest(self, revision: str, digest: str) -> None:
        """in-process 불변 가드는 IO 래퍼가 소유한다(설계 §8.1) — DB 경로에는 append-only
        `content_definitions`와 publish의 hash 강제(§7.2-4a)가 같은 역할을 한다."""

        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"persona {revision} changed after it was pinned")

    @classmethod
    def parse(
        cls, key: str, payload: dict[str, Any], digest: str
    ) -> PersonaSpec | PersonaSpecV5:
        if "schemaVersion" in payload:
            return cls._parse_v5(key, payload, digest)
        actual_fields = frozenset(payload)
        if actual_fields not in cls._LEGACY_FIELD_SETS and actual_fields != cls._FIELDS_V4:
            missing = sorted(cls._FIELDS_V1 - actual_fields)
            unknown = sorted(actual_fields - cls._FIELDS_V4)
            raise ValueError(f"persona asset fields differ; missing={missing}, unknown={unknown}")
        if payload["revision"] != key:
            raise ValueError("persona file name and revision differ")
        reaction_rules = tuple(cls._reaction_rule(raw_rule) for raw_rule in payload["reactionRules"])
        if actual_fields == cls._FIELDS_V4:
            relationship_expression_common = tuple(payload["relationshipExpressionCommon"])
            relationship_expression_by_stage = cls._stage_bullet_map(
                payload["relationshipExpressionByStage"]
            )
            reaction_rules_by_stage = cls._stage_reaction_rule_map(payload["reactionRulesByStage"])
        else:
            relationship_expression_common = tuple(payload["relationshipExpressionPolicy"])
            relationship_expression_by_stage = ()
            reaction_rules_by_stage = ()
        return PersonaSpec(
            persona_id=payload["personaId"],
            revision=payload["revision"],
            display_name=payload["displayName"],
            identity_and_background=payload["identityAndBackground"],
            profile_details=tuple(payload.get("profileDetails", ())),
            speech_level_by_stage=tuple(
                (stage, SpeechLevel(level))
                for stage, level in payload.get("speechLevelByStage", {}).items()
            ),
            values_and_preferences=tuple(payload["valuesAndPreferences"]),
            voice_spec=tuple(payload["voiceSpec"]),
            relationship_expression_common=relationship_expression_common,
            relationship_expression_by_stage=relationship_expression_by_stage,
            latent_conflicts=tuple(payload.get("latentConflicts", ())),
            conversation_drivers=tuple(payload.get("conversationDrivers", ())),
            reaction_rules=reaction_rules,
            reaction_rules_by_stage=reaction_rules_by_stage,
            forbidden_shortcuts=tuple(payload["forbiddenShortcuts"]),
            quality_scenario_ids=tuple(payload["qualityScenarioIds"]),
            source_digest=digest,
        )
```

`_parse_v5`로 승격할 때 실제 작업량은 **본문의 모든 `self.` 참조를 `cls.`로 바꾸는 것**이다
(`self._text_tuple`/`self._text`/`self._object`/`self._list`/`self._referenced_text_tuple`/
`self._behavior_loop_tuple`/`self._expression_pattern_tuple` 등 약 39곳). 그 밖에 바뀌는 것은
시그니처(`cls`)와 `revision` → `key` 이름, **digest pin 블록(247-249행) 삭제**다. 승격 후
`grep -n "self\." src/relationship_quest_chat/domain/prompting/registry.py`로 `resolve`와
`_pin_digest` 밖에 `self.`가 남지 않았는지 확인한다. 모듈 끝에 다음을 추가한다.

```python
def parse_persona(key: str, payload: dict[str, Any], digest: str) -> PersonaSpec | PersonaSpecV5:
    """저장소 중립 persona 파서 (설계 §8.1).

    `key`는 파일 adapter에서는 파일 stem, pg adapter에서는 `(kind, revision)`의 revision이다.
    "파일명 == payload revision" 검사를 여기 남기는 이유는, 그것이 DB 경로에서도 §14-4의 오타
    클래스를 막는 유일한 방어선이기 때문이다.
    """

    return LocalPersonaRegistry.parse(key, payload, digest)
```

(b) `relationship_profiles.py` — `resolve`(119-160)를 IO + parse + pin으로 나눈다.

```python
    def resolve(self, revision: str) -> ChapterRelationshipProfileSpec:
        payload, digest = _load_json(self._directory / f"{revision}.json")
        spec = parse_relationship_profile(revision, payload, digest)
        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(
                f"relationship profile {revision} changed after it was pinned"
            )
        return spec


def parse_relationship_profile(
    key: str, payload: dict[str, Any], digest: str
) -> ChapterRelationshipProfileSpec:
    """저장소 중립 관계 프로필 파서 (설계 §8.1)."""

    _require_exact_fields(payload, _ROOT_FIELDS, "relationship profile")
    if _text(payload["schemaVersion"], "schemaVersion") != RELATIONSHIP_PROFILE_SCHEMA_VERSION:
        raise ValueError("unsupported relationship profile schema")
    if _text(payload["revision"], "revision") != key:
        raise ValueError("relationship profile file name and revision differ")
    return ChapterRelationshipProfileSpec(
        schema_version=payload["schemaVersion"],
        profile_id=_text(payload["profileId"], "profileId"),
        revision=payload["revision"],
        persona_id=_text(payload["personaId"], "personaId"),
        chapter_id=_text(payload["chapterId"], "chapterId"),
        applies_to_stage=Stage(_text(payload["appliesToStage"], "appliesToStage")),
        entry_posture=_text_tuple(payload["entryPosture"], "entryPosture"),
        speech_level=SpeechLevel(_text(payload["speechLevel"], "speechLevel")),
        disclosure_ceiling=_text(payload["disclosureCeiling"], "disclosureCeiling"),
        affection_expression_ceiling=_text(
            payload["affectionExpressionCeiling"],
            "affectionExpressionCeiling",
        ),
        initiative_policy=_text(payload["initiativePolicy"], "initiativePolicy"),
        enabled_loop_refs=_text_tuple(payload["enabledLoopRefs"], "enabledLoopRefs"),
        loop_modifiers=tuple(
            _loop_modifier(value, f"loopModifiers[{index}]")
            for index, value in enumerate(_list(payload["loopModifiers"], "loopModifiers"))
        ),
        expression_delta=_text_tuple(payload["expressionDelta"], "expressionDelta"),
        source_digest=digest,
    )
```

`__all__`에 `"parse_relationship_profile"`을 추가한다.

(c) `model_config.py` — `resolve`(56-86)와 `_validate`(88-141)를 나눈다.

```python
    def resolve(self, version: str) -> WriterModelConfig:
        path = self._directory / f"{version}.json"
        raw = path.read_bytes()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError(f"model config root must be an object: {path}")
        digest = hashlib.sha256(raw).hexdigest()
        config = parse_model_config(version, payload, digest)
        previous = self._digests.setdefault(version, digest)
        if previous != digest:
            raise ImmutableModelConfigChanged(f"model config {version} changed after it was pinned")
        return config


def parse_model_config(key: str, payload: dict[str, Any], digest: str) -> WriterModelConfig:
    """저장소 중립 모델 설정 파서 (설계 §8.1).

    `apiKeyEnv`는 Phase 3의 벤더별 키 배선(§9.6)이 읽는 필드다 — 검증을 여기서 잃으면
    콘텐츠만으로 vendor를 갈아끼웠을 때 잘못된 키로 호출된다.
    """

    actual = frozenset(payload)
    if actual != _MODEL_CONFIG_FIELDS:
        missing = sorted(_MODEL_CONFIG_FIELDS - actual)
        unknown = sorted(actual - _MODEL_CONFIG_FIELDS)
        raise ValueError(f"model config fields differ; missing={missing}, unknown={unknown}")
    _validate_model_config(payload, key)
    return WriterModelConfig(
        config_version=payload["configVersion"],
        provider=payload["provider"],
        endpoint=payload["endpoint"],
        base_url=payload["baseUrl"],
        api_key_env=payload["apiKeyEnv"],
        model=payload["model"],
        reasoning_effort=payload["reasoningEffort"],
        temperature=payload["temperature"],
        max_output_tokens=payload["maxOutputTokens"],
        timeout_seconds=float(payload["timeoutSeconds"]),
        max_retries=payload["maxRetries"],
        store=payload["store"],
        source_digest=digest,
    )
```

`_FIELDS`(34-49)와 `_REASONING_EFFORTS`(50)는 모듈 상수 `_MODEL_CONFIG_FIELDS` / `_REASONING_EFFORTS`로 올리고, 클래스 속성은 하위 호환을 위해 `_FIELDS = _MODEL_CONFIG_FIELDS`로 남긴다. `_validate`(88-141)는 모듈 함수 `_validate_model_config(payload, version)`으로 옮기며 본문은 그대로 둔다(메시지 불변).

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_content_parsers.py tests/test_modular_persona.py tests/test_relationship_profiles.py tests/test_vendor_assessor_model_configs.py -v`
Expected: PASS — 신규 7건 + 기존 25건 이상 전부 통과(에러 메시지 `match=` 단언 포함)

Run: `uv run pytest -q`
Expected: PASS — Phase 0 베이스라인과 동일한 passed 수 + 신규 7건

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/prompting/registry.py \
        src/relationship_quest_chat/domain/prompting/relationship_profiles.py \
        src/relationship_quest_chat/domain/model_config.py tests/test_content_parsers.py
git commit -m "refactor(domain): split loader IO from pure parsing for three asset kinds"
```

---

### Task 6: quest 스펙과 파서

**Files:**
- Create: `src/relationship_quest_chat/domain/quest/__init__.py`
- Create: `src/relationship_quest_chat/domain/quest/models.py`
- Test: `tests/test_quest_models.py`

**Interfaces:**
- Consumes: (없음)
- Produces: `QUEST_SCHEMA_VERSION`, `QuestSpecError(ValueError)`, `QuestChapterBinding`, `QuestSpec`(+ `binding_for`/`predecessors`/`chapter_number`), `parse_quest(key, payload, digest) -> QuestSpec`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_quest_models.py`:

```python
"""quest 자산 스키마 (`character-quest-v1`, 설계 §6.1).

**Phase 2에는 `data/quests/` 파일이 없다** — 저작은 Phase 3이다. 여기서는 payload를 손으로
만들어 파서만 고정한다.
"""

from __future__ import annotations

from typing import Any

import pytest

from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION,
    QuestSpecError,
    parse_quest,
)

DIGEST = "0" * 64
REVISION = "fixture-quest-v1"


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schemaVersion": QUEST_SCHEMA_VERSION,
        "questRevision": REVISION,
        "characterId": "fixture-character",
        "display": {"name": "픽스처", "tagline": "테스트 전용", "order": 2},
        "personaRevision": "han-seoyun-musical-r5",
        "chapters": [
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p1"},
            {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "p2"},
            {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "p3"},
        ],
    }
    payload.update(overrides)
    return payload


def test_parses_the_reference_payload() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.quest_revision == REVISION
    assert quest.character_id == "fixture-character"
    assert quest.display_name == "픽스처"
    assert quest.tagline == "테스트 전용"
    assert quest.display_order == 2
    assert quest.persona_revision == "han-seoyun-musical-r5"
    assert quest.source_digest == DIGEST
    assert tuple(b.chapter_id for b in quest.chapters) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_chapter_number_is_one_based_array_position() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.chapter_number("FIRST_MEETING_CAFE") == 1
    assert quest.chapter_number("SOME_DATE_YAJANG") == 3


def test_predecessors_are_everything_earlier_in_the_array() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.predecessors("FIRST_MEETING_CAFE") == ()
    assert quest.predecessors("SOME_DATE_YAJANG") == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
    )


def test_binding_for_returns_the_chapter_profile_revision() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.binding_for("FIRST_DATE_MUSICAL").profile_revision == "p2"


def test_binding_for_rejects_a_chapter_outside_the_quest() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    with pytest.raises(QuestSpecError, match="chapter is not in this quest"):
        quest.binding_for("UNKNOWN_CHAPTER")


def test_rejects_a_key_that_differs_from_the_payload_revision() -> None:
    with pytest.raises(QuestSpecError, match="file name and questRevision differ"):
        parse_quest("fixture-quest-v2", _payload(), DIGEST)


def test_rejects_an_unsupported_schema_version() -> None:
    with pytest.raises(QuestSpecError, match="unsupported quest schema"):
        parse_quest(REVISION, _payload(schemaVersion="character-quest-v2"), DIGEST)


def test_rejects_unknown_or_missing_root_fields() -> None:
    payload = _payload()
    payload["extra"] = 1

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(REVISION, payload, DIGEST)


def test_rejects_a_repeated_chapter_id() -> None:
    payload = _payload(
        chapters=[
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p1"},
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p2"},
        ]
    )

    with pytest.raises(QuestSpecError, match="must not repeat a chapterId"):
        parse_quest(REVISION, payload, DIGEST)


def test_rejects_an_empty_chapter_array() -> None:
    with pytest.raises(QuestSpecError, match="at least one chapter"):
        parse_quest(REVISION, _payload(chapters=[]), DIGEST)


def test_display_order_may_be_null_but_the_key_is_required() -> None:
    quest = parse_quest(
        REVISION,
        _payload(display={"name": "픽스처", "tagline": "테스트 전용", "order": None}),
        DIGEST,
    )
    assert quest.display_order is None

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(REVISION, _payload(display={"name": "a", "tagline": "b"}), DIGEST)


def test_rejects_a_non_integer_display_order() -> None:
    payload = _payload(display={"name": "픽스처", "tagline": "테스트 전용", "order": "2"})

    with pytest.raises(QuestSpecError, match="display.order must be null or an integer"):
        parse_quest(REVISION, payload, DIGEST)
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_quest_models.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.domain.quest'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/domain/quest/__init__.py`: 빈 파일.

`src/relationship_quest_chat/domain/quest/models.py`:

```python
"""캐릭터 quest 자산 (`character-quest-v1`) — 설계 §6.1.

quest는 "누가 어떤 챕터를 어떤 내용으로 겪는가"를 소유한다. 챕터 **구조**는 코드(챕터 모듈
registry)가, 챕터 **순서와 챕터별 프로필**은 이 스펙이 소유한다. 시퀀스와 선행 DAG는 전부
`chapters` 배열 순서에서 파생된다 — `chapters[i]`의 선행은 `chapters[0..i-1]`이다.

`characterId`와 `personaId`는 별개 네임스페이스다 — 실제로 다르다(`han-seoyun` ↔
`han-seoyun-musical`). 둘의 일치를 요구하지 않는다.

`display.order` 키는 **있어야 하고** 값은 정수 또는 `null`이다(저장소의 exact-field 규약).
`null`이면 카탈로그가 `characterId` 사전순으로 정렬한다(§10.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

QUEST_SCHEMA_VERSION = "character-quest-v1"

_ROOT_FIELDS = frozenset(
    {"schemaVersion", "questRevision", "characterId", "display", "personaRevision", "chapters"}
)
_DISPLAY_FIELDS = frozenset({"name", "tagline", "order"})
_CHAPTER_FIELDS = frozenset({"chapterId", "profileRevision"})


class QuestSpecError(ValueError):
    """quest 자산의 스키마 위반."""


@dataclass(frozen=True, slots=True)
class QuestChapterBinding:
    chapter_id: str
    profile_revision: str


@dataclass(frozen=True, slots=True)
class QuestSpec:
    schema_version: str
    quest_revision: str
    character_id: str
    display_name: str
    tagline: str
    display_order: int | None
    persona_revision: str
    chapters: tuple[QuestChapterBinding, ...]
    source_digest: str

    def __post_init__(self) -> None:
        if not self.chapters:
            raise QuestSpecError("quest must bind at least one chapter")
        chapter_ids = [binding.chapter_id for binding in self.chapters]
        if len(chapter_ids) != len(set(chapter_ids)):
            raise QuestSpecError("quest chapters must not repeat a chapterId")

    def binding_for(self, chapter_id: str) -> QuestChapterBinding:
        for binding in self.chapters:
            if binding.chapter_id == chapter_id:
                return binding
        raise QuestSpecError(f"chapter is not in this quest: {chapter_id}")

    def chapter_number(self, chapter_id: str) -> int:
        """1-기반 배열 위치. 카탈로그의 `number`가 이 값이다(§9.1)."""

        for index, binding in enumerate(self.chapters):
            if binding.chapter_id == chapter_id:
                return index + 1
        raise QuestSpecError(f"chapter is not in this quest: {chapter_id}")

    def predecessors(self, chapter_id: str) -> tuple[str, ...]:
        """이 챕터보다 앞선 챕터 전부 — carryover 선행 검증의 정본이 된다(§9.4)."""

        index = self.chapter_number(chapter_id) - 1
        return tuple(binding.chapter_id for binding in self.chapters[:index])


def parse_quest(key: str, payload: dict[str, Any], digest: str) -> QuestSpec:
    """저장소 중립 quest 파서. `key == payload["questRevision"]`을 검증한다."""

    _require_exact_fields(payload, _ROOT_FIELDS, "quest")
    if payload["schemaVersion"] != QUEST_SCHEMA_VERSION:
        raise QuestSpecError(f"unsupported quest schema: {payload['schemaVersion']}")
    if _text(payload["questRevision"], "questRevision") != key:
        raise QuestSpecError("quest file name and questRevision differ")
    display = _object(payload["display"], "display")
    _require_exact_fields(display, _DISPLAY_FIELDS, "display")
    order = display["order"]
    if order is not None and type(order) is not int:
        raise QuestSpecError("display.order must be null or an integer")
    chapters = tuple(
        _binding(value, f"chapters[{index}]")
        for index, value in enumerate(_list(payload["chapters"], "chapters"))
    )
    return QuestSpec(
        schema_version=payload["schemaVersion"],
        quest_revision=payload["questRevision"],
        character_id=_text(payload["characterId"], "characterId"),
        display_name=_text(display["name"], "display.name"),
        tagline=_text(display["tagline"], "display.tagline"),
        display_order=order,
        persona_revision=_text(payload["personaRevision"], "personaRevision"),
        chapters=chapters,
        source_digest=_text(digest, "digest"),
    )


def _binding(value: object, path: str) -> QuestChapterBinding:
    payload = _object(value, path)
    _require_exact_fields(payload, _CHAPTER_FIELDS, path)
    return QuestChapterBinding(
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        profile_revision=_text(payload["profileRevision"], f"{path}.profileRevision"),
    )


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise QuestSpecError(f"{path} fields differ; missing={missing}, unknown={unknown}")


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise QuestSpecError(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise QuestSpecError(f"{path} must be a list")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QuestSpecError(f"{path} must be non-empty text")
    return value


__all__ = [
    "QUEST_SCHEMA_VERSION",
    "QuestChapterBinding",
    "QuestSpec",
    "QuestSpecError",
    "parse_quest",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_quest_models.py -v`
Expected: PASS (12 passed)

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/quest tests/test_quest_models.py
git commit -m "feat(domain): add the character-quest-v1 spec and parser"
```

---

### Task 7: 파일 콘텐츠 source

**Files:**
- Create: `src/relationship_quest_chat/adapters/content/__init__.py`
- Create: `src/relationship_quest_chat/adapters/content/file_source.py`
- Test: `tests/test_file_content_source.py`

**Interfaces:**
- Consumes: `ports.content_registry`(CONTENT_KINDS, POINTER_KINDS, 에러 3종)
- Produces: `FileContentSource(data_dir)`, `KIND_DIRECTORIES`, `KIND_REVISION_FIELDS`, `KIND_POINTER_KEY_FIELDS` (Task 10 loader가 같은 맵을 재사용한다 — 정본은 여기 하나다)

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_file_content_source.py`:

```python
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import (
    KIND_DIRECTORIES,
    FileContentSource,
)
from relationship_quest_chat.ports.content_registry import (
    CONTENT_KINDS,
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)

DATA = Path(__file__).parents[1] / "data"


@pytest.fixture()
def source() -> FileContentSource:
    return FileContentSource(DATA)


def test_directory_map_covers_every_content_kind() -> None:
    assert set(KIND_DIRECTORIES) == set(CONTENT_KINDS)
    assert KIND_DIRECTORIES["chapter_asset"] == "chapters"
    assert KIND_DIRECTORIES["model_config"] == "models"


def test_raw_returns_the_payload_and_the_file_byte_digest(source: FileContentSource) -> None:
    payload, digest = source.raw("persona", "han-seoyun-musical-r5")

    assert payload["personaId"] == "han-seoyun-musical"
    expected = hashlib.sha256((DATA / "personas" / "han-seoyun-musical-r5.json").read_bytes())
    assert digest == expected.hexdigest()
    assert digest == "09c6a3dcadb7d333efa89fed63298788c52c32ed259259eb2a29d203eaf4e386"


def test_chapter_assets_are_addressed_by_chapter_asset_id_not_filename(
    source: FileContentSource,
) -> None:
    # `first-meeting-cafe-v2.json` → chapterAssetId `first-meeting-cafe-context-v2` (설계 §5.3)
    payload, digest = source.raw("chapter_asset", "first-meeting-cafe-context-v2")

    assert payload["chapterId"] == "FIRST_MEETING_CAFE"
    assert digest == hashlib.sha256(
        (DATA / "chapters" / "first-meeting-cafe-v2.json").read_bytes()
    ).hexdigest()


def test_unknown_revision_raises(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentRevision, match="han-seoyun-musical-r99"):
        source.raw("persona", "han-seoyun-musical-r99")


def test_chapter_asset_pointer_maps_chapter_id_to_asset_id(source: FileContentSource) -> None:
    assert source.pointer("chapter_asset", "SOME_DATE_YAJANG") == "some-date-yajang-context-v1"


def test_list_pointers_is_sorted_by_key(source: FileContentSource) -> None:
    assert source.list_pointers("chapter_asset") == (
        ("FIRST_DATE_MUSICAL", "first-date-musical-context-v1"),
        ("FIRST_MEETING_CAFE", "first-meeting-cafe-context-v2"),
        ("SOME_DATE_YAJANG", "some-date-yajang-context-v1"),
    )


def test_missing_quest_directory_yields_no_pointers(source: FileContentSource) -> None:
    # Phase 2에는 `data/quests/`가 없다 — 저작은 Phase 3이다. 없는 디렉토리는 빈 목록이다.
    assert source.list_pointers("quest") == ()


def test_unknown_pointer_raises(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentPointer, match="NOPE_CHAPTER"):
        source.pointer("chapter_asset", "NOPE_CHAPTER")


def test_kinds_without_pointers_are_rejected(source: FileContentSource) -> None:
    with pytest.raises(ContentSourceError, match="has no pointers"):
        source.pointer("persona", "han-seoyun-musical-r5")


def test_unknown_kind_is_rejected(source: FileContentSource) -> None:
    with pytest.raises(ContentSourceError, match="unknown content kind"):
        source.raw("evaluator", "whatever")


def test_duplicate_pointer_keys_are_rejected(tmp_path: Path) -> None:
    chapters = tmp_path / "chapters"
    chapters.mkdir()
    for name, asset_id in (("a.json", "asset-a"), ("b.json", "asset-b")):
        (chapters / name).write_text(
            '{"chapterAssetId": "%s", "chapterId": "DUPE", "sceneFacts": [], '
            '"relationshipCanon": [], "activityCandidates": []}' % asset_id,
            encoding="utf-8",
        )

    with pytest.raises(ContentSourceError, match="matches multiple definitions"):
        FileContentSource(tmp_path).list_pointers("chapter_asset")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_file_content_source.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.adapters.content'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/adapters/content/__init__.py`: 빈 파일.

`src/relationship_quest_chat/adapters/content/file_source.py`:

```python
"""`data/` 트리를 읽는 `ContentDefinitionSource` 구현 (설계 §8.2).

평가·테스트가 쓰는 쪽이다(D6). 서빙은 pg 구현을 쓴다(D1). 디렉토리 매핑은 현행 저작 구조를
그대로 따르고 파일을 고치지 않는다.

`chapter_asset`만 파일명 규약이 없다 — `first-meeting-cafe-v2.json`의 `chapterAssetId`는
`first-meeting-cafe-context-v2`다. payload에 `revision` 키를 새로 넣으면
`_CHAPTER_ASSET_FIELDS` exact-match가 기존 3개 파일을 전부 깨뜨리므로, 이 kind는
`chapterAssetId`를 revision으로 쓰고 파일명 일치 검증에서 제외한다(§5.3).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.ports.content_registry import (
    POINTER_KINDS,
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)

KIND_DIRECTORIES: dict[str, str] = {
    "persona": "personas",
    "relationship_profile": "relationship_profiles",
    "quest": "quests",
    "chapter_asset": "chapters",
    "model_config": "models",
}

# kind별 revision 원천 필드 (§5.3). Task 10의 publish 로더가 같은 맵을 재사용한다.
KIND_REVISION_FIELDS: dict[str, str] = {
    "persona": "revision",
    "relationship_profile": "revision",
    "quest": "questRevision",
    "chapter_asset": "chapterAssetId",
    "model_config": "configVersion",
}

KIND_POINTER_KEY_FIELDS: dict[str, str] = {
    "quest": "characterId",
    "chapter_asset": "chapterId",
}


class FileContentSource:
    """`data_dir` 아래 5개 디렉토리를 스캔하는 파일 구현."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        directory = self._directory(kind)
        if kind == "chapter_asset":
            for path in sorted(directory.glob("*.json")):
                payload, digest = _load_json(path)
                if payload.get("chapterAssetId") == revision:
                    return payload, digest
            raise UnknownContentRevision(f"no {kind} definition: {revision}")
        path = directory / f"{revision}.json"
        if not path.is_file():
            raise UnknownContentRevision(f"no {kind} definition: {revision}")
        return _load_json(path)

    def pointer(self, kind: str, key: str) -> str:
        for pointer_key, revision in self.list_pointers(kind):
            if pointer_key == key:
                return revision
        raise UnknownContentPointer(f"no {kind} pointer: {key}")

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        key_field = self._pointer_field(kind)
        revision_field = KIND_REVISION_FIELDS[kind]
        pairs: dict[str, str] = {}
        for path in sorted(self._directory(kind).glob("*.json")):
            payload, _ = _load_json(path)
            key = payload.get(key_field)
            revision = payload.get(revision_field)
            if not isinstance(key, str) or not isinstance(revision, str):
                raise ContentSourceError(
                    f"{kind} definition is missing pointer fields: {path.name}"
                )
            if key in pairs:
                raise ContentSourceError(f"{kind} key {key} matches multiple definitions")
            pairs[key] = revision
        return tuple(sorted(pairs.items()))

    def _directory(self, kind: str) -> Path:
        try:
            name = KIND_DIRECTORIES[kind]
        except KeyError as exc:
            raise ContentSourceError(f"unknown content kind: {kind}") from exc
        # 없는 디렉토리의 glob은 예외 없이 빈 목록이다 — Phase 2에는 `data/quests/`가 없다.
        return self._data_dir / name

    @staticmethod
    def _pointer_field(kind: str) -> str:
        if kind not in KIND_DIRECTORIES:
            raise ContentSourceError(f"unknown content kind: {kind}")
        if kind not in POINTER_KINDS:
            raise ContentSourceError(f"content kind has no pointers: {kind}")
        return KIND_POINTER_KEY_FIELDS[kind]


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ContentSourceError(f"content definition root must be an object: {path}")
    return payload, hashlib.sha256(raw).hexdigest()


__all__ = [
    "KIND_DIRECTORIES",
    "KIND_POINTER_KEY_FIELDS",
    "KIND_REVISION_FIELDS",
    "FileContentSource",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_file_content_source.py -v`
Expected: PASS (11 passed)

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/adapters/content tests/test_file_content_source.py
git commit -m "feat(adapters): read content definitions from the data tree"
```

---

### Task 8: 타입별 resolver + 공용 테스트 픽스처 트리

**Files:**
- Create: `src/relationship_quest_chat/domain/content/__init__.py`
- Create: `src/relationship_quest_chat/domain/content/resolvers.py`
- Create: `tests/content_fixtures.py`
- Test: `tests/test_content_resolvers.py`

**Interfaces:**
- Consumes: `ContentDefinitionSource`, `parse_persona`, `parse_relationship_profile`, `parse_model_config`, `parse_quest`, `template_assets.parse_chapter_assets`(Phase 1), `FileContentSource`
- Produces: `resolve_persona_v5`, `resolve_relationship_profile`, `resolve_chapter_assets`, `resolve_model_config`, `resolve_quest`, `quest_for_character`, `chapter_assets_for_chapter`, `list_quests`; 테스트 헬퍼 `build_fixture_data_tree(root) -> Path`, `FIXTURE_QUEST_REVISION`, `FIXTURE_CHARACTER_ID`

- [ ] **Step 1: 실패 테스트 작성**

`tests/content_fixtures.py` (Task 10·11·12·13이 함께 쓴다):

```python
"""Phase 2 콘텐츠 테스트용 합성 `data/` 트리.

`data/quests/`는 Phase 3 저작이므로, Phase 2의 quest 테스트는 전부 이 tmp 트리에서 돈다.
실 자산(persona·프로필·모델 설정·챕터 자산)은 **바이트 그대로 복사**해서 digest가 저장소
정본과 같게 유지하고, 새로 만드는 quest만 `fixture-` 접두사를 붙여 실 revision과 충돌하지
않게 한다(설계 §11.3).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import KIND_DIRECTORIES

REAL_DATA = Path(__file__).parents[1] / "data"

FIXTURE_QUEST_REVISION = "fixture-han-seoyun-quest-v1"
FIXTURE_CHARACTER_ID = "fixture-han-seoyun"
FIXTURE_PERSONA_REVISION = "han-seoyun-musical-r5"

COPIED_FILES: dict[str, tuple[str, ...]] = {
    "persona": ("han-seoyun-musical-r5.json",),
    "relationship_profile": (
        "han-seoyun-first-meeting-r1.json",
        "han-seoyun-first-date-r1.json",
        "han-seoyun-some-date-r1.json",
    ),
    "chapter_asset": (
        "first-meeting-cafe-v2.json",
        "first-date-musical-v1.json",
        "some-date-yajang-v1.json",
    ),
    "model_config": ("dialogue-gemini-3-6-flash-minimal-v1.json",),
}

FIXTURE_QUEST_PAYLOAD: dict[str, object] = {
    "schemaVersion": "character-quest-v1",
    "questRevision": FIXTURE_QUEST_REVISION,
    "characterId": FIXTURE_CHARACTER_ID,
    "display": {"name": "한서윤", "tagline": "뮤지컬을 좋아하는 회사원", "order": 1},
    "personaRevision": FIXTURE_PERSONA_REVISION,
    "chapters": [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "han-seoyun-first-meeting-r1"},
        {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "han-seoyun-first-date-r1"},
        {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "han-seoyun-some-date-r1"},
    ],
}


def build_fixture_data_tree(root: Path, *, quest: dict[str, object] | None = None) -> Path:
    """`root/data`에 5개 kind 디렉토리를 만들고 픽스처 트리를 채운 뒤 그 경로를 돌려준다."""

    data_dir = root / "data"
    for kind, names in COPIED_FILES.items():
        target = data_dir / KIND_DIRECTORIES[kind]
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            shutil.copyfile(REAL_DATA / KIND_DIRECTORIES[kind] / name, target / name)
    quests = data_dir / KIND_DIRECTORIES["quest"]
    quests.mkdir(parents=True, exist_ok=True)
    payload = FIXTURE_QUEST_PAYLOAD if quest is None else quest
    revision = payload["questRevision"]
    assert isinstance(revision, str)
    write_json(quests / f"{revision}.json", payload)
    return data_dir


def write_json(path: Path, payload: object) -> None:
    """publish의 인코딩 규칙(BOM 없음·LF·NUL 없음)을 만족하는 저작 형식으로 쓴다."""

    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
```

`tests/test_content_resolvers.py`:

```python
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content import resolvers
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.ports.content_registry import (
    ContentSourceError,
    UnknownContentPointer,
)
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_REVISION,
    REAL_DATA,
    build_fixture_data_tree,
)


@pytest.fixture()
def source(tmp_path: Path) -> FileContentSource:
    return FileContentSource(build_fixture_data_tree(tmp_path))


def test_resolve_persona_v5_returns_the_modular_spec(source: FileContentSource) -> None:
    persona = resolvers.resolve_persona_v5(source, "han-seoyun-musical-r5")

    assert isinstance(persona, PersonaSpecV5)
    assert persona.persona_id == "han-seoyun-musical"
    assert persona.source_digest == hashlib.sha256(
        (REAL_DATA / "personas" / "han-seoyun-musical-r5.json").read_bytes()
    ).hexdigest()


def test_resolve_persona_v5_rejects_a_legacy_flat_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    (data_dir / "personas" / "han-seoyun-musical-r4.json").write_bytes(
        (REAL_DATA / "personas" / "han-seoyun-musical-r4.json").read_bytes()
    )

    with pytest.raises(ContentSourceError, match="character-persona-v5"):
        resolvers.resolve_persona_v5(FileContentSource(data_dir), "han-seoyun-musical-r4")


def test_resolve_relationship_profile(source: FileContentSource) -> None:
    profile = resolvers.resolve_relationship_profile(source, "han-seoyun-first-date-r1")

    assert profile.chapter_id == "FIRST_DATE_MUSICAL"
    assert profile.persona_id == "han-seoyun-musical"


def test_resolve_model_config(source: FileContentSource) -> None:
    config = resolvers.resolve_model_config(source, "dialogue-gemini-3-6-flash-minimal-v1")

    assert config.model == "gemini-3.6-flash"
    assert config.api_key_env == "GEMINI_API_KEY"


def test_chapter_assets_for_chapter_returns_assets_and_revision(source: FileContentSource) -> None:
    assets, revision = resolvers.chapter_assets_for_chapter(source, "FIRST_DATE_MUSICAL")

    assert revision == "first-date-musical-context-v1"
    assert assets.chapter_id == "FIRST_DATE_MUSICAL"
    assert len(assets.activity_candidates) == 2


def test_quest_for_character_resolves_through_the_pointer(source: FileContentSource) -> None:
    quest = resolvers.quest_for_character(source, FIXTURE_CHARACTER_ID)

    assert quest.quest_revision == FIXTURE_QUEST_REVISION
    assert quest.chapter_number("SOME_DATE_YAJANG") == 3


def test_quest_for_an_unknown_character_raises(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentPointer, match="nobody"):
        resolvers.quest_for_character(source, "nobody")


def test_list_quests_sorts_by_display_order_then_character_id(tmp_path: Path) -> None:
    from tests.content_fixtures import FIXTURE_QUEST_PAYLOAD, write_json

    data_dir = build_fixture_data_tree(tmp_path)
    second = dict(FIXTURE_QUEST_PAYLOAD)
    second["questRevision"] = "fixture-aaa-quest-v1"
    second["characterId"] = "fixture-aaa"
    second["display"] = {"name": "에이", "tagline": "정렬용", "order": None}
    write_json(data_dir / "quests" / "fixture-aaa-quest-v1.json", second)

    quests = resolvers.list_quests(FileContentSource(data_dir))

    # order가 있는 캐릭터가 먼저, 없는 캐릭터는 characterId 사전순으로 뒤에 붙는다(§10.1).
    assert [quest.character_id for quest in quests] == [FIXTURE_CHARACTER_ID, "fixture-aaa"]
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_content_resolvers.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.domain.content'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/domain/content/__init__.py`: 빈 파일.

`src/relationship_quest_chat/domain/content/resolvers.py`:

```python
"""포트 위에 얹는 타입별 얇은 registry (설계 §8.2).

파일이든 DB든 **같은 파싱 함수**를 쓴다 — 그래야 legacy persona 필드 집합 판별과
"파일명 == revision" 검사가 양쪽에서 동일하게 동작한다(§8.1). 이 모듈은 IO를 하지 않고
`ContentDefinitionSource`에만 의존한다.
"""

from __future__ import annotations

from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig, parse_model_config
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_SCHEMA_VERSION_V5,
    PersonaSpecV5,
)
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import QuestSpec, parse_quest
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)


def resolve_persona_v5(source: ContentDefinitionSource, revision: str) -> PersonaSpecV5:
    """quest가 pin할 수 있는 persona는 r5뿐이다(§6.2-3) — legacy flat은 여기서 막는다."""

    payload, digest = source.raw("persona", revision)
    persona = parse_persona(revision, payload, digest)
    if not isinstance(persona, PersonaSpecV5):
        raise ContentSourceError(
            f"persona revision is not {PERSONA_SCHEMA_VERSION_V5}: {revision}"
        )
    return persona


def resolve_relationship_profile(
    source: ContentDefinitionSource, revision: str
) -> ChapterRelationshipProfileSpec:
    payload, digest = source.raw("relationship_profile", revision)
    return parse_relationship_profile(revision, payload, digest)


def resolve_chapter_assets(
    source: ContentDefinitionSource, revision: str
) -> ChapterPromptAssets:
    payload, digest = source.raw("chapter_asset", revision)
    return parse_chapter_assets(revision, payload, digest)


def resolve_model_config(source: ContentDefinitionSource, revision: str) -> WriterModelConfig:
    payload, digest = source.raw("model_config", revision)
    return parse_model_config(revision, payload, digest)


def resolve_quest(source: ContentDefinitionSource, revision: str) -> QuestSpec:
    payload, digest = source.raw("quest", revision)
    return parse_quest(revision, payload, digest)


def quest_for_character(source: ContentDefinitionSource, character_id: str) -> QuestSpec:
    return resolve_quest(source, source.pointer("quest", character_id))


def chapter_assets_for_chapter(
    source: ContentDefinitionSource, chapter_id: str
) -> tuple[ChapterPromptAssets, str]:
    """`(assets, revision)` — revision은 run의 `content_revisions`에 pin된다(§9.3)."""

    revision = source.pointer("chapter_asset", chapter_id)
    return resolve_chapter_assets(source, revision), revision


def list_quests(source: ContentDefinitionSource) -> tuple[QuestSpec, ...]:
    """카탈로그 정렬 순서 — `display.order` 오름차순, 없으면 `characterId` 사전순(§10.1)."""

    quests = [resolve_quest(source, revision) for _, revision in source.list_pointers("quest")]
    return tuple(sorted(quests, key=_catalog_sort_key))


def _catalog_sort_key(quest: QuestSpec) -> tuple[int, int, str]:
    if quest.display_order is None:
        return (1, 0, quest.character_id)
    return (0, quest.display_order, quest.character_id)


__all__ = [
    "chapter_assets_for_chapter",
    "list_quests",
    "quest_for_character",
    "resolve_chapter_assets",
    "resolve_model_config",
    "resolve_persona_v5",
    "resolve_quest",
    "resolve_relationship_profile",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_content_resolvers.py -v`
Expected: PASS (8 passed)

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/content tests/content_fixtures.py \
        tests/test_content_resolvers.py
git commit -m "feat(domain): add storage-neutral content resolvers"
```

---

### Task 9: PostgreSQL 콘텐츠 source

**Files:**
- Create: `src/relationship_quest_chat/adapters/content/pg_source.py`
- Test: `tests/test_pg_content_source.py`

**Interfaces:**
- Consumes: `content_schema.content_definitions`, `content_schema.content_pointers`, `ports.content_registry`
- Produces: `PostgresContentSource(engine)`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_pg_content_source.py`:

```python
"""pg 콘텐츠 source — 캐시 정책이 핵심이다 (설계 §8.3).

정의 행은 불변이라 `(kind, revision)`으로 프로세스 캐시하고, pointer는 매 호출 조회한다.
정의를 매번 읽으면 rehydration 경로마다 질의가 붙고, pointer를 캐시하면 새로 publish된
캐릭터가 프로세스 수명 동안 보이지 않는다. 이 테스트는 publish CLI를 거치지 않고 행을 직접
넣어 adapter만 고정한다.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.ports.content_registry import (
    UnknownContentPointer,
    UnknownContentRevision,
)

pytestmark = pytest.mark.pg

DATA = Path(__file__).parents[1] / "data"
ASSET_FILE = DATA / "chapters" / "first-date-musical-v1.json"
ASSET_REVISION = "first-date-musical-context-v1"


def _insert(engine, *, kind: str, revision: str, raw: bytes) -> str:
    digest = hashlib.sha256(raw).hexdigest()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES (:kind, :revision, :content, :hash)"
            ),
            {
                "kind": kind,
                "revision": revision,
                "content": raw.decode("utf-8"),
                "hash": digest,
            },
        )
    return digest


def _point(engine, *, kind: str, key: str, revision: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_pointers (kind, key, revision) "
                "VALUES (:kind, :key, :revision) "
                "ON CONFLICT (kind, key) DO UPDATE SET revision = EXCLUDED.revision"
            ),
            {"kind": kind, "key": key, "revision": revision},
        )


def test_raw_returns_the_stored_hash_as_the_digest(pg_content_clean) -> None:
    raw = ASSET_FILE.read_bytes()
    digest = _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)

    payload, returned = PostgresContentSource(pg_content_clean).raw("chapter_asset", ASSET_REVISION)

    assert payload["chapterId"] == "FIRST_DATE_MUSICAL"
    # 재직렬화로 다시 계산하지 않는다 — 저장된 content_hash 그대로다(설계 §5.2/§14-1).
    assert returned == digest
    assert returned == hashlib.sha256(raw).hexdigest()


def test_unknown_revision_raises(pg_content_clean) -> None:
    with pytest.raises(UnknownContentRevision, match="nope-v1"):
        PostgresContentSource(pg_content_clean).raw("persona", "nope-v1")


def test_definitions_are_cached_per_kind_and_revision(pg_content_clean) -> None:
    raw = ASSET_FILE.read_bytes()
    _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)
    source = PostgresContentSource(pg_content_clean)
    first = source.raw("chapter_asset", ASSET_REVISION)

    # 행을 지워도 캐시가 답한다 — 불변 행이므로 무효화가 필요 없다는 정책의 관측 가능한 형태다.
    with pg_content_clean.begin() as conn:
        conn.execute(sa.text("DELETE FROM content_definitions"))

    assert source.raw("chapter_asset", ASSET_REVISION) == first


def test_pointers_are_read_on_every_call(pg_content_clean) -> None:
    raw = ASSET_FILE.read_bytes()
    _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)
    _insert(
        pg_content_clean,
        kind="chapter_asset",
        revision="fixture-first-date-context-v2",
        raw=raw.replace(b"first-date-musical-context-v1", b"fixture-first-date-context-v2"),
    )
    source = PostgresContentSource(pg_content_clean)
    _point(pg_content_clean, kind="chapter_asset", key="FIRST_DATE_MUSICAL", revision=ASSET_REVISION)
    assert source.pointer("chapter_asset", "FIRST_DATE_MUSICAL") == ASSET_REVISION

    _point(
        pg_content_clean,
        kind="chapter_asset",
        key="FIRST_DATE_MUSICAL",
        revision="fixture-first-date-context-v2",
    )

    # publish 즉시 반영의 근거 — 재시작 없이 새 pointer가 보인다(§8.3).
    assert source.pointer("chapter_asset", "FIRST_DATE_MUSICAL") == "fixture-first-date-context-v2"


def test_unknown_pointer_raises(pg_content_clean) -> None:
    with pytest.raises(UnknownContentPointer, match="NOPE"):
        PostgresContentSource(pg_content_clean).pointer("chapter_asset", "NOPE")


def test_list_pointers_is_empty_on_an_empty_store_and_sorted_otherwise(
    pg_content_clean,
) -> None:
    source = PostgresContentSource(pg_content_clean)
    assert source.list_pointers("quest") == ()

    raw = ASSET_FILE.read_bytes()
    _insert(pg_content_clean, kind="chapter_asset", revision=ASSET_REVISION, raw=raw)
    for key in ("Z_CHAPTER", "A_CHAPTER"):
        _point(pg_content_clean, kind="chapter_asset", key=key, revision=ASSET_REVISION)

    assert source.list_pointers("chapter_asset") == (
        ("A_CHAPTER", ASSET_REVISION),
        ("Z_CHAPTER", ASSET_REVISION),
    )
```

- [ ] **Step 2: 실패 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_pg_content_source.py -v -m pg`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.adapters.content.pg_source'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/adapters/content/pg_source.py`:

```python
"""`content_definitions`/`content_pointers`를 읽는 서빙용 구현 (설계 §8.2/§8.3).

**정의 행은 불변이라 `(kind, revision)` 단위로 프로세스 캐시한다** — 무효화가 필요 없다.
**pointer는 매 호출 조회한다** — 이것이 "publish 즉시 반영"의 근거다. 두 정책을 뒤집으면
한쪽이 무너진다: 정의를 매번 읽으면 rehydration 경로(`snapshot_from_rows`)마다 질의가 붙고,
pointer를 캐시하면 새로 publish된 캐릭터가 프로세스 수명 동안 보이지 않는다.

digest는 저장된 `content_hash`를 **그대로** 돌려준다. 저장 텍스트를 재직렬화해 다시 계산하면
Golden·Langfuse parity가 정상 데이터에서도 전량 깨진다(§5.2, §14-1).
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
)
from relationship_quest_chat.ports.content_registry import (
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)


class PostgresContentSource:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine
        self._definitions: dict[tuple[str, str], tuple[dict[str, Any], str]] = {}

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        cached = self._definitions.get((kind, revision))
        if cached is not None:
            return cached
        statement = sa.select(
            content_definitions.c.content, content_definitions.c.content_hash
        ).where(
            content_definitions.c.kind == kind,
            content_definitions.c.revision == revision,
        )
        with self._engine.connect() as conn:
            row = conn.execute(statement).one_or_none()
        if row is None:
            raise UnknownContentRevision(f"no {kind} definition: {revision}")
        content, content_hash = row
        payload = json.loads(content)
        if not isinstance(payload, dict):
            raise ContentSourceError(f"{kind} definition root must be an object: {revision}")
        resolved = (payload, content_hash)
        self._definitions[(kind, revision)] = resolved
        return resolved

    def pointer(self, kind: str, key: str) -> str:
        statement = sa.select(content_pointers.c.revision).where(
            content_pointers.c.kind == kind,
            content_pointers.c["key"] == key,
        )
        with self._engine.connect() as conn:
            revision = conn.execute(statement).scalar_one_or_none()
        if revision is None:
            raise UnknownContentPointer(f"no {kind} pointer: {key}")
        return revision

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        statement = (
            sa.select(content_pointers.c["key"], content_pointers.c.revision)
            .where(content_pointers.c.kind == kind)
            .order_by(content_pointers.c["key"])
        )
        with self._engine.connect() as conn:
            return tuple((key, revision) for key, revision in conn.execute(statement))


__all__ = ["PostgresContentSource"]
```

- [ ] **Step 4: 통과 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_pg_content_source.py -v -m pg`
Expected: PASS (6 passed)

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/adapters/content/pg_source.py tests/test_pg_content_source.py
git commit -m "feat(adapters): serve content definitions from PostgreSQL"
```

---

### Task 10: publish 로더 — 인코딩 규칙·revision 도출·교차 참조 검증

**Files:**
- Create: `src/relationship_quest_chat/content_cli/__init__.py`
- Create: `src/relationship_quest_chat/content_cli/loader.py`
- Test: `tests/test_content_loader.py`

**Interfaces:**
- Consumes: `KIND_DIRECTORIES`/`KIND_REVISION_FIELDS`/`KIND_POINTER_KEY_FIELDS`, `parse_persona`, `parse_relationship_profile`, `parse_quest`, `parse_chapter_assets`(Phase 1), `module_registry.chapter_module`/`chapter_module_ids`(Phase 1)
- Produces: `LoadedDefinition`, `LoadedTree`, `ContentLoadError(ValueError)`, `load_data_tree(data_dir)`, `validate_tree(tree)`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_loader.py`:

```python
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    load_data_tree,
    validate_tree,
)
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_PAYLOAD,
    FIXTURE_QUEST_REVISION,
    REAL_DATA,
    build_fixture_data_tree,
    write_json,
)


def test_loads_the_repository_data_tree_and_validates_it() -> None:
    # `data/quests/`는 Phase 2에 없다 — 없는 디렉토리는 0개 정의로 지나가야 한다.
    tree = load_data_tree(REAL_DATA)
    validate_tree(tree)

    kinds = {definition.kind for definition in tree.definitions}
    assert kinds == {"persona", "relationship_profile", "chapter_asset", "model_config"}
    assert ("chapter_asset", "FIRST_MEETING_CAFE", "first-meeting-cafe-context-v2") in tree.pointers


def test_revision_comes_from_the_kind_specific_field() -> None:
    tree = load_data_tree(REAL_DATA)
    by_kind = {(d.kind, d.revision) for d in tree.definitions}

    assert ("model_config", "dialogue-gemini-3-6-flash-minimal-v1") in by_kind
    assert ("persona", "han-seoyun-musical-r5") in by_kind
    # 파일 stem은 `first-meeting-cafe-v2`지만 revision은 chapterAssetId다(설계 §5.3).
    assert ("chapter_asset", "first-meeting-cafe-context-v2") in by_kind


def test_content_hash_is_the_raw_file_byte_digest() -> None:
    tree = load_data_tree(REAL_DATA)
    persona = next(
        d for d in tree.definitions if (d.kind, d.revision) == ("persona", "han-seoyun-musical-r5")
    )

    assert persona.content_hash == hashlib.sha256(persona.path.read_bytes()).hexdigest()
    assert hashlib.sha256(persona.content_text.encode("utf-8")).hexdigest() == persona.content_hash


def test_fixture_tree_pointers_cover_quest_and_chapter_asset(tmp_path: Path) -> None:
    tree = load_data_tree(build_fixture_data_tree(tmp_path))

    assert ("quest", FIXTURE_CHARACTER_ID, FIXTURE_QUEST_REVISION) in tree.pointers
    assert sum(1 for kind, _, _ in tree.pointers if kind == "chapter_asset") == 3


def test_fixture_tree_passes_cross_reference_validation(tmp_path: Path) -> None:
    validate_tree(load_data_tree(build_fixture_data_tree(tmp_path)))


@pytest.mark.parametrize(
    ("mutate", "message"),
    (
        (lambda raw: b"\xef\xbb\xbf" + raw, "BOM"),
        (lambda raw: raw.replace(b"\n", b"\r\n", 1), "LF newlines"),
        (lambda raw: raw.replace(b"{", b"{\x00", 1), "NUL"),
    ),
)
def test_rejects_encoding_violations(tmp_path: Path, mutate, message: str) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    path = data_dir / "models" / "dialogue-gemini-3-6-flash-minimal-v1.json"
    path.write_bytes(mutate(path.read_bytes()))

    with pytest.raises(ContentLoadError, match=message):
        load_data_tree(data_dir)


def test_rejects_a_file_name_that_differs_from_its_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    source = data_dir / "personas" / "han-seoyun-musical-r5.json"
    source.rename(data_dir / "personas" / "han-seoyun-musical-r6.json")

    with pytest.raises(ContentLoadError, match="file name and revision differ"):
        load_data_tree(data_dir)


def test_chapter_assets_are_exempt_from_the_file_name_rule(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    source = data_dir / "chapters" / "first-meeting-cafe-v2.json"
    source.rename(data_dir / "chapters" / "zz-anything.json")

    tree = load_data_tree(data_dir)

    assert any(d.revision == "first-meeting-cafe-context-v2" for d in tree.definitions)


def test_rejects_two_files_claiming_the_same_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    payload = json.loads((data_dir / "chapters" / "first-date-musical-v1.json").read_text())
    write_json(data_dir / "chapters" / "copy-of-first-date.json", payload)

    with pytest.raises(ContentLoadError, match="declared by two files"):
        load_data_tree(data_dir)


def test_rejects_two_quests_for_the_same_character(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    second = dict(FIXTURE_QUEST_PAYLOAD)
    second["questRevision"] = "fixture-han-seoyun-quest-v2"
    write_json(data_dir / "quests" / "fixture-han-seoyun-quest-v2.json", second)

    with pytest.raises(ContentLoadError, match="declared by two files"):
        load_data_tree(data_dir)


def test_rejects_a_quest_chapter_outside_the_module_registry(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = [{"chapterId": "NO_SUCH_CHAPTER", "profileRevision": "x"}]

    with pytest.raises(ContentLoadError, match="unknown chapterId"):
        validate_tree(load_data_tree(build_fixture_data_tree(tmp_path, quest=quest)))


def test_rejects_a_quest_pinning_a_missing_profile(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "fixture-missing-profile-r1"}
    ]

    with pytest.raises(ContentLoadError, match="unknown profileRevision"):
        validate_tree(load_data_tree(build_fixture_data_tree(tmp_path, quest=quest)))


def test_rejects_a_profile_that_does_not_validate_against_the_persona(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    # ch2용 프로필을 ch1 슬롯에 꽂으면 `validate_for`가 chapterId 불일치로 막는다(§6.2-2).
    quest["chapters"] = [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "han-seoyun-first-date-r1"}
    ]

    with pytest.raises(ContentLoadError, match="chapterId"):
        validate_tree(load_data_tree(build_fixture_data_tree(tmp_path, quest=quest)))


def test_rejects_a_quest_pinning_a_legacy_persona(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["personaRevision"] = "han-seoyun-musical-r4"
    data_dir = build_fixture_data_tree(tmp_path, quest=quest)
    (data_dir / "personas" / "han-seoyun-musical-r4.json").write_bytes(
        (REAL_DATA / "personas" / "han-seoyun-musical-r4.json").read_bytes()
    )

    with pytest.raises(ContentLoadError, match="legacy persona"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_broken_stage_chain(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    # ch1(STRANGER→ACQUAINTANCE) 다음에 ch3(entry FLIRTING)를 두면 체인이 끊긴다(§6.2-4).
    quest["chapters"] = [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "han-seoyun-first-meeting-r1"},
        {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "han-seoyun-some-date-r1"},
    ]

    with pytest.raises(ContentLoadError, match="stage chain"):
        validate_tree(load_data_tree(build_fixture_data_tree(tmp_path, quest=quest)))
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_content_loader.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.content_cli'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/content_cli/__init__.py`: 빈 파일.

`src/relationship_quest_chat/content_cli/loader.py`:

```python
"""`data/` 트리 로드와 교차 참조 검증 (설계 §5.2, §5.3, §6.2, §7.2 1~3단계).

publish가 DB를 만지기 **전에** 하는 전부가 여기 있다. 하나라도 실패하면 아무것도 쓰지 않는다.

인코딩 규칙(BOM 없음·LF 개행·NUL 없음)은 §5.2의 TEXT 왕복 보증이다 — Postgres TEXT는 NUL을
담지 못하고, BOM·CRLF는 바이트가 보존돼도 저작 정본과 digest가 갈라지는 경로를 만든다.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import (
    KIND_DIRECTORIES,
    KIND_POINTER_KEY_FIELDS,
    KIND_REVISION_FIELDS,
)
from relationship_quest_chat.domain.chapter.module_registry import (
    chapter_module,
    chapter_module_ids,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import QuestSpec, parse_quest
from relationship_quest_chat.ports.content_registry import CONTENT_KINDS, POINTER_KINDS

_BOM = b"\xef\xbb\xbf"


class ContentLoadError(ValueError):
    """`data/` 트리의 인코딩·명명·교차 참조 위반."""


@dataclass(frozen=True, slots=True)
class LoadedDefinition:
    kind: str
    revision: str
    content_text: str
    content_hash: str
    payload: dict[str, Any]
    path: Path


@dataclass(frozen=True, slots=True)
class LoadedTree:
    definitions: tuple[LoadedDefinition, ...]
    pointers: tuple[tuple[str, str, str], ...]  # (kind, key, revision)


def load_data_tree(data_dir: Path) -> LoadedTree:
    definitions: list[LoadedDefinition] = []
    pointers: list[tuple[str, str, str]] = []
    for kind in CONTENT_KINDS:
        directory = data_dir / KIND_DIRECTORIES[kind]
        by_revision: dict[str, Path] = {}
        by_key: dict[str, Path] = {}
        # 없는 디렉토리는 0개 정의다 — Phase 2에는 `data/quests/`가 아직 없다.
        for path in sorted(directory.glob("*.json")):
            definition = _load_definition(kind, path)
            previous = by_revision.get(definition.revision)
            if previous is not None:
                raise ContentLoadError(
                    f"{kind} revision {definition.revision} is declared by two files: "
                    f"{previous.name}, {path.name}"
                )
            by_revision[definition.revision] = path
            definitions.append(definition)
            if kind not in POINTER_KINDS:
                continue
            key = definition.payload.get(KIND_POINTER_KEY_FIELDS[kind])
            if not isinstance(key, str) or not key.strip():
                raise ContentLoadError(
                    f"{kind} file is missing {KIND_POINTER_KEY_FIELDS[kind]}: {path.name}"
                )
            first = by_key.get(key)
            if first is not None:
                raise ContentLoadError(
                    f"{kind} key {key} is declared by two files: {first.name}, {path.name}"
                )
            by_key[key] = path
            pointers.append((kind, key, definition.revision))
    return LoadedTree(definitions=tuple(definitions), pointers=tuple(pointers))


def _load_definition(kind: str, path: Path) -> LoadedDefinition:
    raw = path.read_bytes()
    if raw.startswith(_BOM):
        raise ContentLoadError(f"content file must not start with a UTF-8 BOM: {path.name}")
    if b"\r" in raw:
        raise ContentLoadError(f"content file must use LF newlines: {path.name}")
    if b"\x00" in raw:
        raise ContentLoadError(f"content file must not contain NUL bytes: {path.name}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContentLoadError(f"content file must be UTF-8: {path.name}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ContentLoadError(f"content file is not valid JSON: {path.name}") from exc
    if not isinstance(payload, dict):
        raise ContentLoadError(f"content file root must be an object: {path.name}")
    field = KIND_REVISION_FIELDS[kind]
    revision = payload.get(field)
    if not isinstance(revision, str) or not revision.strip():
        raise ContentLoadError(f"{kind} file is missing {field}: {path.name}")
    # chapter_asset만 파일명 일치 검증에서 제외한다(§5.3) — 현행 3개 파일의 stem과
    # chapterAssetId가 다르고, payload에 revision 키를 넣으면 exact-field 검사가 깨진다.
    if kind != "chapter_asset" and path.stem != revision:
        raise ContentLoadError(
            f"{kind} file name and revision differ: {path.name} != {revision}"
        )
    return LoadedDefinition(
        kind=kind,
        revision=revision,
        content_text=text,
        content_hash=hashlib.sha256(raw).hexdigest(),
        payload=payload,
        path=path,
    )


def validate_tree(tree: LoadedTree) -> None:
    """설계 §6.2의 정적 검증 전체. 실패하면 publish는 아무것도 쓰지 않는다."""

    definitions = {(d.kind, d.revision): d for d in tree.definitions}
    assets = _chapter_assets(tree)
    for definition in tree.definitions:
        if definition.kind != "quest":
            continue
        quest = parse_quest(definition.revision, definition.payload, definition.content_hash)
        _validate_quest(quest, definitions=definitions, assets=assets)


def _chapter_assets(tree: LoadedTree) -> dict[str, ChapterPromptAssets]:
    known = set(chapter_module_ids())
    assets: dict[str, ChapterPromptAssets] = {}
    for definition in tree.definitions:
        if definition.kind != "chapter_asset":
            continue
        parsed = parse_chapter_assets(
            definition.revision, definition.payload, definition.content_hash
        )
        if parsed.chapter_id not in known:
            raise ContentLoadError(
                f"chapter asset {definition.revision} targets an unknown chapterId: "
                f"{parsed.chapter_id}"
            )
        assets[parsed.chapter_id] = parsed
    return assets


def _validate_quest(
    quest: QuestSpec,
    *,
    definitions: dict[tuple[str, str], LoadedDefinition],
    assets: dict[str, ChapterPromptAssets],
) -> None:
    persona = _persona_v5(quest, definitions)
    known = set(chapter_module_ids())
    previous = None
    quest_chapter_ids = {binding.chapter_id for binding in quest.chapters}
    for binding in quest.chapters:
        if binding.chapter_id not in known:
            raise ContentLoadError(
                f"quest {quest.quest_revision} references an unknown chapterId: "
                f"{binding.chapter_id}"
            )
        # 계약은 **이 트리의 자산**으로 만든다 — 파일 기본 폴백을 타면 발행 대상이 아닌 내용으로
        # 검증하게 된다(§9.2의 주입 seam과 같은 이유).
        contract = chapter_module(binding.chapter_id).contract_factory(
            assets=assets.get(binding.chapter_id)
        )
        profile_definition = definitions.get(
            ("relationship_profile", binding.profile_revision)
        )
        if profile_definition is None:
            raise ContentLoadError(
                f"quest {quest.quest_revision} pins an unknown profileRevision: "
                f"{binding.profile_revision}"
            )
        profile = parse_relationship_profile(
            binding.profile_revision,
            profile_definition.payload,
            profile_definition.content_hash,
        )
        try:
            profile.validate_for(persona=persona, contract=contract)
        except ValueError as exc:
            raise ContentLoadError(
                f"quest {quest.quest_revision} chapter {binding.chapter_id}: {exc}"
            ) from exc
        if previous is not None:
            if previous.target_stage is not contract.entry_stage:
                raise ContentLoadError(
                    f"quest {quest.quest_revision} stage chain breaks before "
                    f"{binding.chapter_id}: {previous.target_stage} != {contract.entry_stage}"
                )
            if (
                previous.next_chapter_id is not None
                and previous.next_chapter_id != binding.chapter_id
            ):
                raise ContentLoadError(
                    f"quest {quest.quest_revision} contradicts contract next_chapter_id: "
                    f"{previous.next_chapter_id} != {binding.chapter_id}"
                )
        previous = contract
    assert previous is not None  # QuestSpec.__post_init__이 빈 배열을 막는다
    if previous.next_chapter_id in quest_chapter_ids:
        raise ContentLoadError(
            f"quest {quest.quest_revision} ends before its contract's next chapter: "
            f"{previous.next_chapter_id}"
        )


def _persona_v5(
    quest: QuestSpec, definitions: dict[tuple[str, str], LoadedDefinition]
) -> PersonaSpecV5:
    definition = definitions.get(("persona", quest.persona_revision))
    if definition is None:
        raise ContentLoadError(
            f"quest {quest.quest_revision} pins an unknown personaRevision: "
            f"{quest.persona_revision}"
        )
    persona = parse_persona(quest.persona_revision, definition.payload, definition.content_hash)
    if not isinstance(persona, PersonaSpecV5):
        # 이 검사가 없으면 아래 `validate_for`가 AttributeError로 죽는다(§6.2-3).
        raise ContentLoadError(
            f"quest {quest.quest_revision} pins a legacy persona: {quest.persona_revision}"
        )
    return persona


__all__ = [
    "ContentLoadError",
    "LoadedDefinition",
    "LoadedTree",
    "load_data_tree",
    "validate_tree",
]
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_content_loader.py -v`
Expected: PASS (17 passed — parametrize 3건 포함)

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/content_cli tests/test_content_loader.py
git commit -m "feat(content-cli): load and cross-validate the data tree before publishing"
```

---

### Task 11: publish / verify

**Files:**
- Create: `src/relationship_quest_chat/content_cli/publish.py`
- Test: `tests/test_content_publish.py`

**Interfaces:**
- Consumes: `load_data_tree`/`validate_tree`, `content_definitions`/`content_pointers`
- Produces: `PublishReport`, `DriftFinding`, `ContentPublishError(RuntimeError)`, `ImmutableContentChanged(ContentPublishError)`, `publish(*, data_dir, engine)`, `verify(*, data_dir, engine)`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_publish.py`:

```python
from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa

from relationship_quest_chat.content_cli.loader import ContentLoadError
from relationship_quest_chat.content_cli.publish import (
    DriftFinding,
    ImmutableContentChanged,
    publish,
    verify,
)
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_PAYLOAD,
    FIXTURE_QUEST_REVISION,
    build_fixture_data_tree,
    write_json,
)

pytestmark = pytest.mark.pg


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    return build_fixture_data_tree(tmp_path)


def _counts(engine) -> tuple[int, int]:
    with engine.connect() as conn:
        return (
            conn.execute(sa.text("SELECT count(*) FROM content_definitions")).scalar_one(),
            conn.execute(sa.text("SELECT count(*) FROM content_pointers")).scalar_one(),
        )


def test_first_publish_creates_every_definition_and_pointer(pg_content_clean, tree: Path) -> None:
    report = publish(data_dir=tree, engine=pg_content_clean)

    # persona 1 + 프로필 3 + 챕터 자산 3 + 모델 설정 1 + quest 1
    assert report.created == 9
    assert report.unchanged == 0
    assert report.pointers_updated == 4  # quest 1 + chapter_asset 3
    assert _counts(pg_content_clean) == (9, 4)


def test_second_publish_is_idempotent(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)

    report = publish(data_dir=tree, engine=pg_content_clean)

    assert (report.created, report.unchanged, report.pointers_updated) == (0, 9, 0)


def test_stored_bytes_round_trip_to_the_source_digest(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)

    with pg_content_clean.connect() as conn:
        content, content_hash = conn.execute(
            sa.text(
                "SELECT content, content_hash FROM content_definitions "
                "WHERE kind = 'persona' AND revision = 'han-seoyun-musical-r5'"
            )
        ).one()
    import hashlib

    assert hashlib.sha256(content.encode("utf-8")).hexdigest() == content_hash
    assert json.loads(content)["personaId"] == "han-seoyun-musical"


def test_changing_a_published_revision_aborts_everything(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    profile_path = tree / "relationship_profiles" / "han-seoyun-first-meeting-r1.json"
    payload = json.loads(profile_path.read_text(encoding="utf-8"))
    payload["disclosureCeiling"] = "changed in place"
    write_json(profile_path, payload)
    # 같은 실행에 신규 revision도 하나 섞어 "전체 중단"을 관측 가능하게 만든다.
    new_quest = dict(FIXTURE_QUEST_PAYLOAD)
    new_quest["questRevision"] = "fixture-han-seoyun-quest-v9"
    write_json(tree / "quests" / "fixture-han-seoyun-quest-v9.json", new_quest)
    (tree / "quests" / f"{FIXTURE_QUEST_REVISION}.json").unlink()

    with pytest.raises(ImmutableContentChanged, match="han-seoyun-first-meeting-r1"):
        publish(data_dir=tree, engine=pg_content_clean)

    with pg_content_clean.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT count(*) FROM content_definitions "
                "WHERE revision = 'fixture-han-seoyun-quest-v9'"
            )
        ).scalar_one()
    assert rows == 0  # 롤백 — 신규 행도 남지 않는다


def test_cross_reference_failure_writes_nothing(pg_content_clean, tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = [{"chapterId": "NO_SUCH_CHAPTER", "profileRevision": "x"}]
    data_dir = build_fixture_data_tree(tmp_path, quest=quest)

    with pytest.raises(ContentLoadError, match="unknown chapterId"):
        publish(data_dir=data_dir, engine=pg_content_clean)

    assert _counts(pg_content_clean) == (0, 0)


def test_pointer_moves_when_the_tree_points_elsewhere(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    moved = dict(FIXTURE_QUEST_PAYLOAD)
    moved["questRevision"] = "fixture-han-seoyun-quest-v2"
    write_json(tree / "quests" / "fixture-han-seoyun-quest-v2.json", moved)
    (tree / "quests" / f"{FIXTURE_QUEST_REVISION}.json").unlink()

    report = publish(data_dir=tree, engine=pg_content_clean)

    assert (report.created, report.pointers_updated) == (1, 1)
    with pg_content_clean.connect() as conn:
        current = conn.execute(
            sa.text("SELECT revision FROM content_pointers WHERE kind = 'quest' AND key = :key"),
            {"key": FIXTURE_CHARACTER_ID},
        ).scalar_one()
    assert current == "fixture-han-seoyun-quest-v2"
    # 롤백 경로: 옛 revision 행은 그대로 있으므로 git을 되돌려 다시 publish하면 pointer만 돌아온다.
    with pg_content_clean.connect() as conn:
        kept = conn.execute(
            sa.text("SELECT count(*) FROM content_definitions WHERE kind = 'quest'")
        ).scalar_one()
    assert kept == 2


def test_verify_reports_nothing_after_a_publish(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)

    assert verify(data_dir=tree, engine=pg_content_clean) == ()


def test_verify_reports_missing_rows(pg_content_clean, tree: Path) -> None:
    findings = verify(data_dir=tree, engine=pg_content_clean)

    assert len(findings) == 9
    assert {finding.reason for finding in findings} == {"missing_in_db"}


def test_verify_reports_hash_and_pointer_drift(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    with pg_content_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE content_definitions SET content_hash = 'tampered' "
                "WHERE kind = 'persona' AND revision = 'han-seoyun-musical-r5'"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE content_pointers SET revision = revision "
                "WHERE kind = 'quest' AND key = :key"
            ),
            {"key": FIXTURE_CHARACTER_ID},
        )
        conn.execute(sa.text("DELETE FROM content_pointers WHERE kind = 'chapter_asset'"))

    findings = verify(data_dir=tree, engine=pg_content_clean)

    assert DriftFinding("persona", "han-seoyun-musical-r5", "hash_mismatch") in findings
    assert (
        DriftFinding("chapter_asset", "FIRST_MEETING_CAFE", "pointer_mismatch") in findings
    )


def test_revisions_only_in_the_database_are_not_drift(pg_content_clean, tree: Path) -> None:
    publish(data_dir=tree, engine=pg_content_clean)
    with pg_content_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content_definitions (kind, revision, content, content_hash) "
                "VALUES ('persona', 'fixture-history-only-r1', '{}', 'x')"
            )
        )

    # append-only 이력과 테스트 픽스처 발행이 정상적으로 만드는 상태다(설계 §7.1).
    assert verify(data_dir=tree, engine=pg_content_clean) == ()
```

- [ ] **Step 2: 실패 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_publish.py -v -m pg`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.content_cli.publish'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/content_cli/publish.py`:

```python
"""`data/` → `content_definitions` 발행과 드리프트 검사 (설계 §7).

publish는 **단일 트랜잭션**이다. 이미 발행된 `(kind, revision)`의 내용이 달라졌으면 그 자리에서
전체를 롤백한다(§7.2-4a) — 이것이 "versioned 자산 제자리 수정 금지"를 기계적으로 강제하는
지점이고, 파일 로더의 in-process `ImmutableAssetChanged`가 프로세스 수명 동안만 하던 일을
영구화한 것이다.

보고에는 **본문을 절대 싣지 않는다**(§14-12). 건수와 식별자만 돌려준다.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
)
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree


@dataclass(frozen=True, slots=True)
class PublishReport:
    created: int
    unchanged: int
    pointers_updated: int


@dataclass(frozen=True, slots=True)
class DriftFinding:
    kind: str
    key: str  # revision 또는 pointer key
    reason: str  # "hash_mismatch" | "missing_in_db" | "pointer_mismatch"


class ContentPublishError(RuntimeError):
    """발행 경로의 실패."""


class ImmutableContentChanged(ContentPublishError):
    """이미 발행된 revision의 내용이 달라졌다 — 전체를 롤백한다."""


def publish(*, data_dir: Path, engine: sa.Engine) -> PublishReport:
    tree = load_data_tree(data_dir)
    validate_tree(tree)
    created = 0
    unchanged = 0
    pointers_updated = 0
    with engine.begin() as conn:
        for definition in tree.definitions:
            existing = conn.execute(
                sa.select(content_definitions.c.content_hash).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing != definition.content_hash:
                    raise ImmutableContentChanged(
                        f"published {definition.kind} revision changed in place: "
                        f"{definition.revision} ({definition.path.name})"
                    )
                unchanged += 1
                continue
            conn.execute(
                sa.insert(content_definitions).values(
                    kind=definition.kind,
                    revision=definition.revision,
                    content=definition.content_text,
                    content_hash=definition.content_hash,
                )
            )
            stored = conn.execute(
                sa.select(content_definitions.c.content).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).scalar_one()
            # §5.2의 바이트 왕복 재확인 — TEXT 왕복이 원본 바이트를 보존하지 못하면 여기서 죽는다.
            if hashlib.sha256(stored.encode("utf-8")).hexdigest() != definition.content_hash:
                raise ContentPublishError(
                    f"stored bytes differ from the source file: "
                    f"{definition.kind}/{definition.revision}"
                )
            created += 1
        for kind, key, revision in tree.pointers:
            current = conn.execute(
                sa.select(content_pointers.c.revision).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).scalar_one_or_none()
            if current == revision:
                continue
            conn.execute(
                pg_insert(content_pointers)
                .values(kind=kind, key=key, revision=revision)
                .on_conflict_do_update(
                    index_elements=["kind", "key"],
                    set_={"revision": revision, "updated_at": sa.text("now()")},
                )
            )
            pointers_updated += 1
    return PublishReport(
        created=created, unchanged=unchanged, pointers_updated=pointers_updated
    )


def verify(*, data_dir: Path, engine: sa.Engine) -> tuple[DriftFinding, ...]:
    """드리프트는 셋뿐이다 (§7.1). **DB에만 있고 파일에 없는 revision은 드리프트가 아니다** —
    append-only 이력과 테스트 픽스처 발행이 정상적으로 만드는 상태다."""

    tree = load_data_tree(data_dir)
    findings: list[DriftFinding] = []
    with engine.connect() as conn:
        for definition in tree.definitions:
            existing = conn.execute(
                sa.select(content_definitions.c.content_hash).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).scalar_one_or_none()
            if existing is None:
                findings.append(
                    DriftFinding(definition.kind, definition.revision, "missing_in_db")
                )
            elif existing != definition.content_hash:
                findings.append(
                    DriftFinding(definition.kind, definition.revision, "hash_mismatch")
                )
        for kind, key, revision in tree.pointers:
            current = conn.execute(
                sa.select(content_pointers.c.revision).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).scalar_one_or_none()
            if current != revision:
                findings.append(DriftFinding(kind, key, "pointer_mismatch"))
    return tuple(findings)


__all__ = [
    "ContentPublishError",
    "DriftFinding",
    "ImmutableContentChanged",
    "PublishReport",
    "publish",
    "verify",
]
```

- [ ] **Step 4: 통과 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_publish.py -v -m pg`
Expected: PASS (10 passed)

Run: `uv run ruff check .`
Expected: 기존 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/content_cli/publish.py tests/test_content_publish.py
git commit -m "feat(content-cli): publish the data tree in one transaction with hash enforcement"
```

---

### Task 12: `relationship-quest-content` 콘솔 스크립트

**Files:**
- Create: `src/relationship_quest_chat/content_cli/__main__.py`
- Modify: `pyproject.toml:[project.scripts]` (12-15행 구간)
- Test: `tests/test_content_cli_main.py`

**Interfaces:**
- Consumes: `publish`/`verify`/`PublishReport`/`DriftFinding`/`ContentPublishError`, `ContentLoadError`
- Produces: `main(argv: list[str] | None = None) -> int`, 콘솔 스크립트 `relationship-quest-content`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_cli_main.py`:

```python
from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

import pytest

from relationship_quest_chat.content_cli.__main__ import EXIT_MISCONFIGURED, main
from tests.content_fixtures import build_fixture_data_tree

REPO_ROOT = Path(__file__).parents[1]


def test_console_script_is_registered() -> None:
    scripts = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]["scripts"]

    assert scripts["relationship-quest-content"] == (
        "relationship_quest_chat.content_cli.__main__:main"
    )


def test_missing_database_url_exits_misconfigured(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    assert main(["publish", "--data-dir", str(tmp_path)]) == EXIT_MISCONFIGURED
    assert "RQC_DATABASE_URL" in capsys.readouterr().err


@pytest.mark.pg
def test_publish_then_verify_round_trip(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)

    assert main(["publish", "--database-url", url, "--data-dir", str(data_dir)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == {"created": 9, "unchanged": 9 - 9, "pointersUpdated": 4}

    assert main(["verify", "--database-url", url, "--data-dir", str(data_dir)]) == 0
    assert json.loads(capsys.readouterr().out) == {"driftCount": 0, "drift": []}


@pytest.mark.pg
def test_verify_exits_one_when_nothing_is_published(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)

    assert main(["verify", "--database-url", url, "--data-dir", str(data_dir)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["driftCount"] == 9
    assert {item["reason"] for item in payload["drift"]} == {"missing_in_db"}


@pytest.mark.pg
def test_publish_reports_no_content_bodies(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)

    main(["publish", "--database-url", url, "--data-dir", str(data_dir)])

    # §14-12: 보고에 콘텐츠 본문을 덤프하지 않는다.
    assert "personaId" not in capsys.readouterr().out


@pytest.mark.pg
def test_in_place_change_exits_one_with_a_message(pg_content_clean, capsys, tmp_path: Path) -> None:
    url = os.environ["RQC_DATABASE_URL"]
    data_dir = build_fixture_data_tree(tmp_path)
    main(["publish", "--database-url", url, "--data-dir", str(data_dir)])
    capsys.readouterr()
    path = data_dir / "relationship_profiles" / "han-seoyun-first-meeting-r1.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["disclosureCeiling"] = "changed in place"
    from tests.content_fixtures import write_json

    write_json(path, payload)

    assert main(["publish", "--database-url", url, "--data-dir", str(data_dir)]) == 1
    assert "changed in place" in capsys.readouterr().err
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_content_cli_main.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.content_cli.__main__'`

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/content_cli/__main__.py`:

```python
"""`relationship-quest-content` 엔트리포인트 (설계 §7.1).

```bash
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc
uv run relationship-quest-content publish          # data/ → DB (멱등)
uv run relationship-quest-content verify           # 드리프트 검사, 무기록
```

배포 파이프라인에서의 위치는 `alembic upgrade head` → `publish` → 서빙이다(§7.3).
기존 `relationship-quest-eval`에 붙이지 않는다 — 그 CLI는 DB 의존이 전혀 없고 평가 경로에
DB를 들이지 않기로 했다(D6).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import sqlalchemy as sa

from relationship_quest_chat.content_cli.loader import ContentLoadError
from relationship_quest_chat.content_cli.publish import ContentPublishError, publish, verify

EXIT_MISCONFIGURED = 2

_MISSING_DATABASE_URL = (
    "RQC_DATABASE_URL is required: content definitions live in PostgreSQL.\n"
    "  docker compose up -d postgres\n"
    "  export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="relationship-quest-content",
        description="Publish versioned content definitions from data/ into PostgreSQL.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("publish", "publish data/ definitions and move pointers (idempotent)"),
        ("verify", "report drift between data/ and the database (writes nothing)"),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("--database-url", default=None, help="defaults to RQC_DATABASE_URL")
        sub.add_argument("--data-dir", default="data", help="content tree root (default: data)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    url = args.database_url or os.environ.get("RQC_DATABASE_URL")
    if not url:
        print(_MISSING_DATABASE_URL, file=sys.stderr)
        return EXIT_MISCONFIGURED
    engine = sa.create_engine(url, future=True)
    data_dir = Path(args.data_dir)
    try:
        if args.command == "publish":
            report = publish(data_dir=data_dir, engine=engine)
            print(
                json.dumps(
                    {
                        "created": report.created,
                        "unchanged": report.unchanged,
                        "pointersUpdated": report.pointers_updated,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        findings = verify(data_dir=data_dir, engine=engine)
        print(
            json.dumps(
                {
                    "driftCount": len(findings),
                    "drift": [
                        {"kind": f.kind, "key": f.key, "reason": f.reason} for f in findings
                    ],
                },
                ensure_ascii=False,
            )
        )
        return 1 if findings else 0
    except (ContentLoadError, ContentPublishError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover - 콘솔 스크립트 경로
    raise SystemExit(main())
```

`pyproject.toml`의 `[project.scripts]`에 한 줄 추가:

```toml
[project.scripts]
relationship-quest-eval = "relationship_quest_chat.evaluation.cli:main"
relationship-quest-poc-api = "relationship_quest_chat.poc_api.__main__:main"
relationship-quest-chat-worker = "relationship_quest_chat.chat_worker.__main__:main"
relationship-quest-content = "relationship_quest_chat.content_cli.__main__:main"
```

- [ ] **Step 4: 통과 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_cli_main.py -v`
Expected: PASS (6 passed)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run relationship-quest-content verify --data-dir data`
Expected: 실 `data/` 트리는 아직 미발행이므로 `{"driftCount": <persona+profile+chapter+model 총 파일 수>, ...}`와 종료 코드 1 — **`missing_in_db`만** 나와야 한다(`hash_mismatch`가 하나라도 있으면 멈추고 보고한다)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run relationship-quest-content publish --data-dir data && RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run relationship-quest-content verify --data-dir data`
Expected: publish는 `created > 0`·`pointersUpdated == 3`(챕터 자산 3, quest는 아직 없음), 이어지는 verify는 `{"driftCount": 0, "drift": []}` 종료 코드 0

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/content_cli/__main__.py pyproject.toml \
        tests/test_content_cli_main.py
git commit -m "feat(content-cli): add the relationship-quest-content console script"
```

---

### Task 13: registry 계약 테스트 — 파일/pg 두 source가 같은 스펙을 돌려준다

**Files:**
- Test: `tests/test_content_registry_contract.py`

**Interfaces:**
- Consumes: `FileContentSource`, `PostgresContentSource`, `domain.content.resolvers`, `publish`, `tests/content_fixtures.py`, `pg_content_clean`
- Produces: (없음 — Phase 3의 서빙 배선 교체가 기대는 안전망)

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_registry_contract.py`:

```python
"""파일 source와 pg source의 동치 계약 (설계 §12.3, §12.2-2).

같은 revision에 **같은 스펙**이 나와야 한다 — 이것이 "DB로 옮겼더니 내용이 달라졌다" 클래스를
구조적으로 막는 지점이다. digest 동일성은 두 층에서 본다.

* **포트 반환값**(`raw()`의 두 번째 요소): 5개 kind 전부.
* **스펙 필드**(`source_digest`): persona / relationship_profile / model_config **3개만**.
  `ChapterPromptAssets`에는 `source_digest` 필드가 없고 quest도 스펙에 digest를 두지 않는다(§5.2).

`data/quests/`는 Phase 3 저작이므로 quest는 tmp 픽스처 트리에서 만든다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content import resolvers
from relationship_quest_chat.ports.content_registry import CONTENT_KINDS
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_REVISION,
    build_fixture_data_tree,
)

pytestmark = pytest.mark.pg

CASES: tuple[tuple[str, str], ...] = (
    ("persona", "han-seoyun-musical-r5"),
    ("relationship_profile", "han-seoyun-first-meeting-r1"),
    ("quest", FIXTURE_QUEST_REVISION),
    ("chapter_asset", "first-date-musical-context-v1"),
    ("model_config", "dialogue-gemini-3-6-flash-minimal-v1"),
)

RESOLVERS = {
    "persona": resolvers.resolve_persona_v5,
    "relationship_profile": resolvers.resolve_relationship_profile,
    "quest": resolvers.resolve_quest,
    "chapter_asset": resolvers.resolve_chapter_assets,
    "model_config": resolvers.resolve_model_config,
}

DIGEST_CARRYING_KINDS = ("persona", "relationship_profile", "model_config")


@pytest.fixture()
def sources(pg_content_clean, tmp_path: Path):
    data_dir = build_fixture_data_tree(tmp_path)
    publish(data_dir=data_dir, engine=pg_content_clean)
    return FileContentSource(data_dir), PostgresContentSource(pg_content_clean)


def test_every_content_kind_has_a_case() -> None:
    assert {kind for kind, _ in CASES} == set(CONTENT_KINDS)


@pytest.mark.parametrize(("kind", "revision"), CASES, ids=[kind for kind, _ in CASES])
def test_raw_payload_and_digest_match(sources, kind: str, revision: str) -> None:
    file_source, pg_source = sources

    assert file_source.raw(kind, revision) == pg_source.raw(kind, revision)


@pytest.mark.parametrize(("kind", "revision"), CASES, ids=[kind for kind, _ in CASES])
def test_resolved_specs_match(sources, kind: str, revision: str) -> None:
    file_source, pg_source = sources
    resolve = RESOLVERS[kind]

    assert resolve(file_source, revision) == resolve(pg_source, revision)


@pytest.mark.parametrize("kind", DIGEST_CARRYING_KINDS)
def test_spec_source_digest_matches_across_sources(sources, kind: str) -> None:
    file_source, pg_source = sources
    revision = next(rev for candidate, rev in CASES if candidate == kind)
    resolve = RESOLVERS[kind]

    from_file = resolve(file_source, revision).source_digest
    from_db = resolve(pg_source, revision).source_digest

    # Langfuse managed prompt 메타데이터로 나가는 값이다 — 여기서 갈라지면 왕복 검증이
    # 정상 데이터에서도 전량 실패한다(설계 §5.2).
    assert from_file == from_db == file_source.raw(kind, revision)[1]


def test_pointer_reads_match(sources) -> None:
    file_source, pg_source = sources

    assert file_source.list_pointers("quest") == pg_source.list_pointers("quest")
    assert file_source.list_pointers("chapter_asset") == pg_source.list_pointers("chapter_asset")
    assert (
        file_source.pointer("quest", FIXTURE_CHARACTER_ID)
        == pg_source.pointer("quest", FIXTURE_CHARACTER_ID)
        == FIXTURE_QUEST_REVISION
    )


def test_quest_and_chapter_asset_helpers_match(sources) -> None:
    file_source, pg_source = sources

    assert resolvers.quest_for_character(file_source, FIXTURE_CHARACTER_ID) == (
        resolvers.quest_for_character(pg_source, FIXTURE_CHARACTER_ID)
    )
    assert resolvers.chapter_assets_for_chapter(file_source, "SOME_DATE_YAJANG") == (
        resolvers.chapter_assets_for_chapter(pg_source, "SOME_DATE_YAJANG")
    )
    assert resolvers.list_quests(file_source) == resolvers.list_quests(pg_source)
```

- [ ] **Step 2: 실패 확인**

Task 1~12를 마친 상태에서는 통과한다. 계약이 실제로 뭔가를 붙잡는지 확인하려면 pg source의 digest 정책을 한 번 깨뜨려 본다.

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_registry_contract.py -v -m pg` — 통과 확인 후, `pg_source.py`의 `raw()`에서 `content_hash` 대신 `hashlib.sha256(content.encode("utf-8")).hexdigest()`를 돌려주도록 임시 수정하고 다시 실행
Expected: 임시 수정 상태에서 FAIL — `test_raw_payload_and_digest_match[...]`가 digest 불일치로 깨진다(재직렬화 금지 규칙이 실제로 걸린다는 증명). 확인 뒤 수정을 되돌린다.

- [ ] **Step 3: 최소 구현**

구현 없음 — Task 5~11이 이 계약의 구현이다. 되돌린 `pg_source.py`가 원래 내용과 같은지 확인한다.

Run: `git diff --stat src/relationship_quest_chat/adapters/content/pg_source.py`
Expected: 출력 없음(임시 수정이 완전히 복구됨)

- [ ] **Step 3b: 프롬프트 byte-일치 테스트 추가** — 스펙 §12.2-2가 요구하는 것은 스펙
동등성이 아니라 **조립된 프롬프트의 byte 동등성**이다. 컴파일러가 스펙의 어떤 필드를 어떤
순서로 렌더하는지는 dataclass 동등성이 보장하지 않으므로 별도로 고정한다.

`tests/test_content_registry_contract.py` 끝에 추가:

```python
@pytest.mark.pg
def test_both_sources_compile_byte_identical_dialogue_prompts(pg_published) -> None:
    """파일 source와 pg source로 해석한 콘텐츠가 **같은 프롬프트 바이트**를 만든다.

    설계 §12.2-2. 스펙 dataclass 동등성만으로는 부족하다 — 컴파일러는
    `source_digest`를 metadata에 싣고 리스트 필드를 순서대로 렌더하므로, 직렬화
    경로가 달라지면 스펙이 같아도 프롬프트가 달라질 수 있다.
    """

    file_source = FileContentSource(REPO / "data")
    pg_source = PostgresContentSource(pg_published)
    compiler = SplitPromptCompiler(writer_register="v2")
    module = chapter_module("FIRST_MEETING_CAFE")
    assets_file, asset_revision = chapter_assets_for_chapter(file_source, module.chapter_id)
    assets_pg, asset_revision_pg = chapter_assets_for_chapter(pg_source, module.chapter_id)
    assert asset_revision == asset_revision_pg

    compiled = []
    for source, assets in ((file_source, assets_file), (pg_source, assets_pg)):
        quest = quest_for_character(source, "han-seoyun")
        binding = quest.binding_for(module.chapter_id)
        compiled.append(
            compiler.compile_dialogue(
                persona=resolve_persona_v5(source, quest.persona_revision),
                profile=resolve_relationship_profile(source, binding.profile_revision),
                contract=module.contract_factory(assets=assets),
                assets=assets,
                prompt_input=_dialogue_prompt_input(),
                user_display_name="차성우",
            )
        )

    assert compiled[0].messages == compiled[1].messages
    assert compiled[0].prompt_version == compiled[1].prompt_version
    assert compiled[0].persona_digest == compiled[1].persona_digest
```

`_dialogue_prompt_input()`은 이 파일 상단에 두는 헬퍼다 — `tests/test_modular_split_prompting.py`가
쓰는 최소 입력을 그대로 복사해 쓴다(턴 1, 사용자 발화 1개, 빈 history). 실제 필드 이름은 그
파일에서 확인해 옮긴다.

- [ ] **Step 4: 통과 확인**

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_content_registry_contract.py -v -m pg`
Expected: PASS (16 passed — parametrize 5+5+3 + 단독 3건)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q`
Expected: PASS — Phase 0 베이스라인 대비 **skip 0건**(pg 갈래가 전부 실행), 신규 테스트가 전부 통과, 기존 실패 0

Run: `uv run pytest -q`
Expected: PASS — DB 없이도 pg 마커만 skip되고 나머지는 전부 통과

Run: `uv run ruff check .`
Expected: 기존 1건(`docs/character-authoring/modern-women-100-v1/validate_portfolio.py` I001) 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add tests/test_content_registry_contract.py
git commit -m "test(content): pin file and postgres sources to the same specs"
```

---

### Phase 2 종료 게이트

- [ ] `RQC_DATABASE_URL` 설정 상태의 `uv run pytest -q` 전량 통과 (pg 마커 skip 0건)
- [ ] `uv run ruff check .` 새 오류 0건
- [ ] `uv run relationship-quest-content publish --data-dir data` → `uv run relationship-quest-content verify --data-dir data`가 `driftCount: 0`으로 끝난다
- [ ] `poc_api/`·`evaluation/`·`adapters/storage/split_serde.py`·`data/` 아래 **versioned 자산 파일**에 diff가 없다 (`git diff --stat` 확인) — 서빙 배선 교체는 Phase 3이다

---

## Phase 3 — quest 저작과 서빙 배선 교체

> 이 페이즈는 Phase 1(`module_registry`, 계약 빌더 `assets` 키워드)과 Phase 2(콘텐츠 포트·파일/pg adapter·`content_cli`·alembic 0002·`chapter_runs.content_revisions` 컬럼)가 이미 병합된 상태를 전제한다. 각 Task 끝의 게이트는 `uv run pytest -q`(가능하면 `RQC_DATABASE_URL` 설정 상태)와 `uv run ruff check .`이다.

---

### Task 1: quest 자산 2종 저작 (`data/quests/`)

**Files:**
- Create: `data/quests/han-seoyun-quest-v1.json`
- Create: `data/quests/wang-dagyeong-quest-v1.json`
- Test: `tests/test_quest_assets.py`
- Modify: `tests/test_file_content_source.py` (Phase 2가 `data/quests/` **부재**를 고정한 테스트)
- Modify: `tests/test_content_publish.py` (같은 이유로 `kinds` 기대 집합)

**Interfaces:**
- Consumes: `domain.quest.models.parse_quest(key, payload, digest) -> QuestSpec`, `adapters.content.file_source.FileContentSource(data_dir)`, `content_cli.loader.load_data_tree(data_dir) -> LoadedTree`, `content_cli.loader.validate_tree(tree) -> None` (전부 Phase 2 산출)
- Produces: `data/quests/*.json` 2개 — 이후 모든 태스크가 캐릭터→persona/프로필/챕터 시퀀스를 여기서만 읽는다. revision 문자열 `han-seoyun-quest-v1`, `wang-dagyeong-quest-v1`.

**주의 — Phase 2가 `data/quests/` 부재를 고정해 뒀다.** 이 태스크가 디렉토리를 만드는 순간
다음 두 테스트가 깨진다. 같은 커밋에서 함께 고친다(고치지 않으면 Task 1의 게이트가 실패한다).

1. `tests/test_file_content_source.py::test_missing_quest_directory_yields_no_pointers` —
   `FileContentSource(REPO / "data").list_pointers("quest") == ()`를 단언한다. 이름을
   `test_quest_pointers_come_from_the_authored_tree`로 바꾸고 본문을 다음으로 교체한다.

```python
def test_quest_pointers_come_from_the_authored_tree() -> None:
    """`data/quests/`가 생긴 뒤에는 pointer가 실제 두 캐릭터를 가리킨다(설계 §7.2-4c)."""

    assert FileContentSource(REPO / "data").list_pointers("quest") == (
        ("han-seoyun", "han-seoyun-quest-v1"),
        ("wang-dagyeong", "wang-dagyeong-quest-v1"),
    )
```

2. `tests/test_content_publish.py`에서 발행 대상 kind 집합을 단언하는 테스트 —
   기대 집합에 `"quest"`를 추가하고, 발행 건수 기대치를 quest 2건만큼 올린다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_quest_assets.py`를 새로 만든다.

```python
"""`data/quests/`의 현행 quest 자산 2종 — pin 문자열과 교차 참조 정본.

이 파일이 고정하는 것은 두 가지다.

1. 두 quest가 실제 존재하는 persona/relationship profile revision과 챕터 모듈을 지목한다
   (`validate_tree`가 §6.2 검증 7개를 한 번에 돌린다).
2. pin 문자열 자체 — 서빙 arm(`poc_api`)과 평가 arm(`evaluation/cli.py`)이 이후
   태스크에서 이 값을 유일한 정본으로 읽으므로, 오타가 여기서 먼저 걸려야 한다.
"""

from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    quest_for_character,
)

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"


def _source() -> FileContentSource:
    return FileContentSource(DATA)


def test_han_seoyun_quest_pins_the_r5_wire() -> None:
    quest = quest_for_character(_source(), "han-seoyun")

    assert quest.quest_revision == "han-seoyun-quest-v1"
    assert quest.schema_version == "character-quest-v1"
    assert quest.character_id == "han-seoyun"
    assert quest.display_name == "한서윤"
    assert quest.tagline == "뮤지컬을 좋아하는 북 디자이너"
    assert quest.display_order == 1
    # characterId('han-seoyun')와 personaId('han-seoyun-musical')는 별개 네임스페이스다.
    assert quest.persona_revision == "han-seoyun-musical-r5"
    assert [(b.chapter_id, b.profile_revision) for b in quest.chapters] == [
        ("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r1"),
        ("FIRST_DATE_MUSICAL", "han-seoyun-first-date-r1"),
        ("SOME_DATE_YAJANG", "han-seoyun-some-date-r1"),
    ]


def test_wang_dagyeong_quest_pins_its_own_persona_and_profiles() -> None:
    quest = quest_for_character(_source(), "wang-dagyeong")

    assert quest.quest_revision == "wang-dagyeong-quest-v1"
    assert quest.character_id == "wang-dagyeong"
    assert quest.display_name == "왕다경"
    assert quest.tagline == "겁 없고 직설적인 객실 방역원"
    assert quest.display_order == 2
    assert quest.persona_revision == "wang-dagyeong-r1"
    assert [(b.chapter_id, b.profile_revision) for b in quest.chapters] == [
        ("FIRST_MEETING_CAFE", "wang-dagyeong-first-meeting-cafe-r1"),
        ("FIRST_DATE_MUSICAL", "wang-dagyeong-first-date-musical-r1"),
        ("SOME_DATE_YAJANG", "wang-dagyeong-some-date-yajang-r1"),
    ]


def test_catalog_order_is_deterministic() -> None:
    assert [quest.character_id for quest in list_quests(_source())] == [
        "han-seoyun",
        "wang-dagyeong",
    ]


def test_chapter_numbers_and_predecessors_come_from_the_array() -> None:
    quest = quest_for_character(_source(), "han-seoyun")

    assert quest.chapter_number("FIRST_MEETING_CAFE") == 1
    assert quest.chapter_number("SOME_DATE_YAJANG") == 3
    assert quest.predecessors("FIRST_MEETING_CAFE") == ()
    assert quest.predecessors("SOME_DATE_YAJANG") == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
    )


def test_real_data_tree_passes_every_cross_reference_rule() -> None:
    """§6.2 검증 7개(챕터 모듈 존재, profile validate_for, PersonaSpecV5 강제,
    스테이지 체인 연속, next_chapter_id 정합, 캐릭터당 quest 1개, chapterId 유일)를
    실제 `data/` 트리에 그대로 돌린다."""

    validate_tree(load_data_tree(DATA))
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_quest_assets.py -v`
Expected: FAIL — `relationship_quest_chat.ports.content_registry.UnknownContentPointer: unknown pointer: quest/han-seoyun` (파일이 없어 `data/quests/` 스캔 결과가 비어 있음).

- [ ] **Step 3: 한서윤 quest 저작**

`data/quests/han-seoyun-quest-v1.json` — BOM 없는 UTF-8, LF, 2-space indent, 끝에 개행 1개.

```json
{
  "schemaVersion": "character-quest-v1",
  "questRevision": "han-seoyun-quest-v1",
  "characterId": "han-seoyun",
  "display": {
    "name": "한서윤",
    "tagline": "뮤지컬을 좋아하는 북 디자이너",
    "order": 1
  },
  "personaRevision": "han-seoyun-musical-r5",
  "chapters": [
    {
      "chapterId": "FIRST_MEETING_CAFE",
      "profileRevision": "han-seoyun-first-meeting-r1"
    },
    {
      "chapterId": "FIRST_DATE_MUSICAL",
      "profileRevision": "han-seoyun-first-date-r1"
    },
    {
      "chapterId": "SOME_DATE_YAJANG",
      "profileRevision": "han-seoyun-some-date-r1"
    }
  ]
}
```

- [ ] **Step 4: 왕다경 quest 저작**

`data/quests/wang-dagyeong-quest-v1.json`.

```json
{
  "schemaVersion": "character-quest-v1",
  "questRevision": "wang-dagyeong-quest-v1",
  "characterId": "wang-dagyeong",
  "display": {
    "name": "왕다경",
    "tagline": "겁 없고 직설적인 객실 방역원",
    "order": 2
  },
  "personaRevision": "wang-dagyeong-r1",
  "chapters": [
    {
      "chapterId": "FIRST_MEETING_CAFE",
      "profileRevision": "wang-dagyeong-first-meeting-cafe-r1"
    },
    {
      "chapterId": "FIRST_DATE_MUSICAL",
      "profileRevision": "wang-dagyeong-first-date-musical-r1"
    },
    {
      "chapterId": "SOME_DATE_YAJANG",
      "profileRevision": "wang-dagyeong-some-date-yajang-r1"
    }
  ]
}
```

- [ ] **Step 5: 인코딩 규칙 확인**

Run: `python3 -c "
import pathlib
for p in sorted(pathlib.Path('data/quests').glob('*.json')):
    raw = p.read_bytes()
    assert not raw.startswith(b'\xef\xbb\xbf'), p
    assert b'\r' not in raw and b'\x00' not in raw, p
    assert raw.endswith(b'\n'), p
    print(p.name, 'ok')
"`
Expected: `han-seoyun-quest-v1.json ok` / `wang-dagyeong-quest-v1.json ok`

- [ ] **Step 6: 통과 확인**

Run: `uv run pytest tests/test_quest_assets.py -v`
Expected: PASS (5 passed)

- [ ] **Step 7: 커밋**

```bash
git add data/quests tests/test_quest_assets.py
git commit -m "feat(quest): 한서윤·왕다경 quest 자산 저작"
```

---

### Task 2: `snapshot_from_rows`에 자산 주입 매개변수 신설

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/split_serde.py:509-517`
- Modify: `src/relationship_quest_chat/adapters/storage/split_serde.py:12-18` (모듈 docstring의 재수화 요령 문단)
- Test: `tests/test_split_serde.py`

**Interfaces:**
- Consumes: `domain.chapter.module_registry.chapter_module(chapter_id) -> ChapterModule` (Phase 1 — `split_serde`의 `poc_api.chapters` 역방향 import는 Phase 1에서 이미 해소됨), `ChapterModule.contract_factory(*, assets=None)`
- Produces: `snapshot_from_rows(*, run_id: str, chapter_id: str, rows: RunRows, assets: ChapterPromptAssets | None = None) -> SplitChapterSnapshot` — Task 4의 두 저장소 adapter가 이 매개변수를 채운다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_split_serde.py` 맨 끝에 추가한다(파일 상단 import에 `from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets` 추가).

```python
def test_snapshot_from_rows_uses_injected_assets() -> None:
    """§9.2의 자산 주입 seam — 재수화가 파일 폴백이 아니라 넘겨받은 자산으로
    계약과 스냅샷을 만든다. ch2 계약은 `assets.relationship_canon`을
    `starting_relationship_canon`으로 그대로 싣기 때문에, 주입이 실제로 계약까지
    닿았는지를 이 한 필드로 관측할 수 있다."""

    _, snapshot = _start("run_injected_assets", "FIRST_DATE_MUSICAL")
    rows = snapshot_to_rows(snapshot)
    injected = replace(
        load_chapter_assets("FIRST_DATE_MUSICAL"),
        chapter_asset_id="fixture-first-date-musical-context-v9",
        relationship_canon=("픽스처 관계 정본 한 줄",),
    )

    rebuilt = snapshot_from_rows(
        run_id="run_injected_assets",
        chapter_id="FIRST_DATE_MUSICAL",
        rows=rows,
        assets=injected,
    )

    assert rebuilt.assets == injected
    assert rebuilt.contract.starting_relationship_canon == ("픽스처 관계 정본 한 줄",)


def test_snapshot_from_rows_without_assets_keeps_the_file_fallback() -> None:
    """평가·테스트 경로는 자산을 주입하지 않는다 — 기본값 폴백이 그대로 남아야
    기존 스위트 전체가 영향을 받지 않는다(§9.2 마지막 문단)."""

    _, snapshot = _start("run_fallback_assets", "FIRST_DATE_MUSICAL")
    rows = snapshot_to_rows(snapshot)

    rebuilt = snapshot_from_rows(
        run_id="run_fallback_assets", chapter_id="FIRST_DATE_MUSICAL", rows=rows
    )

    assert rebuilt.assets == load_chapter_assets("FIRST_DATE_MUSICAL")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_split_serde.py::test_snapshot_from_rows_uses_injected_assets -v`
Expected: FAIL — `TypeError: snapshot_from_rows() got an unexpected keyword argument 'assets'`

- [ ] **Step 3: 최소 구현**

`split_serde.py:509-517`을 교체한다.

```python
def snapshot_from_rows(
    *,
    run_id: str,
    chapter_id: str,
    rows: RunRows,
    assets: ChapterPromptAssets | None = None,
) -> SplitChapterSnapshot:
    """저장 행 → 스냅샷.

    `assets`는 §9.2의 자산 주입 seam이다. 서빙 경로는 run에 pin된 chapter_asset
    revision으로 해석한 자산을 넘기고, 평가·테스트 경로는 생략해 기존
    `load_chapter_assets` 폴백을 그대로 탄다. 계약 빌더와 `start()` **양쪽**에
    같은 값을 넘겨야 한다 — ch2·ch3 계약이 `relationship_canon`을 자산에서
    읽으므로, 한쪽만 주입하면 계약과 스냅샷의 자산이 어긋난다.
    """

    module = chapter_module(chapter_id)
    base = SplitChapterRuntime().start(
        run_id,
        contract=module.contract_factory(assets=assets),
        initial_state=module.initial_state,
        assets=assets,
    )
```

이하 본문(`status = ChapterStatus(...)`부터)은 그대로 둔다. `_state_from_aggregate(..., stage=module.initial_state.stage)`는 **Phase 1 Task 6에서 이미 `module.`로 바뀌어 있다** — 이 태스크에서 다시 손대지 않는다. 바뀌는 것은 위 시그니처와 `contract_factory(assets=assets)` / `start(..., assets=assets)` 두 인자뿐이다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_split_serde.py -v`
Expected: PASS

Run: `uv run pytest -q`
Expected: PASS (기존 건수 유지)

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/adapters/storage/split_serde.py tests/test_split_serde.py
git commit -m "feat(serde): snapshot_from_rows에 자산 주입 매개변수 추가"
```

---

### Task 3: run의 콘텐츠 revision pin (`content_revisions`) 쓰기·읽기

**Files:**
- Modify: `src/relationship_quest_chat/ports/split_run_repository.py:6-11`, `:35-62`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py:73` (`chapter_runs`에 컬럼 추가)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py:246-283`, `:670-691`, `:701-718`
- Modify: `src/relationship_quest_chat/adapters/storage/split_in_memory.py:85-110`, `:262-295`, `:549-565`
- Test: `tests/test_split_run_repository_contract.py:74-108`

**Interfaces:**
- Consumes: alembic 0002(Phase 2 Task 1)가 이미 실제 DB에 만들어 둔 `chapter_runs.content_revisions` nullable JSONB 컬럼
- Produces: `schema.chapter_runs.c.content_revisions`(SQLAlchemy Table 정의), `NewRun.content_revisions: Mapping[str, str]`, `PersistedRun.content_revisions: Mapping[str, str]` — 키는 `"quest" | "relationship_profile" | "chapter_asset"`. Task 4·6이 읽고 쓴다.

**0002는 DB에만 컬럼을 만들었고 `schema.py`의 Table 정의에는 아직 없다.** 그래서 아래 Step 3a가
반드시 먼저 와야 한다 — 없으면 `runs.c.content_revisions`가 `AttributeError`로 죽는다. 반대로
`schema.py`에 컬럼이 생기면 새 DB에서는 0001의 `create_all`이 컬럼까지 만들게 되는데, 0002가
`sa.inspect` 가드로 감싸져 있어 두 경로 모두 정상 동작한다(설계 §11.2-2).

- [ ] **Step 0: `schema.py`의 `chapter_runs`에 컬럼 추가** — 이 스텝을 건너뛰면 이후 모든
스텝이 `AttributeError: 'ImmutableColumnCollection' object has no attribute 'content_revisions'`로
죽는다.

`src/relationship_quest_chat/adapters/storage/postgres/schema.py:73`의
`sa.Column("model_configs", JSONB, nullable=False),` 바로 아래에 추가:

```python
    # run이 실제로 해석한 콘텐츠 revision pin (설계 §9.3). 키는 quest / relationship_profile /
    # chapter_asset이며 persona는 위 `persona_revision` 컬럼이 이미 소유한다. nullable인
    # 이유는 0002 이전에 만들어진 run 때문이다 — 그런 run은 재수화 때 현행 pointer로 해석한다.
    sa.Column("content_revisions", JSONB),
```

Run: `uv run python -c "from relationship_quest_chat.adapters.storage.postgres.schema import chapter_runs; print(chapter_runs.c.content_revisions)"`
Expected: `chapter_runs.content_revisions`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_split_run_repository_contract.py`의 `_new_run` 헬퍼에 매개변수를 추가한다(`:74-108`).

```python
def _new_run(
    run_id: str,
    *,
    user_id: str = "user_alice",
    quest_session_id: str | None = None,
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_MEETING_CAFE",
    new_quest_session: bool = True,
    meeting_context: str | None = "BLIND_DATE",
    carryover_from_run_id: str | None = None,
    content_revisions: dict[str, str] | None = None,
) -> NewRun:
    return NewRun(
        run_id=run_id,
        user_id=user_id,
        quest_session_id=quest_session_id or f"quest_{run_id}",
        new_quest_session=new_quest_session,
        character_id=character_id,
        chapter_id=chapter_id,
        meeting_context=meeting_context,
        carryover_from_run_id=carryover_from_run_id,
        persona_revision="han-seoyun-musical-r4",
        prompt_versions={
            "dialogue": {"version": "first-meeting-dialogue-writer-v1", "hash": "d1"},
            "assessor": {"version": ASSESSOR_VERSION, "hash": "a2"},
            "final": {"version": "first-meeting-final-dialogue-writer-v1", "hash": "f1"},
        },
        model_configs={
            "dialogue": "dialogue-gemini-3-6-flash-minimal-v1",
            "assessor": "assessor-gemini-3-6-flash-low-v1",
            "final": "final-dialogue-gemini-3-6-flash-minimal-v1",
        },
        content_revisions=content_revisions if content_revisions is not None else {},
    )
```

그리고 파일 끝에 계약 테스트 2개를 추가한다.

```python
def test_content_revisions_pin_round_trips(repository) -> None:
    """§9.3: pin은 감사용이 아니라 권위다 — 저장한 값이 재수화 경로에서 그대로
    돌아와야 pointer를 옮겨도 진행 중 run이 흔들리지 않는다."""

    pins = {
        "quest": "han-seoyun-quest-v1",
        "relationship_profile": "han-seoyun-first-meeting-r1",
        "chapter_asset": "first-meeting-cafe-context-v2",
    }
    runtime, snapshot = _start("run_pinned", "FIRST_MEETING_CAFE")
    repository.create_run(
        _new_run("run_pinned", content_revisions=pins), initial_snapshot=snapshot
    )

    persisted = repository.load_run("run_pinned", user_id="user_alice")

    assert dict(persisted.content_revisions) == pins
    assert dict(repository.list_runs(
        user_id="user_alice", character_id="han-seoyun"
    )[0].content_revisions) == pins


def test_runs_created_without_pins_read_back_empty(repository) -> None:
    """0002 이전에 만들어진 행(컬럼 NULL)과 같은 모양 — 재수화가 죽지 않고 빈
    매핑으로 돌아온다. pointer 폴백은 이 값이 비었을 때 서비스가 고른다."""

    runtime, snapshot = _start("run_unpinned", "FIRST_MEETING_CAFE")
    repository.create_run(_new_run("run_unpinned"), initial_snapshot=snapshot)

    assert dict(repository.load_run("run_unpinned").content_revisions) == {}
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_split_run_repository_contract.py -k content_revisions -v`
Expected: FAIL — `TypeError: NewRun.__init__() got an unexpected keyword argument 'content_revisions'`

- [ ] **Step 3: 포트 필드 추가**

`ports/split_run_repository.py` — import를 `from dataclasses import dataclass, field`로 바꾸고 두 dataclass에 필드를 추가한다.

```python
@dataclass(frozen=True, slots=True)
class NewRun:
    run_id: str
    user_id: str
    quest_session_id: str
    new_quest_session: bool          # True → quest_sessions row도 INSERT
    character_id: str
    chapter_id: str
    meeting_context: str | None
    carryover_from_run_id: str | None
    persona_revision: str
    prompt_versions: Mapping[str, Mapping[str, str]]   # role → {"version": ..., "hash": ...}
    model_configs: Mapping[str, str]                   # role → model config id
    # §9.3: 이 run이 해석해 고정한 콘텐츠 revision. 키는 "quest" |
    # "relationship_profile" | "chapter_asset"이며 persona는 위 `persona_revision`
    # 컬럼이 계속 소유한다. 비어 있으면 재수화가 현행 pointer로 폴백한다(0002 이전 행 호환).
    content_revisions: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PersistedRun:
    run_id: str
    user_id: str
    quest_session_id: str
    character_id: str
    chapter_id: str
    meeting_context: str | None
    carryover_from_run_id: str | None
    state_version: int               # chapter_runs 낙관 잠금 카운터
    # 이 run의 assessment pin (prompt_versions["assessor"]["version"])
    assessor_version: str
    snapshot: SplitChapterSnapshot
    content_revisions: Mapping[str, str] = field(default_factory=dict)
```

- [ ] **Step 4: PostgreSQL adapter 쓰기·읽기**

`postgres/repository.py`의 `create_run` INSERT(`:258-273`)에 `persona_revision` 바로 아래 한 줄을 추가한다. **`_RUN_FIELD_COLUMNS`(`:141`)는 건드리지 않는다** — 이 튜플은 `_initial_run_values`(create 쓰기)와 `_rows`(스냅샷 읽기)가 공유하므로 `snapshot_to_rows`가 만들지 않는 키를 넣으면 `create_run`이 `KeyError`로 깨진다(§14-3).

```python
                        persona_revision=new_run.persona_revision,
                        content_revisions=dict(new_run.content_revisions),
```

`_header_query()`(`:670-691`)의 select 목록에 컬럼을 추가한다.

```python
            runs.c.persona_revision,
            runs.c.content_revisions,
            runs.c.prompt_versions,
```

`_persisted`(`:701-718`)에 필드를 채운다.

```python
            assessor_version=header.assessor_version,
            content_revisions=dict(header.content_revisions or {}),
```

- [ ] **Step 5: in-memory adapter 쓰기·읽기**

`split_in_memory.py`의 `_StoredRun`(`:85-110`)에 필드를 추가한다.

```python
    persona_revision: str
    prompt_versions: dict[str, dict[str, str]]
    model_configs: dict[str, str]
    content_revisions: dict[str, str]
    assessor_version: str
```

`create_run`의 `_StoredRun(...)` 조립(`:275-280`)에 한 줄을 추가한다.

```python
                persona_revision=new_run.persona_revision,
                content_revisions=dict(new_run.content_revisions),
```

`_persisted`(`:549-565`)에 한 줄을 추가한다.

```python
            assessor_version=run.assessor_version,
            content_revisions=dict(run.content_revisions),
```

- [ ] **Step 6: 통과 확인**

Run: `uv run pytest tests/test_split_run_repository_contract.py -v`
Expected: PASS (memory 갈래 전부; postgres 갈래는 `RQC_DATABASE_URL` 없으면 skip)

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest tests/test_split_run_repository_contract.py -m pg -v`
Expected: PASS

- [ ] **Step 7: 커밋**

```bash
git add src/relationship_quest_chat/ports/split_run_repository.py src/relationship_quest_chat/adapters/storage tests/test_split_run_repository_contract.py
git commit -m "feat(storage): run에 콘텐츠 revision pin 쓰기·읽기 경로 추가"
```

---

### Task 4: 저장소 adapter가 pin으로 챕터 자산을 해석해 재수화한다

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py:229-243`(생성자·`from_environment`), `:701-718`(`_persisted`)
- Modify: `src/relationship_quest_chat/adapters/storage/split_in_memory.py:222-233`(생성자), `:549-565`(`_persisted`)
- Modify: `src/relationship_quest_chat/poc_api/service.py:317-350`(`PocRunStore.__init__`)
- Modify: `src/relationship_quest_chat/poc_api/app.py:93-125`(`_build_default_store`)
- Test: `tests/test_split_run_repository_contract.py`

**Interfaces:**
- Consumes: `ports.content_registry.ContentDefinitionSource`, `domain.content.resolvers.resolve_chapter_assets(source, revision)`, `domain.content.resolvers.chapter_assets_for_chapter(source, chapter_id) -> (assets, revision)`, Task 2의 `snapshot_from_rows(..., assets=)`, Task 3의 `PersistedRun.content_revisions`
- Produces: `InMemorySplitRunRepository(clock=..., content_source=None)`, `PostgresSplitRunRepository(engine, content_source=None)`, `PostgresSplitRunRepository.from_environment(content_source=None)`, `PocRunStore(..., content_source=...)` — Task 6·10이 쓴다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_split_run_repository_contract.py` 끝에 추가한다. 파일 상단 import에 다음을 더한다.

```python
from dataclasses import replace as dc_replace

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
```

`repository` fixture 아래에 자산 source를 붙인 두 번째 fixture를 추가한다.

```python
class _PinnedAssetSource:
    """실 `data/`를 그대로 서빙하되 한 revision만 픽스처 자산으로 바꾼 source.

    `chapter_asset` pointer는 손대지 않는다 — pin이 pointer를 이긴다는 것이
    여기서 검증할 성질이기 때문이다.
    """

    FIXTURE_REVISION = "fixture-first-date-musical-context-v9"

    def __init__(self, data_dir) -> None:
        self._inner = FileContentSource(data_dir)

    def raw(self, kind: str, revision: str):
        if kind == "chapter_asset" and revision == self.FIXTURE_REVISION:
            payload, digest = self._inner.raw(
                "chapter_asset", "first-date-musical-context-v1"
            )
            return (
                {
                    **payload,
                    "chapterAssetId": self.FIXTURE_REVISION,
                    "relationshipCanon": ["픽스처 관계 정본 한 줄"],
                },
                digest,
            )
        return self._inner.raw(kind, revision)

    def pointer(self, kind: str, key: str) -> str:
        return self._inner.pointer(kind, key)

    def list_pointers(self, kind: str):
        return self._inner.list_pointers(kind)


@pytest.fixture()
def content_repository(request, tmp_path):
    from pathlib import Path

    source = _PinnedAssetSource(Path(__file__).resolve().parents[1] / "data")
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.split_in_memory import (
            InMemorySplitRunRepository,
        )

        return InMemorySplitRunRepository(content_source=source), source
    engine = request.getfixturevalue("pg_clean")
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresSplitRunRepository,
    )

    return PostgresSplitRunRepository(engine, content_source=source), source


@pytest.mark.parametrize(
    "content_repository",
    ["memory", pytest.param("postgres", marks=pytest.mark.pg)],
    indirect=True,
)
def test_rehydration_resolves_assets_from_the_pinned_revision(content_repository) -> None:
    repository, source = content_repository
    _, snapshot = _start("run_asset_pin", "FIRST_DATE_MUSICAL")
    repository.create_run(
        _new_run(
            "run_asset_pin",
            chapter_id="FIRST_DATE_MUSICAL",
            content_revisions={"chapter_asset": source.FIXTURE_REVISION},
        ),
        initial_snapshot=snapshot,
    )

    persisted = repository.load_run("run_asset_pin", user_id="user_alice")

    assert persisted.snapshot.assets.chapter_asset_id == source.FIXTURE_REVISION
    assert persisted.snapshot.contract.starting_relationship_canon == (
        "픽스처 관계 정본 한 줄",
    )


@pytest.mark.parametrize(
    "content_repository",
    ["memory", pytest.param("postgres", marks=pytest.mark.pg)],
    indirect=True,
)
def test_rehydration_falls_back_to_the_pointer_when_unpinned(content_repository) -> None:
    """0002 이전 행(빈 pin)은 현행 pointer로 해석한다(§9.3 기존 행 호환)."""

    repository, _ = content_repository
    _, snapshot = _start("run_asset_unpinned", "FIRST_DATE_MUSICAL")
    repository.create_run(
        _new_run("run_asset_unpinned", chapter_id="FIRST_DATE_MUSICAL"),
        initial_snapshot=snapshot,
    )

    persisted = repository.load_run("run_asset_unpinned", user_id="user_alice")

    assert persisted.snapshot.assets == load_chapter_assets("FIRST_DATE_MUSICAL")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_split_run_repository_contract.py -k pinned -v`
Expected: FAIL — `TypeError: InMemorySplitRunRepository.__init__() got an unexpected keyword argument 'content_source'`

- [ ] **Step 3: 공용 해석 헬퍼 작성**

`src/relationship_quest_chat/adapters/storage/chapter_assets.py`를 새로 만든다 — 두 adapter가 같은 규칙을 쓰도록 한 곳에 둔다.

```python
"""저장소 adapter가 재수화 때 챕터 자산을 해석하는 규칙(§9.3).

pin이 권위다: run 행의 `content_revisions["chapter_asset"]`이 있으면 그 revision을
해석하고, 없을 때만(0002 이전 행) 현행 pointer로 폴백한다. 콘텐츠 source가 아예
주입되지 않은 구성(평가·테스트)에서는 `None`을 돌려주고, 그러면
`snapshot_from_rows`가 기존 파일 폴백을 그대로 탄다.

`content_definitions` 행은 불변이라 `(kind, revision)` 단위로 프로세스 캐시된다(§8.3).
그래서 `load_run`/`list_runs`/`send_message`마다 호출돼도 pin이 있는 경로는 추가
질의를 만들지 않는다 — pointer 폴백만 매번 조회한다.
"""

from __future__ import annotations

from collections.abc import Mapping

from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.content.resolvers import (
    chapter_assets_for_chapter,
    resolve_chapter_assets,
)
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

CHAPTER_ASSET_PIN_KEY = "chapter_asset"


def resolve_run_chapter_assets(
    source: ContentDefinitionSource | None,
    *,
    chapter_id: str,
    content_revisions: Mapping[str, str],
) -> ChapterPromptAssets | None:
    if source is None:
        return None
    revision = content_revisions.get(CHAPTER_ASSET_PIN_KEY)
    if revision:
        return resolve_chapter_assets(source, revision)
    assets, _ = chapter_assets_for_chapter(source, chapter_id)
    return assets


__all__ = ["CHAPTER_ASSET_PIN_KEY", "resolve_run_chapter_assets"]
```

- [ ] **Step 4: 두 adapter 배선**

`postgres/repository.py` 생성자(`:232-243`).

```python
    def __init__(
        self,
        engine: sa.Engine,
        *,
        content_source: ContentDefinitionSource | None = None,
    ) -> None:
        self._engine = engine
        self._content_source = content_source

    @classmethod
    def from_environment(
        cls, *, content_source: ContentDefinitionSource | None = None
    ) -> PostgresSplitRunRepository:
        url = os.getenv("RQC_DATABASE_URL")
        if not url:
            raise SplitRepositoryError(
                "PostgreSQL persistence requires environment variable: RQC_DATABASE_URL"
            )
        return cls(sa.create_engine(url, future=True), content_source=content_source)
```

`_persisted`(`:701-718`)의 `snapshot=` 인자를 바꾼다.

```python
        content_revisions = dict(header.content_revisions or {})
        return PersistedRun(
            ...
            content_revisions=content_revisions,
            snapshot=snapshot_from_rows(
                run_id=header.run_id,
                chapter_id=header.chapter_id,
                rows=self._rows(conn, header),
                assets=resolve_run_chapter_assets(
                    self._content_source,
                    chapter_id=header.chapter_id,
                    content_revisions=content_revisions,
                ),
            ),
        )
```

`split_in_memory.py`도 같은 모양으로 바꾼다.

```python
    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        *,
        content_source: ContentDefinitionSource | None = None,
    ) -> None:
        self._clock = clock
        self._content_source = content_source
        ...
```

```python
    def _persisted(self, run_id: str, run: _StoredRun) -> PersistedRun:
        return PersistedRun(
            ...
            content_revisions=dict(run.content_revisions),
            snapshot=snapshot_from_rows(
                run_id=run_id,
                chapter_id=run.chapter_id,
                rows=run.rows(),
                assets=resolve_run_chapter_assets(
                    self._content_source,
                    chapter_id=run.chapter_id,
                    content_revisions=run.content_revisions,
                ),
            ),
        )
```

- [ ] **Step 5: `PocRunStore`에 콘텐츠 source 주입**

`poc_api/service.py:317-350`의 생성자를 바꾼다. 기본값은 파일 adapter다 — D6에 따라 평가·테스트는 파일 구현을 쓰고, 서빙(`app.py`)만 pg source를 명시 주입한다.

```python
    def __init__(
        self,
        *,
        pipeline_factory: PocPipelineFactory | None = None,
        content_source: ContentDefinitionSource | None = None,
        repository: SplitRunRepository | None = None,
        assessment_mode: str = ASSESSMENT_MODE_INLINE,
        final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    ) -> None:
        if pipeline_factory is None:
            raise RuntimeError(
                "PocRunStore requires a pipeline_factory — the synthetic dialogue/"
                "assessment path is removed; inject a real PocPipelineFactory "
                "(or a test double shaped like one)"
            )
        if assessment_mode not in {ASSESSMENT_MODE_INLINE, ASSESSMENT_MODE_ENQUEUE}:
            raise ValueError(f"unknown assessment mode: {assessment_mode}")
        self._pipeline_factory = pipeline_factory
        # D6: 기본값은 파일 adapter다. 서빙은 app.py가 pg source를 명시 주입하고,
        # `test_serving_reads_no_files`가 그 경로에서 파일이 안 열리는지 고정한다.
        self._content_source = (
            content_source if content_source is not None else default_content_source()
        )
        self._assessment_mode = assessment_mode
        self._final_barrier_timeout_seconds = final_barrier_timeout_seconds
        if repository is None:
            # 폴백 저장소도 같은 콘텐츠 source로 재수화해야 pin이 무력화되지 않는다.
            repository = InMemorySplitRunRepository(content_source=self._content_source)
        self._repository = repository
```

같은 파일 하단(모듈 함수 구역, `_axes` 위)에 기본 source 팩토리를 둔다.

```python
_REPO_ROOT = Path(__file__).resolve().parents[3]


def default_content_source() -> ContentDefinitionSource:
    """평가·테스트·로컬 개발의 기본 콘텐츠 source — git `data/` 트리다(D6).

    서빙은 이것을 쓰지 않는다. `app.py`가 `RQC_DATABASE_URL`이 있을 때
    `PostgresContentSource`를 명시 주입하며, 그 경로에서 파일이 열리지 않음을
    `tests/test_poc_quest_wiring.py::test_serving_reads_no_files`가 고정한다.
    """

    return FileContentSource(_REPO_ROOT / "data")
```

- [ ] **Step 6: 앱 조립 배선**

`poc_api/app.py:93-125`의 `_build_default_store()`를 바꾼다. 커넥션은 열지 않는다(§10.3).

```python
def _build_default_store() -> PocRunStore:
    database_url = os.environ.get("RQC_DATABASE_URL")
    assessment_mode = os.environ.get("RQC_ASSESSMENT_MODE", ASSESSMENT_MODE_INLINE)
    if assessment_mode == ASSESSMENT_MODE_ENQUEUE and not database_url:
        raise RuntimeError(
            "RQC_ASSESSMENT_MODE=enqueue requires RQC_DATABASE_URL — the assessment "
            "outbox is a database table drained by the chat-worker process. Set "
            "RQC_DATABASE_URL, or run the API in inline mode."
        )
    if database_url:
        # 엔진 생성은 커넥션을 열지 않는다 — import는 여전히 네트워크를 건드리지 않는다.
        engine = sa.create_engine(database_url, future=True)
        content_source: ContentDefinitionSource = PostgresContentSource(engine)
        repository = PostgresSplitRunRepository(engine, content_source=content_source)
    else:
        content_source = default_content_source()
        repository = None  # PocRunStore가 같은 source로 in-memory 저장소를 만든다
    return PocRunStore(
        pipeline_factory=_LazyPipelineFactory(content_source),
        content_source=content_source,
        repository=repository,
        assessment_mode=assessment_mode,
    )
```

`_LazyPipelineFactory`는 Task 6에서 `content_source`를 받도록 바꾼다. 이 스텝에서는 생성자만 먼저 받아 보관한다.

```python
    def __init__(self, content_source: ContentDefinitionSource) -> None:
        self._content_source = content_source
        self._factory: PocPipelineFactory | None = None
```

- [ ] **Step 7: 통과 확인**

Run: `uv run pytest tests/test_split_run_repository_contract.py tests/test_poc_app.py -v`
Expected: PASS

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 8: 커밋**

```bash
git add src/relationship_quest_chat/adapters/storage src/relationship_quest_chat/poc_api tests/test_split_run_repository_contract.py
git commit -m "feat(storage): 재수화가 pin된 chapter_asset revision을 해석한다"
```

---

### Task 5: `build_role_clients(source)` — 모델 설정 본문과 `apiKeyEnv` 기반 키 배선

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/generation.py:114-143`
- Modify: `src/relationship_quest_chat/poc_api/app.py:32`, `:68-71`
- Test: `tests/test_poc_generation.py:255-259`

**Interfaces:**
- Consumes: `domain.content.resolvers.resolve_model_config(source, revision) -> WriterModelConfig`, `WriterModelConfig.api_key_env`
- Produces: `poc_api.generation.build_role_clients(source: ContentDefinitionSource) -> PocRoleClients` — Task 6의 `_LazyPipelineFactory`가 호출한다. `default_role_clients()`는 삭제된다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_poc_generation.py`의 `test_default_role_clients_requires_api_key_lazily`(`:255-259`)를 아래 3개로 교체한다. 파일 상단 import에 `from relationship_quest_chat.adapters.content.file_source import FileContentSource`를 추가한다.

```python
def _file_source() -> FileContentSource:
    return FileContentSource(REPO / "data")


def test_build_role_clients_reads_the_key_named_by_the_model_config(monkeypatch):
    """§9.6: 세 역할이 각자 모델 설정의 `apiKeyEnv`가 지목하는 변수를 읽는다.
    현행 세 설정은 모두 `GEMINI_API_KEY`이므로 그 변수 하나로 셋 다 구성된다."""

    monkeypatch.setattr(generation, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[tuple[str, str]] = []

    def _fake_build(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        seen.append((config.config_version, api_key))
        return NeverCalledClient()

    monkeypatch.setattr(generation, "build_author_client", _fake_build)

    clients = generation.build_role_clients(_file_source())

    assert isinstance(clients, generation.PocRoleClients)
    assert seen == [
        (generation.DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
        (generation.ASSESSOR_MODEL_CONFIG_VERSION, "test-key"),
        (generation.FINAL_DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
    ]


def test_build_role_clients_names_the_missing_variable(monkeypatch):
    """vendor를 콘텐츠만으로 갈아끼울 수 있게 되는 순간, 없는 키는 '어느 변수가
    없는지'를 말하며 실패해야 한다(§9.6)."""

    monkeypatch.setattr(generation, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        generation.build_role_clients(_file_source())


def test_build_role_clients_reads_the_environment_lazily(monkeypatch):
    """import는 환경을 건드리지 않는다 — 호출 시점에만 읽는다."""

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    importlib.reload(generation)  # 재import 자체가 예외를 던지지 않아야 한다
```

파일 상단 import에 `import importlib`를 추가한다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_generation.py -k build_role_clients -v`
Expected: FAIL — `TypeError: build_role_clients() takes 1 positional argument but ... 'source'` 계열. 정확히는 `AttributeError`/`TypeError` — 현행 `build_role_clients(api_key: str)`는 `FileContentSource`를 키 문자열로 받아 `LocalModelConfigRegistry`를 파일에서 읽는다.

- [ ] **Step 3: 최소 구현**

`generation.py:114-143`을 교체한다.

```python
def build_role_clients(source: ContentDefinitionSource) -> PocRoleClients:
    """세 역할 클라이언트를 콘텐츠 registry의 모델 설정으로 만든다.

    §9.6: revision 문자열은 코드 상수로 남고(quest는 모델을 소유하지 않는다) 본문만
    콘텐츠에서 온다. 키도 더 이상 `GEMINI_API_KEY` 하나가 아니다 — 각 설정의
    `apiKeyEnv`가 지목하는 변수를 읽으므로, 콘텐츠만으로 vendor를 갈아끼워도
    잘못된 키로 호출되지 않는다.

    `.env` 적재는 여기서(호출 시점에) 한다. import는 환경을 건드리지 않는다.
    """

    load_dotenv(_REPO_ROOT / ".env")
    return PocRoleClients(
        dialogue=_role_client(source, DIALOGUE_MODEL_CONFIG_VERSION),
        assessor=_role_client(source, ASSESSOR_MODEL_CONFIG_VERSION),
        final=_role_client(source, FINAL_DIALOGUE_MODEL_CONFIG_VERSION),
    )


def _role_client(
    source: ContentDefinitionSource, config_version: str
) -> StructuredAuthorClient:
    config = resolve_model_config(source, config_version)
    api_key = os.environ.get(config.api_key_env)
    if not api_key:
        raise RuntimeError(
            f"model config {config.config_version} requires environment variable "
            f"{config.api_key_env}; copy .env.example to .env and set it"
        )
    return build_author_client(config=config, api_key=api_key, langfuse_tracing=False)
```

import 정리: `LocalModelConfigRegistry` 제거, `from relationship_quest_chat.domain.content.resolvers import resolve_model_config`와 `from relationship_quest_chat.ports.content_registry import ContentDefinitionSource` 추가. `_REPO_ROOT`는 `.env` 경로용으로만 남는다.

- [ ] **Step 4: 앱 배선**

`app.py`의 import에서 `default_role_clients`를 지우고 `build_role_clients`를 넣는다. `_LazyPipelineFactory._ensure()`를 바꾼다.

```python
    def _ensure(self) -> PocPipelineFactory:
        if self._factory is None:
            self._factory = PocPipelineFactory(
                build_role_clients(self._content_source),
                content_source=self._content_source,
            )
        return self._factory
```

(`PocPipelineFactory`의 `content_source` 매개변수는 Task 6에서 추가한다. 이 스텝에서는 `_ensure`만 먼저 바꾸면 Task 6 전까지 `TypeError`가 나므로, **Task 6과 함께 통과시킨다** — 여기서는 `PocPipelineFactory(build_role_clients(self._content_source))`까지만 쓰고 Task 6에서 `content_source=`를 더한다.)

- [ ] **Step 5: 통과 확인**

Run: `uv run pytest tests/test_poc_generation.py tests/test_poc_app.py -v`
Expected: PASS

Run: `uv run pytest -q && uv run ruff check .`
Expected: PASS / All checks passed

- [ ] **Step 6: 커밋**

```bash
git add src/relationship_quest_chat/poc_api/generation.py src/relationship_quest_chat/poc_api/app.py tests/test_poc_generation.py
git commit -m "feat(poc): 모델 설정을 콘텐츠에서 해석하고 apiKeyEnv로 키를 배선"
```

---

### Task 6: quest 기반 서빙 배선 교체 — lazy 팩토리, pin 기록, `R5_CHARACTER_PINS` 삭제

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/generation.py:47-241`
- Modify: `src/relationship_quest_chat/poc_api/service.py:61-68`, `:352-444`, `:498-516`, `:1247-1294`
- Modify: `src/relationship_quest_chat/poc_api/app.py:52-91`, `:161-213`
- Modify: `tests/test_poc_live_generation.py:115-155`
- Modify: `tests/test_poc_generation.py:109-252`
- Modify: `tests/test_poc_api_service.py:136-140`
- Test: `tests/test_poc_quest_wiring.py`

**Interfaces:**
- Consumes: Task 1의 quest 자산, Task 3의 `NewRun.content_revisions`, Task 4의 `PocRunStore._content_source`, `domain.content.resolvers.{quest_for_character, resolve_persona_v5, resolve_relationship_profile, resolve_chapter_assets, chapter_assets_for_chapter}`, `domain.chapter.module_registry.chapter_module`
- Produces: `PocPipelineFactory(clients, *, content_source, user_profile_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME)`, `PocPipelineFactory.persona_for(persona_revision) -> PersonaSpecV5`, `PocPipelineFactory.make(*, persona_revision, profile_revision, chapter_id, assets, prior_archives) -> SplitModelPipeline`, `PocRunStore.create`가 기록하는 `content_revisions` 3키 — Task 7·10과 Phase 4의 `list_characters`가 의존한다.

- [ ] **Step 1: 실패 테스트 작성 (공용 픽스처 + 배선 계약)**

`tests/test_poc_quest_wiring.py`를 새로 만든다. 여기 정의하는 `DictContentSource`/`dict_source_from_data`는 Task 7·10이 import해서 재사용한다.

```python
"""quest 기반 서빙 배선 — pin 해석·기록·lazy 팩토리(§9.3, §9.5).

`DictContentSource`는 실 `data/` 트리를 **테스트 셋업 시점에** 한 번 읽어 메모리에
올린 콘텐츠 source다. 서빙 경로가 도는 동안에는 파일을 열지 않으므로
`test_serving_reads_no_files`(Task 10)가 이 위에서 성립하고, pointer만 바꿔 끼우면
publish 이후 상태를 코드 수정 없이 재현할 수 있다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.poc_api import generation
from relationship_quest_chat.poc_api.service import PocRunStore
from relationship_quest_chat.ports.content_registry import (
    UnknownContentPointer,
    UnknownContentRevision,
)
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"


class DictContentSource:
    """`ContentDefinitionSource` 프로토콜의 메모리 구현."""

    def __init__(
        self,
        definitions: dict[tuple[str, str], tuple[dict[str, Any], str]],
        pointers: dict[tuple[str, str], str],
    ) -> None:
        self._definitions = dict(definitions)
        self._pointers = dict(pointers)

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        try:
            payload, digest = self._definitions[(kind, revision)]
        except KeyError as error:
            raise UnknownContentRevision(f"{kind}/{revision}") from error
        return dict(payload), digest

    def pointer(self, kind: str, key: str) -> str:
        try:
            return self._pointers[(kind, key)]
        except KeyError as error:
            raise UnknownContentPointer(f"{kind}/{key}") from error

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                (key, revision)
                for (row_kind, key), revision in self._pointers.items()
                if row_kind == kind
            )
        )

    def with_definition(
        self, kind: str, revision: str, payload: dict[str, Any], digest: str
    ) -> "DictContentSource":
        return DictContentSource(
            {**self._definitions, (kind, revision): (payload, digest)}, self._pointers
        )

    def with_pointer(self, kind: str, key: str, revision: str) -> "DictContentSource":
        return DictContentSource(
            self._definitions, {**self._pointers, (kind, key): revision}
        )


def dict_source_from_data() -> DictContentSource:
    tree = load_data_tree(DATA)
    definitions = {
        (d.kind, d.revision): (d.payload, d.content_hash) for d in tree.definitions
    }
    pointers = {(kind, key): revision for kind, key, revision in tree.pointers}
    return DictContentSource(definitions, pointers)


def _store(factory: ScriptedPipelineFactory, source: DictContentSource) -> PocRunStore:
    return PocRunStore(pipeline_factory=factory, content_source=source)


def test_create_pins_every_resolved_content_revision() -> None:
    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)

    run = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")

    persisted = store._repository.load_run(run["runId"])
    assert dict(persisted.content_revisions) == {
        "quest": "han-seoyun-quest-v1",
        "relationship_profile": "han-seoyun-first-date-r1",
        "chapter_asset": "first-date-musical-context-v1",
    }


def test_create_passes_quest_revisions_to_the_factory() -> None:
    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)

    store.create(character_id="wang-dagyeong", chapter_id="SOME_DATE_YAJANG")

    assert factory.make_calls[0]["persona_revision"] == "wang-dagyeong-r1"
    assert factory.make_calls[0]["profile_revision"] == (
        "wang-dagyeong-some-date-yajang-r1"
    )
    assert factory.make_calls[0]["chapter_id"] == "SOME_DATE_YAJANG"
    assert factory.make_calls[0]["assets"].chapter_id == "SOME_DATE_YAJANG"


def test_unknown_character_is_not_found() -> None:
    source = dict_source_from_data()
    store = _store(ScriptedPipelineFactory(ScriptedPipeline()), source)

    with pytest.raises(KeyError, match="unknown characterId"):
        store.create(character_id="not-a-character", chapter_id="FIRST_MEETING_CAFE")


def test_chapter_outside_the_quest_is_a_bad_request() -> None:
    source = dict_source_from_data()
    quest, digest = source.raw("quest", "han-seoyun-quest-v1")
    trimmed = {
        **quest,
        "questRevision": "fixture-han-seoyun-quest-ch1-only",
        "chapters": quest["chapters"][:1],
    }
    source = source.with_definition(
        "quest", "fixture-han-seoyun-quest-ch1-only", trimmed, digest
    ).with_pointer("quest", "han-seoyun", "fixture-han-seoyun-quest-ch1-only")
    store = _store(ScriptedPipelineFactory(ScriptedPipeline()), source)

    with pytest.raises(ValueError, match="chapter is not in this character's quest"):
        store.create(character_id="han-seoyun", chapter_id="SOME_DATE_YAJANG")


def test_factory_resolves_personas_lazily_by_revision() -> None:
    """§9.5: 기동 시 캐릭터를 열거하지 않는다 — publish된 캐릭터가 프로세스
    수명 동안 안 보이는 결함이 여기서 막힌다."""

    source = dict_source_from_data()
    factory = generation.PocPipelineFactory(
        generation.PocRoleClients(
            dialogue=object(), assessor=object(), final=object()
        ),
        content_source=source,
    )

    assert factory.persona_for("han-seoyun-musical-r5").revision == "han-seoyun-musical-r5"
    assert factory.persona_for("wang-dagyeong-r1").revision == "wang-dagyeong-r1"
    with pytest.raises(UnknownContentRevision):
        factory.persona_for("no-such-persona-r9")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_quest_wiring.py -v`
Expected: FAIL — `TypeError: PocRunStore.__init__() ... ` 이전에 먼저 `AttributeError: 'ScriptedPipelineFactory' object has no attribute 'make_calls'` 형태의 dict 접근 실패, 그리고 `test_factory_resolves_personas_lazily_by_revision`은 `TypeError: PocPipelineFactory.__init__() got an unexpected keyword argument 'content_source'`.

- [ ] **Step 3: `generation.py` 재작성 — lazy 팩토리**

`generation.py:47-112`의 pin 상수·`PocCharacterPins`·`R5_CHARACTER_PINS`·`character_pins`를 전부 삭제하고, `PocPipelineFactory`를 아래로 바꾼다(모듈 docstring도 quest 기반으로 갱신).

```python
class PocPipelineFactory:
    """revision 키로 persona·관계 프로필을 **지연 해석**해 run 하나의
    `SplitModelPipeline`을 조립한다.

    §9.5: 캐릭터 목록을 생성 시점에 열거하지 않는다. 예전 구현은 `R5_CHARACTER_PINS`를
    순회해 모든 캐릭터를 미리 로드했고, `app.py`의 lazy 프록시가 그 인스턴스를 영구
    캐시했다 — 그 구조에서는 새로 publish된 캐릭터가 프로세스 수명 동안 절대 나타나지
    않는다. 여기서는 요청이 준 revision으로 그때그때 해석하고 revision 키로만 캐시한다
    (`content_definitions` 행이 불변이므로 무효화가 필요 없다).
    """

    def __init__(
        self,
        clients: PocRoleClients,
        *,
        content_source: ContentDefinitionSource,
        user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
    ) -> None:
        self._clients = clients
        self._source = content_source
        self._user_display_name = user_profile_display_name
        self._personas: dict[str, PersonaSpecV5] = {}
        self._profiles: dict[str, ChapterRelationshipProfileSpec] = {}
        # writer-spoken-register-username: POC는 언제나 r5 writer를 v2 register로
        # 컴파일한다. 컴파일러는 `contract.dialogue_policy_id`로 챕터를 내부 분기하므로
        # 인스턴스 하나를 모든 `make()`가 공유한다.
        self._compiler = SplitPromptCompiler(writer_register="v2")

    @property
    def user_display_name(self) -> str:
        return self._user_display_name

    def persona_for(self, persona_revision: str) -> PersonaSpecV5:
        persona = self._personas.get(persona_revision)
        if persona is None:
            persona = resolve_persona_v5(self._source, persona_revision)
            self._personas[persona_revision] = persona
        return persona

    def profile_for(self, profile_revision: str) -> ChapterRelationshipProfileSpec:
        profile = self._profiles.get(profile_revision)
        if profile is None:
            profile = resolve_relationship_profile(self._source, profile_revision)
            self._profiles[profile_revision] = profile
        return profile

    def make(
        self,
        *,
        persona_revision: str,
        profile_revision: str,
        chapter_id: str,
        assets: ChapterPromptAssets,
        prior_archives: tuple[ChapterDialogueArchive, ...],
    ) -> SplitModelPipeline:
        persona = self.persona_for(persona_revision)
        profile = self.profile_for(profile_revision)
        contract = chapter_module(chapter_id).contract_factory(assets=assets)
        # publish 시점에도 검증하지만(§6.2-2), 여기서도 한 번 더 본다 — pin이 가리키는
        # 조합이 실제로 이 계약과 맞는지가 프롬프트 조립 직전의 마지막 방어선이다.
        profile.validate_for(persona=persona, contract=contract)
        carryover_policy = (
            NO_CARRYOVER_EVALUATION_POLICY
            if not prior_archives
            else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        )
        return SplitModelPipeline(
            dialogue_client=self._clients.dialogue,
            assessor_client=self._clients.assessor,
            final_dialogue_client=self._clients.final,
            contract=contract,
            assets=assets,
            prompt_compiler=self._compiler,
            r5_context=R5SplitGenerationContext(
                persona=persona,
                relationship_profile=profile,
                prior_chapter_transcripts=prior_archives,
                carryover_policy=carryover_policy,
            ),
        )
```

import 정리: `LocalPersonaRegistry`·`LocalRelationshipProfileRegistry`·`load_chapter_assets`·`chapter_spec`·`Mapping`·`dataclass`(pins용) 제거, `chapter_module`·`resolve_persona_v5`·`resolve_relationship_profile` 추가. `_REPO_ROOT`는 `.env` 경로로만 남긴다.

- [ ] **Step 4: `service.py` create 재배선 + pin 기록**

`service.py:352-424`의 `create`를 바꾼다.

```python
    def create(
        self,
        *,
        character_id: str,
        chapter_id: str,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> dict[str, Any]:
        quest = self._quest(character_id)
        binding = self._binding(quest, chapter_id)
        module = chapter_module(chapter_id)
        assets, asset_revision = chapter_assets_for_chapter(
            self._content_source, chapter_id
        )
        # §9.3: 해석한 revision 전부를 run 행에 pin 한다. 이후 이 run의 모든 rehydration은
        # pointer가 아니라 이 pin을 읽으므로, publish로 pointer를 옮겨도 진행 중인 run이
        # 도중에 다른 persona·프로필·자산으로 바뀌지 않는다.
        revisions = {
            "quest": quest.quest_revision,
            "relationship_profile": binding.profile_revision,
            "chapter_asset": asset_revision,
        }

        if carryover_from_run_id is not None:
            quest_session_id, prior_archives = self._resolve_carryover(
                character_id, chapter_id, carryover_from_run_id, user_id=user_id
            )
        else:
            quest_session_id = f"quest_{uuid.uuid4().hex[:12]}"
            prior_archives = ()

        resolved_meeting_context = _resolve_meeting_context(chapter_id, meeting_context)
        persona = self._pipeline_factory.persona_for(quest.persona_revision)
        pipeline = self._pipeline_for(
            character_id=character_id,
            chapter_id=chapter_id,
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            assets=assets,
            asset_revision=asset_revision,
            prior_archives=prior_archives,
        )

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        snapshot = self._runtime.start(
            run_id,
            contract=module.contract_factory(assets=assets),
            initial_state=module.initial_state,
            assets=assets,
        )
        new_run = NewRun(
            run_id=run_id,
            user_id=user_id,
            quest_session_id=quest_session_id,
            new_quest_session=carryover_from_run_id is None,
            character_id=character_id,
            chapter_id=chapter_id,
            meeting_context=(
                resolved_meeting_context.value
                if resolved_meeting_context is not None
                else None
            ),
            carryover_from_run_id=carryover_from_run_id,
            persona_revision=quest.persona_revision,
            prompt_versions=_prompt_version_pins(snapshot.contract),
            model_configs=POC_MODEL_CONFIGS,
            content_revisions=revisions,
        )
```

(이하 `try: self._repository.create_run(...)` 이후는 그대로 둔다.)

같은 파일에 해석 헬퍼 2개를 `_pipeline_for` 위에 추가한다.

```python
    def _quest(self, character_id: str) -> QuestSpec:
        """이 캐릭터의 현재 quest. 없으면 404다(존재하지 않는 캐릭터)."""

        try:
            return quest_for_character(self._content_source, character_id)
        except ContentSourceError as exc:
            raise KeyError(f"unknown characterId: {character_id}") from exc

    @staticmethod
    def _binding(quest: QuestSpec, chapter_id: str) -> QuestChapterBinding:
        chapter_module(chapter_id)  # 알 수 없는 chapterId는 ValueError → 400
        try:
            return quest.binding_for(chapter_id)
        except QuestSpecError as exc:
            raise ValueError(
                f"chapter is not in this character's quest: {chapter_id}"
            ) from exc
```

`carryover_options`(`:515-516`)의 두 줄을 바꾼다.

```python
        quest = self._quest(character_id)  # 알 수 없는 characterId는 KeyError → 404
        self._binding(quest, chapter_id)   # quest 밖 chapterId는 ValueError → 400
```

- [ ] **Step 5: `_pipeline_for`와 `_rehydrate` 갱신**

`service.py:426-444`를 바꾼다(캐시 키는 이 태스크에서 그대로 두고 Task 7이 고친다).

```python
    def _pipeline_for(
        self,
        *,
        character_id: str,
        chapter_id: str,
        persona_revision: str,
        profile_revision: str,
        assets: ChapterPromptAssets,
        asset_revision: str,
        prior_archives: tuple[ChapterDialogueArchive, ...],
    ) -> SplitModelPipeline:
        key = (character_id, chapter_id, tuple(_archive_digest(a) for a in prior_archives))
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            pipeline = self._pipeline_factory.make(
                persona_revision=persona_revision,
                profile_revision=profile_revision,
                chapter_id=chapter_id,
                assets=assets,
                prior_archives=prior_archives,
            )
            self._pipelines[key] = pipeline
        return pipeline
```

`_rehydrate`(`:1247-1294`)에서 pin을 읽어 해석한다.

```python
        character_id = persisted.character_id
        pins = dict(persisted.content_revisions)
        quest = self._quest(character_id)
        # pin이 권위다. 비어 있는 행(0002 이전)만 현행 quest/pointer로 폴백한다.
        persona_revision = persisted.persona_revision or quest.persona_revision
        profile_revision = pins.get("relationship_profile") or quest.binding_for(
            persisted.chapter_id
        ).profile_revision
        asset_revision = pins.get("chapter_asset")
        if asset_revision:
            assets = resolve_chapter_assets(self._content_source, asset_revision)
        else:
            assets, asset_revision = chapter_assets_for_chapter(
                self._content_source, persisted.chapter_id
            )
        return RunRecord(
            ...
            pipeline=self._pipeline_for(
                character_id=character_id,
                chapter_id=persisted.chapter_id,
                persona_revision=persona_revision,
                profile_revision=profile_revision,
                assets=assets,
                asset_revision=asset_revision,
                prior_archives=prior_archives,
            ),
            persona=self._pipeline_factory.persona_for(persona_revision),
            ...
        )
```

`PersistedRun`에 `persona_revision`이 없으므로, **Task 3에서 추가한 `content_revisions`에 persona를 넣지 않는 대신** `_rehydrate`는 `pins.get("quest")`로 해석한 quest의 `persona_revision`을 쓴다. 즉 위 두 줄을 다음으로 바꾼다.

```python
        pinned_quest_revision = pins.get("quest")
        quest = (
            resolve_quest(self._content_source, pinned_quest_revision)
            if pinned_quest_revision
            else self._quest(character_id)
        )
        persona_revision = quest.persona_revision
```

`service.py` import 블록(`:61-68`)을 갱신한다 — `chapter_spec` 유지(`_dto`가 계속 쓴다), `character_pins` 삭제, 다음을 추가한다.

```python
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.content.resolvers import (
    chapter_assets_for_chapter,
    quest_for_character,
    resolve_chapter_assets,
    resolve_quest,
)
from relationship_quest_chat.domain.quest.models import (
    QuestChapterBinding,
    QuestSpec,
    QuestSpecError,
)
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)
```

- [ ] **Step 6: `app.py` — 404 매핑과 lazy 프록시 시그니처**

`_LazyPipelineFactory`(`:52-91`)에서 `persona` 프로퍼티를 삭제하고 두 메서드를 새 시그니처로 바꾼다.

```python
    def persona_for(self, persona_revision: str):
        return self._ensure().persona_for(persona_revision)

    def make(self, **kwargs) -> SplitModelPipeline:
        return self._ensure().make(**kwargs)
```

`create_run` 라우트(`:161-192`)와 `carryover_options` 라우트(`:195-212`)에 404 분기를 **ValueError 분기보다 먼저** 넣는다.

```python
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "CHARACTER_NOT_FOUND",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc
```

- [ ] **Step 7: 테스트 더블 갱신 (`ScriptedPipelineFactory`)**

`tests/test_poc_live_generation.py:115-155`를 바꾼다.

```python
class ScriptedPipelineFactory:
    """`PocPipelineFactory`-shaped test double (quest 배선 이후 시그니처).

    `make()`는 키워드 전용이며 호출 인자를 `make_calls`에 dict로 그대로 기록한다 —
    서빙이 quest에서 유도한 revision을 팩토리에 넘겼는지를 테스트가 직접 본다.
    `persona_for`는 이제 characterId가 아니라 **persona revision**으로 조회한다.
    """

    def __init__(
        self,
        pipeline: ScriptedPipeline | None = None,
        *,
        by_chapter: dict[str, ScriptedPipeline] | None = None,
        persona: object = "STUB_PERSONA",
        user_display_name: object = None,
        personas_by_revision: dict[str, object] | None = None,
    ) -> None:
        self.persona = persona
        self.user_display_name = user_display_name
        self._personas_by_revision = dict(personas_by_revision or {})
        self._default_pipeline = pipeline
        self._by_chapter = by_chapter or {}
        self.make_calls: list[dict] = []

    def persona_for(self, persona_revision: str):
        return self._personas_by_revision.get(persona_revision, self.persona)

    def make(
        self,
        *,
        persona_revision: str,
        profile_revision: str,
        chapter_id: str,
        assets,
        prior_archives: tuple,
    ):
        self.make_calls.append(
            {
                "persona_revision": persona_revision,
                "profile_revision": profile_revision,
                "chapter_id": chapter_id,
                "assets": assets,
                "prior_archives": prior_archives,
            }
        )
        if chapter_id in self._by_chapter:
            return self._by_chapter[chapter_id]
        if self._default_pipeline is None:
            raise AssertionError(f"no scripted pipeline registered for {chapter_id}")
        return self._default_pipeline
```

`tests/test_poc_api_service.py:110-120`의 `personas_by_character={"wang-dagyeong": "WANG_PERSONA"}`를
`personas_by_revision={"wang-dagyeong-r1": "WANG_PERSONA"}`로 바꾼다. 그리고 다음 두 곳은
**조건부가 아니라 반드시** 고쳐야 한다(새 더블이 `make_calls`에 dict를 기록하므로 튜플 비교가
그대로면 반드시 실패한다).

- `:129-132`의 `assert factory.make_calls == [("han-seoyun", "FIRST_MEETING_CAFE", ()), …]`
  튜플 비교를 dict 키 비교로 바꾼다:

```python
    assert [call["chapter_id"] for call in factory.make_calls] == ["FIRST_MEETING_CAFE"]
    assert factory.make_calls[0]["persona_revision"] == "han-seoyun-musical-r5"
```

- `:135-139`의 `test_create_rejects_unknown_character_before_pipeline_selection`은 기대 예외를
  `ValueError`에서 `KeyError`로 바꾼다(테스트 이름은 유지 — 의미가 그대로다).

- [ ] **Step 8: 기존 테스트 갱신**

먼저 새 시그니처로 깨지는 파일을 전부 찾는다 — 이 목록을 빠뜨리면 수집 단계부터 실패한다.

```bash
grep -rn "PocPipelineFactory(\|persona_for(\|\.make(" tests/ src/relationship_quest_chat/chat_worker/
```

Expected: 최소 `tests/test_poc_generation.py`(생성자 9곳), `tests/test_poc_api_service.py`,
`tests/test_poc_live_play_acceptance.py:115`, `src/relationship_quest_chat/chat_worker/loop.py:297,352`,
`src/relationship_quest_chat/chat_worker/__main__.py:71`. **chat_worker 2개 파일은 Task 6b가
맡는다** — 이 스텝에서는 tests만 고치고, 워커는 Task 6b를 끝낸 뒤에 전체 게이트를 본다.

`tests/test_poc_live_play_acceptance.py:115`의 조립 헬퍼를 고친다:

```python
    return (
        PocPipelineFactory(clients, content_source=FileContentSource(REPO / "data")),
        clients,
    )
```

같은 파일에서 `persona_for(...)`/`make(...)` 호출이 있으면 revision·키워드 형태로 함께 고친다
(`persona_for("han-seoyun-musical-r5")`, `make(persona_revision=…, profile_revision=…,
chapter_id=…, assets=…, prior_archives=…)`).

`tests/test_poc_generation.py`의 팩토리 사용 테스트(`:109-252`)를 새 시그니처로 고친다. 대표 3개:

```python
def _factory() -> generation.PocPipelineFactory:
    return generation.PocPipelineFactory(
        _never_called_clients(), content_source=FileContentSource(REPO / "data")
    )


def test_factory_builds_pipeline_for_each_chapter():
    factory = _factory()
    quest = quest_for_character(FileContentSource(REPO / "data"), "han-seoyun")
    for binding in quest.chapters:
        assets, _ = chapter_assets_for_chapter(
            FileContentSource(REPO / "data"), binding.chapter_id
        )
        pipeline = factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            chapter_id=binding.chapter_id,
            assets=assets,
            prior_archives=(),
        )
        assert isinstance(pipeline, SplitModelPipeline)
        assert pipeline.contract.chapter_id == binding.chapter_id


def test_factory_builds_wang_pipeline_with_exact_persona_and_valid_profiles():
    source = FileContentSource(REPO / "data")
    factory = _factory()
    quest = quest_for_character(source, "wang-dagyeong")

    assert factory.persona_for(quest.persona_revision).revision == "wang-dagyeong-r1"
    for binding in quest.chapters:
        assets, _ = chapter_assets_for_chapter(source, binding.chapter_id)
        pipeline = factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            chapter_id=binding.chapter_id,
            assets=assets,
            prior_archives=(),
        )
        assert pipeline.r5_context is not None
        assert pipeline.r5_context.persona.revision == quest.persona_revision
        assert pipeline.r5_context.relationship_profile.revision == (
            binding.profile_revision
        )


def test_factory_rejects_unknown_persona_revision():
    with pytest.raises(UnknownContentRevision):
        _factory().persona_for("not-a-persona")
```

`test_carryover_pipeline_accepts_matching_chain` / `test_carryover_pipeline_rejects_wrong_chain` / `test_memoryless_pipeline_forbids_archives`도 같은 방식으로 키워드 호출과 quest 유도 revision으로 바꾼다. `test_profile_revision_map_matches_evaluation_arm`(`:248-252`)은 **Task 9에서** 교체하므로 이 태스크에서는 `generation.R5_CHAPTER_PROFILE_REVISIONS` 참조를 quest 값으로 임시 대체하지 말고 `pytest.mark.xfail` 없이 **삭제 후 Task 9에서 새 이름으로 재작성**한다.

`tests/test_poc_api_service.py:136-140`을 바꾼다.

```python
def test_create_rejects_unknown_character() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    with pytest.raises(KeyError, match="unknown characterId"):
        store.create(character_id="not-a-character", chapter_id="FIRST_MEETING_CAFE")
```

- [ ] **Step 9: 통과 확인**

Run: `uv run pytest tests/test_poc_quest_wiring.py -v`
Expected: PASS (5 passed)

Run: `uv run pytest -q && uv run ruff check .`
Expected: PASS / All checks passed

Run: `grep -rn --include="*.py" "R5_CHARACTER_PINS\|PocCharacterPins\|character_pins\|R5_CHAPTER_PROFILE_REVISIONS" src/relationship_quest_chat/poc_api`
Expected: 출력 없음

- [ ] **Step 10: 커밋**

```bash
git add src/relationship_quest_chat/poc_api tests
git commit -m "feat(poc): 캐릭터 pin dict를 quest 해석으로 교체하고 팩토리를 lazy화"
```

---

### Task 6b: `chat_worker`를 quest 배선에 맞춘다

**Files:**
- Modify: `src/relationship_quest_chat/chat_worker/__main__.py:27-28`, `:71`
- Modify: `src/relationship_quest_chat/chat_worker/loop.py:55`, `:297`, `:345-355`
- Test: `tests/test_chat_worker.py`

**Interfaces:**
- Consumes: `PocPipelineFactory(clients, *, content_source)`, `persona_for(persona_revision)`, `make(*, persona_revision, profile_revision, chapter_id, assets, prior_archives)` (Task 6), `PersistedRun.content_revisions` (Task 3), `quest_for_character`/`chapter_assets_for_chapter`/`resolve_*` (Phase 2), `build_role_clients(source)` (Task 5)
- Produces: enqueue 모드 워커가 서빙과 **같은 pin 규약**으로 assessment를 생성한다 — 이것이 없으면 §14-5(pointer 이동 불변식)와 D1(파일 미접근)이 워커 경로에서만 깨진다.

enqueue 모드에서 assessment를 실제로 만드는 것은 API가 아니라 이 워커다. 워커가 같은 팩토리
API를 쓰므로 Task 6의 시그니처 변경이 그대로 파급된다 — 실측: `__main__.py:71`은
`PocPipelineFactory(default_role_clients())`, `loop.py:297`은
`persona_for(persisted.character_id)`, `loop.py:352`는 `make(persisted.character_id,
persisted.chapter_id, archives)`(위치 인자 3개)다.

- [ ] **Step 1: 실패 확인 (선행 태스크가 이미 깨뜨려 놓았다)**

Run: `uv run pytest tests/test_chat_worker.py -q`

Expected: FAIL — `TypeError: PocPipelineFactory.__init__() missing 1 required keyword-only argument: 'content_source'` 또는 `make() takes 1 positional argument but 4 were given`

- [ ] **Step 2: `__main__.py` 배선 교체**

`:27-28`의 import에 `build_role_clients`를 추가하고 `default_role_clients`를 뺀다. `:71` 교체:

```python
        repository = PostgresSplitRunRepository.from_environment()
        content_source = PostgresContentSource(repository.engine)
        # 콘텐츠 본문(모델 설정 포함)은 DB에서 온다(설계 D1). 각 설정의 `apiKeyEnv`가
        # 지목하는 환경변수를 `build_role_clients`가 읽으므로, 키가 없으면 여기서
        # 변수명을 포함한 메시지와 함께 죽는다(API의 503 PROVIDER_UNCONFIGURED와 같은 원인).
        pipeline_factory = PocPipelineFactory(
            build_role_clients(content_source), content_source=content_source
        )
```

`PostgresSplitRunRepository`가 engine을 공개하지 않으면 `engine` property를 추가한다(한 줄).

- [ ] **Step 3: `loop.py`의 pin 해석 교체**

`:297` 교체 — persona를 캐릭터가 아니라 **run이 pin한 revision**으로 해석한다:

```python
            persona=self._pipeline_factory.persona_for(self._persona_revision(persisted)),
```

`_pipeline_for`(`:345-355`) 교체 — 캐시 키와 `make` 호출 모두 revision 기반으로 바꾼다:

```python
    def _pipeline_for(
        self, persisted: PersistedRun, archives: tuple[ChapterDialogueArchive, ...]
    ) -> SplitModelPipeline:
        pins = self._pins(persisted)
        assets = resolve_chapter_assets(self._content_source, pins["chapter_asset"])
        key = (
            self._persona_revision(persisted),
            pins["relationship_profile"],
            pins["chapter_asset"],
            persisted.chapter_id,
            tuple(f"{a.run_id}:{a.chapter_id}:{len(a.messages)}" for a in archives),
        )
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            pipeline = self._pipeline_factory.make(
                persona_revision=self._persona_revision(persisted),
                profile_revision=pins["relationship_profile"],
                chapter_id=persisted.chapter_id,
                assets=assets,
                prior_archives=archives,
            )
            self._pipelines[key] = pipeline
        return pipeline

    def _pins(self, persisted: PersistedRun) -> dict[str, str]:
        """run이 pin한 콘텐츠 revision. 0002 이전 run(NULL)은 현행 pointer로 해석한다(§9.3)."""

        if persisted.content_revisions:
            return dict(persisted.content_revisions)
        quest = quest_for_character(self._content_source, persisted.character_id)
        _, asset_revision = chapter_assets_for_chapter(
            self._content_source, persisted.chapter_id
        )
        return {
            "quest": quest.quest_revision,
            "relationship_profile": quest.binding_for(persisted.chapter_id).profile_revision,
            "chapter_asset": asset_revision,
        }

    def _persona_revision(self, persisted: PersistedRun) -> str:
        pins = self._pins(persisted)
        return resolve_quest(self._content_source, pins["quest"]).persona_revision
```

`AssessmentWorker.__init__`(`:109` 부근)에 `content_source: ContentDefinitionSource` 키워드를
추가하고 `self._content_source`에 담는다. 필요한 import(`resolve_chapter_assets`,
`resolve_quest`, `quest_for_character`, `chapter_assets_for_chapter`,
`ContentDefinitionSource`)를 파일 상단에 넣는다.

- [ ] **Step 4: 워커 테스트 갱신**

`tests/test_chat_worker.py`에서 `AssessmentWorker(...)`를 만드는 모든 곳에
`content_source=FileContentSource(REPO / "data")`를 추가하고, 스크립트 더블 팩토리가
`persona_for(revision)`·키워드 `make(...)`를 받도록 고친다(Task 6에서 만든
`ScriptedPipelineFactory`와 같은 모양으로 맞춘다).

- [ ] **Step 5: pointer 이동 불변식을 워커에서도 고정**

`tests/test_chat_worker.py` 끝에 추가:

```python
def test_worker_uses_the_pinned_revisions_not_the_current_pointer() -> None:
    """§14-5 — pointer가 옮겨져도 진행 중 run의 assessment는 pin된 프로필로 만든다."""

    factory = ScriptedPipelineFactory()
    persisted = _persisted_run(
        content_revisions={
            "quest": "han-seoyun-quest-v1",
            "relationship_profile": "han-seoyun-first-meeting-r1",
            "chapter_asset": "first-meeting-cafe-context-v2",
        }
    )
    worker = AssessmentWorker(
        repository=_repository_with(persisted),
        pipeline_factory=factory,
        config=WorkerConfig(),
        content_source=FileContentSource(REPO / "data"),
    )

    worker.run_once()

    assert factory.make_calls[0]["profile_revision"] == "han-seoyun-first-meeting-r1"
```

`_persisted_run`/`_repository_with`는 이 파일에 이미 있는 헬퍼를 쓴다(없으면 기존 테스트가
쓰는 조립 코드를 헬퍼로 뽑아 재사용한다).

- [ ] **Step 6: 통과 확인**

Run: `uv run pytest tests/test_chat_worker.py -q`
Expected: PASS (기존 전량 + 신규 1건)

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 7: 커밋**

```bash
git add src/relationship_quest_chat/chat_worker/ tests/test_chat_worker.py
git commit -m "refactor(worker): resolve content by run pins instead of characterId"
```

---

### Task 7: 파이프라인 캐시 키에 세 revision 포함 — pointer 이동 불변식

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py:426-444`(`_pipeline_for`), `:343`(`self._pipelines` 타입 주석)
- Test: `tests/test_poc_quest_wiring.py`

**Interfaces:**
- Consumes: Task 6의 `_pipeline_for(*, character_id, chapter_id, persona_revision, profile_revision, assets, asset_revision, prior_archives)`, `DictContentSource.with_definition/with_pointer`
- Produces: 캐시 키 `(character_id, chapter_id, persona_revision, profile_revision, asset_revision, archive digests)` — §14-5의 "pointer 이동이 진행 중 run에 영향을 주면 안 된다" 보증의 나머지 절반.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_poc_quest_wiring.py`에 추가한다.

```python
def _quest_v2_source(source: DictContentSource) -> DictContentSource:
    """한서윤 quest의 ch1 프로필만 픽스처 revision으로 바꾼 v2를 발행하고
    pointer를 옮긴다 — publish 한 번을 그대로 재현한 단일 변수다."""

    profile, profile_digest = source.raw(
        "relationship_profile", "han-seoyun-first-meeting-r1"
    )
    fixture_profile = {**profile, "revision": "fixture-han-seoyun-first-meeting-r2"}
    quest, quest_digest = source.raw("quest", "han-seoyun-quest-v1")
    fixture_quest = {
        **quest,
        "questRevision": "fixture-han-seoyun-quest-v2",
        "chapters": [
            {
                "chapterId": "FIRST_MEETING_CAFE",
                "profileRevision": "fixture-han-seoyun-first-meeting-r2",
            },
            *quest["chapters"][1:],
        ],
    }
    return (
        source.with_definition(
            "relationship_profile",
            "fixture-han-seoyun-first-meeting-r2",
            fixture_profile,
            profile_digest,
        )
        .with_definition(
            "quest", "fixture-han-seoyun-quest-v2", fixture_quest, quest_digest
        )
        .with_pointer("quest", "han-seoyun", "fixture-han-seoyun-quest-v2")
    )


def test_pointer_move_gives_the_next_run_a_new_pipeline() -> None:
    """pin이 권위이려면 파이프라인 캐시 키도 revision을 봐야 한다(§9.3 마지막 문단).
    캐시 키가 (character, chapter, 계보)뿐이면 pointer를 옮긴 뒤 만든 run이
    앞선 run의 파이프라인을 그대로 물려받아 pin이 무력화된다."""

    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)
    store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    store._content_source = _quest_v2_source(source)
    store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    assert [call["profile_revision"] for call in factory.make_calls] == [
        "han-seoyun-first-meeting-r1",
        "fixture-han-seoyun-first-meeting-r2",
    ]


def test_pinned_run_keeps_its_pipeline_after_the_pointer_moves() -> None:
    """반대 방향 — 이미 만들어진 run은 pointer가 옮겨져도 자기 pin으로 재수화된다."""

    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    store._content_source = _quest_v2_source(source)
    store._runs.clear()          # 프로세스 재시작과 같은 조건 — 캐시 없이 재수화한다
    store._pipelines.clear()
    store.get(run["runId"])

    assert factory.make_calls[-1]["profile_revision"] == "han-seoyun-first-meeting-r1"
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_quest_wiring.py -k pointer -v`
Expected: FAIL — `test_pointer_move_gives_the_next_run_a_new_pipeline`이 `assert ['han-seoyun-first-meeting-r1'] == [...]` (make가 한 번만 호출됨)로 실패

- [ ] **Step 3: 최소 구현**

`service.py:343`의 캐시 타입 주석과 `_pipeline_for`의 키를 바꾼다.

```python
        # 키에 세 revision이 들어간다(§9.3): pointer 이동 전후에 만들어진 두 run이
        # 같은 파이프라인을 공유하면 run 행의 pin이 무력화된다.
        self._pipelines: dict[
            tuple[str, str, str, str, str, tuple[str, ...]], SplitModelPipeline
        ] = {}
```

```python
        key = (
            character_id,
            chapter_id,
            persona_revision,
            profile_revision,
            asset_revision,
            tuple(_archive_digest(a) for a in prior_archives),
        )
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_poc_quest_wiring.py -v`
Expected: PASS (7 passed)

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/poc_api/service.py tests/test_poc_quest_wiring.py
git commit -m "fix(poc): 파이프라인 캐시 키에 세 콘텐츠 revision을 포함"
```

---

### Task 8: carryover 선행 검증을 quest 순서에서 유도

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py:446-474`(`_resolve_carryover`)
- Modify: `src/relationship_quest_chat/domain/chapter/transcript.py:102-110`(deprecated 표시)
- Test: `tests/test_quest_assets.py`, `tests/test_poc_carryover_lineage.py`

**Interfaces:**
- Consumes: `QuestSpec.predecessors(chapter_id) -> tuple[str, ...]`, Task 6의 `PocRunStore._quest`
- Produces: `_resolve_carryover`가 글로벌 테이블 대신 quest 배열 순서를 읽는다. `required_predecessor_chapter_ids`는 평가·레거시 전용으로 남는다(새 호출 사이트 금지).

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_quest_assets.py`에 동등성 테스트를 추가한다.

```python
def test_quest_sequences_agree_with_the_legacy_predecessor_table() -> None:
    """§9.4: 선행 정본이 두 곳으로 갈라지지 않게 못 박는다.

    `_REQUIRED_PREDECESSOR_CHAPTER_IDS`는 평가·레거시 호출자를 위해 남지만, 현행
    두 quest에서 유도한 선행 목록과 **반드시** 같아야 한다. 새 챕터를 quest에만
    끼워 넣고 이 테이블을 잊으면 여기서 걸린다.
    """

    from relationship_quest_chat.domain.chapter.transcript import (
        required_predecessor_chapter_ids,
    )

    for quest in list_quests(_source()):
        for binding in quest.chapters:
            assert quest.predecessors(binding.chapter_id) == (
                required_predecessor_chapter_ids(binding.chapter_id)
            ), (quest.character_id, binding.chapter_id)
```

`tests/test_poc_carryover_lineage.py` 끝에 quest 순서 유도 테스트를 추가한다(파일 상단에 `from tests.test_poc_quest_wiring import dict_source_from_data` 추가).

```python
def test_carryover_requirements_come_from_the_quest_sequence() -> None:
    """ch2 carryover 요구는 quest 배열의 앞쪽 전부다 — 글로벌 테이블이 아니라."""

    source = dict_source_from_data()
    quest, digest = source.raw("quest", "han-seoyun-quest-v1")
    # ch1을 뺀 quest: ch2가 시퀀스의 첫 항목이 되므로 선행이 없어져야 한다.
    trimmed = {
        **quest,
        "questRevision": "fixture-han-seoyun-quest-ch2-first",
        "chapters": quest["chapters"][1:],
    }
    source = source.with_definition(
        "quest", "fixture-han-seoyun-quest-ch2-first", trimmed, digest
    ).with_pointer("quest", "han-seoyun", "fixture-han-seoyun-quest-ch2-first")
    store = PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()),
        content_source=source,
    )

    with pytest.raises(ValueError, match="this chapter does not accept carryover"):
        store._resolve_carryover(
            "han-seoyun", "FIRST_DATE_MUSICAL", "run_whatever"
        )
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_carryover_lineage.py::test_carryover_requirements_come_from_the_quest_sequence -v`
Expected: FAIL — `Failed: DID NOT RAISE <class 'ValueError'>` 이후 `ValueError: carryover run not found` (글로벌 테이블이 여전히 `("FIRST_MEETING_CAFE",)`를 돌려줘 선행 검사를 통과시킨다)

- [ ] **Step 3: 최소 구현**

`service.py:446-467`의 앞부분을 바꾼다.

```python
    def _resolve_carryover(
        self,
        character_id: str,
        chapter_id: str,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> tuple[str, tuple[ChapterDialogueArchive, ...]]:
        # §9.4: 선행 목록의 출처는 이 캐릭터의 quest 배열이다. 글로벌
        # `_REQUIRED_PREDECESSOR_CHAPTER_IDS`는 평가·레거시 호출자 전용으로 남기고
        # 서빙에서는 읽지 않는다 — 캐릭터마다 시퀀스가 달라질 수 있기 때문이다.
        quest = self._quest(character_id)
        required = self._binding(quest, chapter_id) and quest.predecessors(chapter_id)
        if not required:
            raise ValueError("this chapter does not accept carryover")
```

`transcript.py:102-110`의 docstring을 갱신한다(동작은 그대로).

```python
def required_predecessor_chapter_ids(chapter_id: str) -> tuple[str, ...]:
    """Return the canonical completed chapters required before ``chapter_id``.

    **Deprecated for serving.** 선행 시퀀스의 정본은 캐릭터별 quest 자산의
    `chapters` 배열이며(`QuestSpec.predecessors`), 서빙 경로는 그쪽만 읽는다. 이
    글로벌 테이블은 평가 러너·레거시 결합형 경로 호환을 위해 남아 있다 — 새 호출
    사이트를 만들지 않는다. 두 정본의 일치는
    `tests/test_quest_assets.py::test_quest_sequences_agree_with_the_legacy_predecessor_table`
    이 고정한다.
    """
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_poc_carryover_lineage.py tests/test_quest_assets.py tests/test_cross_chapter_carryover.py -v`
Expected: PASS

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/poc_api/service.py src/relationship_quest_chat/domain/chapter/transcript.py tests
git commit -m "feat(poc): carryover 선행 검증을 quest 시퀀스에서 유도"
```

---

### Task 9: 평가 arm의 프로필·persona pin을 quest 자산에서 유도

**Files:**
- Modify: `src/relationship_quest_chat/evaluation/cli.py:969-973`, `:1240-1246`
- Test: `tests/test_poc_generation.py`

**Interfaces:**
- Consumes: `FileContentSource`(D6 — 평가는 파일 adapter), `quest_for_character(source, "han-seoyun")`
- Produces: 평가 arm과 서빙 arm이 **같은 quest JSON 하나**를 정본으로 읽는다. `_R5_CHAPTER_PROFILE_REVISIONS` dict는 삭제된다.

- [ ] **Step 1: 실패 테스트 작성**

Task 6에서 지운 `test_profile_revision_map_matches_evaluation_arm` 자리에 새 테스트를 넣는다(`tests/test_poc_generation.py`).

```python
def test_evaluation_arm_pins_come_from_the_quest_asset():
    """§9.5: 서빙 arm과 평가 arm의 pin 일치 보증을 잃지 않는다.

    dict 두 개를 서로 비교하던 옛 테스트를 대체한다 — 이제 정본이 quest JSON
    하나이므로, 평가 arm이 실제로 그 값을 쓰는지를 직접 본다. 보증은 오히려 강해진다.
    """

    quest = quest_for_character(FileContentSource(REPO / "data"), "han-seoyun")

    for binding in quest.chapters:
        context = evaluation_cli._r5_chapter_arm_context(
            project_root=REPO,
            chapter_id=binding.chapter_id,
            model_config_versions=evaluation_cli._SHARED_MODEL_CONFIG_VERSIONS,
        )
        assert context.persona.revision == quest.persona_revision
        assert (
            context.r5_generation_context.relationship_profile.revision
            == binding.profile_revision
        )


def test_evaluation_cli_no_longer_owns_a_profile_revision_table():
    assert not hasattr(evaluation_cli, "_R5_CHAPTER_PROFILE_REVISIONS")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_generation.py -k evaluation_arm -v`
Expected: FAIL — `test_evaluation_cli_no_longer_owns_a_profile_revision_table`이 `assert not True`로 실패

- [ ] **Step 3: 최소 구현**

`evaluation/cli.py:969-973`의 dict를 삭제하고 그 자리에 상수와 헬퍼를 넣는다.

```python
# 평가 arm의 persona·프로필 pin은 서빙과 같은 quest 자산에서 온다(§9.5). D6에 따라
# 평가는 파일 adapter를 쓰므로 DB 의존이 생기지 않는다.
R5_QUEST_CHARACTER_ID = "han-seoyun"


def _r5_quest(project_root: Path) -> QuestSpec:
    return quest_for_character(FileContentSource(project_root / "data"), R5_QUEST_CHARACTER_ID)
```

`:1240-1246`을 바꾼다.

```python
    quest = _r5_quest(project_root)
    persona = LocalPersonaRegistry(project_root / "data" / "personas").resolve(
        quest.persona_revision
    )
    profile = LocalRelationshipProfileRegistry(
        project_root / "data" / "relationship_profiles"
    ).resolve(quest.binding_for(chapter_id).profile_revision)
```

파일 상단 import에 `FileContentSource`, `quest_for_character`, `QuestSpec`를 추가한다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_poc_generation.py tests/test_evaluation_cli.py tests/test_r5_evaluation_cli.py -v`
Expected: PASS

Run: `uv run pytest -q && uv run ruff check .`
Expected: PASS / All checks passed

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/evaluation/cli.py tests/test_poc_generation.py
git commit -m "refactor(evaluation): r5 arm pin을 quest 자산에서 유도"
```

---

### Task 10: `test_serving_reads_no_files` — 서빙 경로의 파일 미접근 실증

**Files:**
- Test: `tests/test_poc_quest_wiring.py`

**Interfaces:**
- Consumes: Task 4의 `PocRunStore(content_source=)`와 콘텐츠 source를 물린 in-memory 저장소, Task 5의 `build_role_clients(source)`, Task 6의 lazy 팩토리, `adapters.llm.stub.StubStructuredAuthorClient`
- Produces: D1(§9.2)의 기계적 증명 — publish 대상 5개 kind 중 어느 것도 서빙 중 파일에서 읽히지 않는다. `LocalPromptRegistry`는 D1 범위 밖이라 제외한다.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_poc_quest_wiring.py` 끝에 추가한다. 상단 import에 다음을 더한다.

```python
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application import split_generation, split_runtime
from relationship_quest_chat.domain.chapter import contract as contract_module
from relationship_quest_chat.domain.chapter import template_assets
from relationship_quest_chat.domain.model_config import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting import split as split_prompting
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    LocalRelationshipProfileRegistry,
)
```

```python
_DIALOGUE_PAYLOAD = {
    "schemaVersion": "character-dialogue-v1",
    "dialogue": "안녕하세요. 저도 이 카페는 처음이에요.",
}
_ASSESSMENT_PAYLOAD = {
    "schemaVersion": "turn-assessment-v1",
    "impacts": [
        {
            "axis": "FAMILIARITY",
            "direction": "UP",
            "magnitude": "SMALL",
            "reasonCode": "RESPECTFUL_CURIOSITY",
            "evidence": "오늘 날씨가 좋네요",
        }
    ],
    "flagCandidates": [],
    "blockerCandidates": [],
    "topicEventCandidates": [],
    "meaningful": True,
}
# 뮤지컬 취향 공개가 없으므로 정산은 FAIL/DECLINE이다 — 이 테스트가 보는 것은
# outcome이 아니라 "정산까지 도달하는 동안 파일이 열리지 않는가"다.
_FINAL_PAYLOAD = {
    "schemaVersion": "final-chapter-dialogue-v1",
    "requiredCharacterAct": "DECLINE",
    "dialogue": "죄송하지만 오늘은 여기까지만 할게요. 마음 써 주신 건 고마워요.",
}


def _forbid_file_content(monkeypatch) -> None:
    """publish 대상 5개 kind의 파일 로더를 전부 막는다.

    `LocalPromptRegistry`는 제외한다 — 프롬프트 번들은 publish kind가 아니라 코드와
    함께 배포되는 자산이다(D1의 범위 한정, D7).
    """

    def _boom(*args, **kwargs):
        raise AssertionError("serving path must not read content files")

    for module in (
        template_assets,
        contract_module,
        split_runtime,
        split_generation,
        split_prompting,
    ):
        monkeypatch.setattr(module, "load_chapter_assets", _boom, raising=True)
    monkeypatch.setattr(LocalPersonaRegistry, "resolve", _boom, raising=True)
    monkeypatch.setattr(LocalRelationshipProfileRegistry, "resolve", _boom, raising=True)
    monkeypatch.setattr(LocalModelConfigRegistry, "resolve", _boom, raising=True)


def test_serving_reads_no_files(monkeypatch) -> None:
    """§9.2: run 생성 → 일반 턴 → 정산 → load_run이 콘텐츠 파일 없이 완주한다.

    콘텐츠 source는 테스트 셋업에서 한 번 만든 메모리 구현이고, 그 뒤로는 다섯 개
    파일 로더가 전부 폭발한다. 자산 주입 seam 세 곳(`runtime.start`,
    `snapshot_from_rows`, 계약 빌더)이 없으면 이 테스트는 반드시 실패한다.
    """

    source = dict_source_from_data()
    _forbid_file_content(monkeypatch)
    monkeypatch.setattr(generation, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    stubs = {
        "dialogue": StubStructuredAuthorClient([_DIALOGUE_PAYLOAD]),
        "assessor": StubStructuredAuthorClient([_ASSESSMENT_PAYLOAD]),
        "final": StubStructuredAuthorClient([_FINAL_PAYLOAD]),
    }
    roles = iter(("dialogue", "assessor", "final"))

    def _stub_client(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        assert api_key == "test-key"
        return stubs[next(roles)]

    monkeypatch.setattr(generation, "build_author_client", _stub_client)

    factory = generation.PocPipelineFactory(
        generation.build_role_clients(source), content_source=source
    )
    store = PocRunStore(pipeline_factory=factory, content_source=source)

    run = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )
    store.send_message(run["runId"], "안녕하세요, 오늘 날씨가 좋네요.")
    settled = store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")
    reloaded = store.get(run["runId"])

    assert settled["settlement"]["outcome"] == "FAIL"
    assert settled["settlement"]["requiredCharacterAct"] == "DECLINE"
    assert reloaded["chapter"]["status"] == "COMPLETED"
    assert reloaded["debug"]["contractChapterId"] == "FIRST_MEETING_CAFE"
```

- [ ] **Step 2: 실패 확인 (seam 회귀 검증)**

이 스텝은 seam이 실제로 필요했음을 증명하는 확인이다. `service.py`의 `self._runtime.start(...)` 호출에서 `assets=assets` 인자만 임시로 지운 뒤 실행한다.

Run: `uv run pytest tests/test_poc_quest_wiring.py::test_serving_reads_no_files -v`
Expected: FAIL — `AssertionError: serving path must not read content files` (`split_runtime.py:165`의 폴백이 발화)

인자를 되돌린다.

- [ ] **Step 3: 통과 확인**

Run: `uv run pytest tests/test_poc_quest_wiring.py -v`
Expected: PASS (10 passed)

- [ ] **Step 4: 전체 게이트**

Run: `uv run pytest -q`
Expected: PASS

Run: `RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q`
Expected: PASS (pg 마커 테스트까지 전부 실행 — 기본 실행은 이들을 조용히 skip하므로 §12.1대로 이 실행이 진짜 게이트다)

Run: `uv run ruff check .`
Expected: `docs/character-authoring/modern-women-100-v1/validate_portfolio.py:308` I001 1건 외 새 오류 없음

- [ ] **Step 5: 커밋**

```bash
git add tests/test_poc_quest_wiring.py
git commit -m "test(poc): 서빙 경로가 콘텐츠 파일을 읽지 않음을 고정"
```

---

## Phase 4 — 카탈로그 API·프론트·실증

> **이 페이즈의 전제**: Phase 1(`domain/chapter/module_registry.py`), Phase 2(`ports/content_registry.py`,
> `adapters/content/*`, `content_cli/*`, `pg_content_clean`), Phase 3(`data/quests/*.json` 2개,
> `PocRunStore`/`PocPipelineFactory`의 content source 배선)이 모두 머지된 상태에서 시작한다.
>
> **베이스라인 실측(2026-08-12, 계획 작성 시점)**
> - `uv run pytest -q` → 1204 passed, 74 skipped (pg 미설정)
> - `uv run ruff check .` → 기존 오류 1건 (`docs/character-authoring/modern-women-100-v1/validate_portfolio.py:308` `I001`, untracked·무관)
> - `cd apps/poc-web && npm run build` → **FAIL**. `tsc -b`가 untracked WIP 테스트 파일 2개에서 19개 오류를 낸다
>   (`src/api/mock/handlers.test.ts` 17건, `src/state/progress.test.ts` 2건 — `Cannot find module 'vitest'` 포함).
>   두 파일을 `tsconfig.app.json`의 `exclude`로 빼면 `tsc -b && vite build`가 통과함을 실측 확인했다
>   (`✓ built in 70ms`, `dist/assets/index-*.js 244.61 kB`). 그래서 **Task 3 Step 1이 프론트 게이트를
>   측정 가능하게 만드는 선행 조건**이다.

---

### Task 1: `PocRunStore.list_characters()` — quest × 챕터 모듈 조합

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py:352` 바로 위(= `create` 정의 직전)에 신규 메서드 삽입
- Test: `tests/test_poc_character_catalog.py` (신규)

**Interfaces:**
- Consumes:
  - `relationship_quest_chat.domain.content.resolvers.list_quests(source) -> tuple[QuestSpec, ...]` (display_order, characterId 순 정렬)
  - `QuestSpec.character_id / display_name / tagline / chapters: tuple[QuestChapterBinding, ...]`
  - `relationship_quest_chat.domain.chapter.module_registry.chapter_module(chapter_id) -> ChapterModule`
    (`title`, `goal_summary`, `turn_limit`, `entry_stage: Stage`, `kernel_ready`)
  - `relationship_quest_chat.adapters.content.file_source.FileContentSource(data_dir)`
  - Phase 3가 `PocRunStore.__init__`에 넣은 content source 필드
- Produces: `PocRunStore.list_characters() -> list[dict[str, Any]]` — Task 2(라우트)·Task 6(픽스처 실증)이 소비

- [ ] **Step 1: Phase 3가 실제로 쓴 필드 이름 확인**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
grep -n "content_source" src/relationship_quest_chat/poc_api/service.py | head -20
```
Expected: `PocRunStore.__init__`의 `content_source: ContentDefinitionSource` 파라미터와 `self._content_source` 대입이 보인다.
**필드명이 `self._content_source`가 아니면 이 태스크의 모든 코드에서 그 이름으로 치환한다.** 아래 코드는 `self._content_source`를 전제한다.

- [ ] **Step 2: 실패 테스트 작성**

`tests/test_poc_character_catalog.py`:
```python
"""§10.1 — `GET /v1/characters`가 돌려줄 카탈로그를 store가 조립한다.

quest 정의(콘텐츠)가 캐릭터 표시 문구와 챕터 **순서·number**를, 챕터 모듈 registry(코드)가
챕터 메타(`title`/`goal_summary`/`turn_limit`/`entry_stage`/`kernel_ready`)를 소유한다.
평가·테스트는 파일 adapter를 쓰므로(D6) 이 파일은 DB를 요구하지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

REPO = Path(__file__).resolve().parents[1]


def _store() -> PocRunStore:
    """파일 콘텐츠 source 위의 store. provider client는 한 번도 만들지 않는다."""

    return PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_source=FileContentSource(REPO / "data"),
    )


def test_catalog_lists_authored_characters_in_deterministic_order() -> None:
    catalog = _store().list_characters()

    # 정렬 정본은 quest `display.order` 오름차순(없으면 characterId 사전순) —
    # `list_quests()`가 이미 그 순서로 돌려주고 `list_characters()`는 재정렬하지 않는다.
    assert [entry["characterId"] for entry in catalog] == ["han-seoyun", "wang-dagyeong"]
    assert [entry["name"] for entry in catalog] == ["한서윤", "왕다경"]
    assert all(entry["tagline"] for entry in catalog)


def test_catalog_chapter_order_and_number_come_from_the_quest_array() -> None:
    catalog = _store().list_characters()
    chapters = catalog[0]["chapters"]

    assert [chapter["chapterId"] for chapter in chapters] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]
    assert [chapter["number"] for chapter in chapters] == [1, 2, 3]


def test_catalog_chapter_meta_is_the_backend_canon() -> None:
    """문구 정본은 백엔드 모듈 registry의 `title`/`goal_summary`다(§10.1).
    프론트가 쓰던 축약 문구("상호 호감 확인")는 폐기된다."""

    catalog = _store().list_characters()
    chapters = catalog[0]["chapters"]

    assert chapters[0] == {
        "chapterId": "FIRST_MEETING_CAFE",
        "number": 1,
        "title": "카페 첫 만남",
        "goal": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
        "turnLimit": 15,
        "entryStage": "STRANGER",
        "kernelReady": True,
    }
    assert chapters[1]["title"] == chapter_module("FIRST_DATE_MUSICAL").title
    assert chapters[1]["goal"] == chapter_module("FIRST_DATE_MUSICAL").goal_summary
    assert chapters[2]["entryStage"] == "FLIRTING"


def test_catalog_chapter_meta_matches_the_run_dto_strings() -> None:
    """§12.3 — 카탈로그와 run DTO가 같은 문자열을 쓴다(D5: run DTO 문자열 불변)."""

    store = _store()
    created = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    entry = next(e for e in store.list_characters() if e["characterId"] == "han-seoyun")
    chapter = next(
        c for c in entry["chapters"] if c["chapterId"] == "FIRST_MEETING_CAFE"
    )

    assert created["chapter"]["title"] == chapter["title"]
    assert created["chapter"]["goalSummary"] == chapter["goal"]
    assert created["chapter"]["turnLimit"] == chapter["turnLimit"]
    assert created["chapter"]["entryStage"] == chapter["entryStage"]
```

- [ ] **Step 3: 실패 확인**

Run: `uv run pytest tests/test_poc_character_catalog.py -v`
Expected: FAIL — 4개 테스트 전부 `AttributeError: 'PocRunStore' object has no attribute 'list_characters'`

- [ ] **Step 4: 최소 구현**

`src/relationship_quest_chat/poc_api/service.py` — import 블록에 추가:
```python
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.content.resolvers import list_quests
```

`PocRunStore.create`(현재 `service.py:352`) 정의 **바로 위**에 삽입:
```python
    def list_characters(self) -> list[dict[str, Any]]:
        """`GET /v1/characters`의 본문 — quest 정의(콘텐츠) × 챕터 모듈 registry(코드).

        소유권이 갈린다. 캐릭터 표시 문구와 **챕터 순서·`number`**는 quest가, 챕터 메타는
        모듈이 소유한다(`number`는 quest `chapters` 배열의 1-기반 인덱스이므로 모듈에
        없다). 정렬은 `list_quests()`가 이미 확정한 것을 그대로 쓴다 — 여기서 다시
        정렬하면 정본이 둘이 된다.

        해석 실패는 삼키지 않는다. quest pointer가 가리키는 정의를 못 읽거나 챕터 모듈이
        없으면 그 캐릭터만 빼는 대신 예외가 그대로 올라가 라우트에서 500이 된다 —
        publish 검증(§6.2)을 통과한 상태에서는 성립할 수 없는 조건이라 조용히 감추면
        "왜 안 보이지"가 어디서도 관측되지 않는다.
        """

        catalog: list[dict[str, Any]] = []
        for quest in list_quests(self._content_source):
            chapters: list[dict[str, Any]] = []
            for number, binding in enumerate(quest.chapters, start=1):
                module = chapter_module(binding.chapter_id)
                chapters.append(
                    {
                        "chapterId": module.chapter_id,
                        "number": number,
                        "title": module.title,
                        "goal": module.goal_summary,
                        "turnLimit": module.turn_limit,
                        "entryStage": module.entry_stage.value,
                        "kernelReady": module.kernel_ready,
                    }
                )
            catalog.append(
                {
                    "characterId": quest.character_id,
                    "name": quest.display_name,
                    "tagline": quest.tagline,
                    "chapters": chapters,
                }
            )
        return catalog
```

- [ ] **Step 5: 통과 확인**

Run: `uv run pytest tests/test_poc_character_catalog.py -v && uv run ruff check src/relationship_quest_chat/poc_api/service.py tests/test_poc_character_catalog.py`
Expected: PASS (4 passed) / `All checks passed`

- [ ] **Step 6: 회귀 확인**

Run: `uv run pytest -q`
Expected: PASS — 베이스라인 대비 4건 증가, 실패 0

- [ ] **Step 7: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add src/relationship_quest_chat/poc_api/service.py tests/test_poc_character_catalog.py
git commit -m "feat(poc-api): add list_characters catalog assembly"
```

---

### Task 2: `GET /v1/characters` 라우트 — 지연 구성 불변식 유지

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/app.py:27-40`(import), `app.py:155-158`(`health()` 아래에 라우트 삽입)
- Test: `tests/test_poc_character_catalog.py` (Task 1 파일에 라우트 테스트 추가)

**Interfaces:**
- Consumes: `PocRunStore.list_characters()` (Task 1), `ports.content_registry.ContentSourceError`
- Produces: `GET /v1/characters` → `list[CatalogCharacter]` JSON — Task 3의 `fetchCatalog()`가 소비

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_poc_character_catalog.py` 끝에 추가:
```python
# --- 라우트 계약 (§10.1, §10.3) ---------------------------------------------

from fastapi.testclient import TestClient  # noqa: E402

from relationship_quest_chat.poc_api import app as app_module  # noqa: E402
from relationship_quest_chat.ports.content_registry import (  # noqa: E402
    UnknownContentPointer,
)


class _CatalogStubStore:
    """라우트만 검증하는 `PocRunStore` 모양 더블."""

    def __init__(
        self,
        payload: list[dict[str, object]] | None = None,
        failure: Exception | None = None,
    ) -> None:
        self._payload = payload if payload is not None else []
        self._failure = failure

    def list_characters(self) -> list[dict[str, object]]:
        if self._failure is not None:
            raise self._failure
        return self._payload


def test_catalog_route_returns_the_store_payload(monkeypatch) -> None:
    payload = [
        {
            "characterId": "han-seoyun",
            "name": "한서윤",
            "tagline": "뮤지컬을 좋아하는 북 디자이너",
            "chapters": [
                {
                    "chapterId": "FIRST_MEETING_CAFE",
                    "number": 1,
                    "title": "카페 첫 만남",
                    "goal": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
                    "turnLimit": 15,
                    "entryStage": "STRANGER",
                    "kernelReady": True,
                }
            ],
        }
    ]
    monkeypatch.setattr(app_module, "_store", _CatalogStubStore(payload))

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 200
    assert response.json() == payload


def test_catalog_route_fails_loudly_when_content_cannot_be_resolved(monkeypatch) -> None:
    monkeypatch.setattr(
        app_module,
        "_store",
        _CatalogStubStore(failure=UnknownContentPointer("quest pointer missing: ghost")),
    )

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 500
    assert response.json()["detail"]["error"]["code"] == "CATALOG_UNRESOLVABLE"


def test_catalog_route_never_builds_provider_clients(monkeypatch) -> None:
    """§10.3 — 카탈로그 응답 경로가 `PocPipelineFactory`를 만들면 안 된다.

    `tests/test_poc_app.py:28`이 고정한 import-시점 불변식의 요청-시점 짝이다.
    이 라우트가 파이프라인을 건드리면 `GEMINI_API_KEY` 없는 환경에서 카탈로그가
    503으로 죽는다.
    """

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    lazy = app_module._LazyPipelineFactory(FileContentSource(REPO / "data"))
    monkeypatch.setattr(
        app_module,
        "_store",
        PocRunStore(
            pipeline_factory=lazy,
            content_source=FileContentSource(REPO / "data"),
        ),
    )

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 200
    assert [entry["characterId"] for entry in response.json()] == [
        "han-seoyun",
        "wang-dagyeong",
    ]
    assert lazy._factory is None


@pytest.mark.pg
def test_catalog_is_empty_and_run_creation_fails_clearly_before_publish(
    pg_content_clean, monkeypatch
) -> None:
    """§12.3 — 발행 전 상태의 관측 가능한 동작을 고정한다.

    배포 순서(`alembic upgrade head` → `publish` → 서빙, §7.3)를 어겼을 때 운영자가 가장
    먼저 만나는 화면이다. 카탈로그는 500이 아니라 **빈 목록**이어야 한다 — quest pointer가
    0개인 것은 해석 실패가 아니라 미발행 상태이기 때문이다(§10.1의 500은 pointer가 있는데
    가리키는 정의를 못 읽는 경우에만 해당한다). run 생성은 원인을 알아볼 수 있는 메시지로
    실패해야 한다.
    """

    store = PocRunStore(
        pipeline_factory=_LazyPipelineFactory(PostgresContentSource(pg_content_clean)),
        content_source=PostgresContentSource(pg_content_clean),
    )
    monkeypatch.setattr(app_module, "_store", store)
    client = TestClient(app_module.app)

    assert store.list_characters() == []
    assert client.get("/v1/characters").json() == []

    created = client.post(
        "/v1/runs", json={"characterId": "han-seoyun", "chapterId": "FIRST_MEETING_CAFE"}
    )

    assert created.status_code == 404
    assert "publish" in created.json()["message"]
```

이 테스트가 요구하는 메시지는 Step 3에서 만든다 — `PocRunStore`가 quest pointer를 찾지 못했을
때 던지는 `KeyError`의 문구에 `publish`라는 단어를 넣어, 404 본문이 원인을 지목하게 한다.
(예: `unknown characterId: han-seoyun (has content been published? run relationship-quest-content publish)`)

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_poc_character_catalog.py -v -k catalog_route`
Expected: FAIL — 3건 모두 `assert 404 == 200` / `assert 404 == 500` (라우트 미등록이라 FastAPI가 404를 준다)

- [ ] **Step 3: 최소 구현**

`src/relationship_quest_chat/poc_api/app.py` — import 블록(`:27-40`)에 추가:
```python
from relationship_quest_chat.ports.content_registry import ContentSourceError
```

`health()`(`app.py:155-158`) 바로 아래에 삽입:
```python
@app.get("/v1/characters")
def list_characters() -> list[dict[str, Any]]:
    """콘텐츠(quest) × 코드(챕터 모듈)로 조립한 캐릭터·챕터 카탈로그.

    `X-User-Id`를 읽지 않는다 — 카탈로그는 소유자별 상태가 아니라 발행된 콘텐츠다.
    `_store.list_characters()`는 요청 시점에 pointer를 조회하므로 publish 직후
    서버 재시작 없이 새 캐릭터가 나타난다(§7.3).
    """

    try:
        return _store.list_characters()
    except (ContentSourceError, ValueError) as exc:
        # 해석 실패한 캐릭터만 빼고 부분 목록을 주지 않는다(§10.1). publish 검증을
        # 통과한 상태에서는 불가능한 조건이라, 조용한 부분 성공은 운영에서 원인
        # 없는 "캐릭터가 사라짐"으로만 관측된다. `ValueError`는 `UnknownChapterModule`·
        # `QuestSpecError`를 함께 잡는다.
        raise HTTPException(status_code=500, detail={
            "error": {
                "code": "CATALOG_UNRESOLVABLE",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_poc_character_catalog.py tests/test_poc_app.py tests/test_poc_api_app.py -v`
Expected: PASS — 신규 3건 포함 전부 통과, `test_importing_app_module_does_not_require_gemini_api_key` 불변

- [ ] **Step 5: 수동 왕복 확인(DB 있는 환경)**

Run:
```bash
docker compose up -d postgres
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc
uv run alembic upgrade head
uv run relationship-quest-content publish
uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010 &
sleep 3 && curl -s localhost:8010/v1/characters | head -c 400 && kill %1
```
Expected: `[{"characterId":"han-seoyun","name":"한서윤",...` — 두 캐릭터, 각 3챕터

- [ ] **Step 6: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add src/relationship_quest_chat/poc_api/app.py tests/test_poc_character_catalog.py
git commit -m "feat(poc-api): serve GET /v1/characters catalog route"
```

---

### Task 3: 프론트 카탈로그 클라이언트 — `api/catalog.ts`와 `ChapterId` 런타임 가드

**Files:**
- Modify: `apps/poc-web/tsconfig.app.json:25`
- Create: `apps/poc-web/src/api/catalog.ts`
- Modify: `apps/poc-web/src/types/api.ts:1-5`
- Modify: `apps/poc-web/src/api/mock/handlers.ts:1-10, 25-41`
- Test: 없음(러너 미도입 — §3.2). 게이트는 `npm run build`(`tsc -b && vite build`)이고, 타입체커가 red/green 역할을 한다.

**Interfaces:**
- Consumes: `GET /v1/characters`(Task 2), `apiFetch<T>(path, init?)`(`src/api/client.ts:17`), `env.apiMode`(`src/config/env.ts`)
- Produces:
  - `apps/poc-web/src/api/catalog.ts`: `CatalogChapter`, `CatalogCharacter`, `fetchCatalog()`
  - `apps/poc-web/src/types/api.ts`: `CHAPTER_IDS`, `isChapterId()`, `CharacterId = string`
  - `apps/poc-web/src/api/mock/handlers.ts`: `fetchCatalog()`
  - → Task 4·5가 소비

- [ ] **Step 1: 프론트 게이트를 측정 가능하게 만든다 (tsconfig에서 테스트 파일 제외)**

`apps/poc-web/tsconfig.app.json:25`의 `"include": ["src"]`를 아래로 교체:
```json
  "include": ["src"],
  /* 러너 미도입 상태의 `*.test.ts`는 타입체크 대상이 아니다 — `vitest` 가 devDependency에
     없어 `tsc -b`가 `Cannot find module 'vitest'`로 죽고, 그러면 `npm run build` 게이트
     자체가 측정 불가능해진다(설계 §3.2: 러너 도입은 별도 작업). 러너가 들어오면 이 줄을
     지운다. */
  "exclude": ["src/**/*.test.ts", "src/**/*.test.tsx"]
```

- [ ] **Step 2: 베이스라인 green 확인**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web && npm run build`
Expected: PASS — `tsc -b` 무오류, `vite build`가 `dist/assets/index-*.js` 생성

- [ ] **Step 3: 실패하는 카탈로그 클라이언트 작성 (red)**

`apps/poc-web/src/api/catalog.ts` 신규:
```ts
import { env } from "../config/env";
import { apiFetch } from "./client";
import * as mock from "./mock/handlers";
import { isChapterId, type ChapterId } from "../types/api";

export type CatalogChapter = {
  chapterId: ChapterId;
  number: number;
  title: string;
  goal: string;
  turnLimit: number;
  entryStage: string;
  kernelReady: boolean;
};

export type CatalogCharacter = {
  characterId: string;
  name: string;
  tagline: string;
  chapters: CatalogChapter[];
};

// 서버는 콘텐츠가 소유한 문자열을 준다. 캐릭터는 동적이라 그대로 통과시키고,
// 챕터는 이 빌드가 아는 리터럴 유니온으로 좁힌다(설계 §10.2).
type RawChapter = Omit<CatalogChapter, "chapterId"> & { chapterId: string };
type RawCharacter = Omit<CatalogCharacter, "chapters"> & { chapters: RawChapter[] };

function narrow(raw: RawCharacter[]): CatalogCharacter[] {
  return raw.map((character) => ({
    characterId: character.characterId,
    name: character.name,
    tagline: character.tagline,
    // 모르는 chapterId는 목록에서 무시한다 — 서버가 이 빌드보다 새 챕터 모듈을
    // 알고 있어도 화면이 깨지지 않는다.
    chapters: character.chapters.filter(
      (chapter): chapter is RawChapter & { chapterId: ChapterId } =>
        isChapterId(chapter.chapterId),
    ),
  }));
}

export async function fetchCatalog(): Promise<CatalogCharacter[]> {
  if (env.apiMode === "mock") return narrow(await mock.fetchCatalog());
  return narrow(await apiFetch<RawCharacter[]>("/v1/characters"));
}
```

- [ ] **Step 4: 실패 확인**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web && npm run build`
Expected: FAIL —
```
src/api/catalog.ts(4,10): error TS2305: Module '"../types/api"' has no exported member 'isChapterId'.
src/api/catalog.ts(43,45): error TS2339: Property 'fetchCatalog' does not exist on type 'typeof import(".../mock/handlers")'.
```

- [ ] **Step 5: `types/api.ts`에 런타임 가드 추가**

`apps/poc-web/src/types/api.ts:1-5`를 교체:
```ts
// 캐릭터는 콘텐츠(quest JSON)가 소유하므로 동적이다 — publish로 늘어난다.
export type CharacterId = string;

// 챕터 모듈은 코드가 소유하고 신규 챕터 저작은 이번 범위 밖이라 집합이 정적이다(§10.2).
// **이 배열은 "아는 id 집합"일 뿐 진행 순서가 아니다** — 순서와 번호는 언제나
// `GET /v1/characters`가 준 quest 배열이 정본이다. 순서 판단에 이 배열을 쓰지 말 것.
export const CHAPTER_IDS = [
  "FIRST_MEETING_CAFE",
  "FIRST_DATE_MUSICAL",
  "SOME_DATE_YAJANG",
] as const;

export type ChapterId = (typeof CHAPTER_IDS)[number];

export function isChapterId(value: unknown): value is ChapterId {
  return (
    typeof value === "string" && (CHAPTER_IDS as readonly string[]).includes(value)
  );
}
```

- [ ] **Step 6: mock 핸들러에 카탈로그 추가 + `kernelReady` 소비처 재배선**

`apps/poc-web/src/api/mock/handlers.ts:10`의 `import { CHAPTERS } from "../../config/catalog";`를 삭제하고, `:1-9` import 블록 아래에 추가:
```ts
import type { CatalogCharacter, CatalogChapter } from "../catalog";

// mock 모드 전용 하드코딩. 실서버 카탈로그(`src/config/catalog.ts`)와 달리 이건
// 의도된 가짜다 — mock은 네트워크를 타지 않으므로 자기 자료를 스스로 소유한다.
const MOCK_CHAPTERS: CatalogChapter[] = [
  {
    chapterId: "FIRST_MEETING_CAFE",
    number: 1,
    title: "카페 첫 만남",
    goal: "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    turnLimit: 15,
    entryStage: "STRANGER",
    kernelReady: true,
  },
  {
    chapterId: "FIRST_DATE_MUSICAL",
    number: 2,
    title: "뮤지컬 첫 데이트",
    goal: "상호 호감을 확인하고 썸 단계로 진입한다",
    turnLimit: 15,
    entryStage: "ACQUAINTANCE",
    kernelReady: true,
  },
  {
    chapterId: "SOME_DATE_YAJANG",
    number: 3,
    title: "야장 술자리",
    goal: "고백으로 연인 관계를 확정한다",
    turnLimit: 15,
    entryStage: "FLIRTING",
    kernelReady: true,
  },
];

const MOCK_CHARACTERS: CatalogCharacter[] = [
  {
    characterId: "han-seoyun",
    name: "한서윤",
    tagline: "뮤지컬을 좋아하는 북 디자이너",
    chapters: MOCK_CHAPTERS,
  },
  {
    characterId: "wang-dagyeong",
    name: "왕다경",
    tagline: "겁 없고 직설적인 객실 방역원",
    chapters: MOCK_CHAPTERS,
  },
];

export async function fetchCatalog(): Promise<CatalogCharacter[]> {
  return MOCK_CHARACTERS;
}
```

`handlers.ts:26`의 조회를 교체:
```ts
  const meta = MOCK_CHAPTERS.find((c) => c.chapterId === body.chapterId);
```
(`:27`의 `if (!meta?.kernelReady) throw new Error("chapter not ready in mock");`와 `:34-40`의 `meta.title`/`meta.goal`/`meta.entryStage`/`meta.turnLimit`는 그대로 동작한다 — 필드명이 같다.)

- [ ] **Step 7: 통과 확인**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web && npm run build`
Expected: PASS — `tsc -b` 무오류, `vite build` 성공

- [ ] **Step 8: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add apps/poc-web/tsconfig.app.json apps/poc-web/src/api/catalog.ts \
        apps/poc-web/src/types/api.ts apps/poc-web/src/api/mock/handlers.ts
git commit -m "feat(poc-web): fetch character catalog from the API"
```

---

### Task 4: 카탈로그 컨텍스트 + 캐릭터·챕터 선택 화면 재배선

**Files:**
- Create: `apps/poc-web/src/state/CatalogContext.tsx`
- Modify: `apps/poc-web/src/App.tsx:1-24`
- Modify: `apps/poc-web/src/pages/CharacterSelectPage.tsx:1-31` (전면)
- Modify: `apps/poc-web/src/pages/ChapterSelectPage.tsx:1-153` (전면)
- Modify: `apps/poc-web/src/state/ProgressContext.tsx:9, 26, 71-86`
- Test: 없음. 게이트는 `npm run build`.

**Interfaces:**
- Consumes: `fetchCatalog()`, `CatalogCharacter`(Task 3), `useProgress()`(`ProgressContext.tsx:152`), `fetchCarryoverOptions()`(`src/api/runs.ts:44`)
- Produces: `CatalogProvider`, `useCatalog() -> { characters, loading, error, reload }`; `statusOf(characterId, chapterId, chapterOrder)` 시그니처 — Task 5가 소비

- [ ] **Step 1: 카탈로그 컨텍스트 작성**

`apps/poc-web/src/state/CatalogContext.tsx` 신규:
```tsx
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { fetchCatalog, type CatalogCharacter } from "../api/catalog";

type CatalogValue = {
  characters: CatalogCharacter[];
  loading: boolean;
  error: string | null;
  reload: () => void;
};

const CatalogContext = createContext<CatalogValue | null>(null);

export function CatalogProvider({ children }: { children: ReactNode }) {
  const [characters, setCharacters] = useState<CatalogCharacter[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // `reload()` 재요청 트리거. 카탈로그는 publish로 바뀌므로 앱을 새로 띄우지 않고도
  // 다시 받을 수 있어야 한다.
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetchCatalog()
      .then((list) => {
        if (!cancelled) setCharacters(list);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  const value = useMemo(
    () => ({ characters, loading, error, reload }),
    [characters, loading, error, reload],
  );

  return <CatalogContext.Provider value={value}>{children}</CatalogContext.Provider>;
}

export function useCatalog() {
  const ctx = useContext(CatalogContext);
  if (!ctx) throw new Error("CatalogProvider missing");
  return ctx;
}
```

- [ ] **Step 2: App에 provider 배선**

`apps/poc-web/src/App.tsx:5` 아래에 import 추가하고 `:10-24`의 `<ProgressProvider>`를 감싼다:
```tsx
import { CatalogProvider } from "./state/CatalogContext";
```
```tsx
  return (
    <CatalogProvider>
      <ProgressProvider>
        <BrowserRouter>
          {/* Routes 블록은 그대로 */}
        </BrowserRouter>
      </ProgressProvider>
    </CatalogProvider>
  );
```

- [ ] **Step 3: `ProgressContext`에서 챕터 순서 하드코딩 제거**

`apps/poc-web/src/state/ProgressContext.tsx:9`의 `import { CHAPTER_ORDER } from "../config/catalog";`를 삭제하고, `:26`의 타입과 `:71-86`의 `statusOf`를 교체:
```tsx
  statusOf: (
    characterId: CharacterId,
    id: ChapterId,
    chapterOrder: readonly ChapterId[],
  ) => ChapterUiStatus;
```
```tsx
  const statusOf = useCallback(
    (
      characterId: CharacterId,
      id: ChapterId,
      // 잠금 판정의 "직전 챕터"는 이 캐릭터의 quest 배열 순서다 — 전역 상수가 아니다.
      // 캐릭터마다 챕터 시퀀스가 다를 수 있으므로 호출자가 카탈로그에서 넘긴다.
      chapterOrder: readonly ChapterId[],
    ): ChapterUiStatus => {
      const characterProgress = scopedProgress(progress, characterId);
      if (characterProgress.activeRunByChapter[id]) return "IN_PROGRESS";
      if (characterProgress.clearedChapterIds.includes(id)) return "CLEARED";
      const idx = chapterOrder.indexOf(id);
      // idx <= 0 은 "첫 챕터" 와 "이 시퀀스에 없는 챕터(-1)" 를 함께 덮는다 — 종전과 같다.
      if (
        idx <= 0 ||
        characterProgress.clearedChapterIds.includes(chapterOrder[idx - 1]!)
      ) {
        return "AVAILABLE";
      }
      return env.devUnlockAll ? "AVAILABLE" : "LOCKED";
    },
    [progress],
  );
```

- [ ] **Step 4: `CharacterSelectPage` 재배선(로딩·실패 UI 포함)**

`apps/poc-web/src/pages/CharacterSelectPage.tsx` 전체 교체:
```tsx
import { Link } from "react-router-dom";
import { env } from "../config/env";
import { useCatalog } from "../state/CatalogContext";

export function CharacterSelectPage() {
  const { characters, loading, error, reload } = useCatalog();

  return (
    <div className="page">
      <header className="page-header">
        <h1>Relationship Quest</h1>
        <p className="muted">POC · 파이프라인 검증 · mode={env.apiMode}</p>
      </header>
      {loading && <p className="muted">캐릭터 목록 불러오는 중…</p>}
      {error && (
        <div className="error-banner">
          캐릭터 목록을 불러오지 못했어요: {error}
          <button type="button" className="btn ghost" onClick={reload}>
            다시 시도
          </button>
        </div>
      )}
      {!loading && !error && characters.length === 0 && (
        <p className="muted">발행된 캐릭터가 없어요. 콘텐츠 publish가 필요합니다.</p>
      )}
      <div className="character-grid">
        {characters.map((character) => (
          <article className="card character-card" key={character.characterId}>
            <div className="avatar" aria-hidden>
              {character.name[0]}
            </div>
            <h2>{character.name}</h2>
            <p>{character.tagline}</p>
            <Link
              className="btn primary"
              to={`/characters/${character.characterId}/chapters`}
            >
              선택
            </Link>
          </article>
        ))}
      </div>
    </div>
  );
}
```

- [ ] **Step 5: `ChapterSelectPage` 재배선**

`apps/poc-web/src/pages/ChapterSelectPage.tsx`의 `:1-17`을 교체(하드코딩 `CARRYOVER_CHAPTER_IDS` 삭제 포함):
```tsx
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { fetchCarryoverOptions } from "../api/runs";
import { useCatalog } from "../state/CatalogContext";
import { useProgress } from "../state/ProgressContext";
import type { CarryoverOptionsResponse, ChapterId } from "../types/api";

export function ChapterSelectPage() {
  const { characterId } = useParams();
  const { characters, loading, error, reload } = useCatalog();
  const character = characters.find(
    (candidate) => candidate.characterId === characterId,
  );
  const { statusOf, setActiveRun } = useProgress();
  const nav = useNavigate();
```
`:34`의 `fetchCarryoverOptions(character.id, expandedChapterId)` → `fetchCarryoverOptions(character.characterId, expandedChapterId)`.

`:49`의 `if (!character) {` 블록 **앞에** 로딩·실패 분기를 추가(훅은 이미 전부 위쪽에 있으므로 순서 규칙 위반 없음):
```tsx
  if (loading) {
    return (
      <div className="page">
        <p className="muted">챕터 목록 불러오는 중…</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="page">
        <div className="error-banner">챕터 목록을 불러오지 못했어요: {error}</div>
        <button type="button" className="btn ghost" onClick={reload}>
          다시 시도
        </button>
      </div>
    );
  }
```
`:60` `return (` 직전에 추가:
```tsx
  // 진행 순서 정본은 이 캐릭터의 quest 배열이다(서버가 준 순서 그대로).
  const chapterOrder = character.chapters.map((chapter) => chapter.chapterId);
```
`:66`의 `{character.name} · 챕터 선택`은 그대로.
`:69-92`의 반복부를 교체:
```tsx
        {character.chapters.map((ch) => {
          const status = statusOf(character.characterId, ch.chapterId, chapterOrder);
          const locked = status === "LOCKED" || !ch.kernelReady;
          // 첫 챕터를 뺀 모든 챕터가 선행 PASS 기억을 이어받을 수 있다 —
          // 하드코딩된 chapterId 목록 대신 카탈로그가 준 번호에서 파생한다.
          const needsCarryover = ch.number > 1;
          const expanded = needsCarryover && expandedChapterId === ch.chapterId;

          return (
            <article
              key={ch.chapterId}
              className={`card chapter-card float ${status.toLowerCase()}`}
              onClick={() => {
                if (locked || !needsCarryover) return;
                setExpandedChapterId(ch.chapterId);
              }}
            >
              <div className="badge">{status}</div>
              {!ch.kernelReady && <div className="badge warn">RUNTIME N/A</div>}
              <h3>
                Ch.{ch.number} {ch.title}
              </h3>
              <p className="muted">목표: {ch.goal}</p>
              <p className="muted">
                턴 {ch.turnLimit} · 시작 {ch.entryStage}
              </p>
```
`:104`·`:112`의 `name={`carryover-${ch.id}`}` → `name={`carryover-${ch.chapterId}`}`.
`:139-141`의 버튼 핸들러:
```tsx
                  setActiveRun(character.characterId, ch.chapterId, null);
                  nav(
                    `/characters/${character.characterId}/chapters/${ch.chapterId}/chat`,
                    {
                      state: expanded ? { carryoverFromRunId: selectedRunId } : undefined,
                    },
                  );
```
`ChapterId` 타입 import는 `expandedChapterId` 상태(`:20`)가 계속 쓰므로 유지한다.

- [ ] **Step 6: 실패/통과 확인**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web && npm run build`
Expected: FAIL — 이 시점엔 아직 `ChatPage.tsx`와 `progress.ts`가 `../config/catalog`를 import하므로 통과하지 않는다. 이번 스텝에서 확인할 것은 **남은 오류가 정확히 그 두 파일에만** 있다는 것:
```
src/pages/ChatPage.tsx(5,...): error TS2724 (또는 CHAPTERS/CHARACTERS 미사용 관련 오류)
```
`CharacterSelectPage.tsx`·`ChapterSelectPage.tsx`·`ProgressContext.tsx`·`CatalogContext.tsx` 관련 오류가 하나라도 남아 있으면 그것부터 고친다.

- [ ] **Step 7: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add apps/poc-web/src/state/CatalogContext.tsx apps/poc-web/src/App.tsx \
        apps/poc-web/src/pages/CharacterSelectPage.tsx \
        apps/poc-web/src/pages/ChapterSelectPage.tsx \
        apps/poc-web/src/state/ProgressContext.tsx
git commit -m "feat(poc-web): wire selection screens to the catalog API"
```

---

### Task 5: `ChatPage` 재배선 + `config/catalog.ts` 삭제 + 진행도 순서 의존 제거

**Files:**
- Modify: `apps/poc-web/src/pages/ChatPage.tsx:1-24, 47-71, 119-123, 151-156`
- Delete: `apps/poc-web/src/config/catalog.ts` (50줄 전체)
- Modify: `apps/poc-web/src/state/progress.ts:1, 39-58, 169-202` (untracked WIP — 삭제된 import를 대체)
- Modify: `apps/poc-web/src/state/progress.test.ts:1-10, 22, 35, 102, 129, 157, 187, 206-215` (untracked WIP — 호출부 정합)
- Test: 없음. 게이트는 `npm run build`.

**Interfaces:**
- Consumes: `useCatalog()`(Task 4), `isChapterId()`(Task 3), `useProgress()`
- Produces: `src/config/catalog.ts` 부재 — 이후 어떤 파일도 하드코딩 카탈로그를 import하지 않는다

- [ ] **Step 1: `ChatPage` 재배선**

`apps/poc-web/src/pages/ChatPage.tsx:5`의 `import { CHAPTERS, CHARACTERS } from "../config/catalog";`를 삭제하고 대신:
```tsx
import { useCatalog } from "../state/CatalogContext";
```
`:16` import 타입 목록에 `isChapterId`를 값으로 따로 추가:
```tsx
import { isChapterId } from "../types/api";
```
`:19-24`를 교체:
```tsx
  const { characterId, chapterId } = useParams();
  const nav = useNavigate();
  const location = useLocation();
  const { markCleared, setActiveRun } = useProgress();
  const { characters } = useCatalog();
  // 부팅은 카탈로그를 기다리지 않는다 — 라우트 파라미터만으로 run을 만들 수 있어야
  // 새로고침 직후 첫 프레임에서 대화가 시작된다. 카탈로그는 헤더 표시에만 쓴다.
  const routeChapterId = isChapterId(chapterId) ? chapterId : null;
  const character = characters.find((c) => c.characterId === characterId);
  const ch = character?.chapters.find((c) => c.chapterId === routeChapterId);
```
`:47-71`의 `boot`:
```tsx
  const boot = useCallback(async () => {
    if (!characterId || !routeChapterId) return;
    if (bootingRef.current) return;
    bootingRef.current = true;
    setError(null);
    setRunId(null);
    setMessages([]);
    setEvaluation(null);
    setSettlement(null);
    setStatus("ACTIVE");
    try {
      const res = await createRun({
        characterId,
        chapterId: routeChapterId,
        meetingContext: "CHANCE_ENCOUNTER",
        carryoverFromRunId,
      });
      applyCreate(res);
      setActiveRun(characterId, routeChapterId, res.runId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      bootingRef.current = false;
    }
  }, [characterId, routeChapterId, setActiveRun, carryoverFromRunId]);
```
`:119-123`:
```tsx
      if (res.evaluation.outcome === "PASS" && characterId && routeChapterId) {
        markCleared(characterId, routeChapterId, res.unlockedChapterId);
      } else if (res.evaluation.outcome && characterId && routeChapterId) {
        setActiveRun(characterId, routeChapterId, null);
      }
```
`:154`:
```tsx
            {ch?.title ?? routeChapterId} · {relationship?.stage ?? "—"} · 턴{" "}
```

- [ ] **Step 2: 하드코딩 카탈로그 삭제**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git rm apps/poc-web/src/config/catalog.ts
grep -rn "config/catalog" apps/poc-web/src/ || echo "no importers left"
```
Expected: `src/state/progress.ts:1`과 `src/state/progress.test.ts:2` 두 곳만 남는다(둘 다 untracked WIP).

- [ ] **Step 3: 실패 확인**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web && npm run build`
Expected: FAIL —
```
src/state/progress.ts(1,36): error TS2307: Cannot find module '../config/catalog' or its corresponding type declarations.
```
(`progress.test.ts`는 Step 1의 tsconfig `exclude`로 이미 빠져 있으므로 오류에 나오지 않는다.)

- [ ] **Step 4: `progress.ts`의 챕터 순서 의존 제거**

`apps/poc-web/src/state/progress.ts:1-6`을 교체:
```ts
import type {
  ChapterId,
  ChapterOutcome,
  ChapterUiStatus,
} from "../types/api";
```
`:39`의 `normalizeProgress` 시그니처와 본문을 교체:
```ts
export function normalizeProgress(
  value: unknown,
  // 레거시 v1(“cleared만 있고 unlocked가 없는”) 진행도를 해석할 때만 필요한 순서다.
  // 정본은 이 캐릭터의 quest 배열이므로 호출자가 카탈로그에서 넘긴다.
  chapterOrder: readonly ChapterId[],
): ProgressState {
  const initial = initialProgress();
  if (!isRecord(value)) return initial;

  const clearedChapterIds = chapterIds(value.clearedChapterIds);
  const hasExplicitUnlocked = Array.isArray(value.unlockedChapterIds);
  const unlockedChapterIds = hasExplicitUnlocked
    ? chapterIds(value.unlockedChapterIds)
    : inferredLegacyUnlocks(clearedChapterIds, chapterOrder);

  return {
    questSessionId:
      typeof value.questSessionId === "string" && value.questSessionId.trim()
        ? value.questSessionId
        : null,
    unlockedChapterIds,
    clearedChapterIds,
    activeRunByChapter: activeRuns(value.activeRunByChapter),
  };
}
```
`:169-202`의 헬퍼 4개를 교체:
```ts
function inferredLegacyUnlocks(
  clearedChapterIds: ChapterId[],
  chapterOrder: readonly ChapterId[],
): ChapterId[] {
  const unlocked = new Set<ChapterId>(["FIRST_MEETING_CAFE"]);
  for (const cleared of clearedChapterIds) {
    const index = chapterOrder.indexOf(cleared);
    if (index >= 0 && index + 1 < chapterOrder.length) {
      unlocked.add(chapterOrder[index + 1]!);
    }
  }
  return orderedUnique([...unlocked]);
}

function chapterIds(value: unknown): ChapterId[] {
  if (!Array.isArray(value)) return [];
  return orderedUnique(value.filter(isStoredChapterId));
}

function activeRuns(value: unknown): Partial<Record<ChapterId, string>> {
  if (!isRecord(value)) return {};
  const result: Partial<Record<ChapterId, string>> = {};
  // localStorage에 남아 있는 모르는 키는 그냥 지나간다 — 챕터 목록이 서버 소유가
  // 된 이상 클라이언트가 "아는 키"만 훑는 방식은 조용한 유실을 만든다.
  for (const [chapterId, runId] of Object.entries(value)) {
    if (typeof runId === "string" && runId.trim()) {
      result[chapterId as ChapterId] = runId;
    }
  }
  return result;
}

// 정렬이 아니라 **최초 등장 순서 유지 중복 제거**다. 표준 순서는 서버가 준
// 배열이고, 여기 들어오는 배열들은 이미 그 순서를 갖고 있다.
function orderedUnique(ids: ChapterId[]): ChapterId[] {
  return [...new Set(ids)];
}

function isStoredChapterId(value: unknown): value is ChapterId {
  return typeof value === "string" && value.trim().length > 0;
}
```

- [ ] **Step 5: `progress.test.ts` 호출부 정합(러너 도입 시 바로 돌도록)**

`apps/poc-web/src/state/progress.test.ts`:
- `:2`의 `import { CHAPTERS } from "../config/catalog";` 삭제
- `:1-10` import 블록 아래에 추가:
```ts
const CHAPTER_ORDER = [
  "FIRST_MEETING_CAFE",
  "FIRST_DATE_MUSICAL",
  "SOME_DATE_YAJANG",
] as const;
```
- `:22`, `:35`, `:102`, `:129`, `:157`, `:187`의 `normalizeProgress({...})` 6곳을 모두 `normalizeProgress({...}, CHAPTER_ORDER)`로 바꾼다(닫는 `)` 직전에 인자 추가)
- `:206-215`의 `describe("chapter catalog", ...)` 블록 전체 삭제 — 챕터 메타 정본은 백엔드로 옮겨졌고 `tests/test_poc_character_catalog.py::test_catalog_chapter_meta_is_the_backend_canon`이 같은 사실을 고정한다

- [ ] **Step 6: 통과 확인**

Run: `cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web && npm run build`
Expected: PASS — `tsc -b` 무오류, `vite build` 성공

- [ ] **Step 7: mock 모드 수동 확인**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/apps/poc-web
VITE_API_MODE=mock npm run dev
```
브라우저에서 `/` → 캐릭터 2장 표시 → 한서윤 선택 → 챕터 3장(Ch.1~3, 목표 문구는 백엔드 정본) → Ch.1 시작 → `/pass` 입력으로 종료 확인. 이후 `Ctrl-C`.
Expected: 카탈로그·잠금·RUNTIME N/A 배지·carryover 패널이 종전과 동일하게 동작

- [ ] **Step 8: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
# `git add -A`를 쓰지 않는다 — `apps/poc-web/src/state/progress.ts`, `progress.test.ts`,
# `useProgress.ts`, `src/api/mock/handlers.test.ts`는 이 계획이 시작될 때 이미 untracked
# WIP이었다(병행 세션 소유). 이 태스크가 실제로 고친 파일만 스테이징하고, WIP 파일을
# 고쳐야 했다면 그 사실을 커밋 메시지 [영향]에 적는다.
git add apps/poc-web/src/pages/ChatPage.tsx \
        apps/poc-web/src/state/ProgressContext.tsx \
        apps/poc-web/src/api/catalog.ts \
        apps/poc-web/src/api/mock/handlers.ts \
        apps/poc-web/src/types/api.ts
git rm apps/poc-web/src/config/catalog.ts
git commit -m "refactor(poc-web): delete the hardcoded catalog and its order coupling"
```

---

### Task 6: 합성 픽스처 캐릭터 실증 — 코드 무수정 연결

**Files:**
- Test: `tests/test_content_fixture_character.py` (신규)

**Interfaces:**
- Consumes:
  - `content_cli.publish.publish(*, data_dir: Path, engine: sa.Engine) -> PublishReport`
  - `adapters.content.pg_source.PostgresContentSource(engine)`, `adapters.content.file_source.FileContentSource(data_dir)`
  - `domain.content.resolvers.list_quests(source)`
  - `poc_api.generation.PocPipelineFactory(clients, *, content_source=...)`, `PocRoleClients`
  - `PocRunStore(pipeline_factory=…, repository=…, content_source=…)`, `PocRunStore.list_characters()`(Task 1)
  - fixture `pg_clean`(`tests/conftest.py:203`), `pg_content_clean`(Phase 2)
- Produces: §12.4-2 실증 — "연결 = JSON 1개 + publish"의 기계적 증거

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_content_fixture_character.py`:
```python
"""§12.4-2 — 합성 픽스처 캐릭터가 **코드 한 줄 고치지 않고** 카탈로그에 등장하고 run까지 만든다.

이 파일이 증명하려는 명제는 하나다: 캐릭터 추가가 코드 변경이 아니라 콘텐츠 릴리스다.
그래서 픽스처는 저장소 `data/`에 넣지 않고 `tmp_path`에 저작해 테스트 DB에만 발행하며
(§11.3), revision에 `fixture-` 접두사를 붙여 실 자산과 네임스페이스를 분리한다.
기존 챕터 모듈 3개는 그대로 쓴다(D8: 신규 챕터 저작은 범위 밖).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresSplitRunRepository,
)
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content.resolvers import list_quests
from relationship_quest_chat.poc_api.generation import PocPipelineFactory, PocRoleClients
from relationship_quest_chat.poc_api.service import PocRunStore

REPO = Path(__file__).resolve().parents[1]

FIXTURE_CHARACTER_ID = "fixture-yun-harin"
FIXTURE_PERSONA_ID = "fixture-yun-harin"
FIXTURE_PERSONA_REVISION = "fixture-yun-harin-r5"
FIXTURE_QUEST_REVISION = "fixture-yun-harin-quest-v1"
FIXTURE_CHAPTERS = (
    ("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r1"),
    ("FIRST_DATE_MUSICAL", "han-seoyun-first-date-r1"),
    ("SOME_DATE_YAJANG", "han-seoyun-some-date-r1"),
)


class _NeverCalledAuthorClient:
    """카탈로그 조회와 run 생성은 provider를 부르지 않는다 — 부르면 그 자리에서 실패한다."""

    def complete_structured(self, request):  # noqa: ANN001 - 테스트 더블
        raise AssertionError(f"provider called: {request.operation_name}")


def _never_called_clients() -> PocRoleClients:
    client = _NeverCalledAuthorClient()
    return PocRoleClients(dialogue=client, assessor=client, final=client)


def _write_json(path: Path, payload: dict) -> None:
    """§5.2의 인코딩 규칙(BOM 없는 UTF-8, LF, NUL 없음)을 지켜 저작한다."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _author_fixture_tree(root: Path) -> Path:
    """quest 1 + persona 1 + relationship profile 3을 담은 publish 입력 트리."""

    data_dir = root / "fixture-data"
    for kind_dir in ("personas", "relationship_profiles", "quests", "chapters", "models"):
        (data_dir / kind_dir).mkdir(parents=True, exist_ok=True)

    # persona는 실 r5를 복제해 식별자만 바꾼다 — loop id 집합이 그대로라 프로필의
    # `enabledLoopRefs`가 계속 유효하고, 이 테스트가 검증하려는 건 persona 저작이
    # 아니라 "연결"이기 때문이다.
    persona = json.loads(
        (REPO / "data" / "personas" / "han-seoyun-musical-r5.json").read_text(
            encoding="utf-8"
        )
    )
    persona["personaId"] = FIXTURE_PERSONA_ID
    persona["revision"] = FIXTURE_PERSONA_REVISION
    persona["displayName"] = "윤하린"
    _write_json(data_dir / "personas" / f"{FIXTURE_PERSONA_REVISION}.json", persona)

    bindings = []
    for chapter_id, source_revision in FIXTURE_CHAPTERS:
        profile = json.loads(
            (
                REPO / "data" / "relationship_profiles" / f"{source_revision}.json"
            ).read_text(encoding="utf-8")
        )
        revision = f"fixture-yun-harin-{chapter_id.lower()}-r1"
        profile["profileId"] = revision.removesuffix("-r1")
        profile["revision"] = revision
        profile["personaId"] = FIXTURE_PERSONA_ID
        _write_json(
            data_dir / "relationship_profiles" / f"{revision}.json", profile
        )
        bindings.append({"chapterId": chapter_id, "profileRevision": revision})

    _write_json(
        data_dir / "quests" / f"{FIXTURE_QUEST_REVISION}.json",
        {
            "schemaVersion": "character-quest-v1",
            "questRevision": FIXTURE_QUEST_REVISION,
            "characterId": FIXTURE_CHARACTER_ID,
            "display": {
                "name": "윤하린",
                "tagline": "픽스처 전용 합성 캐릭터",
                # 실 캐릭터(1, 2) 뒤에 결정론적으로 붙는다.
                "order": 99,
            },
            "personaRevision": FIXTURE_PERSONA_REVISION,
            "chapters": bindings,
        },
    )
    return data_dir


@pytest.mark.pg
def test_fixture_character_is_not_in_the_repository_tree() -> None:
    """전제 확인 — 이 캐릭터를 아는 코드도 파일도 저장소에 없다."""

    authored = {quest.character_id for quest in list_quests(FileContentSource(REPO / "data"))}

    assert FIXTURE_CHARACTER_ID not in authored
    assert not (REPO / "data" / "quests" / f"{FIXTURE_QUEST_REVISION}.json").exists()


@pytest.mark.pg
def test_publishing_a_fixture_quest_adds_a_playable_character(
    pg_clean, pg_content_clean, tmp_path
) -> None:
    engine = pg_content_clean

    # 1) 실 트리를 먼저 발행한다 — 챕터 자산 pointer와 모델 설정이 여기서 온다.
    publish(data_dir=REPO / "data", engine=engine)

    # 2) 픽스처 트리를 발행한다. 코드 변경은 0줄이다.
    report = publish(data_dir=_author_fixture_tree(tmp_path), engine=engine)
    assert report.created == 5  # persona 1 + profile 3 + quest 1

    source = PostgresContentSource(engine)
    assert source.pointer("quest", FIXTURE_CHARACTER_ID) == FIXTURE_QUEST_REVISION

    store = PocRunStore(
        pipeline_factory=PocPipelineFactory(
            _never_called_clients(), content_source=source
        ),
        repository=PostgresSplitRunRepository(engine),
        content_source=source,
    )

    # 3) 카탈로그에 등장한다 — display.order=99라 결정론적으로 맨 뒤다.
    catalog = store.list_characters()
    assert catalog[-1]["characterId"] == FIXTURE_CHARACTER_ID
    entry = catalog[-1]
    assert entry["name"] == "윤하린"
    assert entry["tagline"] == "픽스처 전용 합성 캐릭터"
    assert [chapter["chapterId"] for chapter in entry["chapters"]] == [
        chapter_id for chapter_id, _ in FIXTURE_CHAPTERS
    ]
    assert [chapter["number"] for chapter in entry["chapters"]] == [1, 2, 3]
    # 챕터 메타는 코드가 소유하므로 실 캐릭터와 같은 문자열이다.
    assert entry["chapters"][0]["title"] == "카페 첫 만남"

    # 4) run이 만들어지고 콘텐츠 revision이 pin된다.
    created = store.create(
        character_id=FIXTURE_CHARACTER_ID, chapter_id="FIRST_MEETING_CAFE"
    )
    assert created["characterId"] == FIXTURE_CHARACTER_ID
    assert created["chapterId"] == "FIRST_MEETING_CAFE"
    assert created["chapter"]["turnLimit"] == 15

    persisted = PostgresSplitRunRepository(engine).load_run(created["runId"])
    # `PersistedRun`에는 persona_revision 필드가 없다(포트 정의 확인). persona는 pin된
    # quest를 거쳐 확인한다 — pin이 권위라는 §9.3의 경로를 그대로 밟는 셈이다.
    assert (
        resolve_quest(source, persisted.content_revisions["quest"]).persona_revision
        == FIXTURE_PERSONA_REVISION
    )
    assert persisted.content_revisions["quest"] == FIXTURE_QUEST_REVISION
    assert (
        persisted.content_revisions["relationship_profile"]
        == "fixture-yun-harin-first_meeting_cafe-r1"
    )
```

- [ ] **Step 2: 실패 확인**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
docker compose up -d postgres
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc \
  uv run pytest tests/test_content_fixture_character.py -v -m pg
```
Expected: FAIL — `test_publishing_a_fixture_quest_adds_a_playable_character`가 `assert catalog[-1]["characterId"] == "fixture-yun-harin"` 또는 pin 단언에서 실패(또는 `report.created == 5` 불일치). 첫 테스트(`..._is_not_in_the_repository_tree`)는 PASS여야 한다.

> `RQC_DATABASE_URL` 없이 돌리면 두 테스트 모두 `pg` 마커로 skip된다 — skip은 통과가 아니다(§12.1 함정 8).

- [ ] **Step 3: 실패 원인 좁히기(구현이 아니라 픽스처 저작 조정)**

이 태스크에는 새 프로덕션 코드가 없다. 실패가 나면 원인은 셋 중 하나다.
- `report.created` 불일치 → publish가 세는 단위 확인(`uv run python -c "from relationship_quest_chat.content_cli.publish import PublishReport; print(PublishReport.__doc__)"`) 후 기대값 수정
- `validate_for` 실패 → 프로필의 `personaId`/`appliesToStage`/`enabledLoopRefs`가 복제 원본과 어긋난 것. `chapterId` 필드도 원본 그대로여야 한다
- `content_revisions` 키 이름 → Phase 3 산출물의 `Mapping[str, str]` 키(`"quest" | "relationship_profile" | "chapter_asset"`) 확인:
```bash
grep -n "content_revisions" src/relationship_quest_chat/poc_api/service.py | head
```
어떤 경우에도 **프로덕션 코드를 고쳐 통과시키지 않는다** — 고쳐야 한다면 그건 Phase 2/3의 결함이며 해당 페이즈에서 다룬다.

- [ ] **Step 4: 통과 확인**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc \
  uv run pytest tests/test_content_fixture_character.py -v -m pg
```
Expected: PASS — 2 passed

- [ ] **Step 5: 오염 없음 확인(§11.3)**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc \
  uv run pytest tests/test_content_fixture_character.py -v -m pg
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc \
  uv run pytest -q
git status --short -- data/
```
Expected: 연속 2회 실행 모두 PASS(`pg_content_clean`이 앞선 발행을 비우므로 §7.2-4a hash 불일치가 나지 않는다), 전체 스위트 PASS, `data/`에 변경 0줄

- [ ] **Step 6: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add tests/test_content_fixture_character.py
git commit -m "test(content): prove a fixture character needs no code change"
```

---

### Task 7: 문서 갱신 — 콘텐츠 저장소와 publish 절차

**Files:**
- Modify: `CLAUDE.md:57-92`(§2 현재 파이프라인), `CLAUDE.md:163-224`(§5 구현된 핵심 파일)
- Modify: `README.md:73-101`(POC API와 DB 모드)
- Test: 없음(문서). 검증은 grep과 실제 명령 실행이다.

**Interfaces:**
- Consumes: Phase 1~4의 최종 파일 배치
- Produces: 다음 작업자가 이전 대화 없이 콘텐츠 릴리스를 실행할 수 있는 handoff

- [ ] **Step 1: CLAUDE.md §2 — 파이프라인 앞에 콘텐츠 해석 단계 추가**

`CLAUDE.md:59`의 ```` ```text ```` 블록 **위**에 삽입:
```markdown
런타임 앞에 콘텐츠 해석 단계가 하나 있다. 서빙 서버는 `data/`를 읽지 않는다 —
persona·관계 프로필·quest·챕터 자산·모델 설정 5종은 `content_definitions`(불변 revision
본문)와 `content_pointers`(현재 서빙본)에서 온다.

```text
POST /v1/runs
  → quest pointer(characterId) → quest 정의
  → personaRevision / chapters[chapterId].profileRevision / chapter_asset pointer(chapterId)
  → 해석된 revision 전부를 chapter_runs.content_revisions 에 pin
  → 이후 이 run의 rehydration은 pointer가 아니라 pin을 읽는다

GET /v1/characters
  → list_quests(정렬: display.order → characterId) × chapter_module(chapterId)
  → number는 quest chapters 배열의 1-기반 인덱스, 챕터 메타 문구는 모듈이 소유
```

pin이 권위이므로 콘텐츠를 publish해 pointer를 옮겨도 **이미 ACTIVE/RESOLVING인 run은
도중에 다른 persona·프로필·자산으로 바뀌지 않는다.** 반영 범위는 카탈로그 응답과 이후
새로 만들어지는 run이다.
```
(`CLAUDE.md:92` 끝 문단 뒤에도 한 줄 덧붙인다)
```markdown
콘텐츠 정의 설계 정본은
`docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`다.
```

- [ ] **Step 2: CLAUDE.md §5 — 핵심 파일 목록에 콘텐츠 축 추가**

`CLAUDE.md:224`(`- src/.../poc_api/service.py` 항목 끝) 뒤, `## 6. 현재 검증 상태` 앞에 삽입:
```markdown
- `src/relationship_quest_chat/domain/chapter/module_registry.py`
  - chapterId → 계약 빌더·시작 관계 정본·표시 메타(`title`/`goal_summary`/`turn_limit`/
    `entry_stage`/`kernel_ready`). 흩어져 있던 `poc_api/chapters.py:CHAPTERS`와
    `chapter_progression.py:_CONTRACT_BUILDERS`가 여기로 수렴했다
- `src/relationship_quest_chat/ports/content_registry.py`,
  `src/relationship_quest_chat/adapters/content/file_source.py`,
  `src/relationship_quest_chat/adapters/content/pg_source.py`
  - 콘텐츠 정의 포트와 파일/pg 이중 adapter. **평가·테스트는 파일, 서빙은 pg**이며
    두 구현이 같은 revision에 같은 스펙을 돌려주는지를 계약 테스트가 고정한다
- `src/relationship_quest_chat/domain/quest/models.py`, `data/quests/`
  - `character-quest-v1` — 캐릭터의 챕터 시퀀스 + 챕터별 profileRevision + personaRevision
    + display. "연결"의 정본이고 선행 DAG와 카탈로그 `number`가 여기서 파생된다
- `src/relationship_quest_chat/content_cli/` (`relationship-quest-content`)
  - `publish`(git `data/` → DB, 멱등, 교차 참조 검증, 이미 발행된 revision의 내용이
    바뀌면 전체 중단)와 `verify`(드리프트 검사, 무기록)
- `src/relationship_quest_chat/adapters/storage/postgres/content_schema.py`,
  `migrations/versions/0002_content_definitions.py`
  - 콘텐츠 테이블 2개(**chat metadata와 분리된 별도 MetaData** — 0001의 `create_all`이
    건드리지 않는다)와 `chapter_runs.content_revisions` nullable 컬럼
- `src/relationship_quest_chat/poc_api/service.py`의 `list_characters()`,
  `src/relationship_quest_chat/poc_api/app.py`의 `GET /v1/characters`,
  `apps/poc-web/src/api/catalog.ts`
  - 카탈로그 API와 그 프론트 소비자. `apps/poc-web/src/config/catalog.ts`의 하드코딩
    카탈로그는 삭제됐고, 캐릭터·챕터 목록·문구·`kernelReady`는 전부 서버에서 온다
```

- [ ] **Step 3: CLAUDE.md §9 — 함정 항목 추가**

`CLAUDE.md:524`의 `## 9. 알려진 제한과 함정` 목록 끝(현재 15번 뒤)에 추가:
```markdown
16. **콘텐츠 릴리스는 `alembic upgrade head` → `relationship-quest-content publish` 순서다.**
    publish는 서버 재시작을 요구하지 않지만, 반영 범위는 카탈로그와 **이후 새로 만들어지는
    run**이다. 진행 중 run은 `chapter_runs.content_revisions` pin을 계속 쓴다.
17. **이미 발행된 revision의 내용을 고치면 publish가 전체 중단한다.** 이것이 "versioned
    asset 제자리 수정 금지"의 기계적 강제다. 내용을 바꾸려면 새 revision을 만든다.
18. **콘텐츠 테이블은 `pg_clean`이 비우지 않는다**(별도 MetaData). "빈 목록" 계열 테스트와
    픽스처 발행은 `pg_content_clean`을 명시적으로 요구하고, 픽스처 revision에는
    `fixture-` 접두사를 붙인다.
19. **`apps/poc-web`에는 테스트 러너가 없다.** `tsconfig.app.json`이 `*.test.ts`를 타입체크에서
    제외하고 있고 프론트 게이트는 `npm run build`(`tsc -b && vite build`) 하나다. vitest를
    들이면 그 `exclude`를 지운다.
```

- [ ] **Step 4: README — publish 절차와 프론트 실행 절차**

`README.md:85`(`uv run uvicorn ...` 코드 블록 끝) 뒤에 삽입:
```markdown
콘텐츠 정의(persona·관계 프로필·quest·챕터 자산·모델 설정)는 서버가 파일에서 읽지 않고
DB에서 서빙합니다. 저작 정본은 계속 git `data/`이고, publish CLI가 DB로 밀어 넣습니다.

```bash
uv run alembic upgrade head                  # 0002까지 (콘텐츠 테이블 포함)
uv run relationship-quest-content publish    # data/ → content_definitions/content_pointers
uv run relationship-quest-content verify     # 드리프트 검사(무기록). 드리프트 있으면 exit 1
```

`publish`는 멱등입니다. 두 번 실행하면 전부 `unchanged`이고, **이미 발행된 revision의 내용이
바뀌었으면 아무것도 쓰지 않고 실패**합니다. 롤백은 git에서 파일을 되돌린 뒤 `publish`를 다시
실행하는 것입니다 — 옛 revision 행은 이미 DB에 있으므로 pointer만 되돌아갑니다.

캐릭터 추가는 코드 변경이 아니라 콘텐츠 릴리스입니다. `data/quests/<character>-quest-v1.json`
1개와 그 quest가 pin하는 persona·챕터별 관계 프로필을 저작하고 `publish`하면
`GET /v1/characters`에 즉시 나타납니다(서버 재시작 불필요).

```bash
curl -s localhost:8010/v1/characters | jq '.[].characterId'
```

프론트(`apps/poc-web`)는 이 카탈로그를 받아 캐릭터·챕터 목록을 그립니다. 하드코딩 카탈로그는
없습니다.

```bash
cd apps/poc-web
npm install
npm run build                      # 게이트: tsc -b && vite build
VITE_API_BASE_URL=http://127.0.0.1:8010 npm run dev
VITE_API_MODE=mock npm run dev     # 백엔드 없이 UI만
```
```

- [ ] **Step 5: 문서가 실제와 맞는지 확인**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
grep -n "relationship-quest-content" pyproject.toml README.md CLAUDE.md
uv run relationship-quest-content --help
ls data/quests/
grep -rn "config/catalog" apps/poc-web/src/ || echo "hardcoded catalog gone"
```
Expected: `pyproject.toml`의 console script 등록이 문서와 일치, `--help`가 `publish`/`verify` 두 서브커맨드 출력, `data/quests/`에 quest JSON 2개, 프론트에 `config/catalog` import 0건

- [ ] **Step 6: 페이즈 게이트 전체 실행**

Run:
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
docker compose up -d postgres
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc uv run pytest -q
uv run ruff check .
(cd apps/poc-web && npm run build)
```
Expected:
- pytest: 전량 통과, skip 0(pg 74건 포함 실행됨)
- ruff: `docs/character-authoring/modern-women-100-v1/validate_portfolio.py:308` `I001` 1건 외 새 오류 없음
- npm run build: `tsc -b` 무오류 + `vite build` 성공

- [ ] **Step 7: 커밋**
```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add CLAUDE.md README.md
git commit -m "docs: record the content store and publish procedure"
```

---

### Phase 4 완료 기준 (§12.4 대조)

| 기준 | 증거 |
|---|---|
| §12.4-2 합성 픽스처 캐릭터 코드 무수정 연결 | `tests/test_content_fixture_character.py` 2건 PASS (`-m pg`) |
| §12.4-3 프론트 목록이 API에서 옴 | `apps/poc-web/src/config/catalog.ts` 삭제, `grep -rn "config/catalog" apps/poc-web/src` 0건, `npm run build` PASS |
| §12.3 카탈로그 API 응답 shape·정렬·run DTO 일치 | `tests/test_poc_character_catalog.py` 7건 PASS |
| §10.3 앱 import·요청 시점 지연 구성 | `test_poc_app.py::test_importing_app_module_does_not_require_gemini_api_key` + `test_catalog_route_never_builds_provider_clients` |
| §12.4-4 게이트 | Task 7 Step 6의 세 명령 |

**이 페이즈에서 다루지 않는 것**: `pg_content_clean` 위 "빈 DB → 빈 카탈로그" 테스트는 Phase 2의
fixture 스위트에 속한다. 프론트 테스트 러너(vitest/msw) 도입은 별도 작업이며, 그때
`apps/poc-web/tsconfig.app.json`의 `exclude`를 지우고 `src/state/progress.test.ts`·
`src/api/mock/handlers.test.ts`를 실제로 돌린다(후자는 현재 `CreateRunResponse`에 없는
`activeRunId`/`unlockedChapterIds`/`questSessionId`를 참조하므로 그 작업에서 함께 정합시켜야 한다).

---

