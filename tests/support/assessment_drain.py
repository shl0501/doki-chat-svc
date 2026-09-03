"""테스트용 assessment 워커 대역.

운영에서는 `assessment_worker` 프로세스가 outbox의 assessment 잡을 비운다. 인라인 평가
모드가 사라진 뒤로는 테스트에서도 그 워커를 직접 돌려야 `assessedThroughTurn`이 오르고
정산 배리어가 열린다. `drain_assessments`는 같은 프로세스 안에서 그 워커를 잡이 0이 될
때까지 돌린다 — 실제 워커와 같은 `AssessmentWorker.run_once`를 쓰므로 스토어와 워커의
계약(projection·CAS·잡 완료)이 테스트에서도 그대로 검증된다.
"""

from __future__ import annotations

from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig

_MAX_ROUNDS = 64


class _QuietFactory:
    """워커가 부른 `make()`를 팩토리의 `make_calls` 기록에서 지운다.

    스토어의 파이프라인 pin 규약을 검사하는 테스트는 `factory.make_calls`를 세는데, 워커는
    자기 캐시를 따로 두므로 같은 content로 한 번 더 `make()`를 부른다. 그 호출은 테스트가
    보려는 스토어의 동작이 아니라 이 대역의 부수효과이므로 기록에서 뺀다.
    """

    def __init__(self, inner) -> None:
        self._inner = inner

    def persona_for(self, persona_revision: str):
        return self._inner.persona_for(persona_revision)

    def make(self, **kwargs):
        calls = getattr(self._inner, "make_calls", None)
        before = len(calls) if calls is not None else 0
        pipeline = self._inner.make(**kwargs)
        if calls is not None and len(calls) > before:
            del calls[before:]
        return pipeline


def drain_assessments(
    repository,
    pipeline_factory,
    *,
    config: WorkerConfig | None = None,
) -> int:
    """claim할 assessment 잡이 없어질 때까지 워커를 돌리고, 처리한 잡 수를 돌려준다.

    backoff 중인 잡(스크립트된 assessor 실패)은 claim 대상이 아니므로 그대로 남는다 —
    재시도 자체는 `tests/test_chat_worker.py`가 검증한다.
    """

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=_QuietFactory(pipeline_factory),
        config=config or WorkerConfig(),
    )
    total = 0
    for _ in range(_MAX_ROUNDS):
        processed = worker.run_once()
        if processed == 0:
            return total
        total += processed
    raise AssertionError("assessment outbox did not drain")


def drain_store_assessments(store) -> int:
    """`RunStore`(또는 그 서브클래스)의 저장소·팩토리로 `drain_assessments`를 돈다."""

    return drain_assessments(store._repository, store._pipeline_factory)


def drain_service_assessments(services) -> int:
    """`assemble_application(...)`이 돌려준 서비스 묶음의 `ctx`로 `drain_assessments`를 돈다."""

    return drain_assessments(services.ctx.repository, services.ctx.pipeline_factory)


__all__ = ["drain_assessments", "drain_service_assessments", "drain_store_assessments"]
