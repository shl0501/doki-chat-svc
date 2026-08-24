"""Thin explicit-opt-in wrapper for the one-turn live-provider canary."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping

from relationship_quest_chat.operations.canary import CanaryError, run_provider_canary

EXIT_FAILED = 1
EXIT_REFUSED = 2


def _failure(code: str, *, status: str = "failed") -> str:
    return json.dumps(
        {"schemaVersion": "rqc-canary-result-v1", "status": status, "errorCode": code},
        separators=(",", ":"),
    )


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
) -> int:
    parser = argparse.ArgumentParser(description="Run one bounded live-provider canary turn.")
    parser.add_argument(
        "--confirm-live-provider",
        action="store_true",
        help=(
            "confirm a paid provider call and that deployed generation and assessment "
            "workers are scaled to zero"
        ),
    )
    parser.add_argument("--character", default="wang-dagyeong")
    parser.add_argument("--chapter", default="WANG_FIRST_MEETING_NIGHT_STORE")
    parser.add_argument("--message", default="여기 자주 와?")
    args = parser.parse_args(argv)
    if environ.get("RQC_DEPLOY_ENV") != "canary" or not args.confirm_live_provider:
        print(_failure("LIVE_PROVIDER_OPT_IN_REQUIRED", status="refused"), file=sys.stderr)
        return EXIT_REFUSED
    base_url = environ.get("RQC_CANARY_BASE_URL", "")
    internal_token = environ.get("RQC_INTERNAL_AUTH_TOKEN", "")
    try:
        result = run_provider_canary(
            base_url=base_url,
            internal_token=internal_token,
            character_id=args.character,
            chapter_id=args.chapter,
            message=args.message,
            environ=environ,
        )
    except CanaryError as exc:
        print(_failure(exc.code), file=sys.stderr)
        return EXIT_FAILED
    except Exception:  # fail closed without printing provider, DB, body, or credential details
        print(_failure("CANARY_EXECUTION_FAILED"), file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(result.as_dict(), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
