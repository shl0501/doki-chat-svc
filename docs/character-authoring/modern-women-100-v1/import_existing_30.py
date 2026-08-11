#!/usr/bin/env python3
"""Import or verify the existing women-only 30 in the runtime-valid bundle.

Unchanged persona revisions are copied byte-for-byte.  Personas that received a
portfolio quality redline live as explicit ``-r2`` assets and are verified in
place, never written over their source ``-r1`` revision.  Authoring-slot
relationship profiles are exported as new logical assets with actual runtime
chapter IDs.  Existing unequal targets are never overwritten.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parent
CHARACTER_AUTHORING_ROOT: Final = ROOT.parent
SOURCE_ROOTS: Final = (
    CHARACTER_AUTHORING_ROOT / "modern-women-10-v1",
    CHARACTER_AUTHORING_ROOT / "modern-women-20-v1",
)
OVERRIDES_PATH: Final = ROOT / "runtime-profile-overrides.json"

SLOT_EXPORTS: Final = {
    "CHAPTER_1": ("FIRST_MEETING_CAFE", "STRANGER", "first-meeting-cafe"),
    "CHAPTER_2": ("FIRST_DATE_MUSICAL", "ACQUAINTANCE", "first-date-musical"),
    "CHAPTER_3": ("SOME_DATE_YAJANG", "FLIRTING", "some-date-yajang"),
}
SLUG_PATTERN: Final = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


@dataclass(frozen=True, slots=True)
class PlannedAsset:
    path: Path
    raw: bytes
    authored_redline: bool = False


def _object_without_duplicate_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise RuntimeError(f"duplicate JSON key in override manifest: {key!r}")
        result[key] = value
    return result


def _load_profile_overrides() -> dict[str, tuple[str, dict[str, object]]]:
    if OVERRIDES_PATH.is_symlink() or not OVERRIDES_PATH.is_file():
        raise RuntimeError(
            f"runtime profile override manifest is not a regular file: "
            f"{OVERRIDES_PATH}"
        )
    payload = json.loads(
        OVERRIDES_PATH.read_text(), object_pairs_hook=_object_without_duplicate_keys
    )
    if not isinstance(payload, dict) or set(payload) != {"schemaVersion", "overrides"}:
        raise RuntimeError("runtime profile override manifest has invalid root fields")
    if payload["schemaVersion"] != "runtime-profile-overrides-v1":
        raise RuntimeError("runtime profile override manifest has unknown schemaVersion")
    raw_overrides = payload["overrides"]
    if not isinstance(raw_overrides, list):
        raise RuntimeError("runtime profile overrides must be an array")

    expected_fields = {
        "entryPosture",
        "initiativePolicy",
        "loopModifiers",
        "expressionDelta",
    }
    overrides: dict[str, tuple[str, dict[str, object]]] = {}
    for index, item in enumerate(raw_overrides):
        if not isinstance(item, dict) or set(item) != {
            "targetRevision",
            "sourceRevision",
            "reason",
            "fields",
        }:
            raise RuntimeError(f"runtime profile override[{index}] has invalid fields")
        target_revision = item["targetRevision"]
        source_revision = item["sourceRevision"]
        reason = item["reason"]
        fields = item["fields"]
        if (
            not isinstance(target_revision, str)
            or not target_revision.strip()
            or not isinstance(source_revision, str)
            or not source_revision.strip()
            or not isinstance(reason, str)
            or not reason.strip()
            or not isinstance(fields, dict)
            or set(fields) != expected_fields
        ):
            raise RuntimeError(f"runtime profile override[{index}] is malformed")
        if target_revision in overrides:
            raise RuntimeError(
                f"duplicate runtime profile override target: {target_revision}"
            )
        overrides[target_revision] = (source_revision, fields)
    return overrides


def _json_bytes(payload: dict[str, object]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()


def _safe_target(directory: Path, filename: str) -> Path:
    if Path(filename).name != filename:
        raise RuntimeError(f"unsafe target filename: {filename!r}")
    if directory.exists() and directory.is_symlink():
        raise RuntimeError(f"target directory must not be a symlink: {directory}")
    target = directory / filename
    if target.resolve(strict=False).parent != directory.resolve(strict=False):
        raise RuntimeError(f"target escapes intended directory: {target}")
    return target


def _preflight(path: Path, raw: bytes) -> str:
    if path.exists():
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"target is not a regular file: {path}")
        if path.read_bytes() != raw:
            raise RuntimeError(f"refusing to overwrite unequal target: {path}")
        return "unchanged"
    return "would-create"


def _install_atomic(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise RuntimeError(f"target directory became a symlink: {path.parent}")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            temporary = Path(handle.name)
        if path.exists():
            if path.is_symlink() or not path.is_file() or path.read_bytes() != raw:
                raise RuntimeError(f"target changed after preflight: {path}")
            temporary.unlink()
            temporary = None
            return
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def import_existing(*, write: bool) -> tuple[int, int, dict[str, int]]:
    target_personas = ROOT / "personas"
    target_profiles = ROOT / "relationship-profiles"
    states = {"created": 0, "unchanged": 0, "redlined": 0, "would-create": 0}
    planned: list[PlannedAsset] = []
    persona_count = 0
    profile_count = 0
    profile_overrides = _load_profile_overrides()
    applied_overrides: set[str] = set()

    for source_root in SOURCE_ROOTS:
        source_personas = source_root / "personas"
        source_profiles = source_root / "relationship-profiles"
        if (
            source_root.is_symlink()
            or source_personas.is_symlink()
            or source_profiles.is_symlink()
        ):
            raise RuntimeError(f"source directories must not be symlinks: {source_root}")
        persona_paths = sorted(source_personas.glob("*.json"))
        profile_paths = sorted(
            source_profiles.glob("*.json")
        )
        expected_personas = 10 if source_root.name == "modern-women-10-v1" else 20
        expected_profiles = expected_personas * 3
        if len(persona_paths) != expected_personas:
            raise RuntimeError(
                f"{source_root}: expected {expected_personas} personas, "
                f"found {len(persona_paths)}"
            )
        if len(profile_paths) != expected_profiles:
            raise RuntimeError(
                f"{source_root}: expected {expected_profiles} profiles, "
                f"found {len(profile_paths)}"
            )

        for source in persona_paths:
            if source.is_symlink() or not source.is_file():
                raise RuntimeError(f"persona source is not a regular file: {source}")
            payload = json.loads(source.read_text())
            if payload.get("revision") != source.stem:
                raise RuntimeError(f"persona filename/revision mismatch: {source}")
            persona_id = payload.get("personaId")
            matches = sorted(target_personas.glob(f"{persona_id}-r*.json"))
            if len(matches) > 1:
                raise RuntimeError(
                    f"multiple candidate persona revisions for {persona_id}: {matches}"
                )
            if not matches:
                planned.append(
                    PlannedAsset(
                        path=_safe_target(target_personas, source.name),
                        raw=source.read_bytes(),
                    )
                )
            else:
                candidate = matches[0]
                if candidate.is_symlink() or not candidate.is_file():
                    raise RuntimeError(
                        f"candidate persona is not a regular file: {candidate}"
                    )
                candidate_payload = json.loads(candidate.read_text())
                candidate_revision = candidate_payload.get("revision")
                if candidate_revision != candidate.stem:
                    raise RuntimeError(
                        f"candidate persona filename/revision mismatch: {candidate}"
                    )
                if candidate_payload.get("personaId") != persona_id:
                    raise RuntimeError(f"candidate personaId differs: {candidate}")
                if candidate_revision == source.stem:
                    planned.append(
                        PlannedAsset(path=candidate, raw=source.read_bytes())
                    )
                else:
                    if candidate_revision != f"{persona_id}-r2":
                        raise RuntimeError(
                            f"unexpected redline revision for {persona_id}: "
                            f"{candidate_revision!r}"
                        )
                    for stable_key in (
                        "schemaVersion",
                        "personaId",
                        "displayName",
                        "identity",
                    ):
                        if candidate_payload.get(stable_key) != payload.get(stable_key):
                            raise RuntimeError(
                                f"quality redline changed stable {stable_key}: {candidate}"
                            )
                    planned.append(
                        PlannedAsset(
                            path=candidate,
                            raw=candidate.read_bytes(),
                            authored_redline=True,
                        )
                    )
            persona_count += 1

        for source in profile_paths:
            if source.is_symlink() or not source.is_file():
                raise RuntimeError(f"profile source is not a regular file: {source}")
            payload = json.loads(source.read_text())
            if not isinstance(payload, dict):
                raise RuntimeError(f"profile root is not an object: {source}")
            slot = payload.get("chapterId")
            if slot not in SLOT_EXPORTS:
                raise RuntimeError(f"unknown authoring slot {slot!r}: {source}")
            chapter_id, stage, logical_suffix = SLOT_EXPORTS[slot]
            if payload.get("appliesToStage") != stage:
                raise RuntimeError(f"authoring slot/stage mismatch: {source}")
            persona_id = payload.get("personaId")
            if not isinstance(persona_id, str) or SLUG_PATTERN.fullmatch(persona_id) is None:
                raise RuntimeError(f"invalid personaId: {source}")

            profile_id = f"{persona_id}-{logical_suffix}"
            revision = f"{profile_id}-r1"
            exported = dict(payload)
            exported["profileId"] = profile_id
            exported["revision"] = revision
            exported["chapterId"] = chapter_id
            if revision in profile_overrides:
                source_revision, replacement_fields = profile_overrides[revision]
                if payload.get("revision") != source_revision:
                    raise RuntimeError(
                        f"override source revision mismatch for {revision}: "
                        f"expected {source_revision!r}, found {payload.get('revision')!r}"
                    )
                exported.update(replacement_fields)
                applied_overrides.add(revision)
            target_profile = _safe_target(target_profiles, f"{revision}.json")
            baseline_raw = _json_bytes(exported)
            if target_profile.exists() and target_profile.read_bytes() != baseline_raw:
                if target_profile.is_symlink() or not target_profile.is_file():
                    raise RuntimeError(
                        f"candidate profile is not a regular file: {target_profile}"
                    )
                candidate_profile = json.loads(target_profile.read_text())
                stable_profile_keys = (
                    "schemaVersion",
                    "profileId",
                    "revision",
                    "personaId",
                    "chapterId",
                    "appliesToStage",
                    "speechLevel",
                    "enabledLoopRefs",
                )
                for stable_key in stable_profile_keys:
                    if candidate_profile.get(stable_key) != exported.get(stable_key):
                        raise RuntimeError(
                            f"quality redline changed stable {stable_key}: "
                            f"{target_profile}"
                        )
                planned.append(
                    PlannedAsset(
                        path=target_profile,
                        raw=target_profile.read_bytes(),
                        authored_redline=True,
                    )
                )
            else:
                planned.append(
                    PlannedAsset(path=target_profile, raw=baseline_raw)
                )
            profile_count += 1

    if persona_count != 30 or profile_count != 90:
        raise RuntimeError(
            f"unexpected import totals: personas={persona_count}, profiles={profile_count}"
        )
    unapplied_overrides = sorted(set(profile_overrides) - applied_overrides)
    if unapplied_overrides:
        raise RuntimeError(
            f"runtime profile overrides did not match an export: {unapplied_overrides}"
        )
    target_counts = Counter(asset.path for asset in planned)
    duplicate_targets = sorted(
        str(path) for path, count in target_counts.items() if count > 1
    )
    if duplicate_targets:
        raise RuntimeError(f"duplicate planned targets: {duplicate_targets}")

    preflight = [(asset, _preflight(asset.path, asset.raw)) for asset in planned]
    if write:
        for asset, state in preflight:
            if state == "would-create":
                _install_atomic(asset.path, asset.raw)
                states["created"] += 1
            elif asset.authored_redline:
                states["redlined"] += 1
            else:
                states[state] += 1
    else:
        for asset, state in preflight:
            if asset.authored_redline:
                states["redlined"] += 1
            else:
                states[state] += 1
    return persona_count, profile_count, states


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--write",
        action="store_true",
        help="create missing targets; default is a read-only dry run",
    )
    args = parser.parse_args()
    personas, profiles, states = import_existing(write=args.write)
    mode = "write" if args.write else "dry-run"
    print(
        f"{mode}: existing women imported personas={personas}, profiles={profiles}; "
        f"states={states}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
