"""Test-only metrics: keep planned starts and failures in the denominator."""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections import Counter, defaultdict
from pathlib import Path


def distribution(samples):
    values = sorted(samples)
    if not values:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}

    def at(p):
        return round(values[max(0, math.ceil(len(values) * p) - 1)] * 1000, 3)

    return {
        "count": len(values),
        "p50_ms": at(0.5),
        "p95_ms": at(0.95),
        "p99_ms": at(0.99),
        "max_ms": round(values[-1] * 1000, 3),
    }


class Measurements:
    def __init__(self, directory: Path):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        from scripts.capacity.progress_ledger import ProgressLedger

        self.progress = ProgressLedger(directory / "progress.jsonl")
        self.requests = []
        self.expected = []
        self.schedule = []
        self.output = (directory / "requests.jsonl").open("w")

    def request(self, *, operation, status, elapsed, ok, code=None, member_id=None, **extra):
        row = dict(
            operation=operation,
            status=status,
            elapsed=elapsed,
            ok=ok,
            code=code,
            member_id=member_id,
            **extra,
        )
        self.requests.append(row)
        self.output.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.output.flush()
        request_id = extra.get("progress_request_id")
        if request_id is not None:
            self.progress.finish(request_id, extra["phase"],
                                 "cancelled" if code == "DRIVER_CANCELLED" else "completed", ok)
        return row

    def summarize(self, duration, elapsed_window=None):
        grouped = defaultdict(list)
        for row in self.requests:
            grouped[row["operation"]].append(row)
        window = max(duration, elapsed_window or duration)
        return {
            "duration_seconds": duration,
            "actual_dispatch_window_seconds": window,
            "planned_turn_starts": len(self.schedule),
            "started_turns": sum(x["outcome"] == "started" for x in self.schedule),
            "missed_busy_starts": sum(x["outcome"] == "busy" for x in self.schedule),
            "actual_started_tps": sum(x["outcome"] == "started" for x in self.schedule) / window
            if window
            else 0,
            "scheduler_lag": distribution(
                [
                    max(0, x.get("actual_offset", 0) - x.get("scheduled_offset", 0))
                    for x in self.schedule
                ]
            ),
            "operations": {
                op: {
                    **distribution([x["elapsed"] for x in rows]),
                    "success": sum(x["ok"] for x in rows),
                    "failures": sum(not x["ok"] for x in rows),
                    "codes": dict(Counter(str(x["code"] or x["status"]) for x in rows)),
                    "successful_latency": distribution([x["elapsed"] for x in rows if x["ok"]]),
                    "by_phase": {
                        phase: {
                            **distribution([x["elapsed"] for x in rows if x.get("phase") == phase]),
                            "failures": sum(not x["ok"] for x in rows if x.get("phase") == phase),
                        }
                        for phase in sorted({x.get("phase", "unspecified") for x in rows})
                    },
                }
                for op, rows in grouped.items()
            },
        }

    def close(self):
        self.output.close()
        self.progress.close()


async def sample_resources(stop: asyncio.Event, pids: dict, path: Path, snapshot=None, interval=5):
    start = time.monotonic()
    with path.open("w") as output:
        while not stop.is_set():
            point = {"elapsed_seconds": time.monotonic() - start, "processes": {}}
            for name, pid in pids.items():
                proc = await asyncio.create_subprocess_exec(
                    "ps",
                    "-p",
                    str(pid),
                    "-o",
                    "rss=,%cpu=",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                stdout, _ = await proc.communicate()
                try:
                    rss, cpu = stdout.decode().split()
                    point["processes"][name] = {"rss_kib": int(rss), "cpu_percent": float(cpu)}
                except ValueError:
                    point["processes"][name] = {"exited": True}
            if snapshot:
                try:
                    point["database"] = await asyncio.to_thread(snapshot)
                except Exception as e:
                    point["database_error"] = type(e).__name__
            output.write(json.dumps(point, default=str) + "\n")
            output.flush()
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass
