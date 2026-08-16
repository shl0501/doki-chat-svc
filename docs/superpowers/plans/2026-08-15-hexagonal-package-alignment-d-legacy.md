# Phase D: Isolate Combined Core Runtime

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 결합형 Core 경로를 `legacy/`로 모아 서빙 패키지에서 안 보이게 한다. 삭제하지 않는다.

**Architecture:** C 착지 후. evaluation의 구 live 러너만 `legacy`를 본다.

**Tech Stack:** git mv, pytest AST 경계.

## Global Constraints

- 스펙 §8
- 레거시 평가 경로 삭제 금지
- 서빙(`application` 현행 모듈, `adapters/http`, `assessment_worker`, `chat_generation_worker`)에 `legacy` import 없음
- `LocalPersonaRegistry` 파일 IO는 이 페이즈에서 legacy로 따라간다
- `in_memory.py` 자리는 Core가 비운 뒤에만 비어 있다. 이 페이즈에서 chapter in-memory 파일명을 바꾸지 않아도 된다 (선택 커밋)
- 커밋 `.gitmessage`, `Refs:` 없음

## File map

| 지금 | D 이후 |
|---|---|
| `application/author_turn.py` | `legacy/author_turn.py` |
| `application/replay.py` | `legacy/replay.py` |
| `ports/managed_prompt.py` | `legacy/managed_prompt.py` |
| `ports/repository.py` | `legacy/repository.py` |
| `adapters/storage/in_memory.py` | `legacy/in_memory.py` |
| `application/__init__.py` | replay export 삭제 |
| 루트 `__init__.py` | `replay_core_chapter` export 삭제 |

---

### Task 1: 서빙이 legacy를 안 보는지 테스트를 먼저

**Files:**
- Modify: `tests/test_hexagonal_boundaries.py`
- Modify: `tests/test_legacy_path_retired.py` (PRODUCT 목록에 현행 패키지)

- [ ] **Step 1:**

```python
SERVING = ("application", "adapters/http", "assessment_worker", "chat_generation_worker")

def test_serving_does_not_import_legacy() -> None:
    imported = set()
    for name in SERVING:
        imported |= _imported_modules(SRC / name)
    leaked = {n for n in imported if n == "relationship_quest_chat.legacy" or n.startswith("relationship_quest_chat.legacy.")}
    assert leaked == set()


def test_application_init_does_not_export_core_replay() -> None:
    text = (SRC / "application" / "__init__.py").read_text()
    assert "replay_core_chapter" not in text
    assert "author_turn" not in text
```

- [ ] **Step 2:** FAIL 확인 (`application/__init__.py`가 아직 author_turn을 export).
- [ ] **Step 3:** 구현은 Task 2. 이 테스트는 Task 2와 한 커밋.

---

### Task 2: 파일을 `legacy/`로 옮긴다

**Files:**
- Create: `src/relationship_quest_chat/legacy/__init__.py`
- git mv 다섯 파일
- Modify: `evaluation/live.py`, `evaluation/chapter_live.py` 및 해당 테스트
- Modify: `application/__init__.py`, 루트 `__init__.py`
- Modify: `adapters/storage/__init__.py` — Core repo export 삭제
- Test: `tests/test_in_memory_repository.py`, `tests/test_author_turn_generator.py`

`legacy/__init__.py`:

```python
"""Combined-turn runtime kept for historical evaluation runners. Serving must not import this."""
```

evaluation만 새 경로를 import한다.

`LocalPersonaRegistry`가 `author_turn` 전용이면 `domain/prompting/registry.py`의
파일 로더 클래스를 `legacy/persona_files.py`로 옮긴다. 현행 서빙/resolvers가
`parse_persona`만 쓰면 파서는 domain에 남기고 `Local*` 클래스만 옮긴다.

옮기기 전에:

```
rg "LocalPersonaRegistry|LocalPromptRegistry|from relationship_quest_chat.ports.repository|from relationship_quest_chat.application.author_turn|from relationship_quest_chat.application.replay" src
```

서빙 히트가 있으면 그 import를 콘텐츠 포트 경로로 돌리거나, 정말 레거시면 같이 옮긴다.

- [ ] **Step 1:** 위 rg로 사용처를 표로 남기고 옮긴다.
- [ ] **Step 2:** `uv run pytest -q tests/test_in_memory_repository.py tests/test_author_turn_generator.py tests/test_hexagonal_boundaries.py tests/test_legacy_path_retired.py`
- [ ] **Step 3:** 커밋

```
refactor(legacy): isolate combined core runtime

[왜]
결합형 런타임이 application/ports/storage 최상단에 있어 현행 경로처럼 읽힌다.

[무엇을]
- author_turn, replay, Core repository, Core in-memory를 legacy/로 옮긴다
- application 공개 export에서 replay를 뺀다

[영향]
evaluation live 러너만 경로가 바뀐다. 서빙 동작 불변.
```

---

### Task 3: (선택) managed prompt 파일명 승격

C가 남겨 둔 `ports/split_managed_prompt.py`를 `ports/managed_prompt.py`로 옮긴다.
구 모듈 re-export. 강제 아님. 하면 별도 커밋.

```
refactor(ports): reclaim managed_prompt name for split verifiers
```

---

### Task 4: D 게이트

- [ ] `uv run ruff check src tests && uv run pytest -q`
- [ ] `rg "legacy" src/relationship_quest_chat/application src/relationship_quest_chat/adapters/http src/relationship_quest_chat/assessment_worker src/relationship_quest_chat/chat_generation_worker` → 매치 없음
- [ ] `evaluation/live.py`가 `legacy`를 import하는지 확인 (있어야 함)
