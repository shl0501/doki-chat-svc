"""Hold 1,000 loopback SSE observers; not generation or mixed-lifecycle capacity."""

from __future__ import annotations

import argparse
import asyncio
import json
import resource
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.capacity.connection_capacity import run_probe
from scripts.capacity.transport_probe import Target, private_report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observers", type=int, default=1000)
    parser.add_argument("--duration", type=float, default=8)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.observers != 1000:
        parser.error("connection hold records the 1,000-observer target; do not silently shrink it")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    fixture = subprocess.Popen(
        [sys.executable, "-m", "scripts.capacity.transport_fixture"],
        cwd=Path(__file__).resolve().parents[2],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        line = fixture.stdout.readline()
        port = json.loads(line)["port"]
        targets = [Target("fixture0", f"http://127.0.0.1:{port}/heartbeat")]
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        started = time.monotonic()
        result = asyncio.run(run_probe(targets, observers=args.observers, duration=args.duration))
        result["hold_seconds"] = args.duration
        result["elapsed_seconds"] = time.monotonic() - started
        result["client_rlimit_nofile"] = {"soft": soft, "hard": hard}
        result["scope"] = (
            "synthetic loopback SSE hold; not product generation, mixed lifecycle, "
            "or multi-host WebRTC capacity"
        )
        private_report(args.output / "connection-hold.json", result)
        print(result["assessment"]["status"])
        return 0 if result["assessment"]["status"] != "FAIL" else 1
    finally:
        fixture.terminate()
        try:
            fixture.wait(timeout=5)
        except subprocess.TimeoutExpired:
            fixture.kill()
            fixture.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
