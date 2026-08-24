"""Exit successfully only when no generation job from an older worker can resume."""

from __future__ import annotations

import sys

from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.chat_generation_worker.rollout_fence import (
    NonterminalGenerationJobs,
    assert_no_nonterminal_generation_jobs,
)
from relationship_quest_chat.config import RuntimeSettings

NONTERMINAL_JOBS_MESSAGE = "generation rollout blocked: nonterminal jobs remain"
CHECK_FAILED_MESSAGE = "generation rollout blocked: fence check failed"


def main() -> int:
    engine = None
    exit_code = 0
    message = None
    try:
        settings = RuntimeSettings.from_env()
        engine = build_postgres_engine(settings, role="runtime")
        with engine.connect() as connection:
            assert_no_nonterminal_generation_jobs(connection)
    except NonterminalGenerationJobs:
        exit_code = 1
        message = NONTERMINAL_JOBS_MESSAGE
    except Exception:
        exit_code = 2
        message = CHECK_FAILED_MESSAGE
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except Exception:
                if exit_code == 0:
                    exit_code = 2
                    message = CHECK_FAILED_MESSAGE
    if message is not None:
        print(message, file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
