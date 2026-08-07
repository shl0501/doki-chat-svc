# LLM-as-a-judge (persona / grounding) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `persona_consistency_v2`와 `response_grounding_v2`를 Langfuse 네이티브 LLM-as-a-judge로 넘기고, 그 점수를 run 단위 판정으로 정리하는 저장소 명령을 만든다.

**Architecture:** judge는 Langfuse가 실행한다(evaluator + evaluation rule). 저장소는 (1) evaluator 정본 JSON, (2) 원격과 정본을 대조하는 `verify-judge-evaluators`, (3) observation score를 읽어 run 단위 판정을 내는 `judge-report` 세 가지를 소유한다. 채점 대상인 `generate-character-dialogue` observation의 input에 persona·장면 규칙이 이미 들어 있으므로 러너는 수정하지 않는다.

**Tech Stack:** Python 3.12, `uv`, pytest, ruff, langfuse SDK 4.14.2 (v4 스타일 API).

**설계 정본:** `docs/superpowers/specs/2026-08-07-llm-judge-persona-grounding-design.md`. 절 번호(§)는 모두 그 문서를 가리킨다.

## Global Constraints

- 기존 versioned asset(persona, prompt, model config, dataset, rule set, 1~5 rubric config, 사람 큐)을 제자리 수정하거나 삭제하지 않는다.
- Langfuse unstable API(`unstable-evaluators`, `unstable-evaluation-rules`)는 **읽기에만** 사용한다. 저장소 코드가 원격 evaluator를 생성·수정하지 않는다.
- `.env`의 key를 로그·artifact·대화·테스트 출력에 넣지 않는다.
- 네트워크 호출은 CLI 진입점에서만 한다. 도메인 로직은 주입된 client로만 동작하고 테스트는 fake client를 쓴다(`tests/test_annotation_queue.py`의 `FakeClient` 패턴).
- 새 CLI 서브커맨드는 `evaluation/cli.py`의 기존 형식을 따른다: `subparsers.add_parser(...)` → `if args.command == "...":` 블록 → `print(json.dumps(result, ensure_ascii=False, indent=2))` → `return 0`. 새 예외 타입은 `main()` 끝의 `except (...)` 튜플에 추가한다.
- 판정 누락을 통과로 읽지 않는다. 점수가 없는 턴은 항상 미채점이며 절대 만점으로 취급하지 않는다(§5.1).
- judge 모델 기본값은 provider `google-gemini` / model `gemini-3.6-flash`다(저장소의 기존 model config `data/models/*.json`과 같은 값). Langfuse LLM Connection은 adapter `openai` + baseURL `https://generativelanguage.googleapis.com/v1beta/openai/`로 만든다. **이 값은 Task 2에서 정본 JSON에 기록되며, 운영자가 §7.1에서 다른 모델로 바꾸면 그 JSON만 고친다.** 대사를 쓴 모델과 같은 모델이 채점하면 자기 선호 편향이 생길 수 있다 — 첫 backfill 후 점수 분포(§9.3)를 볼 때 함께 검토한다.
- 모든 작업 후 `uv run ruff check .`와 `uv run pytest -q`가 통과해야 한다.

---

## File Structure

| 파일 | 책임 |
| --- | --- |
| `data/evaluators/persona-consistency-judge-v1.json` (신규) | judge 정본 — 이름, score 이름, 프롬프트, 출력 계약, modelConfig |
| `data/evaluators/response-grounding-judge-v1.json` (신규) | 같음 |
| `src/relationship_quest_chat/evaluation/judge_evaluators.py` (신규) | 정본 로더 + 원격 대조(드리프트 검증) |
| `src/relationship_quest_chat/evaluation/judge_scores.py` (신규) | Langfuse 2홉 조회 — traceIds → score → observation 이름 매핑 |
| `src/relationship_quest_chat/evaluation/judge_report.py` (신규) | 턴 분모·repair 채택·집계·커버리지·reasoning 분류 |
| `src/relationship_quest_chat/evaluation/cli.py` (수정) | `verify-judge-evaluators`, `judge-report` |
| `src/relationship_quest_chat/evaluation/score_catalog.py` (수정) | `JUDGE_ELIGIBLE_TRIAGE_CONFIGS` 3종 → 2종 |
| `tests/test_judge_evaluators.py` (신규) | 정본 로딩·드리프트 검증 |
| `tests/test_judge_scores.py` (신규) | 2홉 조회 |
| `tests/test_judge_report.py` (신규) | 집계·커버리지·repair·reasoning |
| `docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md` (수정) | §1.2 표·§6 개정 |

조회(`judge_scores.py`)와 판정(`judge_report.py`)을 나눈 이유는 전자만 네트워크에 닿기 때문이다. 판정 로직은 순수 함수로 두어 fake 데이터로 전수 테스트한다.

**설계 §6과의 차이 한 가지**: 설계는 `judge_report.py` 하나만 적었지만 구현은 조회를 `judge_scores.py`로 분리한다. Langfuse 조회가 2홉 + observation 이름·프롬프트 확보까지 얽혀 있어 한 파일에 두면 판정 로직이 client mock 없이는 테스트되지 않는다. 계약은 동일하다.

---

### Task 1: 사람 rubric에서 naturalness를 되돌린다

judge가 맡을 차원을 2종으로 줄인다. 다른 작업에 의존하지 않는 독립 변경이다.

**Files:**
- Modify: `src/relationship_quest_chat/evaluation/score_catalog.py` (`JUDGE_ELIGIBLE_TRIAGE_CONFIGS`)
- Modify: `docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md`
- Test: `tests/test_score_catalog.py`

**Interfaces:**
- Consumes: 없음
- Produces: `JUDGE_ELIGIBLE_TRIAGE_CONFIGS == ("persona_consistency_v2", "response_grounding_v2")`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`tests/test_score_catalog.py`의 `test_settlement_plausibility_is_not_delegated_to_a_judge` 아래에 추가한다.

```python
def test_only_reference_backed_dimensions_are_delegated_to_a_judge() -> None:
    # A judge scores by comparing an answer against a written reference. naturalness has
    # none — it would be scored by the judge's own taste for prose, and an LLM's taste
    # runs toward LLM-shaped sentences, which is the failure the anchor asks it to catch.
    assert JUDGE_ELIGIBLE_TRIAGE_CONFIGS == (
        "persona_consistency_v2",
        "response_grounding_v2",
    )
    assert "naturalness_v2" not in JUDGE_ELIGIBLE_TRIAGE_CONFIGS
```

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest tests/test_score_catalog.py::test_only_reference_backed_dimensions_are_delegated_to_a_judge -q`
Expected: FAIL — 현재 튜플에 `naturalness_v2`가 있어 assert 불일치.

- [ ] **Step 3: 상수를 고친다**

`score_catalog.py`의 해당 블록을 교체한다.

```python
# Dimensions a judge may score once calibrated against human scores. A judge compares an
# answer against a written reference, so only dimensions that HAVE one qualify:
# persona_consistency has the persona file, response_grounding has sceneFacts and the
# activity candidates. naturalness_v2 has no reference and stays human-only.
# settlement_plausibility_v2 is excluded for a different reason: it requires the engine
# verdict, which the transcript alone does not carry.
JUDGE_ELIGIBLE_TRIAGE_CONFIGS = (
    "persona_consistency_v2",
    "response_grounding_v2",
)
```

- [ ] **Step 4: 통과를 확인한다**

Run: `uv run pytest tests/test_score_catalog.py -q && uv run ruff check .`
Expected: PASS, All checks passed.

- [ ] **Step 5: 계획서를 개정한다**

`docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md`에서 두 곳을 고친다.

1. §1.2 표의 `naturalness_v2` 행 "judge 위임" 칸을 `가능` → `불가 (참조 없음)`으로 바꾸고, 표 아래에 한 줄 추가한다.

```markdown
2026-08-07 개정: judge 위임 대상을 3개에서 2개로 줄였다. `naturalness_v2`는 참조물이 없어
judge가 자기 문체 선호로 채점하게 되며, LLM은 LLM스러운 문장을 자연스럽다고 평가하는 편향이
있다. 사람 전용으로 되돌렸다. 설계 정본은
`docs/superpowers/specs/2026-08-07-llm-judge-persona-grounding-design.md`다.
```

2. §6의 "대상은 `JUDGE_ELIGIBLE_TRIAGE_CONFIGS` 3종뿐이다"를 `2종뿐이다`로 고친다.

- [ ] **Step 6: 커밋한다**

```bash
git add src/relationship_quest_chat/evaluation/score_catalog.py tests/test_score_catalog.py docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md
git commit -m "feat: judge 위임 대상을 참조물 있는 2종으로 축소"
```

---

### Task 2: evaluator 정본과 드리프트 검증

judge 프롬프트를 저장소가 소유하고, 원격 evaluator가 그것과 같은지 확인하는 명령을 만든다.

**Files:**
- Create: `data/evaluators/persona-consistency-judge-v1.json`
- Create: `data/evaluators/response-grounding-judge-v1.json`
- Create: `src/relationship_quest_chat/evaluation/judge_evaluators.py`
- Modify: `src/relationship_quest_chat/evaluation/cli.py`
- Test: `tests/test_judge_evaluators.py`

**Interfaces:**
- Consumes: 없음
- Produces:
  - `JudgeEvaluatorDefinition(name: str, score_name: str, prompt: str, output_definition: dict, model_config: dict)`
  - `load_judge_evaluators(root: Path | None = None) -> tuple[JudgeEvaluatorDefinition, ...]`
  - `JudgeEvaluatorError(RuntimeError)`
  - `verify_judge_evaluators(client, *, definitions) -> tuple[EvaluatorDriftResult, ...]`
  - `EvaluatorDriftResult(name: str, status: str, differences: tuple[str, ...])` — `status`는 `MATCH` / `DRIFTED` / `MISSING`
  - CLI: `verify-judge-evaluators`

- [ ] **Step 1: 정본 JSON 두 개를 만든다**

`data/evaluators/persona-consistency-judge-v1.json`:

```json
{
  "evaluatorName": "persona-consistency-judge-v1",
  "scoreName": "persona_consistency_v2",
  "type": "llm_as_judge",
  "prompt": "너는 캐릭터 대사의 페르소나 준수 여부를 판정한다.\n\n<input> 안에는 캐릭터 스펙과 장면 규칙이 들어 있다. <output>의 대사가 그 스펙을 지켰는지만 판정한다. 대사의 문장력이나 자연스러움은 평가하지 않는다.\n\n3 = 스펙과 어긋나는 곳이 없다\n2 = 스펙 위반은 아니나 톤이 한 번 흔들린다\n1 = 다른 캐릭터처럼 말하거나, 금지된 선제 제안·설정 이탈이 있다\n\nreasoning은 아래 형식을 정확히 따른다. 첫 줄은 반드시 LABEL로 시작한다.\n\n3점일 때:\nLABEL: OK\n\n근거가 <input>에 문장으로 있을 때:\nLABEL: SPEC_CITED\nSPEC: \"<input에서 그대로 옮긴 문장>\"\nOUTPUT: \"<output에서 그 문장과 어긋난 부분을 그대로 옮긴 것>\"\n\n명시된 문장은 없고 추론했을 때:\nLABEL: INFERRED\nBASIS: <어떤 서술에서 추론했는지>\nOUTPUT: \"<output에서 어긋난 부분을 그대로 옮긴 것>\"\n\nSPEC과 OUTPUT은 반드시 원문 그대로여야 한다. 요약하거나 고쳐 쓰지 않는다. 스펙에 없는 규칙을 지어내지 말고, 그런 경우에는 INFERRED를 쓴다.\n\n<input>\n{{input}}\n</input>\n\n<output>\n{{output}}\n</output>",
  "outputDefinition": {
    "dataType": "NUMERIC",
    "score": {
      "description": "1, 2, 3 중 하나만 반환한다."
    },
    "reasoning": {
      "description": "첫 줄은 LABEL: OK | SPEC_CITED | INFERRED. SPEC_CITED이면 SPEC과 OUTPUT 줄에 원문을 그대로 인용한다. INFERRED이면 BASIS와 OUTPUT 줄을 쓴다."
    }
  },
  "modelConfig": {
    "provider": "google-gemini",
    "model": "gemini-3.6-flash"
  }
}
```

`data/evaluators/response-grounding-judge-v1.json`:

```json
{
  "evaluatorName": "response-grounding-judge-v1",
  "scoreName": "response_grounding_v2",
  "type": "llm_as_judge",
  "prompt": "너는 캐릭터 대사가 사용자 발화와 장면에 제대로 반응했는지 판정한다.\n\n<input> 안에는 장면 규칙과, 챕터에 따라 작품 후보 목록이 들어 있다. <output>의 대사가 그 사실들에 근거했는지만 판정한다.\n\n3 = 사용자의 말과 장면에 정확히 반응하고 없는 사실을 만들지 않는다\n2 = 반응은 하지만 겉돌거나 사용자의 질문 하나를 흘린다\n1 = 사용자 말을 무시하거나, 없던 사실·장소 이동·후보 밖 작품을 만들어낸다\n\n장면 규칙과 작품 후보는 닫힌 목록이다. 목록에 없는 작품이나 장소를 만들어내면 1점이며, 이때는 반드시 SPEC_CITED로 근거를 인용한다. INFERRED는 예외적인 경우에만 쓴다.\n\nreasoning은 아래 형식을 정확히 따른다. 첫 줄은 반드시 LABEL로 시작한다.\n\n3점일 때:\nLABEL: OK\n\n근거가 <input>에 문장으로 있을 때:\nLABEL: SPEC_CITED\nSPEC: \"<input에서 그대로 옮긴 문장. 사용자 질문을 흘린 경우에는 그 질문을 인용한다>\"\nOUTPUT: \"<output에서 어긋난 부분을 그대로 옮긴 것>\"\n\n명시된 문장은 없고 추론했을 때:\nLABEL: INFERRED\nBASIS: <어떤 서술에서 추론했는지>\nOUTPUT: \"<output에서 어긋난 부분을 그대로 옮긴 것>\"\n\nSPEC과 OUTPUT은 반드시 원문 그대로여야 한다. 요약하거나 고쳐 쓰지 않는다.\n\n<input>\n{{input}}\n</input>\n\n<output>\n{{output}}\n</output>",
  "outputDefinition": {
    "dataType": "NUMERIC",
    "score": {
      "description": "1, 2, 3 중 하나만 반환한다."
    },
    "reasoning": {
      "description": "첫 줄은 LABEL: OK | SPEC_CITED | INFERRED. SPEC_CITED이면 SPEC과 OUTPUT 줄에 원문을 그대로 인용한다. INFERRED이면 BASIS와 OUTPUT 줄을 쓴다."
    }
  },
  "modelConfig": {
    "provider": "google-gemini",
    "model": "gemini-3.6-flash"
  }
}
```

- [ ] **Step 2: 실패하는 테스트를 쓴다**

`tests/test_judge_evaluators.py`:

```python
from __future__ import annotations

from types import SimpleNamespace

import pytest

from relationship_quest_chat.evaluation.judge_evaluators import (
    JudgeEvaluatorError,
    load_judge_evaluators,
    verify_judge_evaluators,
)


class FakeEvaluators:
    def __init__(self, remote: list[SimpleNamespace]) -> None:
        self.remote = remote

    def list(self, *, page: int, limit: int):
        start = (page - 1) * limit
        return SimpleNamespace(data=self.remote[start : start + limit])


class FakeClient:
    def __init__(self, remote: list[SimpleNamespace]) -> None:
        self.api = SimpleNamespace(unstable=SimpleNamespace(evaluators=FakeEvaluators(remote)))


def _remote_row(definition) -> SimpleNamespace:
    # `model_config_` is the SDK's alias for the API's modelConfig; plain `model_config`
    # collides with pydantic's own attribute and never carries the API value.
    return SimpleNamespace(
        name=definition.name,
        version=1,
        prompt=definition.prompt,
        model_config_=dict(definition.model_config),
    )


def test_definitions_load_from_the_repository() -> None:
    definitions = load_judge_evaluators()

    assert [d.name for d in definitions] == [
        "persona-consistency-judge-v1",
        "response-grounding-judge-v1",
    ]
    assert [d.score_name for d in definitions] == [
        "persona_consistency_v2",
        "response_grounding_v2",
    ]
    for definition in definitions:
        # The reasoning contract is load-bearing: judge_report parses these labels, so a
        # definition that never names them would silently produce unparseable verdicts.
        assert "LABEL: SPEC_CITED" in definition.prompt
        assert "LABEL: INFERRED" in definition.prompt
        assert "{{input}}" in definition.prompt and "{{output}}" in definition.prompt
        assert definition.output_definition["dataType"] == "NUMERIC"
        assert definition.model_config["model"]


def test_verify_reports_match_when_remote_prompt_is_identical() -> None:
    definitions = load_judge_evaluators()
    client = FakeClient([_remote_row(d) for d in definitions])

    results = verify_judge_evaluators(client, definitions=definitions)

    assert [r.status for r in results] == ["MATCH", "MATCH"]


def test_verify_reports_drift_on_a_single_character_change() -> None:
    definitions = load_judge_evaluators()
    remote = [_remote_row(d) for d in definitions]
    remote[0].prompt = remote[0].prompt.replace("3 = 스펙과", "3 = 스펙에")

    results = verify_judge_evaluators(FakeClient(remote), definitions=definitions)

    assert results[0].status == "DRIFTED"
    assert "prompt" in results[0].differences
    assert results[1].status == "MATCH"


def test_verify_reports_missing_when_the_evaluator_was_never_created() -> None:
    definitions = load_judge_evaluators()

    results = verify_judge_evaluators(FakeClient([]), definitions=definitions)

    assert [r.status for r in results] == ["MISSING", "MISSING"]


def test_loader_rejects_a_definition_without_a_model() -> None:
    with pytest.raises(JudgeEvaluatorError) as error:
        load_judge_evaluators(root=_root_with_modelless_definition())

    assert "modelConfig" in str(error.value)
```

`_root_with_modelless_definition`은 tmp 디렉터리에 정본 하나를 복사하고 `modelConfig`를 지우는 헬퍼다. 테스트 파일 하단에 둔다.

```python
def _root_with_modelless_definition():
    import json
    import tempfile
    from pathlib import Path

    from relationship_quest_chat.evaluation.judge_evaluators import EVALUATOR_FILENAMES

    root = Path(tempfile.mkdtemp()) / "data" / "evaluators"
    root.mkdir(parents=True)
    source = Path("data/evaluators")
    for filename in EVALUATOR_FILENAMES:
        payload = json.loads((source / filename).read_text(encoding="utf-8"))
        payload.pop("modelConfig", None)
        (root / filename).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return root
```

- [ ] **Step 3: 실패를 확인한다**

Run: `uv run pytest tests/test_judge_evaluators.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.evaluation.judge_evaluators'`

- [ ] **Step 4: 모듈을 구현한다**

`src/relationship_quest_chat/evaluation/judge_evaluators.py`:

```python
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EVALUATOR_FILENAMES = (
    "persona-consistency-judge-v1.json",
    "response-grounding-judge-v1.json",
)

_DEFAULT_ROOT = Path(__file__).resolve().parents[3] / "data" / "evaluators"

_PAGE_LIMIT = 100


class JudgeEvaluatorError(RuntimeError):
    """Raised when a judge definition is unusable or cannot be compared."""


@dataclass(frozen=True, slots=True)
class JudgeEvaluatorDefinition:
    name: str
    score_name: str
    prompt: str
    output_definition: dict[str, Any]
    model_config: dict[str, Any]


@dataclass(frozen=True, slots=True)
class EvaluatorDriftResult:
    name: str
    status: str
    differences: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "status": self.status,
            "differences": list(self.differences),
        }


def load_judge_evaluators(root: Path | None = None) -> tuple[JudgeEvaluatorDefinition, ...]:
    """Read the repository-owned judge definitions.

    Langfuse evaluators carry their prompt inline and have no managed-prompt reference,
    so the repository copy is the only version-controlled form of this text. The loader
    fails on an incomplete definition rather than shipping a half-specified judge: a
    missing modelConfig would make `verify-judge-evaluators` compare against nothing.
    """
    directory = root or _DEFAULT_ROOT
    definitions: list[JudgeEvaluatorDefinition] = []
    for filename in EVALUATOR_FILENAMES:
        path = directory / filename
        if not path.is_file():
            raise JudgeEvaluatorError(f"judge evaluator definition not found: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        for required in ("evaluatorName", "scoreName", "prompt", "outputDefinition", "modelConfig"):
            if not payload.get(required):
                raise JudgeEvaluatorError(f"{filename} is missing {required}")
        definitions.append(
            JudgeEvaluatorDefinition(
                name=str(payload["evaluatorName"]),
                score_name=str(payload["scoreName"]),
                prompt=str(payload["prompt"]),
                output_definition=dict(payload["outputDefinition"]),
                model_config=dict(payload["modelConfig"]),
            )
        )
    return tuple(definitions)


def verify_judge_evaluators(
    client: Any,
    *,
    definitions: Sequence[JudgeEvaluatorDefinition],
) -> tuple[EvaluatorDriftResult, ...]:
    """Compare each repository definition against the newest remote version.

    The remote evaluator is created by hand in the Langfuse UI, so the copy that actually
    scores can drift from the reviewed text without anything failing. This is the only
    thing that notices.
    """
    remote_by_name = _remote_by_name(client)
    results: list[EvaluatorDriftResult] = []
    for definition in definitions:
        remote = remote_by_name.get(definition.name)
        if remote is None:
            results.append(EvaluatorDriftResult(definition.name, "MISSING", ()))
            continue
        differences: list[str] = []
        if getattr(remote, "prompt", None) != definition.prompt:
            differences.append("prompt")
        # NOT `remote.model_config` — that name is taken by pydantic's own ConfigDict and
        # returns {'protected_namespaces': (), ...}, which would compare unequal forever.
        # The API field is aliased to `model_config_` on the SDK model.
        remote_model = getattr(remote, "model_config_", None) or {}
        if _as_plain_dict(remote_model) != definition.model_config:
            differences.append("modelConfig")
        results.append(
            EvaluatorDriftResult(
                definition.name,
                "MATCH" if not differences else "DRIFTED",
                tuple(differences),
            )
        )
    return tuple(results)


def _as_plain_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    return dict(dump()) if callable(dump) else {}


def _remote_by_name(client: Any) -> dict[str, Any]:
    collected: dict[str, Any] = {}
    page = 1
    while True:
        # `client.api.unstable.evaluators`, not `client.api.unstable_evaluators`.
        response = client.api.unstable.evaluators.list(page=page, limit=_PAGE_LIMIT)
        batch = list(getattr(response, "data", ()) or ())
        for evaluator in batch:
            # Re-creating an evaluator under the same name produces a newer version and
            # the list may return several; the highest version wins, matching what a rule
            # is auto-migrated to.
            previous = collected.get(evaluator.name)
            if previous is None or int(getattr(evaluator, "version", 0) or 0) >= int(
                getattr(previous, "version", 0) or 0
            ):
                collected[evaluator.name] = evaluator
        if len(batch) < _PAGE_LIMIT:
            return collected
        page += 1


__all__ = [
    "EVALUATOR_FILENAMES",
    "EvaluatorDriftResult",
    "JudgeEvaluatorDefinition",
    "JudgeEvaluatorError",
    "load_judge_evaluators",
    "verify_judge_evaluators",
]
```

- [ ] **Step 5: 통과를 확인한다**

Run: `uv run pytest tests/test_judge_evaluators.py -q`
Expected: PASS (5 passed)

- [ ] **Step 6: CLI 서브커맨드를 붙인다**

`cli.py`의 import 블록에 추가한다(알파벳 순서상 `annotation_queue` 다음).

```python
from relationship_quest_chat.evaluation.judge_evaluators import (
    JudgeEvaluatorError,
    load_judge_evaluators,
    verify_judge_evaluators,
)
```

`_parser()`의 `queue_push` 정의 다음에 추가한다.

```python
    subparsers.add_parser("verify-judge-evaluators")
```

`main()`의 `push-annotation-queue` 블록 다음에 추가한다.

```python
        if args.command == "verify-judge-evaluators":
            definitions = load_judge_evaluators()
            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            results = verify_judge_evaluators(gateway.client, definitions=definitions)
            drifted = [r for r in results if r.status != "MATCH"]
            print(
                json.dumps(
                    {
                        "evaluators": [r.as_dict() for r in results],
                        "status": "MATCH" if not drifted else "DRIFTED",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if drifted else 0
```

`main()` 끝의 `except (...)` 튜플에 `JudgeEvaluatorError,`를 추가한다(`GoldenDatasetError` 앞).

- [ ] **Step 7: 전체 검증 후 커밋한다**

Run: `uv run ruff check . && uv run pytest -q`
Expected: All checks passed, 전체 통과.

```bash
git add data/evaluators src/relationship_quest_chat/evaluation/judge_evaluators.py src/relationship_quest_chat/evaluation/cli.py tests/test_judge_evaluators.py
git commit -m "feat: judge evaluator 정본과 드리프트 검증 명령"
```

---

### Task 3: observation score 2홉 조회

세션 id로는 judge 점수를 읽을 수 없다(§6.1). trace를 먼저 확보하고 traceId로 점수를 읽는다.

**Files:**
- Create: `src/relationship_quest_chat/evaluation/judge_scores.py`
- Test: `tests/test_judge_scores.py`

**Interfaces:**
- Consumes: 없음
- Produces:
  - `ObservationScore(observation_id: str, observation_name: str, trace_id: str, turn_no: int | None, dimension: str, value: float, reasoning: str, observation_input: str)`
  - `JudgeScoreError(RuntimeError)`
  - `JUDGED_OBSERVATION_NAMES: tuple[str, str]`
  - `read_observation_scores(client, *, trace_ids: Sequence[str], dimensions: frozenset[str]) -> tuple[ObservationScore, ...]`

**확인된 API 제약 세 가지.** 구현 전에 읽는다.

1. `observations.get_many`는 **`page`가 아니라 `cursor`** 페이지네이션이다(`response.meta.cursor`, 소진되면 `None`).
2. `fields`를 지정하지 않으면 `input`이 `None`이고, `fields="core,io"`를 주면 `input`은 오지만 **`name`이 `None`이 된다.** 따라서 이름은 서버측 `name=` 필터로 알아낸다 — 어차피 채점 대상이 두 이름뿐이라 이름당 한 번씩 부르면 된다.
3. `input`은 항상 **JSON 문자열**로 온다(`parse_io_as_json`은 v2에서 거부됨). 인용 검사는 `json.loads` 후 `content`를 이어붙인 텍스트에 대해 한다 — 실측으로 21개 메시지 → 7,049자, `한서윤` 10회가 나온다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`tests/test_judge_scores.py`:

```python
from __future__ import annotations

from types import SimpleNamespace

import pytest

from relationship_quest_chat.evaluation.judge_scores import (
    JudgeScoreError,
    read_observation_scores,
)

DIMENSIONS = frozenset({"persona_consistency_v2", "response_grounding_v2"})
BASE = "generate-character-dialogue"
REPAIR = "generate-character-dialogue.repair"
PROMPT_JSON = json.dumps(
    [{"role": "user", "content": "한서윤은 차분하다."}, {"role": "user", "content": "장면은 카페다."}],
    ensure_ascii=False,
)


def _score(name: str, value: float, observation_id: str, trace_id: str, reasoning: str = "LABEL: OK"):
    return SimpleNamespace(
        name=name,
        value=value,
        comment=reasoning,
        subject=SimpleNamespace(kind="observation", id=observation_id, trace_id=trace_id),
    )


def _session_score(name: str):
    return SimpleNamespace(
        name=name, value=1.0, comment=None, subject=SimpleNamespace(kind="session", id="run-1")
    )


class FakeScores:
    def __init__(self, by_trace: dict[str, list]) -> None:
        self.by_trace = by_trace
        self.calls: list[dict] = []

    def get_many_v3(self, **kwargs):
        self.calls.append(kwargs)
        requested = (kwargs.get("trace_id") or "").split(",")
        return SimpleNamespace(data=[s for tid in requested for s in self.by_trace.get(tid, [])])


class FakeObservations:
    """Mirrors the real endpoint: name is filtered server-side and IO comes as a string."""

    def __init__(self, by_trace_and_name: dict[tuple[str, str], list]) -> None:
        self.by_trace_and_name = by_trace_and_name
        self.calls: list[dict] = []

    def get_many(self, *, trace_id: str, name: str, fields: str, limit: int, cursor=None):
        self.calls.append({"trace_id": trace_id, "name": name, "fields": fields})
        rows = self.by_trace_and_name.get((trace_id, name), [])
        return SimpleNamespace(data=rows, meta=SimpleNamespace(cursor=None))


class FakeTrace:
    def __init__(self, turn_by_trace: dict[str, int]) -> None:
        self.turn_by_trace = turn_by_trace

    def get(self, trace_id: str):
        return SimpleNamespace(metadata={"turn_no": self.turn_by_trace.get(trace_id)})


class FakeClient:
    def __init__(self, *, scores, observations, turns) -> None:
        self.scores = FakeScores(scores)
        self.observations = FakeObservations(observations)
        self.api = SimpleNamespace(
            scores_v3=self.scores, observations=self.observations, trace=FakeTrace(turns)
        )


def _observation(observation_id: str, payload: str = PROMPT_JSON):
    # The real endpoint returns name=None when fields="core,io", which is why the reader
    # learns the name from the server-side filter instead of the payload.
    return SimpleNamespace(id=observation_id, name=None, input=payload)


def test_reads_observation_scores_and_resolves_names_turns_and_input() -> None:
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 3.0, "obs-1", "t1")]},
        observations={("t1", BASE): [_observation("obs-1")], ("t1", REPAIR): []},
        turns={"t1": 4},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert len(result) == 1
    assert result[0].observation_name == BASE
    assert result[0].turn_no == 4
    assert result[0].value == 3.0
    # Flattened message content, so a citation can be substring-checked against it.
    assert "한서윤은 차분하다." in result[0].observation_input
    assert "장면은 카페다." in result[0].observation_input


def test_ignores_session_and_trace_scores_and_other_dimensions() -> None:
    # The runner already writes golden_* trace scores and relationship_* session scores
    # into the same run; reading them as judge verdicts would corrupt every aggregate.
    client = FakeClient(
        scores={
            "t1": [
                _score("persona_consistency_v2", 2.0, "obs-1", "t1"),
                _score("golden_outcome_match", 1.0, "obs-1", "t1"),
                _session_score("relationship_final_trust"),
            ]
        },
        observations={("t1", BASE): [_observation("obs-1")], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    result = read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert [s.dimension for s in result] == ["persona_consistency_v2"]


def test_ignores_scores_on_observations_outside_the_judged_names() -> None:
    # A rule that also matched generate-final-dialogue would attach scores under the same
    # dimension name. The final line is written by a different prompt under a pinned act
    # and is deliberately out of scope, so it must not reach the aggregate.
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 1.0, "obs-final", "t1")]},
        observations={("t1", BASE): [], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    assert read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS) == ()


def test_queries_traces_not_the_session() -> None:
    client = FakeClient(
        scores={"t1": [], "t2": []},
        observations={(t, n): [] for t in ("t1", "t2") for n in (BASE, REPAIR)},
        turns={"t1": 1, "t2": 2},
    )

    read_observation_scores(client, trace_ids=["t1", "t2"], dimensions=DIMENSIONS)

    # sessionId is a subject selector in Langfuse, not a traversal: querying by session
    # returns only session-attached scores and none of these. Passing it would read zero.
    assert all("session_id" not in call for call in client.scores.calls)
    assert any("t1" in (call.get("trace_id") or "") for call in client.scores.calls)
    # IO must be requested explicitly or input comes back null and every citation check
    # would silently fail.
    assert all(call["fields"] == "core,io" for call in client.observations.calls)


def test_rejects_a_judged_observation_without_a_readable_prompt() -> None:
    # Without the prompt text, every SPEC_CITED verdict would be classified as fabricated.
    client = FakeClient(
        scores={"t1": [_score("persona_consistency_v2", 1.0, "obs-1", "t1")]},
        observations={("t1", BASE): [_observation("obs-1", payload="")], ("t1", REPAIR): []},
        turns={"t1": 1},
    )

    with pytest.raises(JudgeScoreError) as error:
        read_observation_scores(client, trace_ids=["t1"], dimensions=DIMENSIONS)

    assert "obs-1" in str(error.value)
```

테스트 파일 상단 import에 `import json`을 넣는다.

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest tests/test_judge_scores.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.evaluation.judge_scores'`

- [ ] **Step 3: 모듈을 구현한다**

`src/relationship_quest_chat/evaluation/judge_scores.py`:

```python
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

BASE_DIALOGUE_OBSERVATION = "generate-character-dialogue"
REPAIR_DIALOGUE_OBSERVATION = "generate-character-dialogue.repair"
JUDGED_OBSERVATION_NAMES = (BASE_DIALOGUE_OBSERVATION, REPAIR_DIALOGUE_OBSERVATION)

_PAGE_LIMIT = 100
_TRACE_BATCH = 50


class JudgeScoreError(RuntimeError):
    """Raised when judge scores cannot be resolved against their observations."""


@dataclass(frozen=True, slots=True)
class ObservationScore:
    observation_id: str
    observation_name: str
    trace_id: str
    turn_no: int | None
    dimension: str
    value: float
    reasoning: str
    observation_input: str


def read_observation_scores(
    client: Any,
    *,
    trace_ids: Sequence[str],
    dimensions: frozenset[str],
) -> tuple[ObservationScore, ...]:
    """Read judge scores for a run, two hops.

    A run's scores cannot be fetched by session id. In Langfuse the session filter is a
    subject selector — it returns only scores attached to the session object itself, and
    never the observation-level scores that live on the traces inside it. So the trace ids
    come first (from the run artifact), and the scores are read per trace.

    The score payload carries neither the observation name nor the prompt, so the judged
    observations are fetched too: the name is what the base-vs-`.repair` reconciliation
    keys on, and the prompt is what a citation is checked against.
    """
    unique_trace_ids = tuple(dict.fromkeys(trace_ids))
    if not unique_trace_ids:
        return ()

    judged = _judged_observations(client, unique_trace_ids)
    turns = {tid: _turn_no(client, tid) for tid in unique_trace_ids}

    collected: list[ObservationScore] = []
    for batch in _batched(unique_trace_ids, _TRACE_BATCH):
        response = client.api.scores_v3.get_many_v3(
            trace_id=",".join(batch), fields="core,subject", limit=_PAGE_LIMIT
        )
        for score in list(getattr(response, "data", ()) or ()):
            subject = getattr(score, "subject", None)
            if subject is None or getattr(subject, "kind", None) != "observation":
                continue
            if score.name not in dimensions:
                continue
            observation_id = str(subject.id)
            observation = judged.get(observation_id)
            if observation is None:
                # A score on some other observation — e.g. a rule that also matched the
                # final dialogue, which is out of scope by design. Not an error.
                continue
            name, prompt_text = observation
            if not prompt_text:
                raise JudgeScoreError(
                    "judged observation has no readable prompt, so citations cannot be "
                    f"verified: {observation_id}"
                )
            trace_id = str(getattr(subject, "trace_id", "") or "")
            collected.append(
                ObservationScore(
                    observation_id=observation_id,
                    observation_name=name,
                    trace_id=trace_id,
                    turn_no=turns.get(trace_id),
                    dimension=str(score.name),
                    value=float(score.value),
                    reasoning=str(getattr(score, "comment", None) or ""),
                    observation_input=prompt_text,
                )
            )
    return tuple(collected)


def _judged_observations(
    client: Any, trace_ids: Sequence[str]
) -> dict[str, tuple[str, str]]:
    """observationId -> (name, flattened prompt text) for the two judged names only.

    `fields="core,io"` is required or `input` comes back null, but it also blanks `name`,
    so the name is established by the server-side filter instead — one call per name.
    """
    found: dict[str, tuple[str, str]] = {}
    for trace_id in trace_ids:
        for name in JUDGED_OBSERVATION_NAMES:
            cursor = None
            while True:
                response = client.api.observations.get_many(
                    trace_id=trace_id,
                    name=name,
                    fields="core,io",
                    limit=_PAGE_LIMIT,
                    cursor=cursor,
                )
                for observation in list(getattr(response, "data", ()) or ()):
                    found[str(observation.id)] = (name, _prompt_text(observation.input))
                cursor = getattr(getattr(response, "meta", None), "cursor", None)
                if not cursor:
                    break
    return found


def _prompt_text(payload: Any) -> str:
    """Flatten the messages array the writer was given.

    The endpoint always returns IO as a raw JSON string, so a citation has to be matched
    against the concatenated message content rather than the encoded payload.
    """
    if not payload:
        return ""
    try:
        messages = json.loads(payload) if isinstance(payload, str) else payload
    except json.JSONDecodeError:
        return str(payload)
    if isinstance(messages, list):
        return "\n".join(str(message.get("content", "")) for message in messages)
    return str(messages)


def _turn_no(client: Any, trace_id: str) -> int | None:
    metadata = getattr(client.api.trace.get(trace_id), "metadata", None) or {}
    value = metadata.get("turn_no") if isinstance(metadata, dict) else None
    return int(value) if value is not None else None


def _batched(values: Sequence[str], size: int):
    for start in range(0, len(values), size):
        yield values[start : start + size]


__all__ = [
    "BASE_DIALOGUE_OBSERVATION",
    "JUDGED_OBSERVATION_NAMES",
    "REPAIR_DIALOGUE_OBSERVATION",
    "JudgeScoreError",
    "ObservationScore",
    "read_observation_scores",
]
```

- [ ] **Step 4: 통과를 확인한다**

Run: `uv run pytest tests/test_judge_scores.py -q && uv run ruff check .`
Expected: PASS (5 passed), All checks passed.

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/evaluation/judge_scores.py tests/test_judge_scores.py
git commit -m "feat: judge observation score 2홉 조회"
```

---

### Task 4: reasoning 라벨 파싱과 인용 검증

judge가 지어낸 규칙을 사람이 보기 전에 걸러낸다(§4.3).

**Files:**
- Create: `src/relationship_quest_chat/evaluation/judge_report.py`
- Test: `tests/test_judge_report.py`

**Interfaces:**
- Consumes: 없음
- Produces:
  - `ReasoningLabel` 상수: `OK`, `SPEC_CITED`, `INFERRED`, `SPEC_CITED_INVALID`, `UNPARSEABLE`
  - `ParsedReasoning(label: str, spec_quote: str | None, output_quote: str | None, basis: str | None)`
  - `parse_reasoning(text: str) -> ParsedReasoning`
  - `classify_reasoning(parsed: ParsedReasoning, *, observation_input: str) -> str`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`tests/test_judge_report.py`(첫 블록):

```python
from __future__ import annotations

from relationship_quest_chat.evaluation.judge_report import (
    classify_reasoning,
    parse_reasoning,
)

PROMPT = '한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다.\n장면은 카페다.'


def test_parses_a_spec_cited_verdict() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 같이 뮤지컬 보러 갈래요?"'
    )

    assert parsed.label == "SPEC_CITED"
    assert parsed.spec_quote == "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."
    assert parsed.output_quote == "다음에 같이 뮤지컬 보러 갈래요?"


def test_parses_an_inferred_verdict() -> None:
    parsed = parse_reasoning(
        "LABEL: INFERRED\nBASIS: 차분한 말투라는 서술\nOUTPUT: \"대박!!! 완전 좋아요!!!\""
    )

    assert parsed.label == "INFERRED"
    assert parsed.basis == "차분한 말투라는 서술"
    assert parsed.spec_quote is None


def test_parses_ok() -> None:
    assert parse_reasoning("LABEL: OK").label == "OK"


def test_unlabelled_text_is_unparseable() -> None:
    # An unparseable verdict must not fall through to OK: that would turn a judge failure
    # into a clean bill of health, the same silent-pass error the coverage rule exists for.
    assert parse_reasoning("페르소나랑 좀 안 맞는 것 같아요").label == "UNPARSEABLE"


def test_a_cited_sentence_present_in_the_prompt_stays_spec_cited() -> None:
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\n'
        'SPEC: "한서윤은 첫 만남에서 다음 만남을 먼저 제안하지 않는다."\n'
        'OUTPUT: "다음에 봐요"'
    )

    assert classify_reasoning(parsed, observation_input=PROMPT) == "SPEC_CITED"


def test_a_fabricated_citation_is_separated() -> None:
    # The persona has deliberate gaps, so the judge may legitimately have no sentence to
    # cite — but then it must say INFERRED. Inventing a quote is the failure this catches.
    parsed = parse_reasoning(
        'LABEL: SPEC_CITED\nSPEC: "한서윤은 존댓말만 쓴다."\nOUTPUT: "그래 알았어"'
    )

    assert classify_reasoning(parsed, observation_input=PROMPT) == "SPEC_CITED_INVALID"


def test_inferred_is_not_substring_checked() -> None:
    parsed = parse_reasoning("LABEL: INFERRED\nBASIS: 없는 근거\nOUTPUT: \"뭐라고?\"")

    assert classify_reasoning(parsed, observation_input=PROMPT) == "INFERRED"
```

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest tests/test_judge_report.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'relationship_quest_chat.evaluation.judge_report'`

- [ ] **Step 3: 파서를 구현한다**

`src/relationship_quest_chat/evaluation/judge_report.py`(첫 블록):

```python
from __future__ import annotations

import re
from dataclasses import dataclass

OK = "OK"
SPEC_CITED = "SPEC_CITED"
INFERRED = "INFERRED"
SPEC_CITED_INVALID = "SPEC_CITED_INVALID"
UNPARSEABLE = "UNPARSEABLE"

_LABEL = re.compile(r"^\s*LABEL:\s*(OK|SPEC_CITED|INFERRED)\s*$", re.MULTILINE)
_FIELD = re.compile(r'^\s*(SPEC|OUTPUT|BASIS):\s*(?:"(.*)"|(.*?))\s*$', re.MULTILINE | re.DOTALL)


@dataclass(frozen=True, slots=True)
class ParsedReasoning:
    label: str
    spec_quote: str | None = None
    output_quote: str | None = None
    basis: str | None = None


def parse_reasoning(text: str) -> ParsedReasoning:
    """Read the judge's structured reasoning.

    Anything that does not carry a LABEL is UNPARSEABLE rather than OK. A judge that
    answered in free prose has not made a verdict this report can act on, and treating it
    as a clean result would hide exactly what the label was introduced to expose.
    """
    match = _LABEL.search(text or "")
    if match is None:
        return ParsedReasoning(UNPARSEABLE)
    label = match.group(1)
    fields: dict[str, str] = {}
    for field_match in _FIELD.finditer(text):
        key = field_match.group(1)
        value = field_match.group(2) if field_match.group(2) is not None else field_match.group(3)
        fields.setdefault(key, (value or "").strip())
    return ParsedReasoning(
        label=label,
        spec_quote=fields.get("SPEC"),
        output_quote=fields.get("OUTPUT"),
        basis=fields.get("BASIS"),
    )


def classify_reasoning(parsed: ParsedReasoning, *, observation_input: str) -> str:
    """Turn a parsed verdict into its final bucket.

    Only SPEC_CITED is checkable: it claims a sentence exists in the prompt, so the claim
    is verified against the prompt. INFERRED claims no such sentence and is deliberately
    left unchecked — the persona has gaps the writer is meant to fill, and forcing a quote
    would only pressure the judge into inventing one.
    """
    if parsed.label != SPEC_CITED:
        return parsed.label
    quote = (parsed.spec_quote or "").strip()
    if not quote or quote not in observation_input:
        return SPEC_CITED_INVALID
    return SPEC_CITED
```

- [ ] **Step 4: 통과를 확인한다**

Run: `uv run pytest tests/test_judge_report.py -q && uv run ruff check .`
Expected: PASS (7 passed), All checks passed.

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/evaluation/judge_report.py tests/test_judge_report.py
git commit -m "feat: judge reasoning 라벨 파싱과 인용 검증"
```

---

### Task 5: 턴 분모, repair 채택, 집계

run artifact를 근거로 채점 대상 턴을 세고, repair를 정리하고, 차원별 판정을 낸다.

**Files:**
- Modify: `src/relationship_quest_chat/evaluation/judge_report.py`
- Test: `tests/test_judge_report.py`

**Interfaces:**
- Consumes: `ObservationScore` (Task 3), `classify_reasoning` (Task 4)
- Produces:
  - `ScorableTurn(turn_no: int, repaired: bool)`
  - `read_scorable_turns(run_dir: Path) -> tuple[ScorableTurn, ...]`
  - `DimensionVerdict(dimension: str, minimum: float | None, scored: int, total: int, status: str, one_point_turns: tuple[dict, ...], inferred: tuple[dict, ...], invalid_citations: tuple[dict, ...])` — `status`는 `OK` / `REGRESSION_CANDIDATE` / `INCOMPLETE`
  - `build_run_verdict(*, run_id, scenario_id, turns, scores, dimensions) -> RunVerdict`
  - `RunVerdict(run_id: str, scenario_id: str, dimensions: tuple[DimensionVerdict, ...])`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`tests/test_judge_report.py`에 추가한다.

```python
import json

from relationship_quest_chat.evaluation.judge_report import (
    ScorableTurn,
    build_run_verdict,
    read_scorable_turns,
)
from relationship_quest_chat.evaluation.judge_scores import ObservationScore

DIMS = ("persona_consistency_v2",)
BASE = "generate-character-dialogue"
REPAIR = "generate-character-dialogue.repair"


def _obs(
    turn_no,
    value,
    *,
    name=BASE,
    dimension="persona_consistency_v2",
    reasoning="LABEL: OK",
    prompt="규칙",
):
    return ObservationScore(
        observation_id=f"obs-{turn_no}-{name}",
        observation_name=name,
        trace_id=f"t{turn_no}",
        turn_no=turn_no,
        dimension=dimension,
        value=value,
        reasoning=reasoning,
        observation_input=prompt,
    )


def test_only_committed_dialogue_turns_are_scorable(tmp_path) -> None:
    # The final proposal turn has no dialogue generation and is excluded from judging, so
    # counting it would make every proposal-ending run look short of coverage.
    (tmp_path / "turn-results.jsonl").write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in (
                {"turnNo": 1, "route": "NORMAL_CHAT", "dialogueGeneration": {"repaired": False}},
                {"turnNo": 2, "route": "NORMAL_CHAT", "dialogueGeneration": {"repaired": True}},
                {"turnNo": 3, "route": "FINAL_PROPOSAL", "dialogueGeneration": {}},
            )
        ),
        encoding="utf-8",
    )

    turns = read_scorable_turns(tmp_path)

    assert turns == (ScorableTurn(1, False), ScorableTurn(2, True))


def test_minimum_wins_and_the_one_point_turn_is_listed() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(_obs(1, 3.0), _obs(2, 1.0, reasoning='LABEL: SPEC_CITED\nSPEC: "규칙"\nOUTPUT: "위반"')),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.minimum == 1.0
    assert dimension.status == "REGRESSION_CANDIDATE"
    assert [t["turnNo"] for t in dimension.one_point_turns] == [2]
    assert dimension.one_point_turns[0]["label"] == "SPEC_CITED"


def test_a_repaired_turn_adopts_the_repair_score() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, True),),
        scores=(_obs(1, 1.0, name=BASE), _obs(1, 3.0, name=REPAIR)),
        dimensions=DIMS,
    )

    # The base observation holds the attempt that failed validation and was never shown
    # to the user; scoring it would judge text the product never produced.
    assert verdict.dimensions[0].minimum == 3.0
    assert verdict.dimensions[0].status == "OK"


def test_a_repaired_turn_without_a_repair_score_is_unscored() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, True), ScorableTurn(2, False)),
        scores=(_obs(1, 1.0, name=BASE), _obs(2, 3.0)),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    # Falling back to the base score here would silently reinstate the discarded attempt,
    # and the turn would look covered, so the coverage check could never catch it.
    assert dimension.scored == 1
    assert dimension.total == 2
    assert dimension.status == "INCOMPLETE"


def test_incomplete_never_erases_a_confirmed_violation() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(_obs(1, 1.0),),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert dimension.status == "INCOMPLETE"
    # INCOMPLETE withholds the "no violation found" reading only; findings survive.
    assert [t["turnNo"] for t in dimension.one_point_turns] == [1]


def test_a_run_with_no_scores_at_all_is_incomplete_not_perfect() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False),),
        scores=(),
        dimensions=DIMS,
    )

    assert verdict.dimensions[0].minimum is None
    assert verdict.dimensions[0].status == "INCOMPLETE"


def test_inferred_and_invalid_citations_are_collected_separately() -> None:
    verdict = build_run_verdict(
        run_id="r",
        scenario_id="s",
        turns=(ScorableTurn(1, False), ScorableTurn(2, False)),
        scores=(
            _obs(1, 2.0, reasoning="LABEL: INFERRED\nBASIS: 차분한 말투\nOUTPUT: \"대박!!\""),
            _obs(2, 1.0, reasoning='LABEL: SPEC_CITED\nSPEC: "없는 규칙"\nOUTPUT: "x"', prompt="다른 내용"),
        ),
        dimensions=DIMS,
    )

    dimension = verdict.dimensions[0]
    assert [i["turnNo"] for i in dimension.inferred] == [1]
    assert [i["turnNo"] for i in dimension.invalid_citations] == [2]
```

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest tests/test_judge_report.py -q`
Expected: FAIL — `ImportError: cannot import name 'ScorableTurn'`

- [ ] **Step 3: 집계를 구현한다**

`judge_report.py`에 추가한다(파일 상단 import에 `json`, `Path`, `Sequence`와 아래 `judge_scores` import를 더한다).

```python
import json
from collections.abc import Sequence
from pathlib import Path

from relationship_quest_chat.evaluation.judge_scores import (
    BASE_DIALOGUE_OBSERVATION,
    REPAIR_DIALOGUE_OBSERVATION,
    ObservationScore,
)

STATUS_OK = "OK"
STATUS_REGRESSION = "REGRESSION_CANDIDATE"
STATUS_INCOMPLETE = "INCOMPLETE"


class JudgeReportError(RuntimeError):
    """Raised when a run's artifacts cannot be read."""


@dataclass(frozen=True, slots=True)
class ScorableTurn:
    turn_no: int
    repaired: bool


@dataclass(frozen=True, slots=True)
class DimensionVerdict:
    dimension: str
    minimum: float | None
    scored: int
    total: int
    status: str
    one_point_turns: tuple[dict, ...]
    inferred: tuple[dict, ...]
    invalid_citations: tuple[dict, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "dimension": self.dimension,
            "minimum": self.minimum,
            "coverage": f"{self.scored}/{self.total}",
            "n": self.scored,
            "status": self.status,
            "onePointTurns": list(self.one_point_turns),
            "inferred": list(self.inferred),
            "invalidCitations": list(self.invalid_citations),
        }


@dataclass(frozen=True, slots=True)
class RunVerdict:
    run_id: str
    scenario_id: str
    dimensions: tuple[DimensionVerdict, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "runId": self.run_id,
            "scenarioId": self.scenario_id,
            "dimensions": [d.as_dict() for d in self.dimensions],
        }


def read_scorable_turns(run_dir: Path) -> tuple[ScorableTurn, ...]:
    """The turns a judge is expected to have scored.

    Only committed dialogue turns count. The final proposal turn is written by a different
    prompt under a pinned act and is excluded from judging, so counting it in the
    denominator would mark every proposal-ending run short of coverage.
    """
    path = Path(run_dir) / "turn-results.jsonl"
    if not path.is_file():
        raise JudgeReportError(f"run turn results not found: {path}")
    turns: list[ScorableTurn] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        generation = row.get("dialogueGeneration") or {}
        if not generation:
            continue
        turns.append(ScorableTurn(int(row["turnNo"]), bool(generation.get("repaired"))))
    return tuple(turns)


def build_run_verdict(
    *,
    run_id: str,
    scenario_id: str,
    turns: Sequence[ScorableTurn],
    scores: Sequence[ObservationScore],
    dimensions: Sequence[str],
) -> RunVerdict:
    verdicts = [
        _dimension_verdict(
            dimension=dimension,
            turns=turns,
            scores=[s for s in scores if s.dimension == dimension],
        )
        for dimension in dimensions
    ]
    return RunVerdict(run_id=run_id, scenario_id=scenario_id, dimensions=tuple(verdicts))


def _dimension_verdict(
    *,
    dimension: str,
    turns: Sequence[ScorableTurn],
    scores: Sequence[ObservationScore],
) -> DimensionVerdict:
    by_turn: dict[int, dict[str, ObservationScore]] = {}
    for score in scores:
        if score.turn_no is None:
            continue
        by_turn.setdefault(score.turn_no, {})[score.observation_name] = score

    adopted: list[ObservationScore] = []
    for turn in turns:
        candidates = by_turn.get(turn.turn_no, {})
        # Keyed on the artifact's repaired flag, not on which score happens to exist. If a
        # repaired turn's repair score is missing, falling back to the base score would
        # reinstate the discarded attempt while still looking covered.
        wanted = REPAIR_DIALOGUE_OBSERVATION if turn.repaired else BASE_DIALOGUE_OBSERVATION
        score = candidates.get(wanted)
        if score is not None:
            adopted.append(score)

    one_point: list[dict] = []
    inferred: list[dict] = []
    invalid: list[dict] = []
    for score in adopted:
        parsed = parse_reasoning(score.reasoning)
        # The prompt travels on the score itself, so the citation check needs no extra
        # lookup here and cannot silently fall back to an empty string.
        label = classify_reasoning(parsed, observation_input=score.observation_input)
        entry = {
            "turnNo": score.turn_no,
            "value": score.value,
            "label": label,
            "spec": parsed.spec_quote,
            "output": parsed.output_quote,
            "basis": parsed.basis,
        }
        if score.value <= 1.0:
            one_point.append(entry)
        if label == INFERRED:
            inferred.append(entry)
        if label in (SPEC_CITED_INVALID, UNPARSEABLE):
            invalid.append(entry)

    scored = len(adopted)
    total = len(turns)
    minimum = min((s.value for s in adopted), default=None)
    if scored < total:
        status = STATUS_INCOMPLETE
    elif one_point:
        status = STATUS_REGRESSION
    else:
        status = STATUS_OK
    return DimensionVerdict(
        dimension=dimension,
        minimum=minimum,
        scored=scored,
        total=total,
        status=status,
        one_point_turns=tuple(one_point),
        inferred=tuple(inferred),
        invalid_citations=tuple(invalid),
    )
```

`__all__`에 `DimensionVerdict`, `JudgeReportError`, `RunVerdict`, `ScorableTurn`, `build_run_verdict`, `classify_reasoning`, `parse_reasoning`, `read_scorable_turns`와 라벨 상수(`OK`, `SPEC_CITED`, `INFERRED`, `SPEC_CITED_INVALID`, `UNPARSEABLE`)를 넣는다. 관측 이름 상수는 `judge_scores`가 소유하므로 재정의하지 않는다.

- [ ] **Step 4: 통과를 확인한다**

Run: `uv run pytest tests/test_judge_report.py -q && uv run ruff check .`
Expected: PASS (14 passed), All checks passed.

- [ ] **Step 5: 커밋한다**

```bash
git add src/relationship_quest_chat/evaluation/judge_report.py tests/test_judge_report.py
git commit -m "feat: judge 점수 run 단위 집계와 커버리지 판정"
```

---

### Task 6: `judge-report` CLI

**Files:**
- Modify: `src/relationship_quest_chat/evaluation/cli.py`
- Test: `tests/test_evaluation_cli.py`

**Interfaces:**
- Consumes: Task 2~5 전부
- Produces: CLI `judge-report --run <dir> [--run <dir> ...]`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`tests/test_evaluation_cli.py`에 추가한다.

```python
def test_judge_report_fails_before_the_network_on_a_bad_run_directory(tmp_path, capsys) -> None:
    from relationship_quest_chat.evaluation.cli import main

    # Directory validation runs before dotenv/credentials so a typo fails immediately
    # rather than after a round trip, matching push-annotation-queue.
    exit_code = main(["judge-report", "--run", str(tmp_path / "missing")])

    assert exit_code == 2
    assert json.loads(capsys.readouterr().out)["runStatus"] == "INVALID"
```

- [ ] **Step 2: 실패를 확인한다**

Run: `uv run pytest tests/test_evaluation_cli.py::test_judge_report_fails_before_the_network_on_a_bad_run_directory -q`
Expected: FAIL — `invalid choice: 'judge-report'`

- [ ] **Step 3: CLI를 구현한다**

`cli.py` import에 추가한다.

```python
from relationship_quest_chat.evaluation.judge_report import (
    JudgeReportError,
    build_run_verdict,
    read_scorable_turns,
)
from relationship_quest_chat.evaluation.judge_scores import (
    JudgeScoreError,
    read_observation_scores,
)
```

`_parser()`에 추가한다.

```python
    judge_report = subparsers.add_parser("judge-report")
    judge_report.add_argument("--run", type=Path, action="append", required=True)
```

`main()`에 블록을 추가한다.

```python
        if args.command == "judge-report":
            definitions = load_judge_evaluators()
            dimensions = tuple(d.score_name for d in definitions)
            # Read every artifact before touching the network so a bad path fails without
            # credentials, the same ordering push-annotation-queue uses.
            runs = []
            for run_dir in args.run:
                summary_path = Path(run_dir) / "summary.json"
                if not summary_path.is_file():
                    raise JudgeReportError(f"run summary not found: {summary_path}")
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                runs.append((summary, read_scorable_turns(Path(run_dir))))

            load_dotenv(project_root / ".env")
            gateway = LangfuseEvaluationGateway.from_environment()
            verdicts = []
            for summary, turns in runs:
                trace_ids = list(summary.get("traceIds") or ())
                scores = read_observation_scores(
                    gateway.client,
                    trace_ids=trace_ids,
                    dimensions=frozenset(dimensions),
                )
                verdicts.append(
                    build_run_verdict(
                        run_id=str(summary.get("runId", "")),
                        scenario_id=str(summary.get("scenarioId", "")),
                        turns=turns,
                        scores=scores,
                        dimensions=dimensions,
                    )
                )
            gateway.flush()
            incomplete = sum(
                1 for v in verdicts for d in v.dimensions if d.status == "INCOMPLETE"
            )
            print(
                json.dumps(
                    {
                        "runs": [v.as_dict() for v in verdicts],
                        "incompleteDimensions": incomplete,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
```

`except (...)` 튜플에 `JudgeReportError,`와 `JudgeScoreError,`를 추가한다.

- [ ] **Step 4: 통과를 확인한다**

Run: `uv run pytest tests/test_evaluation_cli.py -q && uv run ruff check .`
Expected: PASS, All checks passed.

- [ ] **Step 5: 전체 검증 후 커밋한다**

Run: `uv run pytest -q`
Expected: 전체 통과.

```bash
git add src/relationship_quest_chat/evaluation/cli.py tests/test_evaluation_cli.py
git commit -m "feat: judge-report CLI"
```

---

### Task 7: 운영 런북을 CLAUDE.md에 반영한다

구현이 끝난 뒤 다음 작업자가 §7 실행 순서를 찾을 수 있게 한다.

**Files:**
- Modify: `CLAUDE.md`

**Interfaces:**
- Consumes: Task 1~6
- Produces: 없음

- [ ] **Step 1: §8 P2.5 절을 갱신한다**

`CLAUDE.md`의 `### P2.5 — LLM-as-a-judge (게이트 아님)` 절 끝에 추가한다.

```markdown
설계·구현 정본은
`docs/superpowers/specs/2026-08-07-llm-judge-persona-grounding-design.md`와
`docs/superpowers/plans/2026-08-07-llm-judge-persona-grounding.md`다. judge 위임 대상은
`persona_consistency_v2`·`response_grounding_v2` 2종이며 `naturalness_v2`는 참조물이 없어
사람 전용으로 되돌렸다. 저장소는 evaluator 정본(`data/evaluators/`), 드리프트 검증
(`verify-judge-evaluators`), run 단위 판정(`judge-report`)을 소유하고 채점 실행은 Langfuse가 한다.

실행 전 선행 조건: 프로젝트에 LLM Connection이 있어야 한다(현재 0개). 없으면 evaluator 생성이
`422 evaluator_preflight_failed`로 실패한다.
```

- [ ] **Step 2: §9 알려진 함정에 항목을 추가한다**

```markdown
14. judge 점수는 **세션 id로 조회되지 않는다.** Langfuse의 score 조회에서 `sessionId`는 세션
    객체에 붙은 점수만 돌려주는 subject 선택자이고 `traceId`와 상호 배타적이다. run의 judge
    점수는 `summary.json`의 `traceIds`를 먼저 확보해 traceId로 읽는다. score payload에는
    observation 이름이 없으므로 base/`.repair` 구분에는 observation 조회가 별도로 필요하다.
15. evaluator를 **같은 이름으로 다시 만들면 돌아가던 rule이 새 버전으로 자동 이동한다.** 옛
    버전에 rule을 pin할 수 없으므로 A/B는 이름을 나눠서(`-v1`/`-v2`) 한다.
```

- [ ] **Step 3: 커밋한다**

```bash
git add CLAUDE.md
git commit -m "docs: LLM-as-a-judge 인수인계 반영"
```

---

## 구현 후 운영 단계 (코드 아님)

아래는 사람이 하는 작업이며 설계 §7에 있다. 계획 완료 조건에 포함하지 않는다.

1. judge 모델을 확정하고 Langfuse에 LLM Connection을 만든다(provider `google-gemini`, adapter `openai`, baseURL `https://generativelanguage.googleapis.com/v1beta/openai/`). **`GEMINI_API_KEY` 값을 대화·로그·artifact에 출력하지 않는다.**
2. `data/evaluators/*.json`의 프롬프트를 Langfuse UI에 붙여 evaluator 2종을 만든다(v4 preview 토글 on). 여기서 score 이름이 실제로 무엇이 되는지 확인하고, `scoreName` 필드가 다르면 정본을 그 값으로 고친다(§9.1).
3. `uv run relationship-quest-eval verify-judge-evaluators` — `MATCH`가 아니면 다음으로 가지 않는다.
4. evaluation rule 2종을 만든다(`name any of` 2종 + `environment any of ["evaluation"]`). 캘리브레이션 전에는 `enabled=false`로 둔다(§8).
5. Traces 테이블에서 **session id로** `split-v53-av2-*` 14개를 선택해 Actions → Evaluate. 예상 점수 수는 evaluator당 122다(§7.2).
6. `uv run relationship-quest-eval judge-report --run evaluation-runs/split-v53-av2-... (14개)`
7. 사람이 1점 턴·INFERRED·SPEC_CITED_INVALID를 확인하고, 세션 큐에서 `naturalness_v2`·`settlement_plausibility_v2` 28개를 채점한다.
8. **점수 분포를 반드시 기록한다.** 전부 3점이면 "위반 없음"과 구별되지 않으므로 앵커·모델을 먼저 의심한다(§9.3).
