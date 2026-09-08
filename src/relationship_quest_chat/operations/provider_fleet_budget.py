"""Offline arithmetic gate for explicitly bound provider/account quota groups."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

_REQUIRED_ROLES = {"generation", "assessment", "repair", "clip", "classification"}
_LIMITS = ("concurrency", "rpm", "tpm")


def _integer(value, name, *, zero=False):
    if not isinstance(value, int) or isinstance(value, bool) or value < (0 if zero else 1):
        raise ValueError(f"{name} must be {'nonnegative' if zero else 'positive'} integer")
    return value


def validate_fleet(profile, *, require_confirmed=False):
    if require_confirmed and profile.get("confirmed") is not True:
        raise ValueError("live validation requires confirmed provider quota")
    if "groups" in profile:
        totals = {}
        roles = set()
        for group in profile["groups"]:
            identifier = group.get("id")
            if (
                not isinstance(identifier, str)
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", identifier) is None
                or identifier in totals
            ):
                raise ValueError("quota group IDs must be unique nonsecret identifiers")
            result, assigned = _validate_group(group, require_enforced=require_confirmed)
            totals[identifier] = result
            roles.update(assigned)
        _require_roles(roles)
        return {"groups": totals}
    totals, roles = _validate_group(profile, require_enforced=require_confirmed)
    _require_roles(roles)
    return totals


def _require_roles(roles):
    if _REQUIRED_ROLES - roles:
        raise ValueError("missing provider roles: " + ", ".join(sorted(_REQUIRED_ROLES - roles)))


def _validate_group(profile, *, require_enforced=False):
    quotas = profile["quota"]
    for key in _LIMITS:
        _integer(quotas[key], f"quota.{key}")
    totals = {"processes": 0, "concurrency": 0, "rpm": 0, "tpm": 0}
    roles = set()
    names = set()
    for allocation in profile["allocations"]:
        if require_enforced and allocation.get("rate_mode") != "enforce":
            raise ValueError("production allocations must explicitly enforce RPM and TPM")
        name = allocation["name"]
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("allocation names must be unique")
        names.add(name)
        assigned = set(allocation["roles"])
        if not assigned or any(
            not isinstance(role, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", role) is None
            for role in assigned
        ):
            raise ValueError("invalid or empty provider roles")
        roles.update(assigned)
        replicas = _integer(allocation["max_replicas"], "max_replicas")
        replicas += _integer(allocation["surge_replicas"], "surge_replicas", zero=True)
        replicas += _integer(allocation["draining_replicas"], "draining_replicas", zero=True)
        processes = replicas * _integer(
            allocation["processes_per_replica"], "processes_per_replica"
        )
        totals["processes"] += processes
        for key in _LIMITS:
            totals[key] += processes * _integer(allocation[key], f"{name}.{key}")
    for key in _LIMITS:
        if totals[key] > quotas[key]:
            raise ValueError(f"fleet {key} allocation {totals[key]} exceeds quota {quotas[key]}")
    return totals, roles


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--require-confirmed", action="store_true")
    args = parser.parse_args(argv)
    try:
        profile = json.loads(args.profile.read_text())
        totals = validate_fleet(profile, require_confirmed=args.require_confirmed)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"provider fleet budget invalid: {error}\n")
    print(
        json.dumps(
            {"confirmed": profile.get("confirmed") is True, "totals": totals}, sort_keys=True
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
