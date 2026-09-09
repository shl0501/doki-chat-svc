"""Unchanged load profiles on a fixed-budget, loopback process fleet."""
from __future__ import annotations


def chat_allocations(profile, replicas):
    if type(replicas) is not int or replicas not in (1, 2, 4):
        raise ValueError('chat replicas must be 1, 2 or 4')
    from scripts.capacity.runtime import capacity_environment
    totals = {
        'RQC_INLINE_DB_MAX_WAITERS': 8,
        'RQC_DB_POOL_SIZE': profile['chat_pool'] + profile['chat_overflow'],
        'RQC_INLINE_GENERATION_MAX_IN_FLIGHT': profile['generation_slots'],
        'RQC_PROVIDER_MAX_CONCURRENCY': profile['generation_slots'],
        'RQC_PROVIDER_RPM': profile['chat_provider_rpm'],
        'RQC_PROVIDER_TPM': profile['chat_provider_tpm'],
    }
    if any(value % replicas or value < replicas for value in totals.values()):
        raise ValueError('Chat budgets must divide exactly across replicas')
    result = []
    for _ in range(replicas):
        env = capacity_environment(profile)
        env.update({key: value // replicas for key, value in totals.items()})
        env.update(RQC_DB_MAX_OVERFLOW=0,
                   RQC_INLINE_DB_MAX_CONCURRENCY=min(8, env['RQC_DB_POOL_SIZE']),
                   RQC_INLINE_GENERATION_MAX_WAITERS=env['RQC_INLINE_GENERATION_MAX_IN_FLIGHT'],
                   RQC_PROVIDER_MAX_WAITERS=env['RQC_PROVIDER_MAX_CONCURRENCY'])
        result.append(env)
    return result


class RoutedClient:
    """One connection pool; stable member routes without changing Driver work."""
    def __init__(self, client, urls, users):
        self.client = client
        self.routes = {f'Bearer {user.token}': urls[user.member_id % len(urls)] for user in users}

    def url(self, path, kwargs):
        if str(path).startswith(('http://', 'https://')):
            return path
        authorization = kwargs.get('headers', {}).get('Authorization')
        if authorization not in self.routes:
            raise ValueError('member route requires known bearer identity')
        return self.routes[authorization] + path

    async def request(self, method, path, **kwargs):
        return await self.client.request(method, self.url(path, kwargs), **kwargs)

    def stream(self, method, path, **kwargs):
        return self.client.stream(method, self.url(path, kwargs), **kwargs)


def main():
    import argparse
    from pathlib import Path
    from scripts.capacity.profiles import load_profile
    from scripts.capacity.runtime import execute
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile', choices=('normal-1000-probe', 'high-100'), required=True)
    parser.add_argument('--api-http-replicas', type=int, choices=(1, 2, 4), default=2)
    parser.add_argument('--chat-replicas', type=int, choices=(1, 2, 4), default=2)
    parser.add_argument('--reserve-receipt-slot', action='store_true')
    parser.add_argument('--api-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    profile = load_profile(args.profile)
    profile.update(reserve_receipt_slot=args.reserve_receipt_slot, require_relay_bytes=True, api_http_replicas=args.api_http_replicas, chat_replicas=args.chat_replicas,
                   execution_state=True, process_owned_generation=True, run_events=True,
                   session_heads=True, bound_run_admission=True, event_driven_recovery=True)
    chat_allocations(profile, args.chat_replicas)
    api_load_allocations(profile, args.api_http_replicas)
    raise SystemExit(execute(profile, api_source=args.api_source, output=args.output))


async def collect_health(client, urls, path, headers):
    import asyncio
    async def read(url):
        response = await client.get(url + path, headers=headers)
        response.raise_for_status()
        return response.json()
    return await asyncio.gather(*(read(url) for url in urls))


def sum_health(rows):
    """Sum gauges/counters only after requiring an identical complete shape."""
    if not rows:
        raise ValueError('missing fleet health')
    import math
    first = rows[0]
    if isinstance(first, dict):
        if any(not isinstance(row, dict) or set(row) != set(first) for row in rows):
            raise ValueError('fleet health shape differs')
        return {key: sum_health([row[key] for row in rows]) for key in first}
    if any(type(row) in (int, float) for row in rows):
        if not all(type(row) in (int, float) for row in rows):
            raise ValueError("missing numeric fleet gauge")
        if any(not math.isfinite(row) or row < 0 for row in rows):
            raise ValueError('negative fleet gauge')
        return sum(rows)
    return first


def api_load_allocations(profile, replicas):
    from scripts.capacity.replica_fixture import api_allocations
    configs, manifest = api_allocations(replicas)
    for config in configs[:-1]:
        config["CHAT_REST_MAX_WAITERS"] = 32 // replicas
        config["API_PROVIDER_MAX_WAITERS"] = 8 // replicas
    configs[-1]["CHAT_REST_MAX_WAITERS"] = 32
    for key, profile_key in (("API_PROVIDER_RPM", "api_provider_rpm"),
                             ("API_PROVIDER_TPM", "api_provider_tpm")):
        if profile[profile_key] < replicas or profile[profile_key] % replicas:
            raise ValueError("API provider budgets must divide exactly")
        for config in configs[:-1]:
            config[key] = profile[profile_key] // replicas
    return configs, manifest


def control_health_drained(row, pid):
    import math
    if (row.get("schema_version") != 1 or row.get("role") != "control"
        or row.get("process_id") != pid or row.get("stream") is not None
        or row.get("provider") is not None or row.get("observers") != 0):
        return False
    try:
        budgets = [row["control"], *[row["rest"][key] for key in ("short", "history", "finalization")]]
        for budget in budgets:
            for key in ("active", "waiting"):
                value = budget[key]
                if type(value) not in (int, float) or not math.isfinite(value) or value != 0:
                    return False
        return True
    except (KeyError, TypeError):
        return False


def http_health_drained(row, *, require_relay_bytes=False):
    try:
        gauges = [row[source][key] for source, keys in {
            "provider": ("active", "waiting"),
            "stream_capacity": ("active", "active_streams", "request_owners", "binding_waiters"),
            "lifecycle_execution": ("active", "waiting"),
            "lifecycle_observers": ("active", "observed_runs"),
        }.items() for key in keys]
        gauges += [row["rest_lanes"][lane][key] for lane in ("short", "history", "finalization")
                   for key in ("active", "waiting")]
        stream = row["stream_capacity"]
        if require_relay_bytes and (type(stream.get("relay_retained_bytes")) is not int
                                    or stream["relay_retained_bytes"] != 0):
            return False
        if "relay_retained_bytes" in stream:
            gauges.append(stream["relay_retained_bytes"])
        return all(type(value) in (int, float) and value == 0 for value in gauges)
    except (KeyError, TypeError):
        return False


async def final_health(client, api_urls, chat_urls, control_url, token, control_pid, *, timeout=5, require_relay_bytes=False):
    import asyncio
    import time
    started = time.monotonic()
    observations = []
    async with asyncio.timeout(timeout):
        while True:
            http = await collect_health(client, api_urls, "/capacity-local/v1/clip-metrics",
                                        {"X-Capacity-Internal-Token": token})
            chat = await collect_health(client, chat_urls, "/internal/operations",
                                        {"X-RQC-Internal-Token": token})
            control = (await collect_health(client, [control_url], "/internal/capacity",
                                           {"X-RQC-Internal-Token": token}))[0] if control_url else None
            drained = (all(http_health_drained(row, require_relay_bytes=require_relay_bytes) for row in http)
                       and all(row.get("inlineAdmission", {}).get("active") == 0
                               and row.get("inlineAdmission", {}).get("waiting") == 0 for row in chat)
                       and (control_url is None or control_health_drained(control, control_pid)))
            observations.append({"elapsed_seconds": time.monotonic() - started, "drained": drained})
            if drained or time.monotonic() - started >= timeout - .2:
                return http, chat, control, observations
            await asyncio.sleep(.1)


if __name__ == '__main__':
    main()
