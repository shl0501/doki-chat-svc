"""Inspect durable credits, or apply an audited compare-and-swap policy change.

No environment variable can make different API replicas use different policies.
The default action is read-only; explicit policy-file + actor/reason/version writes.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.ports.chapter_run_repository import AdmissionPolicy


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-file", type=Path)
    parser.add_argument("--actor")
    parser.add_argument("--reason")
    parser.add_argument("--expected-version", type=int)
    args = parser.parse_args(argv)
    if args.policy_file and (not args.actor or not args.reason or args.expected_version is None):
        parser.error("policy changes require --actor, --reason, --expected-version")
    settings = RuntimeSettings.from_env()
    engine = build_postgres_engine(settings, role="runtime")
    try:
        repository = PostgresChapterRunRepository(engine)
        if args.policy_file:
            payload = json.loads(args.policy_file.read_text())
            policy = AdmissionPolicy(
                mode=payload["mode"],
                global_limit=payload["global_limit"],
                member_limit=payload["member_limit"],
                enforce_members=tuple(payload.get("enforce_members", ())),
            )
            repository.configure_assessment_admission(
                policy, actor=args.actor, reason=args.reason, expected_version=args.expected_version
            )
        print(json.dumps(repository.assessment_admission_snapshot(), sort_keys=True))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
