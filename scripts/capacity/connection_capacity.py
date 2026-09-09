"""V-CAP bounded transport observations, separate from all product release gates."""

from __future__ import annotations

import argparse
import asyncio
import collections
import time

from scripts.capacity.transport_probe import connect_sse, load_targets, private_report

UNOBSERVED = (
    "preparing",
    "binding",
    "end_observers",
    "generation_in_flight",
    "rejection_reason",
    "upstream_pool_wait",
    "fd_count",
    "queued_bytes",
    "event_loop_lag",
    "cpu",
    "rss",
)


def assess_capacity(observers, counts, fault):
    failed = counts["errors"] or counts["early_eof"] or counts["sustained"] < observers
    fault_status = "NOT_EXERCISED" if fault in {"replica-loss", "drain"} else "NOT_REQUESTED"
    return {
        "status": "FAIL"
        if failed
        else ("NOT_EXERCISED" if fault_status == "NOT_EXERCISED" else "TRANSPORT_OBSERVED"),
        "requested_observers": observers,
        "actual_peak_sse": counts["peak"],
        "actual_sustained_sse": counts["sustained"],
        "fault_status": fault_status,
        "validated_capacity": None,
        "operating_capacity": None,
        "product_gates": "NOT_EXERCISED",
        "reason": "Transport alone does not validate canonical, latency, resource or fleet gates.",
    }


async def run_probe(
    targets, *, observers, duration, mode="read", slow_indices=(), timeout=10, fault="none"
):
    if not 1 <= observers <= 1000 or not 0 < duration <= 3600:
        raise ValueError("observers must be 1..1000 and duration in (0,3600]")
    counts = dict(
        opened=0,
        peak=0,
        sustained=0,
        errors=0,
        early_eof=0,
        intentional_disconnects=0,
        wire_bytes=0,
    )
    cohorts = {
        name: dict(opened=0, errors=0, early_eof=0, intentional_disconnects=0, wire_bytes=0)
        for name in ("normal", "slow")
    }
    processes = {
        t.process: {
            "peak_active_sse": 0,
            "active_sse": 0,
            "opened": 0,
            "errors": 0,
            "phases": [],
            **dict.fromkeys(UNOBSERVED),
        }
        for t in targets
    }
    failures = collections.Counter()
    ready = asyncio.Event()
    stop = asyncio.Event()
    completed_opens = 0
    active = 0
    latencies = []
    started = time.monotonic()

    async def observer(index):
        nonlocal completed_opens, active
        cohort = cohorts["slow" if index in slow_indices else "normal"]
        target = targets[index % len(targets)]
        process = processes[target.process]
        sock = None
        opened = False
        begin = time.monotonic()
        try:
            try:
                sock, received = await connect_sse(target, timeout)
                counts["wire_bytes"] += received
                cohort["wire_bytes"] += received
                cohort["opened"] += 1
                counts["opened"] += 1
                active += 1
                process["opened"] += 1
                process["active_sse"] += 1
                process["peak_active_sse"] = max(process["peak_active_sse"], process["active_sse"])
                counts["peak"] = max(counts["peak"], active)
                latencies.append((time.monotonic() - begin) * 1000)
                opened = True
            except (OSError, ValueError, TimeoutError) as exc:
                counts["errors"] += 1
                cohort["errors"] += 1
                process["errors"] += 1
                # Never copy exception text: URLs/headers/body must remain private.
                failures[type(exc).__name__] += 1
                return
            finally:
                completed_opens += 1
                if completed_opens == observers:
                    ready.set()
            selected = mode if index in slow_indices else "read"
            if selected == "disconnect":
                counts["intentional_disconnects"] += 1
                cohort["intentional_disconnects"] += 1
                return
            if selected == "no-read":
                await stop.wait()
                return
            loop = asyncio.get_running_loop()
            while not stop.is_set():
                if selected == "trickle":
                    await asyncio.sleep(0.05)
                data = await loop.sock_recv(sock, 1 if selected == "trickle" else 16384)
                if not data:
                    counts["early_eof"] += 1
                    cohort["early_eof"] += 1
                    return
                counts["wire_bytes"] += len(data)
                cohort["wire_bytes"] += len(data)
        except OSError as exc:
            counts["errors"] += 1
            cohort["errors"] += 1
            process["errors"] += 1
            failures[type(exc).__name__] += 1
        finally:
            if sock is not None:
                sock.close()
            if opened:
                active -= 1
                process["active_sse"] -= 1

    tasks = [asyncio.create_task(observer(i)) for i in range(observers)]
    try:
        await ready.wait()
        counts["sustained"] = active
        for p in processes.values():
            p["phases"].append({"phase": "hold_begin", "active_sse": p["active_sse"]})
        await asyncio.sleep(duration)
        counts["sustained"] = min(counts["sustained"], active)
        for p in processes.values():
            p["phases"].append({"phase": "hold_end", "active_sse": p["active_sse"]})
    finally:
        stop.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    latencies.sort()
    return {
        "schema": "connection-capacity-transport-v1",
        "counts": counts,
        "elapsed_seconds": time.monotonic() - started,
        "hold_seconds": duration,
        "first_frame_p95_ms": latencies[max(0, int(len(latencies) * 0.95) - 1)]
        if latencies
        else None,
        "failure_classes": dict(failures),
        "processes": processes,
        "cohorts": cohorts,
        "process_attribution": "configured_direct_target_labels_not_verified_server_pids",
        "logical_calls": None,
        "assessment": assess_capacity(observers, counts, fault),
    }


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--targets", required=True, help="private synthetic request JSON; see probe README"
    )
    p.add_argument("--observers", type=int, default=25)
    p.add_argument("--workers", type=int, choices=(1, 2, 4), default=1)
    p.add_argument("--replicas", type=int, choices=(1, 2, 4), default=1)
    p.add_argument("--profile", choices=("idle", "heartbeat", "stream", "mixed"), default="idle")
    p.add_argument("--resource-mode", choices=("fixed", "provisioned"), default="fixed")
    p.add_argument(
        "--fault", choices=("none", "replica-loss", "drain", "reconnect-burst"), default="none"
    )
    p.add_argument("--duration", type=float, default=30)
    p.add_argument(
        "--manifest", required=True, help="new output JSON; existing file is never overwritten"
    )
    return p


def main():
    args = parser().parse_args()
    targets = load_targets(args.targets)

    async def execute():
        result = await run_probe(
            targets, observers=args.observers, duration=args.duration, fault=args.fault
        )
        if args.fault == "reconnect-burst":
            second = await run_probe(targets, observers=args.observers, duration=args.duration)
            result["reconnect_phase"] = second
            result["assessment"]["fault_status"] = "TRANSPORT_RECONNECT_ONLY"
            if second["assessment"]["status"] == "FAIL":
                result["assessment"]["status"] = "FAIL"
        return result

    result = asyncio.run(execute())
    result["manifest"] = {
        "workers": args.workers,
        "replicas": args.replicas,
        "profile": args.profile,
        "resource_mode": args.resource_mode,
        "fault": args.fault,
        "http_protocol": "HTTP/1.1",
        "connection_reuse": "one connection per observer; no pool",
        "workload_profile_verified": False,
        "resource_budgets_verified": False,
        "topology_verified": False,
        "synthetic_only": True,
    }
    private_report(args.manifest, result)
    print(result["assessment"]["status"])
    return 1 if result["assessment"]["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
