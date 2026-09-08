"""Aggregate redacted operational events within recorded log byte ranges."""

import json
from collections import Counter, defaultdict

from scripts.capacity.measure import distribution
from scripts.capacity.paths import run_root

ROOT = run_root()


def offsets():
    return {
        role: (ROOT / f"{role}.log").stat().st_size if (ROOT / f"{role}.log").exists() else 0
        for role in json.loads((ROOT / "processes.json").read_text())
    }


def summarize(start, end=None):
    end = end or offsets()
    out = {}
    for role, position in start.items():
        path = ROOT / f"{role}.log"
        if not path.exists():
            continue
        events = Counter()
        enums = Counter()
        series = defaultdict(list)
        maximum = {}
        with path.open("rb") as f:
            f.seek(position)
            for line in f.read(max(0, end[role] - position)).decode(errors="replace").splitlines():
                marker = line.find("{")
                if marker < 0:
                    continue
                try:
                    event = json.loads(line[marker:])
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                name = event.get("event", event.get("name", ""))
                if not name:
                    continue
                events[name] += 1
                if event.get("outcome") is not None:
                    enums[f"{name}:{event['outcome']}"] += 1
                for field, value in event.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        if field.endswith("Ms") and not field.endswith("AtMonotonicMs"):
                            series[f"{name}.{field}"].append(value / 1000)
                        elif field in {
                            "active",
                            "inFlight",
                            "providerInFlight",
                            "waiters",
                            "depth",
                            "pending",
                            "projectionLagTurns",
                            "oldestBlockedLaneSeconds",
                        }:
                            key = f"{name}.{field}"
                            maximum[key] = max(maximum.get(key, value), value)
        out[role] = {
            "events": dict(events),
            "outcomes": dict(enums),
            "timings": {k: distribution(v) for k, v in series.items()},
            "maxima": maximum,
        }
    return out
