"""Thin wrapper for the fixed deterministic 20-run load smoke."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping

from relationship_quest_chat.operations.canary import CanaryError, run_load_smoke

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
    if argv:
        print(_failure("LOAD_ARGUMENTS_NOT_SUPPORTED", status="refused"), file=sys.stderr)
        return EXIT_REFUSED
    if environ.get("RQC_DEPLOY_ENV") != "canary":
        print(_failure("CANARY_ENVIRONMENT_REQUIRED", status="refused"), file=sys.stderr)
        return EXIT_REFUSED
    try:
        result = run_load_smoke(
            base_url=environ.get("RQC_CANARY_BASE_URL", ""),
            internal_token=environ.get("RQC_INTERNAL_AUTH_TOKEN", ""),
        )
    except CanaryError as exc:
        print(_failure(exc.code), file=sys.stderr)
        return EXIT_FAILED
    except Exception:  # fail closed without printing endpoint bodies or configuration
        print(_failure("LOAD_EXECUTION_FAILED"), file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(result.as_dict(), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
