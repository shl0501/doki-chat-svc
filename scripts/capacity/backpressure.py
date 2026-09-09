"""V-BP real TCP relay observation. Product isolation requires separate server evidence."""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import signal
import socket
import subprocess
import sys
import time
from dataclasses import replace
from urllib.parse import urlsplit, urlunsplit

from scripts.capacity.connection_capacity import run_probe
from scripts.capacity.transport_probe import load_targets, private_report


def assess_backpressure(mode, sender):
    return {
        "status": "BACKPRESSURE_OBSERVED"
        if mode in {"no-read", "trickle"} and sender.get("blocked_send_count", 0) > 0
        else "NOT_EXERCISED",
        "transport": "ASGI_BOUNDARY_NOT_IMPLEMENTED" if mode == "blocked-send" else "TCP",
        "isolation_status": "NOT_EXERCISED",
        "reason": "Relay drain does not establish producer/canonical/lease/ACK isolation.",
    }


async def relay_main(host, port):
    """Independent relay process: bounded upstream reader and downstream write buffer."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    metrics = dict(
        blocked_send_count=0,
        max_send_wait_ms=0.0,
        write_buffer_high_water_bytes=0,
        relayed_wire_bytes=0,
        connections=0,
        relay_errors=0,
    )
    tasks = set()

    async def connection(reader, writer):
        task = asyncio.current_task()
        tasks.add(task)
        upstream_writer = None
        request_task = None
        try:
            metrics["connections"] += 1
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            writer.transport.set_write_buffer_limits(high=16384, low=4096)
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, limit=16384), 5
            )

            async def forward_request():
                while chunk := await reader.read(16384):
                    upstream_writer.write(chunk)
                    await upstream_writer.drain()
                upstream_writer.close()

            request_task = asyncio.create_task(forward_request())
            while chunk := await upstream_reader.read(16384):
                writer.write(chunk)
                metrics["relayed_wire_bytes"] += len(chunk)
                metrics["write_buffer_high_water_bytes"] = max(
                    metrics["write_buffer_high_water_bytes"],
                    writer.transport.get_write_buffer_size(),
                )
                began = time.monotonic()
                drain = asyncio.create_task(writer.drain())
                try:
                    try:
                        await asyncio.wait_for(asyncio.shield(drain), 0.05)
                    except TimeoutError:
                        # A socket-backed drain remains pending after 50ms.
                        metrics["blocked_send_count"] += 1
                        await drain
                finally:
                    metrics["max_send_wait_ms"] = max(
                        metrics["max_send_wait_ms"], (time.monotonic() - began) * 1000
                    )
                    if not drain.done():
                        drain.cancel()
                    await asyncio.gather(drain, return_exceptions=True)
        except (OSError, TimeoutError):
            metrics["relay_errors"] += 1
        finally:
            if request_task:
                request_task.cancel()
                await asyncio.gather(request_task, return_exceptions=True)
            writer.close()
            if upstream_writer:
                upstream_writer.close()
            tasks.discard(task)

    server = await asyncio.start_server(connection, "127.0.0.1", 0, limit=16384)
    print(json.dumps({"port": server.sockets[0].getsockname()[1]}), flush=True)
    async with server:
        await stop.wait()
    remaining = list(tasks)
    for task in remaining:
        task.cancel()
    await asyncio.gather(*remaining, return_exceptions=True)
    print(json.dumps(metrics), flush=True)


def launch_relay(target):
    parsed = urlsplit(target.url)
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "scripts.capacity.backpressure",
            "--relay",
            parsed.hostname,
            str(parsed.port or 80),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    # The only child startup output is its anonymous loopback port.
    import select

    if not select.select([child.stdout], [], [], 10)[0]:
        child.kill()
        child.wait()
        raise RuntimeError("relay startup timed out")
    try:
        port = json.loads(child.stdout.readline())["port"]
    except Exception:
        child.kill()
        child.wait()
        raise RuntimeError("relay startup failed") from None
    proxy_url = urlunsplit(("http", f"127.0.0.1:{port}", parsed.path, parsed.query, ""))
    return child, replace(target, url=proxy_url)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--relay":
        asyncio.run(relay_main(sys.argv[2], int(sys.argv[3])))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", required=True)
    parser.add_argument("--observers", type=int, default=10)
    parser.add_argument("--hop", choices=("api-client", "chat-api"), required=True)
    parser.add_argument("--slow-percent", type=int, choices=(0, 1, 10, 50, 100), default=10)
    parser.add_argument(
        "--mode", choices=("no-read", "trickle", "disconnect", "blocked-send"), required=True
    )
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    targets = load_targets(args.targets)
    if len(targets) > 16:
        parser.error("TCP probe supports at most 16 direct target relays")
    if not 1 <= args.observers <= 1000 or not 0 < args.duration <= 3600:
        parser.error("observers must be 1..1000; duration must be in (0,3600]")
    children, proxies, senders = [], [], []
    result = {"schema": "backpressure-transport-v1", "transport_run": None}
    try:
        if args.mode != "blocked-send":
            for target in targets:
                child, proxy = launch_relay(target)
                children.append(child)
                proxies.append(proxy)
            indices = list(range(args.observers))
            random.Random(args.seed).shuffle(indices)
            count = args.observers * args.slow_percent // 100
            result["actual_slow_observers"] = count
            result["actual_normal_observers"] = args.observers - count
            result["transport_run"] = asyncio.run(
                run_probe(
                    proxies,
                    observers=args.observers,
                    duration=args.duration,
                    mode=args.mode,
                    slow_indices=set(indices[:count]),
                )
            )
    finally:
        for child in children:
            child.terminate()
        for child in children:
            try:
                output, _ = child.communicate(timeout=5)
                senders.append(json.loads(output.strip().splitlines()[-1]))
            except (subprocess.TimeoutExpired, ValueError, IndexError):
                child.kill()
                child.wait()
                senders.append({"collection_error": True})
    total = {
        "blocked_send_count": sum(s.get("blocked_send_count", 0) for s in senders),
        "max_send_wait_ms": max((s.get("max_send_wait_ms", 0) for s in senders), default=0),
    }
    result["senders"] = senders
    result["assessment"] = assess_backpressure(args.mode, total)
    if any(s.get("collection_error") for s in senders) or (
        result["transport_run"] and result["transport_run"]["counts"]["errors"]
    ):
        result["assessment"]["status"] = "FAIL"
    result["manifest"] = {
        "hop": args.hop,
        "hop_verified": False,
        "mode": args.mode,
        "slow_percent": args.slow_percent,
        "seed": args.seed,
        "duration": args.duration,
        "http_protocol": "HTTP/1.1",
        "synthetic_only": True,
        "measurement_boundary": "relay_to_probe_client",
        "upstream_reader_limit_bytes": 16384,
        "downstream_write_high_water_bytes": 16384,
        "max_copy_chunk_bytes": 16384,
        "blocked_send_threshold_ms": 50,
        "product_size_or_controlled_large_output": "must_be_declared_in_run_notes",
    }
    private_report(args.manifest, result)
    print(result["assessment"]["status"])
    return 1 if result["assessment"]["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
