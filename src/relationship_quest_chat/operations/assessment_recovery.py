"""Inspect or explicitly recover an assessment using operator database access.

Inspection is the default. No provider configuration or provider call is needed.
The request id is an idempotency key and must be reused after an uncertain response.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.assessment_recovery import recover_assessment
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentRecoveryRejected,
    AssessmentRecoveryRequest,
    ChapterRepositoryError,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--turn-no", required=True, type=int)
    parser.add_argument(
        "--recover", action="store_true", help="mutate with an audited recovery request"
    )
    parser.add_argument("--user-id")
    parser.add_argument("--expected-claim-version", type=int)
    parser.add_argument("--actor")
    parser.add_argument("--reason")
    parser.add_argument("--recovery-id")
    args = parser.parse_args(argv)
    request = None
    if args.recover:
        required = ["user_id", "expected_claim_version", "actor", "reason", "recovery_id"]
        missing = [
            "--" + name.replace("_", "-") for name in required if getattr(args, name) is None
        ]
        if missing:
            parser.error("recovery requires " + ", ".join(missing))
        try:
            request = AssessmentRecoveryRequest(
                **{name: getattr(args, name) for name in ["run_id", "turn_no", *required]}
            )
        except ValueError as exc:
            parser.error(str(exc))
    engine = None
    try:
        settings = RuntimeSettings.from_env()
        if not settings.database_url:
            parser.error("RQC_DATABASE_URL is required")
        engine = build_postgres_engine(settings, role="runtime")
        repository = PostgresChapterRunRepository(engine)
        if request is not None:
            result = asdict(recover_assessment(repository, request))
        else:
            jobs = schema.assessment_jobs
            with engine.connect() as conn:
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
                row = (
                    conn.execute(
                        sa.select(jobs).where(
                            jobs.c.run_id == args.run_id,
                            jobs.c.turn_no == args.turn_no,
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    raise AssessmentRecoveryRejected("assessment job does not exist")
                result = dict(row)
                runs, raw = schema.chapter_runs, schema.assessment_results
                # Age is measured from enqueue of the first unapplied turn, only
                # when FAILED or a saved later result proves a blocked projection.
                unprojected = sa.exists(
                    sa.select(sa.literal(True)).where(
                        raw.c.run_id == runs.c.id,
                        raw.c.turn_no > runs.c.assessed_through_turn,
                    )
                )
                age = conn.scalar(
                    sa.select(
                        sa.extract(
                            "epoch",
                            sa.func.clock_timestamp() - jobs.c.created_at,
                        )
                    )
                    .select_from(jobs.join(runs, runs.c.id == jobs.c.run_id))
                    .where(
                        jobs.c.run_id == args.run_id,
                        jobs.c.turn_no == runs.c.assessed_through_turn + 1,
                        runs.c.status.in_(["ACTIVE", "RESOLVING"]),
                        sa.or_(jobs.c.status == "FAILED", unprojected),
                    )
                )
                result["oldest_blocked_lane_seconds"] = (
                    None if age is None else min(31_536_000.0, max(0.0, float(age)))
                )
            result["recovery_history"] = [
                asdict(audit)
                for audit in repository.assessment_recovery_history(args.run_id, args.turn_no)
            ]
        print(json.dumps(result, default=str, sort_keys=True))
        return 0
    except (ChapterRepositoryError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except sa.exc.SQLAlchemyError:
        # SQLAlchemy exceptions may contain credentials/DSNs or payload parameters.
        print("assessment recovery database operation failed", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
