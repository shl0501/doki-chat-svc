"""Separate real assessment scheduler + ordered projector, with a loopback SDK wire."""

import argparse

from scripts.capacity.fake_provider import configure_runtime, install_provider_boundary
from scripts.capacity.telemetry import (
    configure_telemetry,
    install_event_timestamps,
    instrument_http_pools,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.check and args.once:
        parser.error("--check and --once are mutually exclusive")
    data = configure_runtime(args.runtime)
    configure_telemetry()
    install_event_timestamps()
    instrument_http_pools()
    install_provider_boundary(data)
    from relationship_quest_chat.assessment_worker.__main__ import main as run_worker

    return run_worker(["--check"] if args.check else ["--once"] if args.once else [])


if __name__ == "__main__":
    raise SystemExit(main())
