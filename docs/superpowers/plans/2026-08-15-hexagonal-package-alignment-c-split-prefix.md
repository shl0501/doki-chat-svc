# Phase C: Drop `split_` From Serving Types

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 현행 서빙 타입에서 `split_` 접두사를 뺀다. 별칭 한 주기. evaluation 러너 파일명과 `in_memory.py`는 건드리지 않는다.

**Architecture:** B 착지 후. 정본 파일에 구 클래스 **정의**가 없고 별칭만 있다.

**Tech Stack:** git mv, 별칭, pytest.

## Global Constraints

- 스펙 §7
- `split_in_memory.py` 파일명 유지 (`in_memory.py`는 D)
- `ports/split_managed_prompt.py` 파일명 유지 (D)
- `evaluation/split_*.py` 파일명 유지, import만 갱신
- 콘텐츠 revision 문자열의 `split` 금지 (prompt id 등)
- 별칭 삭제 금지
- 커밋 `.gitmessage`, `Refs:` 없음

## File map

| 지금 | 정본 |
|---|---|
| `SplitChapterSnapshot` | `ChapterSnapshot` |
| `SplitChapterRuntime` | `ChapterRuntime` |
| `SplitRuntimeViolation` | `ChapterRuntimeViolation` |
| `application/split_runtime.py` | `application/chapter_runtime.py` |
| `SplitRunRepository` | `ChapterRunRepository` |
| `SplitRepositoryError` 및 하위 예외 | `ChapterRepositoryError` 등 |
| `ports/split_run_repository.py` | `ports/chapter_run_repository.py` |
| `InMemorySplitRunRepository` | `InMemoryChapterRunRepository` |
| `adapters/storage/split_serde.py` | `adapters/storage/chapter_serde.py` |
| `application/split_generation.py` | `application/chapter_generation.py` |
| `SplitModelPipeline` | `ChapterModelPipeline` |
| `domain/split_contracts.py` | `domain/chapter_output_contracts.py` |

---

### Task 1: 스냅샷·런타임 이름

**Files:**
- `domain/chapter/snapshot.py` — 클래스 이름
- `application/split_runtime.py` → `application/chapter_runtime.py`
- 모든 import
- Test: `tests/test_chapter_snapshot.py`, `tests/test_split_chapter_runtime.py` (파일명 유지)

**Interfaces:**
- Produces:

```python
class ChapterSnapshot: ...
SplitChapterSnapshot = ChapterSnapshot

class ChapterRuntime: ...
SplitChapterRuntime = ChapterRuntime

class ChapterRuntimeViolation(ValueError): ...
SplitRuntimeViolation = ChapterRuntimeViolation
```

- [ ] **Step 1: 정본 이름이 존재하는지 테스트**

```python
from relationship_quest_chat.domain.chapter.snapshot import (
    ChapterSnapshot,
    SplitChapterSnapshot,
)

def test_chapter_snapshot_alias() -> None:
    assert SplitChapterSnapshot is ChapterSnapshot
```

- [ ] **Step 2: 실패 확인 후 클래스 이름을 바꾸고 별칭을 남긴다**

`application/chapter_runtime.py`로 `git mv`한 뒤 `application/split_runtime.py`는
re-export만 남긴다.

- [ ] **Step 3:** `uv run pytest -q tests/test_chapter_snapshot.py tests/test_split_chapter_runtime.py tests/test_split_serde.py`
- [ ] **Step 4: 커밋**

```
refactor(runtime): rename SplitChapter types to Chapter

[왜]
split은 이제 변형이 아니라 유일한 런타임이다.

[무엇을]
- ChapterSnapshot / ChapterRuntime 정본, 구 이름은 별칭
- 모듈 chapter_runtime.py, split_runtime.py는 re-export

[영향]
evaluation 파일명 불변.
```

---

### Task 2: 저장소 포트·serde

**Files:**
- `ports/split_run_repository.py` → `ports/chapter_run_repository.py` + 구 파일 re-export
- 예외·프로토콜 이름
- `split_serde.py` → `chapter_serde.py` + 구 모듈 re-export
- `InMemorySplitRunRepository` → `InMemoryChapterRunRepository` (파일명 유지)
- postgres repository import

- [ ] **Step 1: 별칭 테스트**

```python
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRunRepository,
    SplitRunRepository,
)
assert ChapterRunRepository is SplitRunRepository  # 둘 다 Protocol이면 is 가 아닐 수 있다
```

Protocol은 이름만 바꾼다. 별칭은 `SplitRunRepository = ChapterRunRepository`.
`is`로 비교 가능하다.

예외: `ChapterRepositoryError`, `ConcurrentRunUpdate`는 이름에 split이 없으면 유지.
`SplitRepositoryError` → `ChapterRepositoryError`, 별칭 유지.
`StaleGenerationClaim` 등은 그대로.

- [ ] **Step 2: import 일괄**

Run: `rg "split_run_repository|split_serde|InMemorySplitRunRepository|SplitRepositoryError" src tests`

- [ ] **Step 3:** `uv run pytest -q tests/test_split_run_repository_contract.py tests/test_split_serde.py tests/test_poc_store_persistence.py`
- [ ] **Step 4: 커밋**

```
refactor(ports): rename SplitRunRepository to ChapterRunRepository

[왜]
저장소 포트가 현재 런타임의 유일한 포트인데 접두사가 임시처럼 읽힌다.

[무엇을]
- ChapterRunRepository / chapter_serde 정본
- split_in_memory.py 파일명은 유지하고 클래스만 개명

[영향]
DB 스키마 불변.
```

---

### Task 3: generation·output contracts

**Files:**
- `application/split_generation.py` → `application/chapter_generation.py`
- `SplitModelPipeline` → `ChapterModelPipeline`
- `domain/split_contracts.py` → `domain/chapter_output_contracts.py`
- 구 모듈 re-export

스키마 버전 문자열(`character-dialogue-v1` 등)은 바꾸지 않는다.

- [ ] **Step 1:** 별칭 테스트 `ChapterModelPipeline is SplitModelPipeline`
- [ ] **Step 2:** import 일괄 `rg "split_generation|split_contracts|SplitModelPipeline"`
- [ ] **Step 3:** `uv run pytest -q tests/test_split_generation.py tests/test_split_output_contracts.py tests/test_poc_generation.py`
- [ ] **Step 4: 커밋**

```
refactor(generation): drop split_ prefix from pipeline module

[왜]
생성 파이프라인이 유일한 경로인데 모듈명이 분기처럼 읽힌다.

[무엇을]
- chapter_generation / chapter_output_contracts 정본
- 스키마 버전 문자열은 불변

[영향]
provider JSON Schema 불변.
```

---

### Task 4: C 게이트

- [ ] **Step 1:** `uv run ruff check src tests && uv run pytest -q`
- [ ] **Step 2:** 정본 파일에 `class SplitChapter` 정의가 없는지 확인 (`rg "^class Split" src/relationship_quest_chat/domain src/relationship_quest_chat/application src/relationship_quest_chat/ports`)
  별칭 줄 `SplitX =` 만 허용.
- [ ] **Step 3:** evaluation 파일명 `split_chapter_live.py` 등이 남아 있는지 확인 (있어야 함).
