"""Phase 2 콘텐츠 테스트용 합성 `data/` 트리.

`data/quests/`는 Phase 3 저작이므로, Phase 2의 quest 테스트는 전부 이 tmp 트리에서 돈다.
실 자산(persona·프로필·모델 설정·챕터 자산)은 **바이트 그대로 복사**해서 digest가 저장소
정본과 같게 유지하고, 새로 만드는 quest만 `fixture-` 접두사를 붙여 실 revision과 충돌하지
않게 한다(설계 §11.3).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import KIND_DIRECTORIES
from tests.support.paths import DATA_DIR

REAL_DATA = DATA_DIR

#: locale 픽스처가 쓰는 두 번째 언어 revision 이름. 실 저작 자산(Task 7)과 겹치지 않게
#: `locale-fixture` 를 끼워 둔다.
LOCALE_FIXTURE_QUEST_REVISION = "lee-seoyeon-quest-locale-fixture-en-v1"
LOCALE_FIXTURE_PERSONA_REVISION = "lee-seoyeon-locale-fixture-en-r1"
LOCALE_FIXTURE_FRAME_REVISION = "split-frame-locale-fixture-en-v1"

#: 프롬프트 체인 fork 가 revision 이름 끝에 붙이는 꼬리. 챕터 정의·프로필·번들은
#: 챕터마다 하나씩 생기므로 ko revision 이름에 이 꼬리를 붙여 파생시킨다.
LOCALE_FIXTURE_SUFFIX = "-locale-fixture-en"

FIXTURE_QUEST_REVISION = "fixture-han-seoyun-quest-v1"
FIXTURE_CHARACTER_ID = "fixture-han-seoyun"
FIXTURE_PERSONA_REVISION = "han-seoyun-musical-r5"

COPIED_FILES: dict[str, tuple[str, ...]] = {
    "persona": ("han-seoyun-musical-r5.json",),
    "relationship_profile": (
        "han-seoyun-first-meeting-r1.json",
        "han-seoyun-first-date-r1.json",
        "han-seoyun-some-date-r1.json",
    ),
    "chapter_asset": (
        "first-meeting-cafe-v2.json",
        "first-date-musical-v1.json",
        "some-date-yajang-v1.json",
    ),
    "activity": ("musical-v1.json",),
    "chapter_definition": ("first-date-musical-v5.json",),
    "split_prompt_bundle": ("first-date-musical-r5-v5.json",),
    "model_config": ("dialogue-gemini-3-6-flash-minimal-v1.json",),
    # Both frames: the pinned v2 bundle names `split-frame-r5-v2` explicitly, and
    # `split-frame-r5-v1` stays the implicit frame for tests that downgrade that
    # bundle to the v1 schema.
    "prompt_frame": ("split-frame-r5-v1.json", "split-frame-r5-v2.json"),
}

FIXTURE_DEFINITION_COUNT = sum(len(names) for names in COPIED_FILES.values()) + 1
"""`build_fixture_data_tree`가 만드는 전체 definition 개수(COPIED_FILES 각 kind + quest 1개).

새 kind가 COPIED_FILES에 추가될 때마다 이 값이 함께 움직이므로, publish/verify 개수를
검증하는 테스트는 리터럴 대신 이 상수를 참조한다.
"""

FIXTURE_QUEST_PAYLOAD: dict[str, object] = {
    "schemaVersion": "character-quest-v1",
    "questRevision": FIXTURE_QUEST_REVISION,
    "characterId": FIXTURE_CHARACTER_ID,
    "display": {"name": "한서윤", "tagline": "뮤지컬을 좋아하는 회사원", "order": 1},
    "personaRevision": FIXTURE_PERSONA_REVISION,
    "chapters": [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "han-seoyun-first-meeting-r1"},
        {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "han-seoyun-first-date-r1"},
        {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "han-seoyun-some-date-r1"},
    ],
}


def build_fixture_data_tree(root: Path, *, quest: dict[str, object] | None = None) -> Path:
    """`root/data`에 5개 kind 디렉토리를 만들고 픽스처 트리를 채운 뒤 그 경로를 돌려준다."""

    data_dir = root / "data"
    for kind, names in COPIED_FILES.items():
        target = data_dir / KIND_DIRECTORIES[kind]
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            shutil.copyfile(REAL_DATA / KIND_DIRECTORIES[kind] / name, target / name)
    quests = data_dir / KIND_DIRECTORIES["quest"]
    quests.mkdir(parents=True, exist_ok=True)
    payload = FIXTURE_QUEST_PAYLOAD if quest is None else quest
    revision = payload["questRevision"]
    assert isinstance(revision, str)
    write_json(quests / f"{revision}.json", payload)
    return data_dir


def write_json(path: Path, payload: object) -> None:
    """publish의 인코딩 규칙(BOM 없음·LF·NUL 없음)을 만족하는 저작 형식으로 쓴다."""

    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fork(payload: dict[str, Any], revision_field: str, revision: str) -> dict[str, Any]:
    forked = deepcopy(payload)
    forked[revision_field] = revision
    return forked


def _localize_prompt_chain(
    data_dir: Path,
    quest: dict[str, Any],
    *,
    runtime_overrides: Mapping[str, object] | None,
) -> None:
    """quest 의 각 챕터가 가리키는 프로필·번들·프레임·챕터 정의를 fork 한다.

    콘텐츠 존재 게이트는 비-ko membership 이 chapter/persona/relationship_profile/
    split_prompt_bundle/prompt_frame revision 중 **하나라도** ko 와 같으면 거절한다.
    그래서 발행까지 가는 픽스처는 quest·persona 만이 아니라 이 체인 전체를 저작한
    트리여야 한다. frame 은 한 locale 안에서 하나여야 하므로(loader 의 active pack
    검사) 챕터들이 같은 fork 를 공유한다.
    """

    definitions = data_dir / KIND_DIRECTORIES["chapter_definition"]
    bundles = data_dir / KIND_DIRECTORIES["split_prompt_bundle"]
    frames = data_dir / KIND_DIRECTORIES["prompt_frame"]
    profiles = data_dir / KIND_DIRECTORIES["relationship_profile"]

    first = _read_json(definitions / f"{quest['chapters'][0]['chapterRevision']}.json")
    ko_frame_revision = _read_json(bundles / f"{first['splitPromptBundleRevision']}.json")[
        "frameRevision"
    ]
    write_json(
        frames / f"{LOCALE_FIXTURE_FRAME_REVISION}.json",
        _fork(
            _read_json(frames / f"{ko_frame_revision}.json"),
            "promptFrameRevision",
            LOCALE_FIXTURE_FRAME_REVISION,
        ),
    )
    for index, binding in enumerate(quest["chapters"]):
        profile_revision = f"{binding['profileRevision']}{LOCALE_FIXTURE_SUFFIX}"
        write_json(
            profiles / f"{profile_revision}.json",
            _fork(
                _read_json(profiles / f"{binding['profileRevision']}.json"),
                "revision",
                profile_revision,
            ),
        )
        definition = _read_json(definitions / f"{binding['chapterRevision']}.json")
        bundle_revision = f"{definition['splitPromptBundleRevision']}{LOCALE_FIXTURE_SUFFIX}"
        bundle = _fork(
            _read_json(bundles / f"{definition['splitPromptBundleRevision']}.json"),
            "splitPromptBundleRevision",
            bundle_revision,
        )
        bundle["frameRevision"] = LOCALE_FIXTURE_FRAME_REVISION
        write_json(bundles / f"{bundle_revision}.json", bundle)
        chapter_revision = f"{binding['chapterRevision']}{LOCALE_FIXTURE_SUFFIX}"
        forked = _fork(definition, "chapterRevision", chapter_revision)
        forked["splitPromptBundleRevision"] = bundle_revision
        if index == 0 and runtime_overrides:
            forked["runtime"] = {**forked["runtime"], **runtime_overrides}
        write_json(definitions / f"{chapter_revision}.json", forked)
        binding["profileRevision"] = profile_revision
        binding["chapterRevision"] = chapter_revision


def _drop_free_chat_chapters(data_dir: Path, quest: dict[str, Any]) -> None:
    """gate 가 없는 뒤따르는 챕터(자유 통화)를 quest 에서 떼어낸다.

    완전성 게이트가 보는 상태를 만든다 — 한 캐릭터의 FREE_CHAT 만 그 언어가 없으면
    챕터별 locale 집합이 섞이므로 부분 발행이라 거절해야 한다.
    """

    definitions = data_dir / KIND_DIRECTORIES["chapter_definition"]
    quest["chapters"] = [
        binding
        for binding in quest["chapters"]
        if _read_json(definitions / f"{binding['chapterRevision']}.json")["runtime"].get("gate")
        is not None
    ]


def build_multi_locale_tree(
    root: Path,
    *,
    locale: str = "en",
    authored: bool = True,
    localized_prompt_chain: bool = False,
    share_persona: bool = False,
    drop_free_chat: bool = False,
    drop_all_chapters: bool = False,
    runtime_overrides: Mapping[str, object] | None = None,
) -> Path:
    """ko 실트리를 복사해 두 번째 locale quest pointer 하나를 얹은 v2 manifest 트리.

    authored=True는 그 언어의 quest·persona revision을 새로 저작한 매니페스트다 —
    quest revision이 갈리면 챕터 aggregate revision이, persona revision이 갈리면
    캐릭터 aggregate revision이 locale마다 달라진다. persona가 캐릭터 버전 payload에
    실리므로, 이 갈림이 곧 "en run이 en persona를 읽는다"의 저작 쪽 전제다.
    실제 en 자산 저작은 Task 7이고 여기서는 tmp 트리만 만든다.

    authored=False는 그 저작을 빼먹은 매니페스트다 — 두 번째 locale pointer가 ko
    revision을 그대로 가리켜서 membership만 생기고 내용은 ko다.

    나머지 knob 은 publish 게이트가 판정할 상태를 하나씩 만든다:

    - localized_prompt_chain: 프로필·번들·프레임·챕터 정의까지 fork 한다. 콘텐츠 존재
      게이트를 통과하는 유일한 모양이라 발행까지 가는 테스트는 전부 이걸 쓴다.
    - share_persona: 그 체인은 저작하고 persona 만 ko 를 그대로 쓴다. character
      revision 은 quest revision 때문에 갈리지만 persona 본문은 한국어로 남는 구멍이다.
    - drop_free_chat: 그 언어 quest 에서 FREE_CHAT 챕터를 뺀다(완전성 게이트).
    - drop_all_chapters: 그 언어 quest 를 챕터 없이 둔다. quest pointer 만으로 캐릭터
      membership 은 생기고 챕터 membership 은 하나도 안 생긴다 — 챕터끼리 대조하는
      완전성 게이트가 못 보는 모양이라 캐릭터 축·챕터 축 대조가 필요하다.
    - runtime_overrides: 그 언어 첫 챕터 정의의 `runtime` 블록에 덮어쓸 값. 구조
      동일성 게이트가 보는 블록을 갈라 놓는다.
    """

    from tests.support.active_content import active_quest_revision
    from tests.support.content import ACTIVE_CHARACTER_UID

    data_dir = root / "data"
    shutil.copytree(REAL_DATA, data_dir)
    from tests.support.pointer_manifest import materialize_ko_v1

    materialize_ko_v1(data_dir)
    ko_revision = active_quest_revision(ACTIVE_CHARACTER_UID)
    quest_path = data_dir / KIND_DIRECTORIES["quest"] / f"{ko_revision}.json"
    localized_revision = ko_revision
    if authored:
        payload = _read_json(quest_path)
        if not share_persona:
            persona_dir = data_dir / KIND_DIRECTORIES["persona"]
            persona = _read_json(persona_dir / f"{payload['personaRevision']}.json")
            persona["revision"] = LOCALE_FIXTURE_PERSONA_REVISION
            persona["displayName"] = f"{persona['displayName']} ({locale})"
            write_json(persona_dir / f"{LOCALE_FIXTURE_PERSONA_REVISION}.json", persona)
            payload["personaRevision"] = LOCALE_FIXTURE_PERSONA_REVISION
        if localized_prompt_chain:
            _localize_prompt_chain(data_dir, payload, runtime_overrides=runtime_overrides)
        if drop_free_chat:
            _drop_free_chat_chapters(data_dir, payload)
        if drop_all_chapters:
            payload["chapters"] = []
        payload["questRevision"] = LOCALE_FIXTURE_QUEST_REVISION
        localized_revision = LOCALE_FIXTURE_QUEST_REVISION
        write_json(
            data_dir / KIND_DIRECTORIES["quest"] / f"{LOCALE_FIXTURE_QUEST_REVISION}.json",
            payload,
        )
    pointers_dir = data_dir / "pointers"
    v1 = json.loads((pointers_dir / "content-pointers-v1.json").read_text(encoding="utf-8"))
    entries = [{**entry, "locale": "ko"} for entry in v1["pointers"]]
    entries.append(
        {
            "kind": "quest",
            "key": str(ACTIVE_CHARACTER_UID),
            "state": "ACTIVE",
            "revision": localized_revision,
            "locale": locale,
        }
    )
    write_json(
        pointers_dir / "content-pointers-v2.json",
        {"schemaVersion": "content-pointer-manifest-v2", "pointers": entries},
    )
    (pointers_dir / "content-pointers-v1.json").unlink()
    return data_dir
