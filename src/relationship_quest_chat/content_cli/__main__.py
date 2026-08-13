"""`relationship-quest-content` 엔트리포인트 (설계 §7.1).

```bash
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc
uv run relationship-quest-content publish          # data/ → DB (멱등)
uv run relationship-quest-content verify           # 드리프트 검사, 무기록
```

배포 파이프라인에서의 위치는 `alembic upgrade head` → `publish` → 서빙이다(§7.3).
기존 `relationship-quest-eval`에 붙이지 않는다 — 그 CLI는 DB 의존이 전혀 없고 평가 경로에
DB를 들이지 않기로 했다(D6).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.content_cli.loader import ContentLoadError
from relationship_quest_chat.content_cli.publish import ContentPublishError, publish, verify

EXIT_MISCONFIGURED = 2

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="relationship-quest-content",
        description="Publish versioned content definitions from data/ into PostgreSQL.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("publish", "publish data/ definitions and move pointers (idempotent)"),
        ("verify", "report drift between data/ and the database (writes nothing)"),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("--database-url", default=None, help="defaults to RQC_DATABASE_URL")
        sub.add_argument("--data-dir", default="data", help="content tree root (default: data)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    env = dict(os.environ)
    if args.database_url:
        env["RQC_CONTENT_DATABASE_URL"] = args.database_url
    try:
        settings = RuntimeSettings.from_env(env)
        settings.validate_job("content")
        engine = build_postgres_engine(settings, role="content")
    except SettingsError as exc:
        print(
            f"{exc}; set RQC_CONTENT_DATABASE_URL (or RQC_DATABASE_URL outside production)",
            file=sys.stderr,
        )
        return EXIT_MISCONFIGURED
    data_dir = Path(args.data_dir)
    try:
        if args.command == "publish":
            report = publish(data_dir=data_dir, engine=engine)
            print(
                json.dumps(
                    {
                        "releaseId": report.release_id,
                        "created": report.created,
                        "unchanged": report.unchanged,
                        "pointersUpdated": report.pointers_updated,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        findings = verify(data_dir=data_dir, engine=engine)
        print(
            json.dumps(
                {
                    "driftCount": len(findings),
                    "drift": [
                        {"kind": f.kind, "key": f.key, "reason": f.reason} for f in findings
                    ],
                },
                ensure_ascii=False,
            )
        )
        return 1 if findings else 0
    except (ContentLoadError, ContentPublishError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover - 콘솔 스크립트 경로
    raise SystemExit(main())
