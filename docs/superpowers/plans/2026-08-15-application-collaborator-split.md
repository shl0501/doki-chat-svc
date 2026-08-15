# Application Collaborator Split Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `ContextBound`를 없애고 turn/close가 서로의 private을 부르지 않게 한다.

**Architecture:** `RunHandle`이 load/rehydrate/quest/pipeline만 소유한다. 배리어·정산 재개는 `ChapterClose`만. 교차 호출은 `TurnRecovery` / `ChapterSettlement` 공개 메서드다. HTTP와 `PocRunStore` 시그니처는 그대로다.

**Tech Stack:** 기존 `application/` 패키지, pytest, 아키텍처 AST 테스트.

## Global Constraints

- 스펙: `docs/superpowers/specs/2026-08-15-application-collaborator-split-design.md`
- 이번 사이클은 백로그 1+2만. `app.py` 축소와 `test_poc_*` 일괄 이전은 금지
- 공개 HTTP·DTO·SSE 불변
- `PocRunStore` 공개 메서드 시그니처 불변
- `application` → `poc_api` / `adapters` import 금지
- `ContextBound` 클래스 삭제
- `_replay` / `_handle_final` underscore 교차 호출 금지
- `bind_turns` 삭제
- 정산·배리어 알고리즘 변경 금지
- 커밋 메시지: `.gitmessage`. `Refs:` 없음
- 작업 디렉터리: `.worktrees/hexagonal-application-boundary` (`feat/hexagonal-application-boundary`)

## File map

| 파일 | 책임 |
|---|---|
| `application/collaborators.py` | `TurnRecovery`, `ChapterSettlement` 프로토콜 |
| `application/run_handle.py` | `AppContext`, `RunHandle` |
| `application/run_support.py` | `RunRecord`·헬퍼만. `ContextBound` 없음 |
| `application/chapter_close.py` | 배리어·정산 + 공개 settlement 메서드 |
| `application/turn_intake.py` | 공개 `replay` / `retry_pending_assessment` |
| `application/catalog.py` `journey.py` `run_query.py` | `RunHandle` 주입 |
| `poc_api/service.py` | 조립만 변경 (`bind_turns` 제거) |
| `tests/test_application_collaborators.py` | 교차 private 없음·ContextBound 없음 |

---

### Task 1: 금지 형태를 테스트로 잠근다

**Files:**
- Create: `tests/test_application_collaborators.py`

**Interfaces:**
- Consumes: 없음
- Produces: `test_context_bound_is_gone`, `test_turn_and_close_do_not_call_private_cross_methods`

- [ ] **Step 1: Write the failing tests**

```python
from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "src" / "relationship_quest_chat" / "application"


def test_context_bound_is_gone() -> None:
    text = (APP / "run_support.py").read_text()
    assert "class ContextBound" not in text


def _attribute_calls(path: Path) -> set[tuple[str, str]]:
    tree = ast.parse(path.read_text(), filename=str(path))
    found: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "self"
            and node.attr.startswith("_")
        ):
            found.add((node.value.attr, node.attr))
    return found


def test_turn_and_close_do_not_call_private_cross_methods() -> None:
    turn_calls = _attribute_calls(APP / "turn_intake.py")
    close_calls = _attribute_calls(APP / "chapter_close.py")
    forbidden = {
        ("_close", "_handle_final"),
        ("_close", "_retry_final"),
        ("_close", "_resume_no_proposal_settlement"),
        ("_turns", "_replay"),
        ("_turns", "_retry_pending_assessment"),
    }
    assert not (turn_calls & forbidden)
    assert not (close_calls & forbidden)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/test_application_collaborators.py`

Expected: FAIL. `class ContextBound`가 있고, `self._close._handle_final` / `self._turns._replay`가 남아 있다.

- [ ] **Step 3: Do not implement production moves in this task**

테스트만 둔다. 초록은 Task 3 커밋에서 만든다. 단독으로 빨간 테스트를 커밋하지 않는다.

---

### Task 2: `RunHandle`과 프로토콜

**Files:**
- Create: `src/relationship_quest_chat/application/collaborators.py`
- Create: `src/relationship_quest_chat/application/run_handle.py`
- Modify: `src/relationship_quest_chat/application/run_support.py`
- Test: `tests/test_application_collaborators.py`에 프로토콜 존재 스모크 추가 가능

**Interfaces:**
- Consumes: 현행 `AppContext`, `ContextBound`의 load/quest/pipeline 메서드
- Produces:

```python
# collaborators.py
class TurnRecovery(Protocol):
    def replay(self, rec: RunRecord, client_message_id: str) -> dict[str, Any] | None: ...
    def retry_pending_assessment(self, rec: RunRecord) -> None: ...

class ChapterSettlement(Protocol):
    def handle_final(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
    ) -> dict[str, Any]: ...
    def retry_final(
        self, rec: RunRecord, *, client_message_id: str | None = None
    ) -> dict[str, Any]: ...
    def resume_no_proposal_settlement(self, rec: RunRecord) -> dict[str, Any]: ...
    def await_assessment_barrier(
        self, rec: RunRecord, *, cutoff: int, turn_unchanged: bool = False
    ) -> None: ...
    def resume_settlement(self, rec: RunRecord) -> None: ...

# run_handle.py
@dataclass
class AppContext:  # 필드는 현행과 동일
    ...

class RunHandle:
    def __init__(self, ctx: AppContext) -> None: ...
    def require(self, run_id: str, *, user_id: str) -> RunRecord: ...
    def record(self, run_id: str, *, user_id: str) -> RunRecord | None: ...
    def sync(self, persisted: PersistedRun) -> RunRecord: ...
    def rehydrate(self, persisted: PersistedRun) -> RunRecord: ...
    def records_for(self, character_id: str, *, user_id: str) -> dict[str, RunRecord]: ...
    def quest(self, character_id: str) -> QuestSpec: ...
    def quest_with_release(self, character_id: str) -> tuple[QuestSpec, str | None]: ...
    def binding(self, quest: QuestSpec, chapter_id: str) -> QuestChapterBinding: ...
    def pipeline_for(self, ...) -> SplitModelPipeline: ...
```

`ContextBound`의 `_require` 등 본문을 `RunHandle`으로 **옮긴다.** 배리어/정산은 아직 `ContextBound`에 남겨도 되고, 이 태스크에서 close로 같이 옮겨도 된다. 남기면 Task 3이 옮긴다.

`run_support.py`에서 `class ContextBound`를 이 태스크 끝에 삭제하려면 catalog/journey/query/intake/close를 동시에 `RunHandle`로 바꿔야 한다. 한 커밋에 다 넣어도 된다(동작 불변 move).

권장 순서(한 커밋):

1. `collaborators.py` + `run_handle.py` 추가 (`AppContext` 이동 포함)
2. 다섯 서비스가 `RunHandle`을 필드로 들고 `self._handle.require(...)`를 부름. 잠시 `self._require = self._handle.require` 같은 별칭은 쓰지 말고 호출부를 치환한다
3. `_await_assessment_barrier` / `_resume_settlement` 본문을 `ChapterClose`로 옮기고, `TurnIntake`의 `self._resume_settlement` / `self._await_assessment_barrier`를 `self._settlement.resume_settlement` / `await_assessment_barrier`로 바꾼다
4. `ContextBound` 삭제
5. `PocRunStore`가 `RunHandle(ctx)`를 만들어 각 서비스에 넘긴다

- [ ] **Step 1: Add a protocol smoke test**

```python
def test_collaborator_protocols_exist() -> None:
    from relationship_quest_chat.application.collaborators import (
        ChapterSettlement,
        TurnRecovery,
    )
    from relationship_quest_chat.application.run_handle import RunHandle

    assert TurnRecovery
    assert ChapterSettlement
    assert RunHandle
```

- [ ] **Step 2: Run to see import fail**

Run: `uv run pytest -q tests/test_application_collaborators.py::test_collaborator_protocols_exist`

Expected: FAIL — 모듈 없음.

- [ ] **Step 3: Move handle + rewire services**

`PocRunStore.__init__` 조립 예:

```python
ctx = AppContext(...)
handle = RunHandle(ctx)
query = RunQuery(handle)
close = ChapterClose(handle, query)
turns = TurnIntake(handle, query, settlement=close)
close.set_recovery(turns)
catalog = CatalogService(handle)
journey = JourneyService(handle, query)
```

`ChapterClose.set_recovery`는 `TurnRecovery`만 받는다. `finalize`는 `self._recovery.replay` / `retry_pending_assessment`를 부른다. `bind_turns`는 삭제한다.

`TurnIntake`는 `ChapterSettlement`을 `self._settlement`로 들고,
`self._close._handle_final` → `self._settlement.handle_final` (공개 이름).

`ChapterClose`의 `_handle_final`을 `handle_final`로 rename한다. 내부 `_handle_final_enqueued`는 private으로 남긴다.

- [ ] **Step 4: Run tests**

Run:

```bash
uv run pytest -q tests/test_application_collaborators.py \
  tests/test_hexagonal_boundaries.py \
  tests/test_poc_store_facade.py \
  tests/test_poc_live_generation.py \
  tests/test_poc_journey.py \
  tests/test_poc_character_catalog.py \
  tests/test_wang_pack_runtime.py \
  tests/test_async_turn_output_api.py \
  tests/test_chat_worker.py
```

Expected: Task 1의 두 금지 테스트 포함 전부 PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application \
  src/relationship_quest_chat/poc_api/service.py \
  tests/test_application_collaborators.py
git commit -m "$(cat <<'EOF'
refactor(application): replace ContextBound with RunHandle

[왜]
파일은 나뉘었는데 모든 서비스가 정산·배리어를  inherited 해서 카탈로그도 settle을 본다.

[무엇을]
- RunHandle이 load/rehydrate/quest/pipeline만 소유한다
- 배리어·정산은 ChapterClose 공개 메서드다
- TurnRecovery/ChapterSettlement로 private 교차 호출을 없앤다
- ContextBound와 bind_turns를 삭제한다

[영향]
공개 HTTP 불변. PocRunStore 시그니처 불변.
EOF
)"
```

---

### Task 3: 교차 private가 없는지 고정하고 스위트

**Files:**
- Modify: `tests/test_application_collaborators.py` (이미 Task 1에 있음 — 이 태스크는 초록 확인 + 전체 스위트)

**Interfaces:**
- Consumes: Task 2의 공개 메서드 이름
- Produces: 기본 스위트 초록

- [ ] **Step 1: Confirm no leftover ContextBound or bind_turns**

Run:

```bash
rg "class ContextBound|bind_turns|_close\._handle_final|_turns\._replay" \
  src/relationship_quest_chat
```

Expected: 매치 없음 (테스트 문자열 제외).

- [ ] **Step 2: Run the default suite**

Run: `uv run pytest -q && uv run ruff check src/relationship_quest_chat tests/test_application_collaborators.py tests/test_hexagonal_boundaries.py`

Expected: 스위트 PASS. ruff는 이번 파일만 강제한다. 레포 전역 I001(authoring 스크립트)은 고치지 않는다.

- [ ] **Step 3: Commit only if Step 1–2 produced extra lock comments or test tweaks**

추가 변경이 없으면 커밋하지 않는다.

---

## Spec coverage

| 스펙 | 태스크 |
|---|---|
| §2 백로그 4개 기록 | 스펙 문서 (구현 없음) |
| §2 이번 사이클 1+2만 | Global Constraints |
| §3 RunHandle / close 정산 / 공개 교차 | 2 |
| §4 프로토콜·조립 | 2 |
| §5 하지 않는 것 | Global Constraints |
| §6 ContextBound 없음, underscore 교차 없음, bind_turns 없음 | 1, 2, 3 |
| §7 백로그 3·4 | 문서만 |
