"""Validate and run local HTTP/PG capacity profiles without vendor requests."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.capacity.profiles import load_profile, validate_profile


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--process-owned", action="store_true")
    parser.add_argument("--run-events", action="store_true")
    parser.add_argument("--session-heads", action="store_true")
    parser.add_argument("--execution-state", action="store_true")
    parser.add_argument("--bound-run-admission", action="store_true")
    parser.add_argument("--event-driven-recovery", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--require-confirmed", action="store_true")
    parser.add_argument("--api-source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        profile = load_profile(args.profile, workers=args.workers)
        profile["process_owned_generation"] = args.process_owned
        profile["run_events"] = args.run_events
        profile["session_heads"] = args.session_heads
        profile["execution_state"] = args.execution_state
        profile["bound_run_admission"] = args.bound_run_admission
        profile["event_driven_recovery"] = args.event_driven_recovery
        if args.event_driven_recovery and not args.run_events:
            raise ValueError("event-driven recovery requires --run-events")
        summary = validate_profile(profile, require_confirmed=args.require_confirmed)
    except (ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    if args.check:
        print(json.dumps(summary, sort_keys=True))
        return 0
    if args.api_source is None or args.output is None:
        parser.error("execution requires --api-source and a new --output directory")
    from scripts.capacity.runtime import execute

    return execute(profile, api_source=args.api_source, output=args.output)


if __name__ == "__main__":
    raise SystemExit(main())
