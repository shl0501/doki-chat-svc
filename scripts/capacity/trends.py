"""Predeclared soak windows; a drained final snapshot cannot hide sustained growth."""

import math
from statistics import median

from scripts.capacity.telemetry import soak_window_plan, summarize_timing_windows


def check_trends(
    samples,
    roles,
    *,
    duration,
    workload_start,
    telemetry_events=None,
    workload_started_monotonic=None,
):
    if duration < 1800:
        return {"ok": True, "applicable": False, "reason": "short run is not a soak test"}
    warmup, width, count = soak_window_plan(duration)
    windows, errors, growth = [], [], []
    for index in range(count):
        lower = workload_start + warmup + index * width
        rows = [r for r in samples if lower <= r["elapsed_seconds"] < lower + width]
        # The resource sampler runs every five seconds. Missing observations are
        # not interpolated; require at least 90% of each full window.
        if len(rows) < math.ceil(width / 5 * 0.9):
            errors.append({"window": index, "error": "insufficient observations"})
            continue
        values = {}
        try:
            for role in roles:
                for metric in ("rss_kib", "cpu_percent"):
                    values[f"{role}.{metric}"] = median(r["processes"][role][metric] for r in rows)
            for metric in (
                "outstanding_credits",
                "assessment_cursor_gap",
                "oldest_outstanding_credit_seconds",
            ):
                ordered = sorted(float(r["database"]["chat"]["counts"][metric]) for r in rows)
                values[metric] = ordered[math.ceil(len(ordered) * 0.95) - 1]
            ordered = sorted(
                float(r["database"]["api"]["counts"]["oldest_due_finalization_seconds"])
                for r in rows
            )
            values["oldest_due_finalization_seconds"] = ordered[math.ceil(len(ordered) * 0.95) - 1]
            if any(not math.isfinite(value) or value < 0 for value in values.values()):
                raise ValueError("invalid metric")
        except (KeyError, TypeError, ValueError) as exc:
            errors.append({"window": index, "error": type(exc).__name__})
            continue
        windows.append(
            {"index": index, "start_seconds": lower, "samples": len(rows), "metrics": values}
        )
    if len(windows) == count:
        for metric in windows[0]["metrics"]:
            if metric.endswith("cpu_percent"):
                continue  # Report CPU; memory and queue growth are the explicit gates.
            for offset in range(len(windows) - 3):
                values = [w["metrics"][metric] for w in windows[offset : offset + 4]]
                if all(b > a for a, b in zip(values, values[1:], strict=False)):
                    growth.append({"metric": metric, "first_window": offset, "values": values})
    telemetry = summarize_timing_windows(
        telemetry_events,
        roles,
        duration=duration,
        workload_started_monotonic=workload_started_monotonic,
    )
    return {
        "ok": not errors and not growth and telemetry["ok"],
        "applicable": True,
        "warmup_seconds": warmup,
        "window_seconds": width,
        "expected_full_windows": count,
        "windows": windows,
        "errors": errors,
        "growth": growth,
        "telemetry": telemetry,
        "policy": (
            "three consecutive increases require investigation; "
            "sampled stability is not proof of no leaks"
        ),
    }
