"""Task-local correlation for actual provider calls, never metric labels."""

from contextlib import contextmanager
from contextvars import ContextVar

_CONTEXT: ContextVar[dict[str, object] | None] = ContextVar("generation_context", default=None)


def current_generation_context() -> dict[str, object]:
    return dict(_CONTEXT.get() or {})


@contextmanager
def generation_context(*, run_id: str, job_id: str, attempt: int):
    token = _CONTEXT.set({"runId": run_id, "jobId": job_id, "attempt": attempt})
    try:
        yield
    finally:
        _CONTEXT.reset(token)
