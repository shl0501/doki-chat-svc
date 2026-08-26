"""Explicit-opt-in wrapper for the fixed thirty-run native stream canary."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping

from relationship_quest_chat.operations.stream_canary import (
    SCHEMA_VERSION,
    StreamCanaryError,
    run_stream_canary,
)

EXIT_FAILED = 1
EXIT_REFUSED = 2


def _failure(code: str, *, status: str = "failed") -> str:
    return json.dumps(
        {"schemaVersion": SCHEMA_VERSION, "status": status, "errorCode": code},
        separators=(",", ":"),
    )


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
) -> int:
    parser = argparse.ArgumentParser(
        description="Run the fixed thirty-sample native dialogue stream canary."
    )
    parser.add_argument(
        "--confirm-live-provider",
        action="store_true",
        help="confirm thirty paid provider turns in the isolated canary environment",
    )
    args = parser.parse_args(argv)
    if environ.get("RQC_DEPLOY_ENV") != "canary":
        print(_failure("CANARY_ENVIRONMENT_REQUIRED", status="refused"), file=sys.stderr)
        return EXIT_REFUSED
    if not args.confirm_live_provider:
        print(_failure("LIVE_PROVIDER_OPT_IN_REQUIRED", status="refused"), file=sys.stderr)
        return EXIT_REFUSED
    try:
        result = run_stream_canary(
            base_url=environ.get("RQC_CANARY_BASE_URL", ""),
            internal_token=environ.get("RQC_INTERNAL_AUTH_TOKEN", ""),
        )
    except StreamCanaryError as exc:
        print(_failure(exc.code), file=sys.stderr)
        return EXIT_FAILED
    except Exception:  # noqa: BLE001 - fail closed without exposing runtime details
        print(_failure("CANARY_EXECUTION_FAILED"), file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(result.as_dict(), ensure_ascii=False, separators=(",", ":")))
    return 0 if result.passed else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
