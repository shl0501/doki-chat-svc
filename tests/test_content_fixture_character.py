"""§12.4-2 — 합성 픽스처 캐릭터가 **코드 한 줄 고치지 않고** 카탈로그에 등장하고 run까지 만든다.

이 파일이 증명하려는 명제는 하나다: 캐릭터 추가가 코드 변경이 아니라 콘텐츠 릴리스다.
그래서 픽스처는 저장소 `data/`에 넣지 않고 `tmp_path`에 저작해 테스트 DB에만 발행하며
(§11.3), revision에 `fixture-` 접두사를 붙여 실 자산과 네임스페이스를 분리한다.
기존 챕터 모듈 3개는 그대로 쓴다(D8: 신규 챕터 저작은 범위 밖).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresSplitRunRepository,
)
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content.resolvers import list_quests, resolve_quest
from relationship_quest_chat.poc_api.generation import PocPipelineFactory, PocRoleClients
from relationship_quest_chat.poc_api.service import PocRunStore

REPO = Path(__file__).resolve().parents[1]

FIXTURE_CHARACTER_ID = "fixture-yun-harin"
FIXTURE_PERSONA_ID = "fixture-yun-harin"
FIXTURE_PERSONA_REVISION = "fixture-yun-harin-r5"
FIXTURE_QUEST_REVISION = "fixture-yun-harin-quest-v1"
FIXTURE_CHAPTERS = (
    ("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r1"),
    ("FIRST_DATE_MUSICAL", "han-seoyun-first-date-r1"),
    ("SOME_DATE_YAJANG", "han-seoyun-some-date-r1"),
)


class _NeverCalledAuthorClient:
    """카탈로그 조회와 run 생성은 provider를 부르지 않는다 — 부르면 그 자리에서 실패한다."""

    def complete_structured(self, request):  # noqa: ANN001 - 테스트 더블
        raise AssertionError(f"provider called: {request.operation_name}")


def _never_called_clients() -> PocRoleClients:
    client = _NeverCalledAuthorClient()
    return PocRoleClients(dialogue=client, assessor=client, final=client)


def _write_json(path: Path, payload: dict) -> None:
    """§5.2의 인코딩 규칙(BOM 없는 UTF-8, LF, NUL 없음)을 지켜 저작한다."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _author_fixture_tree(root: Path) -> Path:
    """quest 1 + persona 1 + relationship profile 3을 담은 publish 입력 트리."""

    data_dir = root / "fixture-data"
    for kind_dir in ("personas", "relationship_profiles", "quests", "chapters", "models"):
        (data_dir / kind_dir).mkdir(parents=True, exist_ok=True)

    # persona는 실 r5를 복제해 식별자만 바꾼다 — loop id 집합이 그대로라 프로필의
    # `enabledLoopRefs`가 계속 유효하고, 이 테스트가 검증하려는 건 persona 저작이
    # 아니라 "연결"이기 때문이다.
    persona = json.loads(
        (REPO / "data" / "personas" / "han-seoyun-musical-r5.json").read_text(
            encoding="utf-8"
        )
    )
    persona["personaId"] = FIXTURE_PERSONA_ID
    persona["revision"] = FIXTURE_PERSONA_REVISION
    persona["displayName"] = "윤하린"
    _write_json(data_dir / "personas" / f"{FIXTURE_PERSONA_REVISION}.json", persona)

    bindings = []
    for chapter_id, source_revision in FIXTURE_CHAPTERS:
        profile = json.loads(
            (
                REPO / "data" / "relationship_profiles" / f"{source_revision}.json"
            ).read_text(encoding="utf-8")
        )
        revision = f"fixture-yun-harin-{chapter_id.lower()}-r1"
        profile["profileId"] = revision.removesuffix("-r1")
        profile["revision"] = revision
        profile["personaId"] = FIXTURE_PERSONA_ID
        _write_json(
            data_dir / "relationship_profiles" / f"{revision}.json", profile
        )
        bindings.append({"chapterId": chapter_id, "profileRevision": revision})

    _write_json(
        data_dir / "quests" / f"{FIXTURE_QUEST_REVISION}.json",
        {
            "schemaVersion": "character-quest-v1",
            "questRevision": FIXTURE_QUEST_REVISION,
            "characterId": FIXTURE_CHARACTER_ID,
            "display": {
                "name": "윤하린",
                "tagline": "픽스처 전용 합성 캐릭터",
                # 실 캐릭터(1, 2) 뒤에 결정론적으로 붙는다.
                "order": 99,
            },
            "personaRevision": FIXTURE_PERSONA_REVISION,
            "chapters": bindings,
        },
    )
    return data_dir


@pytest.mark.pg
def test_fixture_character_is_not_in_the_repository_tree() -> None:
    """전제 확인 — 이 캐릭터를 아는 코드도 파일도 저장소에 없다."""

    authored = {quest.character_id for quest in list_quests(FileContentSource(REPO / "data"))}

    assert FIXTURE_CHARACTER_ID not in authored
    assert not (REPO / "data" / "quests" / f"{FIXTURE_QUEST_REVISION}.json").exists()


@pytest.mark.pg
def test_publishing_a_fixture_quest_adds_a_playable_character(
    pg_clean, pg_content_clean, tmp_path
) -> None:
    engine = pg_content_clean

    # 1) 실 트리를 먼저 발행한다 — 챕터 자산 pointer와 모델 설정이 여기서 온다.
    publish(data_dir=REPO / "data", engine=engine)

    # 2) 픽스처 트리를 발행한다. 코드 변경은 0줄이다.
    report = publish(data_dir=_author_fixture_tree(tmp_path), engine=engine)
    assert report.created == 5  # persona 1 + profile 3 + quest 1

    source = PostgresContentSource(engine)
    assert source.pointer("quest", FIXTURE_CHARACTER_ID) == FIXTURE_QUEST_REVISION

    store = PocRunStore(
        pipeline_factory=PocPipelineFactory(
            _never_called_clients(), content_source=source
        ),
        repository=PostgresSplitRunRepository(engine),
        content_source=source,
    )

    # 3) 카탈로그에 등장한다 — display.order=99라 결정론적으로 맨 뒤다.
    catalog = store.list_characters()
    assert catalog[-1]["characterId"] == FIXTURE_CHARACTER_ID
    entry = catalog[-1]
    assert entry["name"] == "윤하린"
    assert entry["tagline"] == "픽스처 전용 합성 캐릭터"
    assert [chapter["chapterId"] for chapter in entry["chapters"]] == [
        chapter_id for chapter_id, _ in FIXTURE_CHAPTERS
    ]
    assert [chapter["number"] for chapter in entry["chapters"]] == [1, 2, 3]
    # 챕터 메타는 코드가 소유하므로 실 캐릭터와 같은 문자열이다.
    assert entry["chapters"][0]["title"] == "카페 첫 만남"

    # 4) run이 만들어지고 콘텐츠 revision이 pin된다.
    created = store.create(
        character_id=FIXTURE_CHARACTER_ID, chapter_id="FIRST_MEETING_CAFE"
    )
    assert created["characterId"] == FIXTURE_CHARACTER_ID
    assert created["chapterId"] == "FIRST_MEETING_CAFE"
    assert created["chapter"]["turnLimit"] == 15

    persisted = PostgresSplitRunRepository(engine).load_run(created["runId"])
    # `PersistedRun`에는 persona_revision 필드가 없다(포트 정의 확인). persona는 pin된
    # quest를 거쳐 확인한다 — pin이 권위라는 §9.3의 경로를 그대로 밟는 셈이다.
    assert (
        resolve_quest(source, persisted.content_revisions["quest"]).persona_revision
        == FIXTURE_PERSONA_REVISION
    )
    assert persisted.content_revisions["quest"] == FIXTURE_QUEST_REVISION
    assert (
        persisted.content_revisions["relationship_profile"]
        == "fixture-yun-harin-first_meeting_cafe-r1"
    )
