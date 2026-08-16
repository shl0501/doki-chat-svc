# Phase A: Chapter Snapshot Off Application

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 포트와 storage가 `application.split_runtime`을 보지 않게 하고, domain이 챕터 자산 파일을 열지 않게 한다.

**Architecture:** 스냅샷 값 객체와 `initial_snapshot()`은 `domain/chapter/snapshot.py`가 소유한다. `SplitChapterRuntime`은 application에 남고 `start()`는 `initial_snapshot()`을 부른다. `load_chapter_assets`는 `adapters/content/chapter_files.py`로 옮긴다. 이름은 A에서 바꾸지 않는다.

**Tech Stack:** 기존 패키지, pytest AST 경계 테스트, ruff.

## Global Constraints

- 스펙: `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §5
- 공개 HTTP·DTO·SSE 불변
- 스냅샷/런타임 **이름 유지** (`SplitChapterSnapshot` 등)
- `LocalPersonaRegistry` 파일 IO는 이번 페이즈 금지 (D)
- `test_poc_*` 파일명 유지
- 역사 `docs/superpowers/**` 개명 금지
- 커밋 메시지: `.gitmessage`. `Refs:` 없음
- 한 태스크가 초록이 된 뒤에만 다음 태스크

## File map

| 파일 | 책임 |
|---|---|
| `domain/chapter/snapshot.py` | 스냅샷 타입 + `initial_snapshot` |
| `application/split_runtime.py` | `SplitChapterRuntime`만. 타입은 domain에서 import 후 re-export |
| `ports/split_run_repository.py` | snapshot을 domain에서 import |
| `adapters/storage/split_serde.py` | `initial_snapshot`, application 없음 |
| `adapters/storage/split_in_memory.py` | domain snapshot |
| `adapters/storage/postgres/repository.py` | domain snapshot |
| `adapters/content/chapter_files.py` | `load_chapter_assets` |
| `domain/chapter/template_assets.py` | 파서·dataclass만 |
| `domain/chapter/contract.py` | ch2/ch3 `assets` 필수 |
| `domain/prompting/split.py` | `assets` 필수 |
| `tests/test_hexagonal_boundaries.py` | A 화살표 잠금 |
| `tests/test_chapter_snapshot.py` | `initial_snapshot` 단위 |

---

### Task 1: 화살표 테스트를 먼저 빨갛게

**Files:**
- Modify: `tests/test_hexagonal_boundaries.py`
- Test: 같은 파일

**Interfaces:**
- Consumes: 기존 `_imported_modules`
- Produces: `test_ports_do_not_import_application`, `test_driven_adapters_do_not_import_application`, `test_domain_does_not_load_chapter_asset_files`

- [ ] **Step 1: 실패하는 경계 테스트를 추가한다**

```python
def test_ports_do_not_import_application() -> None:
    imported = _imported_modules(SRC / "ports")
    leaked = {name for name in imported if name.startswith("relationship_quest_chat.application")}
    assert leaked == set()


def test_driven_adapters_do_not_import_application() -> None:
    imported = set()
    for name in ("storage", "llm", "content", "internal"):
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.application")
    }
    assert leaked == set()


def test_domain_does_not_load_chapter_asset_files() -> None:
    imported = _imported_modules(SRC / "domain")
    assert "relationship_quest_chat.adapters.content.chapter_files" not in imported
    text = "\n".join(path.read_text() for path in (SRC / "domain").rglob("*.py"))
    assert "def load_chapter_assets" not in text
    assert "data" + "/chapters" not in text.replace("\\", "/")
```

`data/chapters` 문자열은 주석에도 있으면 실패한다. domain 주석에서 그 경로를 지우거나
테스트는 정의만 본다. 구현 시 **정의**만 검사하도록 아래를 쓴다.

```python
def test_domain_does_not_define_load_chapter_assets() -> None:
    for path in (SRC / "domain").rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "load_chapter_assets":
                raise AssertionError(f"{path} defines load_chapter_assets")
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if getattr(target, "id", None) == "_DEFAULT_CHAPTER_ASSET_DIRECTORY":
                        raise AssertionError(f"{path} keeps a chapter-asset directory constant")
```

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py::test_ports_do_not_import_application tests/test_hexagonal_boundaries.py::test_driven_adapters_do_not_import_application tests/test_hexagonal_boundaries.py::test_domain_does_not_define_load_chapter_assets`

Expected: FAIL. ports가 `application.split_runtime`을 보고, storage가 같은 모듈을 보고, domain에 `load_chapter_assets`가 있다.

- [ ] **Step 3: 이 태스크는 구현 없이 커밋한다**

실패하는 테스트만 랜딩한다. 다음 태스크가 초록으로 만든다.

```bash
git add tests/test_hexagonal_boundaries.py
git commit -m "$(cat <<'EOF'
test(hex): lock ports and storage off application

[왜]
포트가 application 스냅샷을 보는 역방향을 테스트로 먼저 고정한다.

[무엇을]
- ports↛application, driven↛application, domain load_chapter_assets 금지 테스트

[영향]
이 커밋만으로는 스위트가 빨갛다. 다음 태스크가 구현한다.
EOF
)"
```

이 저장소는 빨간 main을 싫어하면 Step 3을 건너뛰고 Task 2와 한 커밋으로 묶어도 된다.
기본은 **한 커밋에 테스트+구현**(Task 2 끝). Task 1 단독 커밋은 선택.

---

### Task 2: 스냅샷 타입과 `initial_snapshot`

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/snapshot.py`
- Modify: `src/relationship_quest_chat/application/split_runtime.py`
- Test: `tests/test_chapter_snapshot.py` (신설)
- Test: `tests/test_split_chapter_runtime.py` (기존 start 케이스 유지)

**Interfaces:**
- Consumes: `SplitChapterRuntime.start()`의 검증·조립 본문
- Produces:

```python
def initial_snapshot(
    run_id: str,
    *,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    template: CoreChapterTemplate | None = None,
    initial_state: RelationshipState | None = None,
    opening_dialogue: str | None = None,
) -> SplitChapterSnapshot: ...
```

`SplitChapterRuntime.start`는 이 함수를 그대로 호출하고 엔진을 만들지 않은 채
같은 스냅샷을 반환한다.

- [ ] **Step 1: `initial_snapshot` 단위 테스트를 쓴다**

```python
# tests/test_chapter_snapshot.py
from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
from relationship_quest_chat.domain.chapter.snapshot import initial_snapshot
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage


def _empty_assets(chapter_id: str = "FIRST_MEETING_CAFE") -> ChapterPromptAssets:
    return ChapterPromptAssets(
        chapter_asset_id="test",
        chapter_id=chapter_id,
        scene_facts=(),
        relationship_canon=(),
        activity_candidates=(),
    )


def test_initial_snapshot_allows_implicit_stranger_for_first_meeting() -> None:
    snap = initial_snapshot(
        "run_1",
        contract=first_meeting_contract(),
        assets=_empty_assets(),
    )
    assert snap.run_id == "run_1"
    assert snap.assessed_through_turn == 0
    assert snap.dialogue_turns == ()


def test_initial_snapshot_rejects_missing_state_when_entry_is_not_stranger() -> None:
    from relationship_quest_chat.domain.chapter.contract import first_date_contract
    import pytest

    assets = ChapterPromptAssets(
        chapter_asset_id="test",
        chapter_id="FIRST_DATE_MUSICAL",
        scene_facts=(),
        relationship_canon=("x",),
        activity_candidates=(),
    )
    # first_date_contract는 Task 4에서 assets 필수가 된다. Task 2 동안은
    # 아직 선택이라 이 테스트는 first_date_contract(assets=assets)로 쓴다.
    with pytest.raises(Exception, match="explicit initial_state"):
        initial_snapshot(
            "run_2",
            contract=first_date_contract(assets=assets),
            assets=assets,
        )
```

Task 2 시점의 `first_date_contract`는 아직 파일 폴백이 있다. 테스트는
`assets=`를 넘기면 폴백을 안 탄다. Task 4가 시그니처를 필수로 바꿔도 이 호출은 유효.

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

Run: `uv run pytest -q tests/test_chapter_snapshot.py`
Expected: FAIL — `domain.chapter.snapshot` 없음.

- [ ] **Step 3: 타입과 `initial_snapshot`을 옮긴다**

`application/split_runtime.py`의 dataclass 다섯 개와 `start()` 검증 본문을
`domain/chapter/snapshot.py`로 옮긴다. `SplitRuntimeViolation`은 application에 남긴다.
`initial_snapshot`은 같은 조건에서 `ValueError` 또는 domain 전용
`ChapterSnapshotError(ValueError)`를 던진다. application `start()`는 그걸
`SplitRuntimeViolation`으로 감싸도 되고, 예외 타입을 공유해도 된다.

결정(고정): **검증 예외는 지금과 같은 `SplitRuntimeViolation`을 쓰지 않는다.**
domain이 application 예외를 보면 화살표가 깨진다. domain은
`ChapterSnapshotError(ValueError)`를 던지고, `SplitChapterRuntime.start()`가
`except ChapterSnapshotError as exc: raise SplitRuntimeViolation(str(exc)) from exc`.
기존 `test_split_chapter_runtime.py`의 `start()` 예외 타입은 그대로다.

serde는 Task 3에서 `ChapterSnapshotError`/`initial_snapshot`을 직접 부른다.

`application/split_runtime.py` 하단:

```python
from relationship_quest_chat.domain.chapter.snapshot import (
    AssessmentSubmission,
    BeatResolution,
    DialogueTurn,
    FinalProposal,
    SplitChapterSnapshot,
)

__all__ = [
    "AssessmentSubmission",
    "BeatResolution",
    "DialogueTurn",
    "FinalProposal",
    "SplitChapterRuntime",
    "SplitChapterSnapshot",
    "SplitRuntimeViolation",
]
```

기존 `from application.split_runtime import SplitChapterSnapshot`는 유지된다.

- [ ] **Step 4: 테스트를 통과시킨다**

Run: `uv run pytest -q tests/test_chapter_snapshot.py tests/test_split_chapter_runtime.py tests/test_split_serde.py`
Expected: PASS. 경계 테스트 `test_ports_do_not_import_application`은 아직 FAIL.

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/chapter/snapshot.py \
  src/relationship_quest_chat/application/split_runtime.py \
  tests/test_chapter_snapshot.py tests/test_hexagonal_boundaries.py
git commit -m "$(cat <<'EOF'
refactor(domain): own chapter snapshot types

[왜]
포트와 storage가 application 런타임을 보고 있다. 값 객체는 domain이 소유해야 한다.

[무엇을]
- SplitChapterSnapshot과 구성 타입을 domain/chapter/snapshot.py로 옮긴다
- initial_snapshot으로 빈 스냅샷 조립을 추출한다
- application.split_runtime은 타입을 re-export한다

[영향]
공개 HTTP 불변. 심볼 이름 불변. 다음 태스크가 포트·storage import를 돌린다.
EOF
)"
```

---

### Task 3: 포트와 storage가 domain을 보게

**Files:**
- Modify: `ports/split_run_repository.py`
- Modify: `adapters/storage/split_serde.py`
- Modify: `adapters/storage/split_in_memory.py`
- Modify: `adapters/storage/postgres/repository.py`
- Test: `tests/test_hexagonal_boundaries.py`
- Test: `tests/test_split_serde.py`

**Interfaces:**
- Consumes: `initial_snapshot`, `SplitChapterSnapshot` from domain
- Produces: storage/ports에 `relationship_quest_chat.application` 문자열 없음

- [ ] **Step 1: serde가 `SplitChapterRuntime()`을 안 쓰는지 테스트를 보강한다**

`tests/test_split_serde.py`의 `test_split_serde_does_not_import_the_poc_api_layer` 옆에:

```python
def test_split_serde_does_not_import_application() -> None:
    tree = ast.parse(Path(split_serde_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    leaked = [name for name in sorted(imported) if name.startswith("relationship_quest_chat.application")]
    assert leaked == []
```

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

Run: `uv run pytest -q tests/test_split_serde.py::test_split_serde_does_not_import_application`
Expected: FAIL.

- [ ] **Step 3: import를 돌리고 `snapshot_from_rows`가 `initial_snapshot`을 부른다**

`split_serde.py`의

```python
base = SplitChapterRuntime().start(...)
```

를

```python
base = initial_snapshot(
    run_id,
    contract=resolved_contract,
    assets=resolved_assets,
    initial_state=resolved_initial_state,
)
```

로 바꾼다. `assets is None`이면 파일을 열지 말고 기존 `SplitSerdeError`를 던진다
(메시지: `snapshot_from_rows requires assets`). 파일 폴백 삭제는 이 태스크에서 한다.

`split_in_memory.py` / `postgres/repository.py` / `ports/split_run_repository.py`는
import 경로만 `domain.chapter.snapshot`으로 바꾼다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py::test_ports_do_not_import_application tests/test_hexagonal_boundaries.py::test_driven_adapters_do_not_import_application tests/test_split_serde.py tests/test_split_run_repository_contract.py tests/test_poc_store_persistence.py`
Expected: 두 경계 테스트 PASS. serde 호출부가 `assets=`를 안 넘기면 그 테스트를 고친다.

`adapters/observability`가 application을 import하는 것은 이 테스트 대상이 아니다
(`internal/storage/llm/content`만). E에서 옮긴다.

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/ports/split_run_repository.py \
  src/relationship_quest_chat/adapters/storage \
  tests/test_split_serde.py tests/test_hexagonal_boundaries.py
git commit -m "$(cat <<'EOF'
refactor(storage): read chapter snapshot from domain

[왜]
저장소 어댑터가 application 런타임을 생성해 빈 스냅샷을 만들고 있다.

[무엇을]
- 포트·in-memory·postgres·serde가 domain.chapter.snapshot을 본다
- serde는 initial_snapshot을 쓰고 assets 없이 파일을 열지 않는다

[영향]
평가·테스트의 snapshot_from_rows 호출은 assets를 넘겨야 한다.
EOF
)"
```

---

### Task 4: `load_chapter_assets`를 content adapter로

**Files:**
- Create: `src/relationship_quest_chat/adapters/content/chapter_files.py`
- Modify: `domain/chapter/template_assets.py` — 로더 삭제, 파서만
- Modify: `domain/chapter/contract.py` — `first_date_contract` / `some_date_contract`의 `assets` 필수
- Modify: `domain/prompting/split.py` — assets 폴백 삭제
- Modify: evaluation / tests / serde 호출부의 import
- Test: `tests/test_chapter_template_assets.py`
- Test: `tests/test_hexagonal_boundaries.py::test_domain_does_not_define_load_chapter_assets`

**Interfaces:**
- Consumes: 현행 `load_chapter_assets(chapter_id, *, directory=...)`
- Produces: 같은 시그니처가 `adapters.content.chapter_files`에 있다

- [ ] **Step 1: 계약 빌더가 assets 없이 깨지는지 테스트를 추가한다**

```python
# tests/test_chapter_contract.py
def test_first_date_contract_requires_assets() -> None:
    import pytest
    with pytest.raises(TypeError):
        first_date_contract()
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/test_chapter_contract.py::test_first_date_contract_requires_assets`
Expected: FAIL — 지금 `assets`는 선택이고 파일을 연다.

- [ ] **Step 3: 로더를 옮기고 시그니처를 필수로 바꾼다**

`first_date_contract(*, assets: ChapterPromptAssets) -> ChapterContract`
`some_date_contract(*, assets: ChapterPromptAssets) -> ChapterContract`

`split.py`의 `assets if assets is not None else load_chapter_assets(...)` 세 곳을
지우고 `assets is None`이면 `ValueError("chapter assets are required")`.

모든 `from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets`를
`from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets`로
돌린다. 제품 코드(domain/application)에는 새 import가 없어야 한다. 호출자는
evaluation, tests, adapters, 계약 테스트.

`rg "load_chapter_assets" src tests`로 잔여를 확인한다. domain에 정의가 없어야 한다.

- [ ] **Step 4: 통과 확인**

Run: `uv run ruff check src tests && uv run pytest -q tests/test_hexagonal_boundaries.py tests/test_chapter_contract.py tests/test_chapter_template_assets.py tests/test_split_prompting.py tests/test_split_chapter_runtime.py`
Expected: PASS. 이어서 `uv run pytest -q`.

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/adapters/content/chapter_files.py \
  src/relationship_quest_chat/domain/chapter/template_assets.py \
  src/relationship_quest_chat/domain/chapter/contract.py \
  src/relationship_quest_chat/domain/prompting/split.py \
  src tests
git commit -m "$(cat <<'EOF'
refactor(content): move chapter asset file IO to adapter

[왜]
domain 계약 빌더와 컴파일러가 git data/chapters를 직접 연다.

[무엇을]
- load_chapter_assets를 adapters/content/chapter_files.py로 옮긴다
- first_date/some_date 계약과 split compiler는 assets를 필수로 받는다

[영향]
테스트·평가 호출부는 adapter 로더를 import한다. 서빙은 계속 ContentDefinitionSource.
EOF
)"
```

---

### Task 5: A 게이트

- [ ] **Step 1: 전체 기본 스위트**

Run: `uv run ruff check src tests && uv run pytest -q`
Expected: 전부 PASS (pg는 skip).

- [ ] **Step 2: 스펙 §5.4 네 금지를 눈으로 대조한다**

`tests/test_hexagonal_boundaries.py`에 ports↛app, driven↛app, domain에 로더 정의 없음.

- [ ] **Step 3: 남은 잔여**

Run: `rg "SplitChapterRuntime\\(" src/relationship_quest_chat/adapters src/relationship_quest_chat/ports`
Expected: 매치 없음.

Phase A 끝. B로 넘어가기 전에 이 플랜의 커밋이 main에 있어야 한다.
