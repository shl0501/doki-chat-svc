#!/usr/bin/env python3
"""Build the exact women-100 portfolio sidecar from cohort assignments and assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parent
CANONICAL_ROOT_DEFAULT: Final = (
    Path.home() / ".codex" / "worktrees" / "persona-r5-carryover"
)
SIDECARS: Final = (
    ROOT / "assignment-sidecars" / "existing-30.json",
    ROOT / "assignment-sidecars" / "new-01-24.json",
    ROOT / "assignment-sidecars" / "new-25-47.json",
    ROOT / "assignment-sidecars" / "new-48-70.json",
)
SIDECAR_FIELDS: Final = frozenset(
    {
        "personaId",
        "harmCategoryId",
        "surfaceArchetypes",
        "outerInnerPresentation",
        "toxicCoded",
        "toxicityMode",
        "attractionEngine",
        "safetyBoundary",
        "primaryLoopId",
        "theoryLenses",
    }
)
CHAPTER_ORDER: Final = (
    "FIRST_MEETING_CAFE",
    "FIRST_DATE_MUSICAL",
    "SOME_DATE_YAJANG",
)
SOURCE_SLOT_BY_CHAPTER: Final = {
    "FIRST_MEETING_CAFE": "CHAPTER_1",
    "FIRST_DATE_MUSICAL": "CHAPTER_2",
    "SOME_DATE_YAJANG": "CHAPTER_3",
}
SOURCE_DIR_BY_COHORT: Final = {
    "modern-women-10-v1": ROOT.parent / "modern-women-10-v1",
    "modern-women-20-v1": ROOT.parent / "modern-women-20-v1",
}
THEORY_LENSES_BY_CATEGORY: Final = {
    "choice_consent": ["CAPS", "SDT", "IPC", "ConsentEthics"],
    "emotion_meaning": ["CAPS", "Mentalization", "IER", "ConsentEthics"],
    "time_contact": [
        "CAPS",
        "DemandWithdraw",
        "Reactance",
        "ConsentEthics",
    ],
    "disclosure_social_role": ["CAPS", "CPM", "IPC", "ConsentEthics"],
    "body_space_rhythm": ["CAPS", "Proxemics", "SDT", "ConsentEthics"],
    "repair_closure": ["CAPS", "RuptureRepair", "SDT", "ConsentEthics"],
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read(path: Path) -> Any:
    return json.loads(path.read_text(), object_pairs_hook=_unique_object)


def _canonical_digest(canonical_root: Path) -> str:
    relative_paths = (
        "src/relationship_quest_chat/domain/prompting/registry.py",
        "src/relationship_quest_chat/domain/prompting/modular_models.py",
        "src/relationship_quest_chat/domain/prompting/relationship_profiles.py",
        "src/relationship_quest_chat/domain/chapter/contract.py",
    )
    digest = hashlib.sha256()
    for relative in relative_paths:
        path = canonical_root / relative
        digest.update(relative.encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _git_commit(canonical_root: Path) -> str:
    completed = subprocess.run(
        ["git", "-C", str(canonical_root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _cohort(persona_id: str) -> str:
    for cohort_id, source_dir in SOURCE_DIR_BY_COHORT.items():
        matches = list((source_dir / "personas").glob(f"{persona_id}-r*.json"))
        if matches:
            if len(matches) != 1:
                raise RuntimeError(
                    f"expected one source persona revision for {persona_id}, got {matches}"
                )
            return cohort_id
    return "modern-women-100-new-70"


def _existing_source_profile(
    *, persona_id: str, cohort_id: str, chapter_id: str
) -> dict[str, str]:
    source_dir = SOURCE_DIR_BY_COHORT[cohort_id] / "relationship-profiles"
    slot = SOURCE_SLOT_BY_CHAPTER[chapter_id]
    matches: list[tuple[Path, dict[str, Any]]] = []
    for path in source_dir.glob(f"{persona_id}-*.json"):
        payload = _read(path)
        if payload.get("chapterId") == slot:
            matches.append((path, payload))
    if len(matches) != 1:
        raise RuntimeError(
            f"expected one {slot} source profile for {persona_id}, got {matches}"
        )
    _, payload = matches[0]
    return {
        "sourceChapterId": slot,
        "sourceRevision": payload["revision"],
    }


def _existing_source_persona_revision(*, persona_id: str, cohort_id: str) -> str:
    source_dir = SOURCE_DIR_BY_COHORT[cohort_id] / "personas"
    matches: list[dict[str, Any]] = []
    for path in source_dir.glob(f"{persona_id}-r*.json"):
        payload = _read(path)
        if payload.get("personaId") == persona_id:
            matches.append(payload)
    if len(matches) != 1:
        raise RuntimeError(
            f"expected one source persona revision for {persona_id}, got {matches}"
        )
    return matches[0]["revision"]


def build(canonical_root: Path) -> dict[str, Any]:
    missing = [str(path) for path in SIDECARS if not path.is_file()]
    if missing:
        raise RuntimeError(f"assignment sidecars are incomplete: {missing}")
    sidecar_entries: list[dict[str, Any]] = []
    for path in SIDECARS:
        payload = _read(path)
        if not isinstance(payload, list):
            raise RuntimeError(f"sidecar root must be an array: {path}")
        for index, entry in enumerate(payload):
            if not isinstance(entry, dict) or frozenset(entry) != SIDECAR_FIELDS:
                raise RuntimeError(f"sidecar fields differ: {path}[{index}]")
            sidecar_entries.append(entry)
    if len(sidecar_entries) != 100:
        raise RuntimeError(f"expected 100 sidecar entries, got {len(sidecar_entries)}")
    persona_ids = [entry["personaId"] for entry in sidecar_entries]
    if len(persona_ids) != len(set(persona_ids)):
        raise RuntimeError("sidecar personaIds must be unique")

    persona_payloads: dict[str, dict[str, Any]] = {}
    for path in sorted((ROOT / "personas").glob("*.json")):
        payload = _read(path)
        persona_payloads[payload["personaId"]] = payload
    if set(persona_payloads) != set(persona_ids):
        raise RuntimeError("sidecar persona set differs from persona asset set")

    profiles_by_persona: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for path in sorted((ROOT / "relationship-profiles").glob("*.json")):
        payload = _read(path)
        persona_id = payload["personaId"]
        chapter_id = payload["chapterId"]
        if chapter_id in profiles_by_persona[persona_id]:
            raise RuntimeError(f"duplicate profile chapter for {persona_id}: {chapter_id}")
        profiles_by_persona[persona_id][chapter_id] = payload

    assignments: list[dict[str, Any]] = []
    cohort_counts: dict[str, int] = defaultdict(int)
    for roster_no, sidecar in enumerate(sidecar_entries, start=1):
        persona_id = sidecar["personaId"]
        persona = persona_payloads[persona_id]
        cohort_id = _cohort(persona_id)
        cohort_counts[cohort_id] += 1
        source_persona_revision = (
            persona["revision"]
            if cohort_id == "modern-women-100-new-70"
            else _existing_source_persona_revision(
                persona_id=persona_id,
                cohort_id=cohort_id,
            )
        )
        profile_refs: list[dict[str, str]] = []
        actual_profiles = profiles_by_persona.get(persona_id, {})
        if set(actual_profiles) != set(CHAPTER_ORDER):
            raise RuntimeError(f"runtime profile set incomplete for {persona_id}")
        for chapter_id in CHAPTER_ORDER:
            profile = actual_profiles[chapter_id]
            if cohort_id == "modern-women-100-new-70":
                source = {
                    "sourceChapterId": chapter_id,
                    "sourceRevision": profile["revision"],
                }
            else:
                source = _existing_source_profile(
                    persona_id=persona_id,
                    cohort_id=cohort_id,
                    chapter_id=chapter_id,
                )
            profile_refs.append(
                {
                    "chapterId": chapter_id,
                    "revision": profile["revision"],
                    **source,
                }
            )
        assignments.append(
            {
                "rosterNo": roster_no,
                "personaId": persona_id,
                "personaRevision": persona["revision"],
                "genderIdentity": "WOMAN",
                "sourceCohortId": cohort_id,
                "sourcePersonaRevision": source_persona_revision,
                "profiles": profile_refs,
                "harmCategoryId": sidecar["harmCategoryId"],
                "surfaceArchetypes": sidecar["surfaceArchetypes"],
                "outerInnerPresentation": sidecar["outerInnerPresentation"],
                "toxicCoded": sidecar["toxicCoded"],
                "toxicityMode": sidecar["toxicityMode"],
                "attractionEngine": sidecar["attractionEngine"],
                "safetyBoundary": sidecar["safetyBoundary"],
                "primaryLoopId": sidecar["primaryLoopId"],
                "theoryLenses": THEORY_LENSES_BY_CATEGORY[
                    sidecar["harmCategoryId"]
                ],
            }
        )
    expected_cohorts = {
        "modern-women-10-v1": 10,
        "modern-women-20-v1": 20,
        "modern-women-100-new-70": 70,
    }
    if dict(cohort_counts) != expected_cohorts:
        raise RuntimeError(
            f"cohort counts differ: got {dict(cohort_counts)}, expected {expected_cohorts}"
        )

    return {
        "schemaVersion": "persona-portfolio-manifest-v1",
        "portfolioId": "modern-women-100-v1",
        "revision": "modern-women-100-v1-r1",
        "expectedCounts": {
            "personas": 100,
            "profilesPerPersona": 3,
            "profiles": 300,
        },
        "canonicalPins": {
            "carryoverGitCommit": _git_commit(canonical_root),
            "canonicalCodeSha256": _canonical_digest(canonical_root),
            "personaSchemaVersion": "character-persona-v5",
            "relationshipProfileSchemaVersion": "chapter-relationship-profile-v1",
        },
        "sourceCohorts": [
            {
                "id": "modern-women-10-v1",
                "expectedAssignments": 10,
                "profileSourceKind": "AUTHORING_SLOT_EXPORT",
            },
            {
                "id": "modern-women-20-v1",
                "expectedAssignments": 20,
                "profileSourceKind": "AUTHORING_SLOT_EXPORT",
            },
            {
                "id": "modern-women-100-new-70",
                "expectedAssignments": 70,
                "profileSourceKind": "DIRECT_RUNTIME_ASSET",
            },
        ],
        "harmCategoryDefinitions": [
            {"id": "choice_consent", "label": "동의와 선택 대신 정하기"},
            {"id": "emotion_meaning", "label": "감정과 의미 대신 정하기"},
            {"id": "time_contact", "label": "연락과 종료권 밀어붙이기"},
            {
                "id": "disclosure_social_role",
                "label": "사적 정보·호의·역할을 밖으로 넓히기",
            },
            {"id": "body_space_rhythm", "label": "몸·공간·속도 밀어붙이기"},
            {"id": "repair_closure", "label": "사과·예의로 관계 결론 앞지르기"},
        ],
        "surfaceArchetypeDefinitions": [
            {
                "id": "adult_social_dominance",
                "label": "일진-coded 성인 사회적 지배",
                "nonDiagnostic": True,
            },
            {
                "id": "attention_option_manipulation",
                "label": "어장관리-coded 관심·선택지 조작",
                "nonDiagnostic": True,
            },
            {
                "id": "rude_contempt",
                "label": "싸가지 없음-coded 무례·경멸",
                "nonDiagnostic": True,
            },
            {
                "id": "cold_warm_alternation",
                "label": "츤데레-coded 냉담·온기 교대",
                "nonDiagnostic": True,
            },
            {
                "id": "menhera_coded",
                "label": "멘헤라-coded 표현 표면",
                "nonDiagnostic": True,
            },
        ],
        "outerInnerPresentationDefinitions": [
            {"id": "OUTER_STRONG_INNER_SOFT", "label": "외강내유"},
            {"id": "OUTER_SOFT_INNER_STRONG", "label": "외유내강"},
            {"id": "OUTER_SOFT_INNER_SOFT", "label": "외유내유"},
            {"id": "OUTER_STRONG_INNER_STRONG", "label": "외강내강"},
        ],
        "theoryLensDefinitions": [
            {"id": "CAPS", "nonDiagnosticUse": "조건부 인과 구조"},
            {"id": "SDT", "nonDiagnosticUse": "욕구 만족·좌절 해석"},
            {"id": "IPC", "nonDiagnosticUse": "대인 agency·communion 위치 해석"},
            {
                "id": "Mentalization",
                "nonDiagnosticUse": "모호한 단서에 붙인 마음 상태 해석의 확신도",
            },
            {"id": "IER", "nonDiagnosticUse": "대인간 정서조절 기능 가설"},
            {
                "id": "Attachment",
                "nonDiagnosticUse": "관계별 근접성 조절의 제한적·낮은 신뢰도 가설",
            },
            {
                "id": "RejectionSensitivity",
                "nonDiagnosticUse": "거절 단서 기대의 좁은 appraisal 가설",
            },
            {
                "id": "DemandWithdraw",
                "nonDiagnosticUse": "요구·추격 성분과 철수 해석의 반증 검토",
            },
            {"id": "CPM", "nonDiagnosticUse": "정보 소유·공개 경계 조율"},
            {"id": "Proxemics", "nonDiagnosticUse": "거리·영역·이동 리듬 해석"},
            {
                "id": "RuptureRepair",
                "nonDiagnosticUse": "영향 인정·권리 반환·자기 비용 수습",
            },
            {"id": "Reactance", "nonDiagnosticUse": "자유 위협의 예상 영향"},
            {
                "id": "ConsentEthics",
                "nonDiagnosticUse": "심리이론과 분리된 범위별 동의·권리 guardrail",
            },
        ],
        "assignments": assignments,
    }


def _write_atomic(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--canonical-root", type=Path, default=CANONICAL_ROOT_DEFAULT)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    manifest = build(args.canonical_root.resolve())
    raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    target = ROOT / "portfolio-manifest.json"
    if args.write:
        _write_atomic(target, raw)
        print(f"wrote {target}: {len(manifest['assignments'])} assignments")
    else:
        print(
            f"dry-run: {len(manifest['assignments'])} assignments, "
            f"would write {target}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
