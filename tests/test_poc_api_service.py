"""POC API regression cover for the domain seams it reads through.

`RunStore` reads `FinalSettlementMetrics` and the chapter contracts directly, but
had no test of its own: the ch3 merge renamed `musical_preference_disclosed` to
`prerequisite_disclosed` and the settlement payload kept the old attribute, an
`AttributeError` reachable in two API calls that the whole suite stayed green through.
These tests pin the two seams that broke.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    some_date_contract,
)
from relationship_quest_chat.ports.author import RoleClients
from tests.chapter_unlock import seed_chapter_unlock
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    chapter_content,
    chapter_contract,
    quest_spec,
)
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)
from tests.test_poc_quest_wiring import (
    _ASSESSMENT_PAYLOAD,
    _DIALOGUE_PAYLOAD,
    _FixedRoleClientFactory,
    _journey_behavior,
    _publish_slug_only_quest,
    dict_source_from_data,
)


def _settled_run() -> dict:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 뮤지컬을 자주 보러 가요.")],
        assess_script=[StubAssessment(simple_assessment())],
        final_script=[StubDialogue("아직은 잘 모르겠어요. 조금만 더 이야기해 봐요.")],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )
    store.send_message(run["runId"], "뮤지컬 좋아하세요? 어떤 작품 보셨어요?")
    return store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")


def test_settlement_payload_exposes_prerequisite_metric() -> None:
    settlement = _settled_run()["settlement"]

    assert settlement is not None
    assert isinstance(settlement["metrics"]["prerequisiteSatisfied"], bool)
    assert settlement["outcome"] in {"PASS", "FAIL"}


def test_chapter_uids_match_the_live_contracts() -> None:
    """DTO title/goalSummary come from the pinned chapter definition, so a
    contract rename that misses a published definition must fail here instead
    of silently describing a chapter that no longer exists.

    `first_date_contract`/`some_date_contract`는 레거시 in-code 빌더라 아카이브된
    한서윤 챕터만 안다 — 그 exact revision으로 대조한다(archived donor behavior).
    """
    for contract in (
        first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
    ):
        assert (
            chapter_contract(ARCHIVED_HAN_QUEST_REVISION, contract.chapter_key).chapter_key
            == contract.chapter_key
        )


def test_dto_chapter_title_and_goal_summary_come_from_the_catalog() -> None:
    """The DTO's `chapter.title`/`chapter.goalSummary` must be byte-identical to
    the pinned chapter definition display — a single catalog source."""
    pipeline = ScriptedPipeline()
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    seed_chapter_unlock(store, ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH3_UID)

    display = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID).definition.display
    assert run["chapter"]["title"] == display.title
    assert run["chapter"]["goalSummary"] == display.goal_summary
    assert "POC 미배선" not in run["chapter"]["goalSummary"]


def test_chapter_three_create_and_normal_turn_work_with_stub_pipeline() -> None:
    """`create` now resolves every chapter through its definition, so ch3 is no
    longer hardcoded-rejected. Real ch3 PASS needs a real pipeline (Task 7); here a
    stub pipeline stands in to confirm create and a normal turn still work."""
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("여기 분위기 좋죠. 자주 오시나요?")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    chapter_uid = ACTIVE_CH3_UID
    seed_chapter_unlock(store, ACTIVE_CHARACTER_UID, chapter_uid)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=chapter_uid)

    dto = store.send_message(run["runId"], "오늘 여기 분위기 좋네요.")

    assert dto["chapterUid"] == str(chapter_uid)
    assert dto["chapter"]["status"] == "ACTIVE"


def test_two_character_runs_keep_their_selected_personas_isolated() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[
            StubDialogue("한서윤 응답입니다."),
            StubDialogue("왕다경 응답입니다."),
        ],
        assess_script=[
            StubAssessment(simple_assessment()),
            StubAssessment(simple_assessment()),
        ],
    )
    factory = ScriptedPipelineFactory(
        pipeline,
        persona="FIRST_PERSONA",
        personas_by_revision={
            quest_spec(OTHER_ACTIVE_CHARACTER_UID).persona_revision: "SECOND_PERSONA"
        },
    )
    store = RunStore(pipeline_factory=factory)
    first = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    second = store.create(
        character_uid=OTHER_ACTIVE_CHARACTER_UID, chapter_uid=OTHER_ACTIVE_CH1_UID
    )

    store.send_message(first["runId"], "첫 번째 캐릭터에게 보내는 말")
    store.send_message(second["runId"], "두 번째 캐릭터에게 보내는 말")

    assert pipeline.dialogue_personas == ["FIRST_PERSONA", "SECOND_PERSONA"]
    assert pipeline.assess_personas == ["FIRST_PERSONA", "SECOND_PERSONA"]
    assert store._runs[first["runId"]].persona == "FIRST_PERSONA"
    assert store._runs[second["runId"]].persona == "SECOND_PERSONA"
    assert [call["chapter_uid"] for call in factory.make_calls] == [
        ACTIVE_CH1_UID,
        OTHER_ACTIVE_CH1_UID,
    ]
    # 두 캐릭터의 persona revision이 실제로 다를 때만 FIRST/SECOND 구분이 의미를
    # 가진다. 우연히 같아지면 격리 단언이 조용히 공허해지므로 전제를 못 박는다.
    assert (
        quest_spec(ACTIVE_CHARACTER_UID).persona_revision
        != quest_spec(OTHER_ACTIVE_CHARACTER_UID).persona_revision
    )
    assert factory.make_calls[0]["persona_revision"] == (
        quest_spec(ACTIVE_CHARACTER_UID).persona_revision
    )
    assert factory.make_calls[1]["persona_revision"] == (
        quest_spec(OTHER_ACTIVE_CHARACTER_UID).persona_revision
    )


def test_create_rejects_unknown_character_before_pipeline_selection() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(KeyError, match="unknown characterUid"):
        store.create(
            character_uid=UUID("91111111-1111-4111-8111-111111111111"),
            chapter_uid=ACTIVE_CH1_UID,
        )


def _catalog_identity_order(catalog: list[dict[str, object]]) -> tuple[object, ...]:
    return tuple(
        (
            character["characterUid"],
            tuple(chapter["chapterUid"] for chapter in character["chapters"]),
        )
        for character in catalog
    )


@pytest.mark.parametrize("variant", ("missing", "duplicate", "changed"))
def test_http_boundaries_keep_slug_metadata_out_of_identity_and_behavior(
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
) -> None:
    source = dict_source_from_data()
    dialogue_client = StubStructuredAuthorClient(
        [_DIALOGUE_PAYLOAD, _DIALOGUE_PAYLOAD]
    )
    assessor_client = StubStructuredAuthorClient(
        [_ASSESSMENT_PAYLOAD, _ASSESSMENT_PAYLOAD]
    )
    factory = PipelineFactory(
        _FixedRoleClientFactory(
            RoleClients(
                dialogue=dialogue_client,
                assessor=assessor_client,
                final=StubStructuredAuthorClient([]),
            )
        ),
        content_source=source,
    )
    store = RunStore(pipeline_factory=factory, content_source=source)
    monkeypatch.setattr(app_module, "_store", store)
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "slug-boundary-secret")

    def headers(user_id: str, **extra: str) -> dict[str, str]:
        return {
            "X-User-Id": user_id,
            "X-RQC-Internal-Token": "slug-boundary-secret",
            **extra,
        }

    character_text = str(ACTIVE_CHARACTER_UID)
    chapter_text = str(ACTIVE_CH1_UID)
    session_path = (
        f"/v1/me/characters/{character_text}/chapters/{chapter_text}/session"
    )
    journey_path = f"/v1/me/characters/{character_text}/journey"

    with TestClient(app_module.app) as client:
        baseline_catalog_response = client.get(
            "/v1/characters", headers=headers("slug-session-owner")
        )
        assert baseline_catalog_response.status_code == 200
        baseline_catalog = baseline_catalog_response.json()

        first_response = client.post(
            session_path,
            headers=headers(
                "slug-session-owner", **{"Idempotency-Key": "stable-session-key"}
            ),
            json={},
        )
        assert first_response.status_code == 200
        first = first_response.json()
        store.send_message(
            first["runId"],
            "안녕하세요, 오늘 날씨가 좋네요.",
            user_id="slug-session-owner",
        )
        baseline_run_response = client.get(
            f"/v1/runs/{first['runId']}", headers=headers("slug-session-owner")
        )
        assert baseline_run_response.status_code == 200
        baseline_run = baseline_run_response.json()
        baseline_journey_response = client.get(
            journey_path, headers=headers("slug-session-owner")
        )
        assert baseline_journey_response.status_code == 200
        baseline_journey = baseline_journey_response.json()
        baseline_cache_keys = tuple(store._pipelines)

        _publish_slug_only_quest(source, variant)
        restarted_store = RunStore(
            pipeline_factory=factory,
            content_source=source,
            repository=store._repository,
        )
        monkeypatch.setattr(app_module, "_store", restarted_store)

        changed_catalog_response = client.get(
            "/v1/characters", headers=headers("slug-session-owner")
        )
        assert changed_catalog_response.status_code == 200
        changed_catalog = changed_catalog_response.json()
        changed_journey_response = client.get(
            journey_path, headers=headers("slug-session-owner")
        )
        assert changed_journey_response.status_code == 200
        changed_journey = changed_journey_response.json()
        restarted_run_response = client.get(
            f"/v1/runs/{first['runId']}", headers=headers("slug-session-owner")
        )
        assert restarted_run_response.status_code == 200
        restarted_run = restarted_run_response.json()
        replay_response = client.post(
            session_path,
            headers=headers(
                "slug-session-owner", **{"Idempotency-Key": "stable-session-key"}
            ),
            json={},
        )
        assert replay_response.status_code == 200

        second_response = client.post(
            "/v1/runs",
            headers=headers("slug-pipeline-owner"),
            json={"characterUid": character_text, "chapterUid": chapter_text},
        )
        assert second_response.status_code == 200
        second = second_response.json()
        restarted_store.send_message(
            second["runId"],
            "안녕하세요, 오늘 날씨가 좋네요.",
            user_id="slug-pipeline-owner",
        )

    assert _catalog_identity_order(changed_catalog) == _catalog_identity_order(
        baseline_catalog
    )
    assert _journey_behavior(changed_journey) == _journey_behavior(baseline_journey)
    assert replay_response.json()["runId"] == first["runId"]
    assert restarted_run["relationship"] == baseline_run["relationship"]
    assert restarted_run["relationship"]["stage"] == baseline_run["relationship"]["stage"]
    assert restarted_run["relationship"]["axes"] == baseline_run["relationship"]["axes"]
    assert tuple(restarted_store._pipelines) == baseline_cache_keys
    assert len(restarted_store._pipelines) == 1
    assert dialogue_client.requests[1] == dialogue_client.requests[0]
