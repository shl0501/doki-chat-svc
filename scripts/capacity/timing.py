"""Join request and provider intervals by immutable identity, never by percentile."""

from __future__ import annotations

import json
from collections import defaultdict, deque
from pathlib import Path

from scripts.capacity.measure import distribution


def read_events(path: Path, *, start_byte=0, end_byte=None):
    events = []
    with path.open("rb") as handle:
        handle.seek(start_byte)
        raw = handle.read() if end_byte is None else handle.read(max(0, end_byte - start_byte))
    for line in raw.decode(errors="replace").splitlines():
        marker = line.find("{")
        if marker < 0:
            continue
        try:
            value = json.loads(line[marker:])
        except ValueError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events


def pair_provider_intervals(events):
    """Older events split the interval; pair immutable identity and FIFO calls."""
    started = defaultdict(deque)
    completed = []
    for event in events:
        if not event.get("jobId"):
            continue
        key = tuple(event.get(k) for k in ("jobId", "attempt", "provider", "endpoint"))
        if event.get("event") == "provider.call_started":
            started[key].append(event)
        elif event.get("event") == "provider.call_finished":
            row = dict(event)
            previous = started[key].popleft() if started[key] else {}
            if (
                "providerStartedAtMonotonicMs" not in row
                and "providerStartedAtMonotonicMs" in previous
            ):
                row["providerStartedAtMonotonicMs"] = previous["providerStartedAtMonotonicMs"]
            completed.append(row)
    return completed


def correlate(requests, expected, api_events, provider_events):
    identities = {row["api_turn_id"]: row for row in expected if row.get("api_turn_id")}
    api_by_turn = defaultdict(list)
    provider_by_attempt = defaultdict(list)
    for event in api_events:
        if event.get("turnId"):
            api_by_turn[event["turnId"]].append(event)
    for event in provider_events:
        if event.get("jobId"):
            provider_by_attempt[(event["jobId"], event.get("attempt"))].append(event)
    missing, invalid, samples = [], [], []
    for request in requests:
        if not request["ok"] or request["operation"] != "message":
            continue
        turn_id = request.get("api_turn_id")
        identity = identities.get(turn_id, {})
        key = (identity.get("generation_job_id"), identity.get("generation_attempt"))
        api = api_by_turn.get(turn_id, [])
        provider = provider_by_attempt.get(key, [])
        if len(api) != 1 or not provider:
            missing.append(
                {"turnId": turn_id, "api_intervals": len(api), "provider_intervals": len(provider)}
            )
            continue
        try:
            start, end = api[0]["started"], api[0]["completed"]
            intervals = sorted(
                (
                    row["providerStartedAtMonotonicMs"] / 1000,
                    row["providerCompletedAtMonotonicMs"] / 1000,
                )
                for row in provider
            )
            if any(not start <= pstart <= pend <= end for pstart, pend in intervals):
                raise ValueError("interval outside request")
            merged = []
            for pstart, pend in intervals:
                if merged and pstart <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], pend)
                else:
                    merged.append([pstart, pend])
            external_seconds = sum(pend - pstart for pstart, pend in merged)
        except (KeyError, TypeError, ValueError):
            invalid.append({"turnId": turn_id})
            continue
        samples.append(
            {
                "turnId": turn_id,
                "jobId": key[0],
                "attempt": key[1],
                "total_seconds": end - start,
                "provider_seconds": external_seconds,
                "server_added_seconds": (end - start) - external_seconds,
            }
        )
    return {
        "scope": (
            "API ASGI ingress through last body; matched inline provider interval o"
            "n same host monotonic clock"
        ),
        "missing": missing,
        "invalid": invalid,
        "samples": samples,
        "server_added": distribution([row["server_added_seconds"] for row in samples]),
    }


class RecordRequestTiming:
    """Test-only outer ASGI recorder: no body buffering, IDs from response headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        import time

        if scope["type"] != "http" or not scope.get("path", "").endswith("messages:stream"):
            return await self.app(scope, receive, send)
        started = time.monotonic()
        turn_id = None
        completed = None
        headers_at = None
        request_id = None

        async def recording_send(message):
            nonlocal turn_id, completed, headers_at, request_id
            if message["type"] == "http.response.start":
                headers = {k.lower(): v for k, v in message.get("headers", [])}
                raw = headers.get(b"x-chat-turn-id")
                turn_id = raw.decode() if raw else None
                headers_at = time.monotonic()
                request_id = headers.get(b"x-request-id", b"").decode()
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                completed = time.monotonic()

        try:
            await self.app(scope, receive, recording_send)
        finally:
            if turn_id and completed is not None:
                from scripts.capacity.telemetry import emit_telemetry

                emit_telemetry(
                    {
                        "event": "capacity.request_completed",
                        "turnId": turn_id,
                        "started": started,
                        "completed": completed,
                        "headers_at": headers_at,
                        "requestId": request_id,
                    }
                )
