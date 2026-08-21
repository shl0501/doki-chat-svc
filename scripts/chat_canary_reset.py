"""Thin CLI wrapper around the guarded canary database reset."""

from __future__ import annotations

import argparse
import os
import sys

from relationship_quest_chat.admin.canary_reset import (
    CanaryResetError,
    CanaryResetSettings,
    reset_canary,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Destructively reset the canary chat database.",
    )
    parser.add_argument("--confirm-destructive-reset", required=True, metavar="DATABASE")
    args = parser.parse_args(argv)
    try:
        settings = CanaryResetSettings.from_env(
            os.environ, confirm_database=args.confirm_destructive_reset
        )
        reset_canary(settings)
    except CanaryResetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"canary database reset complete: {settings.target.database}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
