"""Pure, versioned RSS assessment; no process, file, network or business mutation.

RSS is resident memory, not proof of a retaining owner. Completion denominators
are database-wide exposure, including for individual worker processes.
"""

import hashlib
import math
from statistics import median

POLICY_VERSION = "rss-v2"
HEADROOM_FRACTION = 0.8
NET_WARNING_FRACTION = 0.01
WARNING_HOURS = 72
OPERATIONAL_HOURS = 24
IDENTITY_FIELDS = ("run_id", "resources_sha256", "comparison_sha256")


def _number(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("expected numeric value")
    value = float(value)
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError("invalid numeric value")
    return value


def _completed(row, group, state):
    rows = row["database"]["chat"][group]
    if not isinstance(rows, list):
        raise ValueError("completion group is not a list")
    seen, count = set(), 0
    for item in rows:
        status, value = item["state"], item["count"]
        if not isinstance(status, str) or status in seen:
            raise ValueError("invalid or duplicate completion state")
        if type(value) is not int or value < 0:
            raise ValueError("invalid completion count")
        seen.add(status)
        if status == state:
            count = value
    # An existing empty SQL GROUP BY result means zero, not missing telemetry.
    return count


def _identity(value):
    if value is None:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("run_id"), str):
        raise ValueError("invalid run identity")
    if not value["run_id"].strip():
        raise ValueError("empty run id")
    for name in IDENTITY_FIELDS[1:]:
        digest = value.get(name)
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError("missing identity digest")
        if any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("invalid identity digest")
    return {key: value[key] for key in IDENTITY_FIELDS}


def _slope(xs, ys):
    pairs = [
        (ys[j] - ys[i]) / (xs[j] - xs[i])
        for i in range(len(xs))
        for j in range(i + 1, len(xs))
        if xs[j] > xs[i]
    ]
    return median(pairs) if pairs else None


def _matching_repeat(metric, budget, identity, priors):
    matches = []
    if identity is None:
        return matches
    for prior in priors:
        other = prior.get("run_identity")
        if not isinstance(other, dict):
            continue
        if (
            prior.get("policy_version") != POLICY_VERSION
            or prior.get("observations_valid") is not True
            or prior.get("qualification_eligible") is not True
            or prior.get("instrumented") is not False
            or other.get("comparison_sha256") != identity["comparison_sha256"]
            or other.get("run_id") == identity["run_id"]
            or other.get("resources_sha256") == identity["resources_sha256"]
        ):
            continue
        prior_metrics = prior.get("metrics", {})
        if not isinstance(prior_metrics, dict):
            raise ValueError("malformed prior metrics")
        evidence = prior_metrics.get(metric, {})
        if not isinstance(evidence, dict):
            raise ValueError("malformed prior metric")
        if evidence.get("budget_mib") != budget:
            continue
        if type(evidence.get("full_windows")) is not int:
            raise ValueError("invalid prior full-window count")
        if (
            evidence.get("full_windows", 0) >= 4
            and evidence.get("headroom_24h_risk") is True
            and _number(evidence.get("net_drift_mib", 0)) > 0
            and _number(evidence.get("slope_mib_per_hour", 0)) > 0
        ):
            matches.append({key: other.get(key) for key in IDENTITY_FIELDS})
    return matches


def _metric(name, windows, budget, legacy_flag, identity, priors, instrumented):
    ys = [window["rss_mib"][name] for window in windows]
    xs = [window["center_seconds"] / 3600 for window in windows]
    hourly = _slope(xs, ys)
    net, last = ys[-1] - ys[0], ys[-1]
    growing = net > 0 and hourly is not None and hourly > 0
    headroom = budget * HEADROOM_FRACTION
    hours = max(0, (headroom - last) / hourly) if growing else None
    projection = {str(h): last + hourly * h if growing else None for h in (24, 72)}
    if any(not math.isfinite(v) for v in (net, hourly, last) if v is not None):
        raise ValueError("nonfinite derived rate")
    if any(not math.isfinite(v) for v in [hours, *projection.values()] if v is not None):
        raise ValueError("nonfinite projection")
    warnings = []
    if last >= headroom:
        warnings.append("steady_rss_at_or_above_80_percent")
    if net > 0 and net >= budget * NET_WARNING_FRACTION:
        warnings.append("net_drift_at_least_1_percent_of_budget")
    if hours is not None and hours <= WARNING_HOURS:
        warnings.append("projected_80_percent_headroom_within_72h")
    if legacy_flag:
        warnings.append("legacy_monotonic_rss_increase")
    risk = hours is not None and hours <= OPERATIONAL_HOURS
    repeats = _matching_repeat(name, budget, identity, priors) if risk and not instrumented else []
    status = "reproduced" if repeats else "unverified"
    if risk and not repeats:
        warnings.append("provisional_24h_risk_requires_independent_followup")

    associations = {}
    for group, state in (("generation", "READY"), ("assessment", "DONE")):
        jobs = [window["completed"][group] for window in windows]
        job_slope = _slope(jobs, ys)
        rate = job_slope * 1000 if job_slope is not None else None
        if rate is not None and not math.isfinite(rate):
            raise ValueError("nonfinite job association")
        associations[group] = {
            "source": f"database.chat.{group}.{state}",
            "scope": "shared fleet completion exposure; not this process's completed jobs",
            "completed_delta": jobs[-1] - jobs[0],
            "mib_per_1000_completed_jobs": rate,
            "applicable": rate is not None,
            "reason": None if rate is not None else "no increasing completed-job denominator",
            "causal_retention_proof": False,
        }
    return {
        "full_windows": len(windows),
        "budget_mib": budget,
        "last_median_mib": last,
        "net_drift_mib": net,
        "slope_mib_per_hour": hourly,
        "positive_growth": growing,
        "planning_headroom_mib": headroom,
        "hours_to_80_percent": hours,
        "projected_rss_mib": projection,
        "headroom_24h_risk": risk,
        "warnings": warnings,
        "reproducibility": {
            "status": status,
            "independent_matching_runs": repeats,
            "reason": None if repeats else "no verified independent comparable risk observation",
        },
        "release_blocked": bool(repeats),
        "completed_job_association": associations,
    }


def assess_rss(
    samples,
    roles,
    *,
    duration,
    workload_start,
    process_budget_mib=512,
    fleet_budget_mib=4096,
    legacy_growth=(),
    instrumented=False,
    known_unbounded_retention=False,
    run_identity=None,
    repeat_assessments=(),
):
    """Assess one run. Known retention is an external evidence assertion.

    comparison_sha256 must cover workload shape/rate, product pins, process
    topology, provider delay, input/history pattern and memory budgets. A caller
    supplies prior immutable assessments; a boolean 'reproduced' is not accepted.
    """
    errors, blockers, windows, metrics = [], [], [], {}
    warnings, validated = [], []
    identity = None
    budgets = None
    peaks = {"process_mib": {}, "fleet_mib": None}
    applicable, warmup, width, expected = False, None, None, 0
    try:
        duration = _number(duration, positive=True)
        workload_start = _number(workload_start)
        process_budget_mib = _number(process_budget_mib, positive=True)
        fleet_budget_mib = _number(fleet_budget_mib, positive=True)
        budgets = {"process_mib": process_budget_mib, "fleet_mib": fleet_budget_mib}
        if type(instrumented) is not bool or type(known_unbounded_retention) is not bool:
            raise ValueError("evidence flags must be booleans")
        if not isinstance(roles, (tuple, list)) or not roles:
            raise ValueError("missing process inventory")
        if any(not isinstance(role, str) or not role or role == "fleet" for role in roles):
            raise ValueError("invalid process name")
        if len(set(roles)) != len(roles):
            raise ValueError("duplicate process inventory")
        identity = _identity(run_identity)
        if not isinstance(repeat_assessments, (tuple, list)):
            raise ValueError("repeat evidence must be a sequence")
        for prior in repeat_assessments:
            if not isinstance(prior, dict):
                raise ValueError("malformed repeat evidence")
            if prior.get("run_identity") is not None:
                _identity(prior["run_identity"])
        if not isinstance(samples, (tuple, list)) or not samples:
            raise ValueError("no resource observations")
        if not isinstance(legacy_growth, (tuple, list)) or any(
            not isinstance(item, dict) or not isinstance(item.get("metric"), str)
            for item in legacy_growth
        ):
            raise ValueError("malformed legacy growth evidence")
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        errors.append({"error": str(exc), "stage": "configuration"})

    if not errors:
        applicable = duration >= 1800
        if applicable:
            warmup, width = (600, 1200) if duration >= 7200 else (300, 300)
            expected = max(0, int((duration - warmup) // width))
        previous_time, previous_completed = None, None
        for index, row in enumerate(samples):
            try:
                timestamp = _number(row["elapsed_seconds"])
                if previous_time is not None and timestamp <= previous_time:
                    raise ValueError("resource timestamps must strictly increase")
                if set(row["processes"]) != set(roles):
                    raise ValueError("process inventory differs")
                rss = {role: _number(row["processes"][role]["rss_kib"]) / 1024 for role in roles}
                rss["fleet"] = _number(sum(rss.values()))
                completed = {
                    "generation": _completed(row, "generation", "READY"),
                    "assessment": _completed(row, "assessment", "DONE"),
                }
                if previous_completed is not None and any(
                    completed[group] < previous_completed[group] for group in completed
                ):
                    raise ValueError("completed-job counter decreased or reset")
                previous_time, previous_completed = timestamp, completed
                validated.append({"at": timestamp, "rss": rss, "completed": completed})
                for role in roles:
                    old = peaks["process_mib"].get(role)
                    peaks["process_mib"][role] = rss[role] if old is None else max(old, rss[role])
                old = peaks["fleet_mib"]
                peaks["fleet_mib"] = rss["fleet"] if old is None else max(old, rss["fleet"])
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                errors.append({"sample": index, "error": str(exc), "stage": "observations"})

        for role, peak in peaks["process_mib"].items():
            if peak > process_budget_mib:
                blockers.append({"metric": role, "reason": "absolute_process_rss_ceiling"})
        if peaks["fleet_mib"] is not None and peaks["fleet_mib"] > fleet_budget_mib:
            blockers.append({"metric": "fleet", "reason": "absolute_fleet_rss_ceiling"})
        if applicable:
            for index in range(expected):
                start = workload_start + warmup + index * width
                rows = [row for row in validated if start <= row["at"] < start + width]
                if len(rows) < math.ceil(width / 5 * 0.9):
                    errors.append({"window": index, "error": "insufficient observations"})
                    continue
                windows.append(
                    {
                        "index": index,
                        "start_seconds": start,
                        "center_seconds": start + width / 2,
                        "samples": len(rows),
                        "rss_mib": {
                            role: median(row["rss"][role] for row in rows)
                            for role in [*roles, "fleet"]
                        },
                        "completed": {
                            group: median(row["completed"][group] for row in rows)
                            for group in ("generation", "assessment")
                        },
                    }
                )
            if len(windows) < 4:
                errors.append({"error": "fewer than four full postwarmup windows"})
            if not errors and len(windows) == expected:
                flagged = {item["metric"] for item in legacy_growth}
                for role in [*roles, "fleet"]:
                    try:
                        result = _metric(
                            role,
                            windows,
                            fleet_budget_mib if role == "fleet" else process_budget_mib,
                            f"{role}.rss_kib" in flagged,
                            identity,
                            repeat_assessments,
                            instrumented,
                        )
                        metrics[role] = result
                        warnings.extend(
                            {"metric": role, "reason": reason} for reason in result["warnings"]
                        )
                        if result["release_blocked"]:
                            blockers.append(
                                {"metric": role, "reason": "reproduced_24h_headroom_risk"}
                            )
                    except (KeyError, TypeError, ValueError, OverflowError) as exc:
                        errors.append({"metric": role, "stage": "derived", "error": str(exc)})

    if known_unbounded_retention is True:
        blockers.append({"reason": "externally_confirmed_unbounded_completed_object_retention"})
    valid = not errors
    memory_ok = valid and not blockers
    eligible = instrumented is False
    followup = any(m["headroom_24h_risk"] and not m["release_blocked"] for m in metrics.values())
    return {
        "policy_version": POLICY_VERSION,
        "scope": "memory only; no integrity, latency or total qualification verdict",
        "ok": memory_ok and eligible,
        "memory_ok": memory_ok,
        "observations_valid": valid,
        "qualification_eligible": eligible,
        "instrumented": instrumented if type(instrumented) is bool else None,
        "known_unbounded_retention_external": known_unbounded_retention
        if type(known_unbounded_retention) is bool
        else None,
        "release_blocked": bool(blockers),
        "followup_required": followup,
        "applicable": applicable,
        "reason": None
        if applicable
        else "invalid input"
        if errors
        else "short run has no soak-trend claim; absolute limits still apply",
        "warmup_seconds": warmup,
        "window_seconds": width,
        "expected_full_windows": expected,
        "uncompared_tail_seconds": duration - warmup - width * expected if applicable else None,
        "run_identity": identity,
        "reproducibility": "reproduced"
        if any(m["reproducibility"]["status"] == "reproduced" for m in metrics.values())
        else "unverified",
        "policy": {
            "headroom_fraction": HEADROOM_FRACTION,
            "net_warning_fraction": NET_WARNING_FRACTION,
            "warning_hours": WARNING_HOURS,
            "operational_hours": OPERATIONAL_HOURS,
        },
        "budgets": budgets,
        "peaks": peaks,
        "windows": windows,
        "metrics": metrics,
        "warnings": warnings,
        "release_blockers": blockers,
        "errors": errors,
        "heap_ownership_proven": False,
        "instrumentation_note": "instrumented runs cannot qualify" if instrumented else None,
    }


def build_memory_sidecar(assessment, inputs, *, assessed_at, rationale):
    """Hash exact immutable input bytes; callers choose a NEW sidecar path."""
    if not inputs or not isinstance(inputs, dict):
        raise ValueError("sidecar requires named source bytes")
    if (
        not isinstance(assessed_at, str)
        or not assessed_at
        or not isinstance(rationale, str)
        or not rationale
    ):
        raise ValueError("sidecar requires assessment time and policy-change rationale")
    digests = {}
    for name, data in inputs.items():
        if not isinstance(name, str) or not name or not isinstance(data, bytes):
            raise ValueError("input must be named exact bytes")
        digests[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return {
        "kind": "additive_memory_assessment",
        "policy_version": POLICY_VERSION,
        "assessed_at": assessed_at,
        "rationale": rationale,
        "inputs": digests,
        "original_report_rewritten": False,
        "scope": "memory only; original total qualification result is unchanged",
        "memory_assessment": assessment,
    }
