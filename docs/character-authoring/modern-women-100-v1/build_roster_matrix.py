#!/usr/bin/env python3
"""Build the readable 100-person roster from the validated portfolio manifest."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parent
EXPECTED_PERSONAS: Final = 100


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read(path: Path) -> Any:
    return json.loads(path.read_text(), object_pairs_hook=_unique_object)


def _escape(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def _definition_map(values: Any, *, label_key: str = "label") -> dict[str, str]:
    if not isinstance(values, list):
        raise RuntimeError("definition collection must be an array")
    result: dict[str, str] = {}
    for definition in values:
        if not isinstance(definition, dict):
            raise RuntimeError("definition must be an object")
        identifier = definition.get("id")
        label = definition.get(label_key)
        if not isinstance(identifier, str) or not isinstance(label, str):
            raise RuntimeError("definition id and label must be strings")
        if identifier in result:
            raise RuntimeError(f"duplicate definition id: {identifier}")
        result[identifier] = label
    return result


def _load_personas(root: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for path in sorted((root / "personas").glob("*.json")):
        payload = _read(path)
        if not isinstance(payload, dict):
            raise RuntimeError(f"persona root must be an object: {path}")
        persona_id = payload.get("personaId")
        if not isinstance(persona_id, str) or not persona_id:
            raise RuntimeError(f"personaId must be nonblank: {path}")
        if persona_id in result:
            raise RuntimeError(f"duplicate personaId: {persona_id}")
        result[persona_id] = payload
    return result


def build(root: Path) -> str:
    manifest_path = root / "portfolio-manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"portfolio manifest is missing: {manifest_path}")
    manifest = _read(manifest_path)
    if not isinstance(manifest, dict):
        raise RuntimeError("manifest root must be an object")
    assignments = manifest.get("assignments")
    if not isinstance(assignments, list) or len(assignments) != EXPECTED_PERSONAS:
        raise RuntimeError(
            f"expected {EXPECTED_PERSONAS} manifest assignments, "
            f"got {len(assignments) if isinstance(assignments, list) else 'non-array'}"
        )

    categories = _definition_map(manifest.get("harmCategoryDefinitions"))
    archetypes = _definition_map(manifest.get("surfaceArchetypeDefinitions"))
    presentations = _definition_map(
        manifest.get("outerInnerPresentationDefinitions")
    )
    personas = _load_personas(root)
    assignment_ids = [assignment.get("personaId") for assignment in assignments]
    if set(assignment_ids) != set(personas):
        raise RuntimeError("manifest persona set differs from persona assets")

    ordered = sorted(assignments, key=lambda item: item["rosterNo"])
    if [item["rosterNo"] for item in ordered] != list(
        range(1, EXPECTED_PERSONAS + 1)
    ):
        raise RuntimeError("rosterNo must be exactly 1..100")

    category_members: dict[str, list[str]] = defaultdict(list)
    category_counts: Counter[str] = Counter()
    presentation_counts: Counter[str] = Counter()
    toxic_count = 0
    rows: list[str] = []
    for assignment in ordered:
        persona_id = assignment["personaId"]
        persona = personas[persona_id]
        identity = persona["identity"]
        category_id = assignment["harmCategoryId"]
        presentation_id = assignment["outerInnerPresentation"]
        surface_ids = assignment["surfaceArchetypes"]
        surface_labels = [archetypes[item] for item in surface_ids]
        toxic = assignment["toxicCoded"]
        if toxic:
            toxic_count += 1
        category_counts[category_id] += 1
        presentation_counts[presentation_id] += 1
        category_members[category_id].append(persona["displayName"])
        mode = assignment["toxicityMode"]
        safety = assignment["safetyBoundary"]
        rows.append(
            "| {no} | `{pid}` | {name} | {age} | {job} | {category} | "
            "{presentation} | {surface} | {failure} | {repair} |".format(
                no=assignment["rosterNo"],
                pid=_escape(persona_id),
                name=_escape(persona["displayName"]),
                age=identity["age"],
                job=_escape(identity["occupation"]),
                category=_escape(categories[category_id]),
                presentation=_escape(presentations[presentation_id]),
                surface=_escape(" · ".join(surface_labels) if surface_labels else "—"),
                failure=_escape(mode["observableChoice"]),
                repair=_escape(
                    f"{safety['returnedRight']} / 비용: {safety['paidCost']}"
                ),
            )
        )

    category_summary = " / ".join(
        f"{categories[key]} {category_counts[key]}명" for key in categories
    )
    presentation_summary = " / ".join(
        f"{presentations[key]} {presentation_counts[key]}명"
        for key in presentations
    )
    introduction = (
        "이 표는 `portfolio-manifest.json`과 실제 PersonaSpecV5 identity에서 생성한 "
        "검토용 색인이다. 범주·독자용 표면 인상·외강/외유 × 내강/내유는 비진단적 "
        "저작 보조 정보이며 고정 페르소나의 원인이나 실제 사람의 유형을 뜻하지 "
        "않는다."
    )
    roster_header = (
        "| # | personaId | 이름 | 나이 | 직업 | 쉬운 범주 | 표현 사분면 | "
        "독자용 표면 | 압력 아래 대표 실패 | 반환 권리·자기 비용 |"
    )
    lines = [
        "# Modern Women 100 — roster 및 쉬운 범주 매트릭스",
        "",
        introduction,
        "",
        "## 한눈에 보기",
        "",
        f"- 인물: {len(ordered)}명",
        f"- 톡식 표면 포함: {toxic_count}명",
        f"- 범주 분포: {category_summary}",
        f"- 표현 사분면: {presentation_summary}",
        "",
        "## 범주별 묶음",
        "",
    ]
    for category_id, label in categories.items():
        members = " · ".join(category_members[category_id])
        lines.extend(
            [
                f"### {label} — {category_counts[category_id]}명",
                "",
                members,
                "",
            ]
        )
    lines.extend(
        [
            "## 100명 전체",
            "",
            roster_header,
            "|---:|---|---|---:|---|---|---|---|---|---|",
            *rows,
            "",
            "## 읽는 법",
            "",
            "- 쉬운 범주는 실제로 손상되는 권리·행동 영역을 찾기 위한 색인이다.",
            "- 독자용 표면 인상은 캐릭터를 빠르게 알아보게 하는 표현이지 진단이나 면책이 아니다.",
            "- 대표 실패와 수습의 정본 근거는 각 persona의 `primaryLoopId`와 BehaviorLoop 필드다.",
            "- 어떤 이론·표면·범주보다 ConsentEthics와 `forbiddenShortcut`이 우선한다.",
            "",
        ]
    )
    return "\n".join(lines)


def _write_atomic(path: Path, content: str) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as handle:
            handle.write(content)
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
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    content = build(root)
    target = root / "roster-and-category-matrix.md"
    if args.write:
        _write_atomic(target, content)
        print(f"wrote {target}")
    else:
        print(f"dry-run: would write {target} ({len(content.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
