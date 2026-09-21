from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import (
    KIND_DIRECTORIES,
    FileContentSource,
)
from relationship_quest_chat.ports.content_registry import (
    CONTENT_KINDS,
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)
from tests.support.content import (
    ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
)
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID
from tests.support.paths import DATA_DIR

DATA = DATA_DIR


@pytest.fixture()
def source() -> FileContentSource:
    return FileContentSource(DATA)


def test_directory_map_covers_every_content_kind() -> None:
    assert set(KIND_DIRECTORIES) == set(CONTENT_KINDS)
    assert KIND_DIRECTORIES["chapter_asset"] == "chapters"
    assert KIND_DIRECTORIES["model_config"] == "models"


def test_raw_returns_the_payload_and_the_file_byte_digest(source: FileContentSource) -> None:
    payload, digest = source.raw("persona", "han-seoyun-musical-r5")

    assert payload["personaId"] == "han-seoyun-musical"
    expected = hashlib.sha256((DATA / "personas" / "han-seoyun-musical-r5.json").read_bytes())
    assert digest == expected.hexdigest()
    assert digest == "09c6a3dcadb7d333efa89fed63298788c52c32ed259259eb2a29d203eaf4e386"


def test_chapter_assets_are_addressed_by_chapter_asset_id_not_filename(
    source: FileContentSource,
) -> None:
    # `first-meeting-cafe-v2.json` → chapterAssetId `first-meeting-cafe-context-v2` (설계 §5.3)
    payload, digest = source.raw("chapter_asset", "first-meeting-cafe-context-v2")

    assert payload["chapterId"] == "FIRST_MEETING_CAFE"
    assert (
        digest
        == hashlib.sha256(
            (DATA / "chapters" / "first-meeting-cafe-v2.json").read_bytes()
        ).hexdigest()
    )


def test_unknown_revision_raises(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentRevision, match="han-seoyun-musical-r99"):
        source.raw("persona", "han-seoyun-musical-r99")


def test_retired_legacy_chapter_asset_pointer_is_not_resolved(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentPointer, match="SOME_DATE_YAJANG"):
        source.pointer("chapter_asset", "SOME_DATE_YAJANG")


def test_list_pointers_is_sorted_by_key(source: FileContentSource) -> None:
    assert source.list_pointers("chapter_asset") == ()


def test_quest_pointers_come_from_the_authored_tree(source: FileContentSource) -> None:
    """`data/quests/`가 생긴 뒤에는 pointer가 실제 두 캐릭터를 가리킨다(설계 §7.2-4c).

    `source.list_pointers`가 시험 대상이므로 리터럴을 박는 대신 manifest 원문을 독립적으로
    다시 읽어 비교한다 — 다음 pointer 이동이 이 테스트를 다시 건드리지 않아도 된다.
    """

    manifest = json.loads(
        (DATA / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    expected = tuple(
        sorted(
            (item["key"], item["revision"])
            for item in manifest["pointers"]
            if item["kind"] == "quest" and item["state"] == "ACTIVE"
        )
    )
    assert [key for key, _ in expected] == [
        str(OTHER_ACTIVE_CHARACTER_UID),
        str(PARK_SERA_CHARACTER_UID),
        str(HAN_SOMIN_CHARACTER_UID),
        str(ACTIVE_CHARACTER_UID),
        str(SEO_JIAN_CHARACTER_UID),
    ]
    assert source.list_pointers("quest") == expected


def test_unknown_pointer_raises(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentPointer, match="NOPE_CHAPTER"):
        source.pointer("chapter_asset", "NOPE_CHAPTER")


def test_kinds_without_pointers_are_rejected(source: FileContentSource) -> None:
    with pytest.raises(ContentSourceError, match="has no pointers"):
        source.pointer("persona", "han-seoyun-musical-r5")


def test_unknown_kind_is_rejected(source: FileContentSource) -> None:
    with pytest.raises(ContentSourceError, match="unknown content kind"):
        source.raw("evaluator", "whatever")


def test_duplicate_pointer_keys_are_rejected(tmp_path: Path) -> None:
    chapters = tmp_path / "chapters"
    chapters.mkdir()
    for name, asset_id in (("a.json", "asset-a"), ("b.json", "asset-b")):
        (chapters / name).write_text(
            f'{{"chapterAssetId": "{asset_id}", "chapterId": "DUPE", "sceneFacts": [], '
            '"relationshipCanon": [], "activityCandidates": []}',
            encoding="utf-8",
        )

    with pytest.raises(ContentSourceError, match="matches multiple definitions"):
        FileContentSource(tmp_path).list_pointers("chapter_asset")


def test_v4_quest_without_a_manifest_uses_character_uid_as_its_pointer_key(
    tmp_path: Path,
) -> None:
    quests = tmp_path / "quests"
    quests.mkdir()
    (quests / "fixture-v4.json").write_text(
        json.dumps(
            {
                "schemaVersion": "character-quest-v4",
                "questRevision": "fixture-v4",
                "characterUid": "30000000-0000-4000-8000-000000000001",
            }
        ),
        encoding="utf-8",
    )

    assert FileContentSource(tmp_path).list_pointers("quest") == (
        ("30000000-0000-4000-8000-000000000001", "fixture-v4"),
    )


def _write_manifest(tmp_path: Path, name: str, payload: dict) -> None:
    pointers = tmp_path / "pointers"
    pointers.mkdir(parents=True, exist_ok=True)
    (pointers / name).write_text(json.dumps(payload), encoding="utf-8")


_KO_QUEST = "40000000-0000-4000-8000-000000000001"
_JA_QUEST = "40000000-0000-4000-8000-000000000002"


def test_v2_manifest_pointers_are_filtered_by_locale(tmp_path: Path) -> None:
    _write_manifest(
        tmp_path,
        "content-pointers-v2.json",
        {
            "schemaVersion": "content-pointer-manifest-v2",
            "pointers": [
                {
                    "kind": "quest",
                    "key": _KO_QUEST,
                    "locale": "ko",
                    "state": "ACTIVE",
                    "revision": "fixture-quest-v1",
                },
                {
                    "kind": "quest",
                    "key": _KO_QUEST,
                    "locale": "ja",
                    "state": "ACTIVE",
                    "revision": "fixture-quest-ja-v1",
                },
                {
                    "kind": "quest",
                    "key": _JA_QUEST,
                    "locale": "ja",
                    "state": "ACTIVE",
                    "revision": "fixture-other-quest-ja-v1",
                },
            ],
        },
    )
    source = FileContentSource(tmp_path)

    assert source.list_pointers("quest") == ((_KO_QUEST, "fixture-quest-v1"),)
    assert source.list_pointers("quest", locale="ja") == (
        (_KO_QUEST, "fixture-quest-ja-v1"),
        (_JA_QUEST, "fixture-other-quest-ja-v1"),
    )
    assert source.list_pointers("quest", locale="en") == ()
    assert source.pointer("quest", _KO_QUEST, locale="ja") == "fixture-quest-ja-v1"


def test_v1_manifest_pointers_answer_only_the_default_locale(tmp_path: Path) -> None:
    _write_manifest(
        tmp_path,
        "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": _KO_QUEST,
                    "state": "ACTIVE",
                    "revision": "fixture-quest-v1",
                }
            ],
        },
    )
    source = FileContentSource(tmp_path)

    assert source.list_pointers("quest") == ((_KO_QUEST, "fixture-quest-v1"),)
    assert source.list_pointers("quest", locale="ja") == ()


def test_two_pointer_manifest_versions_are_rejected(tmp_path: Path) -> None:
    entry = {
        "kind": "quest",
        "key": _KO_QUEST,
        "state": "ACTIVE",
        "revision": "fixture-quest-v1",
    }
    _write_manifest(
        tmp_path,
        "content-pointers-v1.json",
        {"schemaVersion": "content-pointer-manifest-v1", "pointers": [entry]},
    )
    _write_manifest(
        tmp_path,
        "content-pointers-v2.json",
        {
            "schemaVersion": "content-pointer-manifest-v2",
            "pointers": [{**entry, "locale": "ko"}],
        },
    )

    with pytest.raises(ContentSourceError, match="two pointer manifests"):
        FileContentSource(tmp_path).list_pointers("quest")


def test_directory_scan_answers_only_the_default_locale(tmp_path: Path) -> None:
    quests = tmp_path / "quests"
    quests.mkdir()
    (quests / "fixture-v4.json").write_text(
        json.dumps(
            {
                "schemaVersion": "character-quest-v4",
                "questRevision": "fixture-v4",
                "characterUid": _KO_QUEST,
            }
        ),
        encoding="utf-8",
    )

    assert FileContentSource(tmp_path).list_pointers("quest", locale="ja") == ()


@pytest.mark.parametrize(
    "locale",
    [None, "", "xx-INVALID!", "KO", 7],
    ids=["missing", "empty", "malformed", "uppercase", "not-a-string"],
)
def test_v2_manifest_entry_without_a_valid_locale_is_rejected(tmp_path: Path, locale) -> None:
    """로더가 거절하는 입력은 이쪽도 거절해야 한다 — 조용히 건너뛰면 두 reader가 갈라진다."""

    entry = {
        "kind": "quest",
        "key": _KO_QUEST,
        "state": "ACTIVE",
        "revision": "fixture-quest-v1",
    }
    if locale is not None:
        entry["locale"] = locale
    _write_manifest(
        tmp_path,
        "content-pointers-v2.json",
        {"schemaVersion": "content-pointer-manifest-v2", "pointers": [entry]},
    )

    with pytest.raises(ContentSourceError, match="locale"):
        FileContentSource(tmp_path).list_pointers("quest")
