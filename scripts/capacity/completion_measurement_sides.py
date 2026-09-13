"""Two-sided source validation and pre-run agreement for the R04 frozen A/B.

A clean A/B needs three separate things to be true, and this module refuses to
start a run unless all three hold.

First, the measurer must know which side it is measuring. The original guard
pinned one Chat worktree and one API worktree by absolute path, which is exactly
right for a single-sided run and rejects a baseline run outright. That guard is
not removed here. It becomes the revised entry of an explicit registry, and
every side declares its own paths, its branch and the commit whose business tree
it must still carry.

Second, the baseline's business code must not have moved. Comparing HEAD to the
frozen commit would fail the moment the baseline receives the common harness
overlay, which it must receive, so the check compares the business tree objects
instead: src and alembic on Chat, app and alembic on API. A harness-only overlay
leaves those object ids untouched; a business edit cannot.

Third, the two sides must have been offered the same workload under the same
limits. That comparison happens before any container, process or request exists,
because a mismatch discovered afterwards has already cost a full run and cannot
be repaired by analysis.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

# Chat keeps its migrations under `migrations`; the guard named `alembic`, a path
# that does not exist in either tree, so a trigger change was never business
# code to it. Migration 0022 is exactly such a change.
CHAT_BUSINESS_PATHS = ("src", "migrations")
API_BUSINESS_PATHS = ("app", "alembic")
HARNESS_ROOT = "scripts/capacity"

# The frozen commits this stage measures. Baseline Chat and API are ancestors of
# their revised heads and carry no command-stage module at all, so command-stage
# telemetry is structurally revised-only on both sides. The revised commits are
# the R06 business trees: Chat persists a settled finalize once and reads the
# pinned content through the cache; the API takes a settled completion in the
# transaction that releases the sender and applies it under the same pair lock
# as its barrier. The API's b0e69b9 only rewrites comments over the measured
# 2836c2b, and the Chat's 7779f220 only rewraps docstrings, merges import
# statements and drops redundant annotation quotes over the measured 67ff3a07,
# so each frozen commit follows the tip the final worktree carries.
REVISED_CHAT_COMMIT = "7779f220"
REVISED_API_COMMIT = "b0e69b9"
BASELINE_CHAT_COMMIT = "290c2c82"
BASELINE_API_COMMIT = "7a116ab"


def sides(*, revised_chat, revised_api, baseline_chat, baseline_api):
    """Build the registry from the caller's constants so they stay in one place."""
    return {
        "revised": {
            "chat": {
                "path": Path(revised_chat),
                "branch": "codex/completion-progress-20260912",
                "business_base": REVISED_CHAT_COMMIT,
                "business_paths": CHAT_BUSINESS_PATHS,
            },
            "api": {
                "path": Path(revised_api),
                "branch": "codex/completion-progress-api-20260912",
                "business_base": REVISED_API_COMMIT,
                "business_paths": API_BUSINESS_PATHS,
            },
        },
        "baseline": {
            "chat": {
                "path": Path(baseline_chat),
                "branch": "codex/r04-baseline-chat-20260913",
                "business_base": BASELINE_CHAT_COMMIT,
                "business_paths": CHAT_BUSINESS_PATHS,
            },
            "api": {
                "path": Path(baseline_api),
                "branch": "codex/r04-baseline-api-20260913",
                "business_base": BASELINE_API_COMMIT,
                "business_paths": API_BUSINESS_PATHS,
            },
        },
    }


def _git(root, *args):
    return subprocess.check_output(
        ["git", *args], cwd=root, text=True, stderr=subprocess.DEVNULL
    ).strip()


def tree_id(root, ref, relative):
    """Object id of one subtree, or None when that path does not exist there.

    A missing path is reported rather than silently treated as equal to another
    missing path; the caller compares the pair including the None.
    """
    try:
        return _git(root, "rev-parse", f"{ref}:{relative}")
    except subprocess.CalledProcessError:
        return None


def harness_digest(chat):
    """One digest over the executable harness, so both sides can be proven equal.

    Only the harness is hashed. Application source is deliberately excluded: the
    two sides are supposed to differ there, and that difference is the thing
    being measured.
    """
    root = Path(chat) / HARNESS_ROOT
    digest = hashlib.sha256()
    names = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "__pycache__" not in path.parts
    )
    for name in names:
        digest.update(name.encode())
        digest.update(b"\x00")
        digest.update((root / name).read_bytes())
        digest.update(b"\x00")
    return {"sha256": digest.hexdigest(), "files": len(names), "root": HARNESS_ROOT}


def validate_side(name, registry, *, chat, api):
    """Prove these two trees are the declared side, or refuse to measure.

    Raises before anything is created. The returned evidence names the real HEAD
    commits and business tree objects that were accepted, so the report does not
    have to trust the declaration it was handed.
    """
    if name not in registry:
        raise ValueError("unknown measurement side")
    resolved = {"chat": Path(chat).resolve(), "api": Path(api).resolve()}
    evidence = {}
    for role, expected in registry[name].items():
        root = resolved[role]
        if root != expected["path"].resolve():
            raise ValueError(f"{role} worktree is not the declared {name} source path")
        branch = _git(root, "branch", "--show-current")
        if branch != expected["branch"]:
            raise ValueError(f"{role} worktree is not on the declared {name} branch")
        head = _git(root, "rev-parse", "HEAD")
        trees, frozen = {}, {}
        for relative in expected["business_paths"]:
            trees[relative] = tree_id(root, "HEAD", relative)
            frozen[relative] = tree_id(root, expected["business_base"], relative)
        if trees != frozen:
            moved = sorted(key for key in trees if trees[key] != frozen[key])
            raise ValueError(
                f"{role} business tree moved from the frozen {name} commit: {', '.join(moved)}"
            )
        evidence[role] = {
            "path": str(root),
            "branch": branch,
            "head_commit": head,
            "business_base": _git(root, "rev-parse", expected["business_base"]),
            "business_trees": trees,
            "business_paths": list(expected["business_paths"]),
        }
    return {"side": name, "sources": evidence, "harness": harness_digest(resolved["chat"])}


def infer_side(registry, *, chat, api):
    """Name the side these two paths are, without guessing between candidates."""
    root = {"chat": Path(chat).resolve(), "api": Path(api).resolve()}
    matched = [
        name
        for name, entry in registry.items()
        if all(entry[role]["path"].resolve() == root[role] for role in ("chat", "api"))
    ]
    return matched[0] if len(matched) == 1 else None


def profile_digest(profile):
    return hashlib.sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# Everything named here must be identical on both sides or the comparison is not
# a comparison. Source commits and business trees are deliberately absent: they
# are the independent variable.
COMPARED_MANIFEST_FIELDS = (
    "scenario",
    "workload",
    "processes",
    "process_counts",
    "chat_env",
    "worker_env",
    "api_env",
    "fake_delays",
    "limits",
    "policy",
    "harness_sha256",
    "profile_sha256",
)


def comparable_manifest(profile, *, scenario, side, chat):
    """The configuration half of the manifest, built before any process exists."""
    from scripts.capacity.runtime import api_capacity_environment, capacity_environment

    workers = profile["workers"]
    api_env = api_capacity_environment(profile)
    return {
        "schema_version": 1,
        "side": side,
        "scenario": scenario,
        "workload": {
            key: profile.get(key)
            for key in (
                "name",
                "workload",
                "users",
                "active_users",
                "rate",
                "duration",
                "turns_per_call",
                "init_concurrency",
                "opening_source",
                "expected_overload",
            )
        },
        "processes": ["fake", "chat", "api"] + [f"worker{n}" for n in range(workers)],
        "process_counts": {
            "api": 1,
            "chat": 1,
            "assessment_workers": workers,
            "fake_provider": 1,
        },
        "chat_env": capacity_environment(profile),
        "worker_env": capacity_environment(profile, worker=True),
        "api_env": api_env,
        "fake_delays": {
            key: profile.get(key)
            for key in (
                "dialogue_seconds",
                "assessment_seconds",
                "clip_seconds",
                "worker_poll_seconds",
            )
        },
        "limits": {
            key: profile.get(key)
            for key in (
                "chat_pool",
                "chat_overflow",
                "worker_pool",
                "worker_overflow",
                "api_pool",
                "api_overflow",
                "db_connection_budget",
                "admin_connection_reserve",
                "generation_slots",
                "worker_slots",
                "api_provider_slots",
                "api_finalization_slots",
                "api_finalization_http_slots",
                "global_limit",
                "member_limit",
                "chat_provider_rpm",
                "chat_provider_tpm",
                "worker_provider_rpm",
                "worker_provider_tpm",
                "api_provider_rpm",
                "api_provider_tpm",
            )
        },
        "policy": {
            "api_provider_capacity_mode": api_env["API_PROVIDER_CAPACITY_MODE"],
            "expected_request_owner_limit": 100,
            "feature_flags": {
                key: profile.get(key)
                for key in (
                    "execution_state",
                    "process_owned_generation",
                    "run_events",
                    "session_heads",
                    "bound_run_admission",
                    "event_driven_recovery",
                )
            },
        },
        "harness_sha256": harness_digest(chat)["sha256"],
        "profile_sha256": profile_digest(profile),
    }


def _flatten(value, prefix=""):
    if isinstance(value, dict):
        flat = {}
        for key, item in value.items():
            flat.update(_flatten(item, f"{prefix}.{key}" if prefix else str(key)))
        return flat
    if isinstance(value, list):
        flat = {}
        for index, item in enumerate(value):
            flat.update(_flatten(item, f"{prefix}[{index}]"))
        return flat or {prefix: []}
    return {prefix: value}


def manifest_differences(current, peer):
    """Every compared field whose value differs, named by its full path."""
    differences = []
    for field in COMPARED_MANIFEST_FIELDS:
        here = _flatten(current.get(field), field)
        there = _flatten(peer.get(field), field)
        for key in sorted(set(here) | set(there)):
            if here.get(key) != there.get(key):
                differences.append(
                    {"field": key, "this_side": here.get(key), "peer_side": there.get(key)}
                )
    return differences


def require_manifest_agreement(current, peer_root):
    """Refuse to run when the peer run was not offered the same configuration.

    The peer is the other side's completed output directory. Its absence is a
    missing required input rather than a pass, so that raises as well.
    """
    path = Path(peer_root) / "measurement-manifest.json"
    if not path.is_file():
        raise ValueError("peer manifest is missing; the comparison has no second side")
    peer = json.loads(path.read_text())
    if peer.get("side") == current.get("side"):
        raise ValueError("peer manifest names the same side; a side cannot be compared to itself")
    differences = manifest_differences(current, peer)
    if differences:
        raise ValueError(
            "measurement configuration differs from the peer run: "
            + ", ".join(entry["field"] for entry in differences[:8])
        )
    return {
        "peer": str(peer_root),
        "peer_side": peer.get("side"),
        "compared_fields": list(COMPARED_MANIFEST_FIELDS),
        "differences": [],
    }


def background_db_limit(capacity):
    """Read B from whichever db_work shape this API build publishes.

    R01 replaced the per-role dict with a single background ceiling, so the two
    sides report the same number under different keys. Normalising here keeps the
    comparison about the value while the shape difference stays visible.
    """
    work = capacity.get("db_work") or {}
    modern = (work.get("background_db_work") or {}).get("limit")
    if modern is not None:
        return {"limit": modern, "shape": "background_db_work"}
    legacy = (work.get("limits") or {}).get("background")
    if legacy is not None:
        return {"limit": legacy, "shape": "role_limits"}
    return {"limit": None, "shape": "unavailable"}


def _get_json(client, url, *, token=None):
    response = client.get(url, headers={"X-RQC-Internal-Token": token} if token else {})
    response.raise_for_status()
    return response.json()


def read_runtime_limits(config, *, chat, inventory=None, output=None):
    """Read the limits the live processes actually installed, not source defaults.

    The API publishes its own counters, so B, the request-owner ceiling, the REST
    lanes and the pool come from inside that process. The fake provider reports
    the delays it will really apply. Chat has no endpoint carrying the lifecycle
    thread budget, so it is taken from the environment its own live child
    published after validating its runtime file, and the derived runner floors are
    computed by that tree's own function when the tree has one.

    A read that fails is recorded by name and leaves its values null. Losing a
    whole measurement to a diagnostics request would be worse than carrying the
    gap, and the gap still fails the peer comparison, because null does not equal
    a number.
    """
    import httpx

    limits = {"read_at": "after startup, before any workload request", "errors": {}}

    def read(name, url, *, token):
        try:
            return _get_json(client, url, token=token)
        except Exception as exc:
            limits["errors"][name] = type(exc).__name__
            return {}

    token = config["INTERNAL_TOKEN"]
    with httpx.Client(timeout=10, trust_env=False) as client:
        capacity = read("api_capacity", config["API_URL"] + "/internal/capacity", token=token)
        stream = capacity.get("stream_capacity") or {}
        pool = capacity.get("db_pool") or {}
        limits["api"] = {
            "background_db": background_db_limit(capacity),
            "request_owner_limit": (stream.get("limits") or {}).get("request_owners"),
            "preparing_requests_limit": (stream.get("limits") or {}).get("preparing_requests"),
            "active_streams_limit": (stream.get("limits") or {}).get("active_streams"),
            "db_pool": {key: pool.get(key) for key in ("size", "overflow", "checked_out")},
            "rest_lanes": capacity.get("rest"),
            "provider": capacity.get("provider"),
            "control_lane": capacity.get("control"),
            "role": capacity.get("role"),
        }
        # The synthetic provider authenticates every route with the same internal
        # token the rest of the fixture uses.
        limits["fake_provider"] = {
            "controls": read("fake_metrics", config["FAKE_URL"] + "/metrics", token=token).get(
                "controls"
            )
        }
        operations = read(
            "chat_operations", config["CHAT_URL"] + "/internal/operations", token=token
        )
        limits["chat"] = {
            "assessment_admission_mode": (operations.get("assessmentAdmission") or {}).get("mode"),
            "inline_admission": operations.get("inlineAdmission"),
        }
    published = {}
    if inventory and output:
        identity = Path(output) / "source-identities" / f"{inventory['chat']['pid']}.json"
        if identity.is_file():
            published = json.loads(identity.read_text()).get("chat_environment") or {}
    limits["chat"]["published_environment"] = {
        key: published.get(key)
        for key in (
            "RQC_LIFECYCLE_MAX_CONCURRENCY",
            "RQC_DB_POOL_SIZE",
            "RQC_DB_MAX_OVERFLOW",
            "RQC_PROVIDER_MAX_CONCURRENCY",
            "RQC_INLINE_GENERATION_MAX_IN_FLIGHT",
            "RQC_INLINE_DB_MAX_CONCURRENCY",
            "RQC_ASSESSMENT_MAX_IN_FLIGHT",
            "RQC_WORKER_POLL_SECONDS",
        )
    }
    limits["chat"]["lifecycle"] = chat_lifecycle_shape(
        chat, published.get("RQC_LIFECYCLE_MAX_CONCURRENCY")
    )
    return limits


def chat_lifecycle_shape(chat, concurrency):
    """Derive the runner's role floors using the measured tree's own rule.

    The baseline has no role split at all, so it reports absent rather than a
    fabricated zero. That asymmetry is a real property of the two builds.
    """
    if concurrency is None:
        return {"max_concurrency": None, "roles": "unknown"}
    limit = int(concurrency)
    source = Path(chat) / "src/relationship_quest_chat/adapters/http/app.py"
    text = source.read_text() if source.is_file() else ""
    if "_lifecycle_role_reservations" not in text:
        return {
            "max_concurrency": limit,
            "roles": "absent",
            "note": "this build has no lifecycle runner role split",
        }
    reservations = (
        {"lifecycle_control": 0, "lifecycle_execution": 0}
        if limit < 2
        else {"lifecycle_control": 1, "lifecycle_execution": limit - 1}
    )
    return {
        "max_concurrency": limit,
        "roles": "present",
        "reservations": reservations,
        "execution_consumers": max(1, limit),
    }


# Limits that must agree for the two runs to be comparable. Shape differences and
# revised-only structure are recorded but never compared, because demanding they
# match would reject the very change under measurement.
#
# Only configured ceilings belong here. A live gauge must not: the pool's
# overflow() counter reads -pool_size plus whatever is currently checked out, so
# two healthy processes legitimately report different values microseconds apart.
# The configured overflow is already pinned by the manifest gate, which compares
# the profile's api_overflow before anything starts.
COMPARED_LIMIT_FIELDS = (
    "api.background_db.limit",
    "api.request_owner_limit",
    "api.preparing_requests_limit",
    "api.active_streams_limit",
    "api.db_pool.size",
    "chat.assessment_admission_mode",
    "chat.lifecycle.max_concurrency",
    "chat.published_environment.RQC_LIFECYCLE_MAX_CONCURRENCY",
    "chat.published_environment.RQC_DB_POOL_SIZE",
    "chat.published_environment.RQC_DB_MAX_OVERFLOW",
    "chat.published_environment.RQC_PROVIDER_MAX_CONCURRENCY",
    "chat.published_environment.RQC_INLINE_GENERATION_MAX_IN_FLIGHT",
    "chat.published_environment.RQC_ASSESSMENT_MAX_IN_FLIGHT",
    "fake_provider.controls.dialogue.delay_seconds",
    "fake_provider.controls.assessment.delay_seconds",
    "fake_provider.controls.final.delay_seconds",
    "fake_provider.controls.user_final.delay_seconds",
)


def limit_differences(current, peer):
    here, there = _flatten(current), _flatten(peer)
    return [
        {"field": field, "this_side": here.get(field), "peer_side": there.get(field)}
        for field in COMPARED_LIMIT_FIELDS
        if here.get(field) != there.get(field)
    ]


def require_limit_agreement(current, peer_root):
    """Refuse to issue the first request when the live limits differ from the peer."""
    path = Path(peer_root) / "measurement-runtime-limits.json"
    if not path.is_file():
        raise ValueError("peer runtime limits are missing; the comparison has no second side")
    differences = limit_differences(current, json.loads(path.read_text()))
    if differences:
        raise ValueError(
            "live runtime limits differ from the peer run: "
            + ", ".join(entry["field"] for entry in differences[:8])
        )
    return {
        "peer": str(peer_root),
        "compared_fields": list(COMPARED_LIMIT_FIELDS),
        "differences": [],
    }
