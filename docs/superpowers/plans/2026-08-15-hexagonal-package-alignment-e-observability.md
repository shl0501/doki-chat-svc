# Phase E: Move Langfuse Mirrors Into Evaluation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Langfuse prompt mirror를 `adapters/`에서 빼 평가 도구 트리로 옮긴다.

**Architecture:** D 착지 후. 서빙 LLM 어댑터의 `langfuse_tracing` 플래그는 그대로 둔다.

**Tech Stack:** git mv, pytest AST.

## Global Constraints

- 스펙 §9
- 원격 Langfuse prompt/dataset 이름 불변
- `adapters/llm`의 tracing 옵션 불변
- 서빙 adapters → evaluation import 금지
- 커밋 `.gitmessage`, `Refs:` 없음

## File map

| 지금 | E 이후 |
|---|---|
| `adapters/observability/langfuse_*.py` | `evaluation/observability/langfuse_*.py` |
| `adapters/observability/` | 삭제 |

---

### Task 1: 경계 테스트

**Files:**
- Modify: `tests/test_hexagonal_boundaries.py`

```python
def test_driven_adapters_do_not_import_evaluation() -> None:
    imported = set()
    for name in ("http", "storage", "llm", "content", "outbound"):
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {n for n in imported if n.startswith("relationship_quest_chat.evaluation")}
    assert leaked == set()


def test_adapters_observability_package_is_gone() -> None:
    assert not (SRC / "adapters" / "observability").exists()
```

- [ ] **Step 1:** 테스트 추가. `test_adapters_observability_package_is_gone`은 Task 2 전에 FAIL.
- [ ] **Step 2:** `test_driven_adapters_do_not_import_evaluation`은 지금 PASS여야 한다 (http/storage/llm/content/outbound는 evaluation을 안 본다). 실패하면 그 import를 먼저 끊는다. observability 자체는 이 목록에 넣지 않는다.

---

### Task 2: 패키지 이동

**Files:**
- git mv `adapters/observability` → `evaluation/observability`
- Modify: `evaluation/cli.py`, `evaluation/split_chapter_live.py`, `evaluation/local_prompt_blueprint.py`, `evaluation/r5_candidate.py`, `evaluation/chapter_live.py`, `evaluation/live.py` 및 해당 테스트
- Delete: 빈 `adapters/observability`

- [ ] **Step 1:**

```
rg "adapters.observability" src tests
```

모든 히트를 `evaluation.observability`로 돌린다.

- [ ] **Step 2:** `uv run pytest -q tests/test_langfuse_split_prompt_gateway.py tests/test_langfuse_first_date_prompt_gateway.py tests/test_langfuse_modular_prompt_gateway.py tests/test_langfuse_some_date_prompt_gateway.py tests/test_hexagonal_boundaries.py tests/test_local_prompt_blueprint.py`
- [ ] **Step 3: 커밋**

```
refactor(eval): move langfuse prompt mirrors out of adapters

[왜]
prompt mirror는 서빙 driven adapter가 아니라 평가 CLI 도구다.

[무엇을]
- adapters/observability를 evaluation/observability로 옮긴다
- 서빙 adapters → evaluation 금지를 잠근다

[영향]
Langfuse 원격 이름 불변. 서빙 경로 불변.
```

---

### Task 3: E 게이트 (프로그램 종료)

- [ ] `uv run ruff check src tests && uv run pytest -q`
- [ ] `adapters/observability` 없음
- [ ] 스펙 §3 허용/금지 표를 `test_hexagonal_boundaries.py`와 한 줄씩 대조
- [ ] 별칭 삭제 커밋을 만들지 않았는지 확인 (다음 사이클)
