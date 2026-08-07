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
