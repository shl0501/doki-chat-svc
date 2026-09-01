"""quest 기반 서빙 배선 — pin 해석·기록·lazy 팩토리(§9.3, §9.5).

`DictContentSource`는 실 `data/` 트리를 **테스트 셋업 시점에** 한 번 읽어 메모리에
올린 콘텐츠 source다. 서빙 경로가 도는 동안에는 파일을 열지 않으므로
`test_serving_reads_no_files`(Task 10)가 이 위에서 성립하고, pointer만 바꿔 끼우면
publish 이후 상태를 코드 수정 없이 재현할 수 있다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from relationship_quest_chat.adapters.content import file_source
from relationship_quest_chat.adapters.content.local_registries import (
    LocalModelConfigRegistry,
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.http.service import (
    default_content_repository,
)
from relationship_quest_chat.adapters.llm import role_clients as role_clients_mod
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.adapters.storage import chapter_serde
from relationship_quest_chat.application import chapter_generation, chapter_runtime
from relationship_quest_chat.application.pipeline import (
    PipelineFactory,
)
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.chapter import contract as contract_module
from relationship_quest_chat.domain.chapter import template_assets
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting import split as split_prompting
from relationship_quest_chat.ports.author import RoleClients
from relationship_quest_chat.ports.content_registry import (
    UnknownContentPointer,
    UnknownContentRevision,
)
from tests.chapter_unlock import seed_chapter_unlock
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    ACTIVE_CHARACTER_UIDS,
    quest_spec,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"

# pointer 이동 한 번을 재현하는 픽스처 revision 이름 — 실 revision과 충돌하지 않는다.
_FIXTURE_PROFILE_REVISION = "fixture-active-first-meeting-r2"
_FIXTURE_QUEST_REVISION = "fixture-active-quest-v2"


class _FixedRoleClientFactory:
    def __init__(self, clients: RoleClients) -> None:
        self._clients = clients

    def clients_for(self, bundle: object) -> RoleClients:
        return self._clients


class DictContentSource:
    """`ContentDefinitionSource` 프로토콜의 메모리 구현."""

    def __init__(
        self,
        definitions: dict[tuple[str, str], tuple[dict[str, Any], str]],
        pointers: dict[tuple[str, str], str],
    ) -> None:
        self._definitions = dict(definitions)
        self._pointers = dict(pointers)

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        try:
            payload, digest = self._definitions[(kind, revision)]
        except KeyError as error:
            raise UnknownContentRevision(f"{kind}/{revision}") from error
        return dict(payload), digest

    def pointer(self, kind: str, key: str) -> str:
        try:
            return self._pointers[(kind, key)]
        except KeyError as error:
            raise UnknownContentPointer(f"{kind}/{key}") from error

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                (key, revision)
                for (row_kind, key), revision in self._pointers.items()
                if row_kind == kind
            )
        )

    def with_definition(
        self, kind: str, revision: str, payload: dict[str, Any], digest: str
    ) -> DictContentSource:
        return DictContentSource(
            {**self._definitions, (kind, revision): (payload, digest)}, self._pointers
        )

    def with_pointer(self, kind: str, key: str, revision: str) -> DictContentSource:
        return DictContentSource(self._definitions, {**self._pointers, (kind, key): revision})


def dict_source_from_data() -> DictContentSource:
    tree = load_data_tree(DATA)
    definitions = {(d.kind, d.revision): (d.payload, d.content_hash) for d in tree.definitions}
    pointers = {(kind, key): revision for kind, key, revision in tree.pointers}
    return DictContentSource(definitions, pointers)


def _store(factory: ScriptedPipelineFactory, source: DictContentSource) -> RunStore:
    return RunStore(pipeline_factory=factory, content_source=source)


def test_default_content_repository_compiles_git_data_tree() -> None:
    """The HTTP adapter sits one directory deeper than the old `poc_api` package.

    `Path(__file__).parents[3]` now resolves to `src/`, which has no `data/quests`.
    A wrong parent count shows up as `CharacterNotFound: han-seoyun` in every
    store that uses the default file source.
    """

    keys = {
        item.character_uid
        for item in default_content_repository().list_characters(limit=100).items
    }
    assert set(ACTIVE_CHARACTER_UIDS) <= keys


def _raw_json(relative_path: str) -> dict[str, Any]:
    return json.loads((DATA / relative_path).read_text(encoding="utf-8"))


def test_create_pins_every_resolved_content_revision() -> None:
    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)

    seed_chapter_unlock(store, ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH2_UID)

    persisted = store._repository.load_run(run["runId"])
    # 기대값은 resolver 모듈(quest_for_character/resolve_quest_chapter)을 거치지 않고
    # data/ 원문 JSON을 직접 읽어 만든다 — resolver 안의 버그가 store가 실제로 쓰는 값과
    # 기대값 양쪽에 똑같이 반영돼 테스트가 이를 못 잡는 것을 막기 위한 독립 oracle이다.
    # pointer-현행 revision을 리터럴로 박지 않으므로 다음 콘텐츠 재발급이 이 테스트를
    # 다시 건드리지 않아도 된다.
    pointer_manifest = _raw_json("pointers/content-pointers-v1.json")
    quest_revision = next(
        item["revision"]
        for item in pointer_manifest["pointers"]
        if item["kind"] == "quest"
        and item["key"] == str(ACTIVE_CHARACTER_UID)
        and item["state"] == "ACTIVE"
    )
    quest_payload = _raw_json(f"quests/{quest_revision}.json")
    binding = next(
        chapter
        for chapter in quest_payload["chapters"]
        if chapter["chapterUid"] == str(ACTIVE_CH2_UID)
    )
    chapter_definition = _raw_json(f"chapter_definitions/{binding['chapterRevision']}.json")
    bundle_revision = chapter_definition["splitPromptBundleRevision"]
    bundle_payload = _raw_json(f"split_prompt_bundles/{bundle_revision}.json")

    expected_revisions = {
        "quest": quest_revision,
        "persona": quest_payload["personaRevision"],
        "relationship_profile": binding["profileRevision"],
        "chapter_definition": binding["chapterRevision"],
        "chapter_asset": chapter_definition["scene"]["chapterAssetRevision"],
        "split_prompt_bundle": bundle_revision,
    }
    scene_activity = chapter_definition["scene"].get("activityRevision")
    if scene_activity is not None:
        expected_revisions["scene_activity"] = scene_activity
    terminal_activity = chapter_definition["runtime"]["terminalAction"].get("activityRevision")
    if terminal_activity is not None:
        expected_revisions["terminal_activity"] = terminal_activity
    prerequisite_activity = chapter_definition["runtime"]["gate"].get(
        "prerequisiteActivityRevision"
    )
    if prerequisite_activity is not None:
        expected_revisions["prerequisite_activity"] = prerequisite_activity
    frame_revision = bundle_payload.get("frameRevision")
    if frame_revision is not None:
        expected_revisions["prompt_frame"] = frame_revision

    assert dict(persisted.content_revisions) == expected_revisions
    assert persisted.content_pin_version == 1
    assert persisted.content_release_id is None


def test_create_passes_quest_revisions_to_the_factory() -> None:
    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)

    seed_chapter_unlock(store, ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)
    store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH3_UID)

    # 기대 revision은 활성 quest 원문에서 읽는다 — 리터럴을 박으면 다음 재발급마다
    # 테스트를 다시 저작해야 하고, store가 실제로 넘긴 값과 무관하게 굳는다.
    quest = quest_spec(ACTIVE_CHARACTER_UID)
    binding = quest.binding_for(ACTIVE_CH3_UID)
    assert factory.make_calls[0]["persona_revision"] == quest.persona_revision
    assert factory.make_calls[0]["profile_revision"] == binding.profile_revision
    assert factory.make_calls[0]["character_uid"] == ACTIVE_CHARACTER_UID
    assert factory.make_calls[0]["chapter_uid"] == ACTIVE_CH3_UID
    assert factory.make_calls[0]["chapter_key"] == factory.make_calls[0]["assets"].chapter_key


def test_unknown_character_is_not_found() -> None:
    source = dict_source_from_data()
    store = _store(ScriptedPipelineFactory(ScriptedPipeline()), source)

    with pytest.raises(KeyError, match="unknown characterUid"):
        store.create(character_uid=uuid4(), chapter_uid=ACTIVE_CH1_UID)


def test_chapter_outside_the_quest_is_a_bad_request() -> None:
    source = dict_source_from_data()
    quest_revision = quest_spec(ACTIVE_CHARACTER_UID).quest_revision
    quest, digest = source.raw("quest", quest_revision)
    trimmed = {
        **quest,
        "questRevision": "fixture-active-quest-ch1-only",
        "chapters": quest["chapters"][:1],
    }
    source = source.with_definition(
        "quest", "fixture-active-quest-ch1-only", trimmed, digest
    ).with_pointer(
        "quest", str(ACTIVE_CHARACTER_UID), "fixture-active-quest-ch1-only"
    )
    store = _store(ScriptedPipelineFactory(ScriptedPipeline()), source)

    with pytest.raises(ValueError, match="chapter is not in this character's quest"):
        store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH3_UID)


class _CallRecordingSource:
    """다른 source를 감싸 `raw`/`pointer`/`list_pointers` 호출을 그대로 기록한다.

    "construction이 source를 건드리지 않는다"는 주장은 완성된 source를 미리 채워
    넣고 이후 조회가 성공하는지만 봐서는 증명되지 않는다(eager 구현도 그 조회에
    똑같이 답할 수 있다). 이 이중은 실제로 **언제** 호출됐는지를 기록해, construction
    직후 `calls`가 비어 있는지를 직접 확인할 수 있게 한다."""

    def __init__(self, inner: DictContentSource) -> None:
        self._inner = inner
        self.calls: list[tuple[str, ...]] = []

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        self.calls.append(("raw", kind, revision))
        return self._inner.raw(kind, revision)

    def pointer(self, kind: str, key: str) -> str:
        self.calls.append(("pointer", kind, key))
        return self._inner.pointer(kind, key)

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        self.calls.append(("list_pointers", kind))
        return self._inner.list_pointers(kind)


class _MutableContentSource:
    """`ContentDefinitionSource` 프로토콜을 따르되 **제자리에서** publish할 수 있는
    이중이다.

    `DictContentSource`는 `with_definition`이 매번 새 인스턴스를 돌려주는 불변 값
    타입이라, "construction 이후 publish된 것이 보이는가"를 증명하려면 factory가
    들고 있는 바로 그 참조에 데이터를 추가해야 한다 — 새 인스턴스를 만들어 봐야
    factory는 여전히 옛 참조를 본다."""

    def __init__(self) -> None:
        self._definitions: dict[tuple[str, str], tuple[dict[str, Any], str]] = {}
        self._pointers: dict[tuple[str, str], str] = {}

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        try:
            payload, digest = self._definitions[(kind, revision)]
        except KeyError as error:
            raise UnknownContentRevision(f"{kind}/{revision}") from error
        return dict(payload), digest

    def pointer(self, kind: str, key: str) -> str:
        try:
            return self._pointers[(kind, key)]
        except KeyError as error:
            raise UnknownContentPointer(f"{kind}/{key}") from error

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                (key, revision)
                for (row_kind, key), revision in self._pointers.items()
                if row_kind == kind
            )
        )

    def publish(self, kind: str, revision: str, payload: dict[str, Any], digest: str) -> None:
        self._definitions[(kind, revision)] = (payload, digest)


def test_factory_resolves_personas_lazily_by_revision() -> None:
    """§9.5: 기동 시 캐릭터를 열거하지 않는다 — publish된 캐릭터가 프로세스
    수명 동안 안 보이는 결함이 여기서 막힌다.

    기존 단언(조회가 성공/실패한다)만으로는 __init__이 미리 전부 읽어 두는 구현과
    구별되지 않는다 — source가 이미 완성돼 있으므로 eager 구현도 똑같이 답한다.
    `_CallRecordingSource.calls`를 construction 직후에 검사해 실제 호출 시점을
    증명한다."""

    source = dict_source_from_data()
    recorder = _CallRecordingSource(source)
    factory = PipelineFactory(
        _FixedRoleClientFactory(RoleClients(dialogue=object(), assessor=object(), final=object())),
        content_source=recorder,
    )
    assert recorder.calls == []

    assert factory.persona_for("han-seoyun-musical-r6").revision == "han-seoyun-musical-r6"
    assert factory.persona_for("wang-dagyeong-r2").revision == "wang-dagyeong-r2"
    with pytest.raises(UnknownContentRevision):
        factory.persona_for("no-such-persona-r9")


def test_factory_sees_a_persona_published_after_construction() -> None:
    """post-construction 가시성의 반대쪽 증명 — construction 시점에는 source가
    비어 있어 eager 구현이라면 아무것도 캐시할 게 없다. 그 뒤에 publish된 persona가
    바로 조회되면, 매 호출이 실제로 source를 다시 읽는다는 뜻이다."""

    empty = _MutableContentSource()
    factory = PipelineFactory(
        _FixedRoleClientFactory(RoleClients(dialogue=object(), assessor=object(), final=object())),
        content_source=empty,
    )

    real_source = dict_source_from_data()
    payload, digest = real_source.raw("persona", "han-seoyun-musical-r6")
    empty.publish("persona", "han-seoyun-musical-r6", payload, digest)

    assert factory.persona_for("han-seoyun-musical-r6").revision == "han-seoyun-musical-r6"


def _quest_v2_source(source: DictContentSource) -> DictContentSource:
    """활성 대표 quest의 ch1 프로필만 픽스처 revision으로 바꾼 다음 revision을 발행하고
    pointer를 옮긴다 — publish 한 번을 그대로 재현한 단일 변수다."""

    quest_spec_now = quest_spec(ACTIVE_CHARACTER_UID)
    binding = quest_spec_now.binding_for(ACTIVE_CH1_UID)
    profile, profile_digest = source.raw("relationship_profile", binding.profile_revision)
    fixture_profile = {**profile, "revision": _FIXTURE_PROFILE_REVISION}
    quest, quest_digest = source.raw("quest", quest_spec_now.quest_revision)
    fixture_quest = {
        **quest,
        "questRevision": _FIXTURE_QUEST_REVISION,
        "chapters": [
            {
                **quest["chapters"][0],
                "profileRevision": _FIXTURE_PROFILE_REVISION,
            },
            *quest["chapters"][1:],
        ],
    }
    return (
        source.with_definition(
            "relationship_profile",
            _FIXTURE_PROFILE_REVISION,
            fixture_profile,
            profile_digest,
        )
        .with_definition("quest", _FIXTURE_QUEST_REVISION, fixture_quest, quest_digest)
        .with_pointer("quest", str(ACTIVE_CHARACTER_UID), _FIXTURE_QUEST_REVISION)
    )


def test_pointer_move_gives_the_next_run_a_new_pipeline() -> None:
    """pin이 권위이려면 파이프라인 캐시 키도 revision을 봐야 한다(§9.3 마지막 문단).
    캐시 키가 (character, chapter, 계보)뿐이면 pointer를 옮긴 뒤 만든 run이
    앞선 run의 파이프라인을 그대로 물려받아 pin이 무력화된다."""

    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)
    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="revision-r1",
    )

    store._content_source = _quest_v2_source(source)
    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="revision-r2",
    )

    assert [call["profile_revision"] for call in factory.make_calls] == [
        quest_spec(ACTIVE_CHARACTER_UID).binding_for(ACTIVE_CH1_UID).profile_revision,
        _FIXTURE_PROFILE_REVISION,
    ]


def test_pinned_run_keeps_its_pipeline_after_the_pointer_moves() -> None:
    """반대 방향 — 이미 만들어진 run은 pointer가 옮겨져도 자기 pin으로 재수화된다."""

    source = dict_source_from_data()
    factory = ScriptedPipelineFactory(ScriptedPipeline())
    store = _store(factory, source)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)

    store._content_source = _quest_v2_source(source)
    store._runs.clear()  # 프로세스 재시작과 같은 조건 — 캐시 없이 재수화한다
    store._pipelines.clear()
    store.get(run["runId"])

    assert factory.make_calls[-1]["profile_revision"] == (
        quest_spec(ACTIVE_CHARACTER_UID).binding_for(ACTIVE_CH1_UID).profile_revision
    )


def _publish_slug_only_quest(source: DictContentSource, variant: str) -> None:
    current = quest_spec(ACTIVE_CHARACTER_UID)
    payload, digest = source.raw("quest", current.quest_revision)
    revision = f"fixture-slug-{variant}-quest-v1"
    changed = {**payload, "questRevision": revision}
    chapters = [dict(chapter) for chapter in payload["chapters"]]
    if variant == "missing":
        changed.pop("characterSlug", None)
        for chapter in chapters:
            chapter.pop("chapterSlug", None)
    elif variant == "duplicate":
        changed["characterSlug"] = "duplicate-slug"
        for chapter in chapters:
            chapter["chapterSlug"] = "duplicate-slug"
    elif variant == "changed":
        changed["characterSlug"] = "changed-character-slug"
        for index, chapter in enumerate(chapters, start=1):
            chapter["chapterSlug"] = f"changed-chapter-slug-{index}"
    else:
        raise AssertionError(variant)
    changed["chapters"] = chapters
    source._definitions[("quest", revision)] = (changed, digest)
    source._pointers[("quest", str(ACTIVE_CHARACTER_UID))] = revision


def _journey_behavior(journey: dict[str, Any]) -> tuple[object, ...]:
    return (
        journey["characterUid"],
        journey["journeyStatus"],
        tuple(
            (
                chapter["chapterUid"],
                chapter["status"],
                chapter["activeRunId"],
                chapter["latestOutcome"],
            )
            for chapter in journey["chapters"]
        ),
        journey["capabilities"],
    )


@pytest.mark.parametrize("variant", ("missing", "duplicate", "changed"))
def test_slug_metadata_never_changes_cache_prompt_cards_or_session_identity(
    variant: str,
) -> None:
    source = dict_source_from_data()
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("같은 답변입니다."), StubDialogue("같은 답변입니다.")],
        assess_script=[
            StubAssessment(simple_assessment()),
            StubAssessment(simple_assessment()),
        ],
    )
    factory = ScriptedPipelineFactory(pipeline)
    store = _store(factory, source)
    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="slug-session-owner",
        idempotency_key="stable-session-key",
    )
    store.send_message(
        first["runId"],
        "같은 사용자 메시지",
        user_id="slug-session-owner",
    )
    baseline_journey = store.character_journey(
        ACTIVE_CHARACTER_UID,
        user_id="slug-session-owner",
    )

    _publish_slug_only_quest(source, variant)

    changed_journey = store.character_journey(
        ACTIVE_CHARACTER_UID,
        user_id="slug-session-owner",
    )
    store._runs.clear()
    replay = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="slug-session-owner",
        idempotency_key="stable-session-key",
    )
    second = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="slug-pipeline-owner",
    )
    store.send_message(
        second["runId"],
        "같은 사용자 메시지",
        user_id="slug-pipeline-owner",
    )

    assert replay["runId"] == first["runId"]
    assert _journey_behavior(changed_journey) == _journey_behavior(baseline_journey)
    assert [chapter["chapterUid"] for chapter in changed_journey["chapters"]] == [
        chapter["chapterUid"] for chapter in baseline_journey["chapters"]
    ]
    assert len(factory.make_calls) == 1
    assert pipeline.dialogue_prompt_inputs[1] == pipeline.dialogue_prompt_inputs[0]


_DIALOGUE_PAYLOAD = {
    "schemaVersion": "character-dialogue-v1",
    "dialogue": "안녕하세요. 저도 이 카페는 처음이에요.",
}
_ASSESSMENT_PAYLOAD = {
    "schemaVersion": "turn-assessment-v1",
    "impacts": [
        {
            "axis": "FAMILIARITY",
            "direction": "UP",
            "magnitude": "SMALL",
            "reasonCode": "RESPECTFUL_CURIOSITY",
            "evidence": "오늘 날씨가 좋네요",
        }
    ],
    "flagCandidates": [],
    "blockerCandidates": [],
    "topicEventCandidates": [],
    "meaningful": True,
}
_FINAL_PAYLOAD = {
    "schemaVersion": "final-chapter-dialogue-v1",
    # 활성 ch1은 topic 전제 게이트가 없는 evidence-only 챕터라, 1턴짜리 제안은 전제
    # 미공개(DECLINE)가 아니라 관계 준비도 미달(DEFER)로 정산된다. 최종 작가는 엔진이
    # 정한 act를 바꿀 수 없으므로(FINAL_ACT_MISMATCH) 스텁 페이로드도 그 act와 같아야
    # 한다. 이 테스트가 보는 것은 정산 outcome이 아니라 "정산까지 도달하는 동안
    # 콘텐츠 파일이 열리지 않는가"다.
    "requiredCharacterAct": "DEFER",
    "dialogue": "아직은 조금 더 이야기해 보고 싶어요. 마음 써 주신 건 고마워요.",
}


def _forbid_file_content(monkeypatch) -> None:
    """publish 대상 5개 kind의 파일 로더를 전부 막는다.

    `LocalPromptRegistry`는 제외한다 — 프롬프트 번들은 publish kind가 아니라 코드와
    함께 배포되는 자산이다(D1의 범위 한정, D7).

    다섯 개 module-level `load_chapter_assets` 참조와 세 `Local*Registry.resolve`만
    막으면 실제 최고 확률 회귀는 여전히 통과한다 — `content_source=` 인자가 빠지거나
    `RQC_DATABASE_URL` 배선이 바뀌어 `RunStore`가 `default_content_source()`(=
    `FileContentSource`)로 조용히 폴백하는 경로다. 이 폴백은 위 8개 seam 중 어느 것도
    거치지 않고 `FileContentSource.raw`/`list_pointers`/`pointer`가 공유하는
    `file_source._load_json`으로 직접 디스크를 연다. 그래서 그 함수도 함께 막아야
    폴백이 이 guard를 뚫고 조용히 통과하지 않는다.
    """

    def _boom(*args, **kwargs):
        raise AssertionError("serving path must not read content files")

    for module in (
        template_assets,
        contract_module,
        chapter_generation,
        chapter_runtime,
        split_prompting,
        chapter_serde,
    ):
        if hasattr(module, "load_chapter_assets"):
            monkeypatch.setattr(module, "load_chapter_assets", _boom, raising=True)
    monkeypatch.setattr(LocalPersonaRegistry, "resolve", _boom, raising=True)
    monkeypatch.setattr(LocalRelationshipProfileRegistry, "resolve", _boom, raising=True)
    monkeypatch.setattr(LocalModelConfigRegistry, "resolve", _boom, raising=True)
    monkeypatch.setattr(file_source, "_load_json", _boom, raising=True)


def test_serving_reads_no_files(monkeypatch) -> None:
    """§9.2: run 생성 → 일반 턴 → 정산 → load_run이 콘텐츠 파일 없이 완주한다.

    콘텐츠 source는 테스트 셋업에서 한 번 만든 메모리 구현이고, 그 뒤로는 다섯 개
    파일 로더가 전부 폭발한다. 자산 주입 seam 중 `runtime.start`·`snapshot_from_rows`
    두 곳은 이 테스트가 없으면 반드시 실패한다.

    **계약 빌더 seam은 여기서 검증되지 않는다.** 이 챕터(`FIRST_MEETING_CAFE`)의
    `first_meeting_contract`는 `assets` 인자를 받기만 하고 읽지 않으므로(inert) —
    무엇을 넘겨도 이 테스트는 통과한다. 계약 빌더가 `assets.relationship_canon`을
    실제로 읽는 ch2·ch3 경로는
    `test_serving_reads_no_files_for_a_chapter_whose_contract_reads_assets`가 따로
    고정한다.
    """

    source = dict_source_from_data()
    _forbid_file_content(monkeypatch)
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    stubs = {
        "dialogue": StubStructuredAuthorClient([_DIALOGUE_PAYLOAD]),
        "assessor": StubStructuredAuthorClient([_ASSESSMENT_PAYLOAD]),
        "final": StubStructuredAuthorClient([_FINAL_PAYLOAD]),
        "user_final": StubStructuredAuthorClient([]),
    }
    roles = iter(("dialogue", "assessor", "final", "user_final"))

    def _stub_client(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        assert api_key == "test-key"
        return stubs[next(roles)]

    monkeypatch.setattr(role_clients_mod, "build_author_client", _stub_client)

    factory = PipelineFactory(EnvRoleClientFactory(source), content_source=source)
    store = RunStore(pipeline_factory=factory, content_source=source)

    run = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )
    store.send_message(run["runId"], "안녕하세요, 오늘 날씨가 좋네요.")
    settled = store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")
    reloaded = store.get(run["runId"])

    assert settled["settlement"]["outcome"] == "FAIL"
    assert settled["settlement"]["requiredCharacterAct"] == "DEFER"
    assert reloaded["chapter"]["status"] == "COMPLETED"
    expected_chapter_key = resolve_quest_chapter(
        source, quest_for_character_uid(source, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    ).definition.chapter_key
    assert reloaded["debug"]["contractChapterKey"] == expected_chapter_key


def test_serving_reads_no_files_for_a_chapter_whose_contract_reads_assets(
    monkeypatch,
) -> None:
    """계약 빌더 seam 보강 — `test_serving_reads_no_files`가 쓰는 `FIRST_MEETING_CAFE`는
    `first_meeting_contract`가 `assets`를 받기만 하고 읽지 않아 그 seam이 inert하다(위
    독스트링 정정 참고). `assets.relationship_canon`을 실제로 읽는 것은 `first_date_contract`
    (ch2)·`some_date_contract`(ch3)뿐이다.

    이 테스트는 활성 대표 캐릭터의 ch2로 run을 만들어 그 seam을 실제로 건넌다. beat
    트리거나 정산은 이 seam과 무관하므로 `create()` 한 번으로 범위를 좁혔다 —
    `RunStore.create()`가 `module.contract_factory(assets=assets)`를 호출하는
    순간 계약 빌더 seam을 통과하고, 결과 계약의 `starting_relationship_canon`이
    (파일이 아니라) 주입된 `assets`에서 왔는지를 직접 비교해 증명한다.
    """

    source = dict_source_from_data()
    # 새 팩의 chapter_asset은 pointer가 아니라 chapter_definition의
    # `scene.chapterAssetRevision`으로 고정된다 — quest 체인을 그대로 타고 내려가
    # 서빙이 쓰는 것과 같은 assets를 얻는다.
    expected_assets = resolve_quest_chapter(
        source, quest_for_character_uid(source, ACTIVE_CHARACTER_UID), ACTIVE_CH2_UID
    ).assets
    _forbid_file_content(monkeypatch)
    store = _store(ScriptedPipelineFactory(ScriptedPipeline()), source)

    seed_chapter_unlock(store, ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH2_UID)

    assert run["chapterUid"] == str(ACTIVE_CH2_UID)
    resolved_contract = store._runs[run["runId"]].snapshot.contract
    assert resolved_contract.starting_relationship_canon == expected_assets.relationship_canon
    assert resolved_contract.starting_relationship_canon != ()
