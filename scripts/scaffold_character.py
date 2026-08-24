"""r5-templates → data/ 캐릭터 팩 스캐폴드 (창작 마커 유지).

    uv run python scripts/scaffold_character.py --character-id kim-example --prefix KIM

11개 저작 자산 + 캐릭터 전용 prompt bundle 3개를 캐릭터 소유 revision으로 스탬프한다.

핵심 계약 두 가지:

1. **창작 마커는 그대로 남는다.** [교체 필수]/replace_ 마커는 저작이 끝날 때까지
   유지되고, pack-validate와 publish의 placeholder 거부가 미저작 팩의 서빙을
   기계적으로 차단한다. 스캐폴드는 ID·revision·참조만 채운다.
2. **포인터는 건드리지 않는다.** 저작 완료 → pack-validate 통과 후에 사람이
   명시적으로 ACTIVE 포인터를 추가한다. 스캐폴드가 곧 서빙이 되면 안 된다.

공유 prompt bundle은 캐릭터 전용 revision으로 복제해 지목한다 — 두 quest가 한
bundle을 공유하면 frame bump 재발급이 같은 파일을 두 번 만들려다 충돌한다
(2026-08-25 문해원 편입에서 확인된 실패 모드).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "docs" / "character-authoring" / "r5-templates"

_SLOTS = ("first-meeting", "first-date", "some-date")


class ScaffoldError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ScaffoldPlan:
    character_id: str
    prefix: str
    persona_revision: str
    quest_revision: str
    chapter_ids: tuple[str, str, str]
    profile_revisions: tuple[str, str, str]
    definition_revisions: tuple[str, str, str]
    asset_revisions: tuple[str, str, str]
    bundle_revisions: tuple[str, str, str]


def plan_for(character_id: str, prefix: str) -> ScaffoldPlan:
    if not character_id or not prefix:
        raise ScaffoldError("--character-id and --prefix must not be empty")
    if prefix != prefix.upper():
        raise ScaffoldError("--prefix must be upper case (chapterId namespace)")
    return ScaffoldPlan(
        character_id=character_id,
        prefix=prefix,
        persona_revision=f"{character_id}-r1",
        quest_revision=f"{character_id}-quest-v1",
        chapter_ids=(
            f"{prefix}_FIRST_MEETING",
            f"{prefix}_FIRST_DATE",
            f"{prefix}_SOME_DATE",
        ),
        profile_revisions=tuple(f"{character_id}-{slot}-r1" for slot in _SLOTS),
        definition_revisions=tuple(f"{character_id}-{slot}-v1" for slot in _SLOTS),
        asset_revisions=tuple(f"{character_id}-{slot}-context-v1" for slot in _SLOTS),
        bundle_revisions=tuple(f"{character_id}-{slot}-bundle-r1" for slot in _SLOTS),
    )


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ScaffoldError(f"expected a JSON object: {path}")
    return payload


def _template(relative: str) -> dict[str, Any]:
    return _read_json(TEMPLATES / relative)


def scaffold_character_pack(data_dir: Path, plan: ScaffoldPlan) -> tuple[Path, ...]:
    """Stamp the 14 files. Refuses to overwrite anything that already exists."""

    writes: list[tuple[Path, dict[str, Any]]] = []

    persona = _template("personas/authoring-template-r1.json")
    persona["personaId"] = plan.character_id
    persona["revision"] = plan.persona_revision
    writes.append((data_dir / "personas" / f"{plan.persona_revision}.json", persona))

    for index in range(3):
        n = index + 1

        profile = _template(f"relationship-profiles/authoring-template-chapter-{n}-r1.json")
        profile["profileId"] = plan.profile_revisions[index]
        profile["revision"] = plan.profile_revisions[index]
        profile["personaId"] = plan.character_id
        profile["chapterId"] = plan.chapter_ids[index]
        writes.append(
            (
                data_dir / "relationship_profiles" / f"{plan.profile_revisions[index]}.json",
                profile,
            )
        )

        asset = _template(f"chapters/authoring-template-chapter-{n}-r1.json")
        asset["chapterAssetId"] = plan.asset_revisions[index]
        asset["chapterId"] = plan.chapter_ids[index]
        writes.append(
            (data_dir / "chapters" / f"{plan.asset_revisions[index]}.json", asset)
        )

        definition = _template(f"chapter-definitions/authoring-template-chapter-{n}-r1.json")
        definition["chapterRevision"] = plan.definition_revisions[index]
        definition["chapterId"] = plan.chapter_ids[index]
        definition["scene"]["chapterAssetRevision"] = plan.asset_revisions[index]
        shared_bundle_revision = definition["splitPromptBundleRevision"]
        definition["splitPromptBundleRevision"] = plan.bundle_revisions[index]
        writes.append(
            (
                data_dir / "chapter_definitions" / f"{plan.definition_revisions[index]}.json",
                definition,
            )
        )

        bundle = copy.deepcopy(
            _read_json(data_dir / "split_prompt_bundles" / f"{shared_bundle_revision}.json")
        )
        bundle["splitPromptBundleRevision"] = plan.bundle_revisions[index]
        writes.append(
            (
                data_dir / "split_prompt_bundles" / f"{plan.bundle_revisions[index]}.json",
                bundle,
            )
        )

    quest = _template("quests/authoring-template-r1.json")
    quest["questRevision"] = plan.quest_revision
    quest["characterId"] = plan.character_id
    quest["personaRevision"] = plan.persona_revision
    for index, binding in enumerate(quest["chapters"]):
        binding["chapterId"] = plan.chapter_ids[index]
        binding["chapterRevision"] = plan.definition_revisions[index]
        binding["profileRevision"] = plan.profile_revisions[index]
    writes.append((data_dir / "quests" / f"{plan.quest_revision}.json", quest))

    existing = [path for path, _ in writes if path.exists()]
    if existing:
        raise ScaffoldError(
            "refusing to overwrite existing definitions: "
            + ", ".join(str(p.relative_to(data_dir)) for p in existing)
        )
    for path, payload in writes:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return tuple(path for path, _ in writes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--character-id", required=True, help="예: kim-example")
    parser.add_argument("--prefix", required=True, help="chapterId 접두어 (예: KIM)")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args(argv)
    try:
        plan = plan_for(args.character_id, args.prefix)
        written = scaffold_character_pack(args.data_dir, plan)
    except ScaffoldError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for path in written:
        print(f"wrote {path.relative_to(args.data_dir.parent)}")
    print()
    print("다음 순서:")
    print("1. [교체 필수]/replace_ 마커를 전부 저작한다 (persona → profile → scene 순).")
    print(f"2. pack-validate로 닫힌 검증을 돌린다: --quest {plan.quest_revision}")
    print("3. 통과하면 data/pointers/content-pointers-v1.json에 ACTIVE quest 포인터를 추가한다.")
    print("4. scripts/freeze_served_wire.py 재생성 + 로스터 테스트 갱신 후 publish한다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
