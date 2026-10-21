"""열린 run의 언어 전환: 같은 판을 이어가되 다음 턴부터 새 언어 사본으로 생성한다."""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.application.errors import (
    LocaleNotAvailable,
    LocaleSwitchIncompatible,
)
from relationship_quest_chat.application.run_locale import incompatibility
from relationship_quest_chat.domain.content.aggregates import SUPPORTED_CONTENT_LOCALES
from relationship_quest_chat.ports.chapter_run_repository import (
    RunLocaleSwitchBusy,
    RunLocaleSwitchRejected,
)
from tests.support.application_services import application_services
from tests.support.assessment_drain import drain_service_assessments
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)


def _services(turns: int = 3):
    return application_services(
        ScriptedPipeline(
            dialogue_script=[StubDialogue(f"대사 {index}") for index in range(turns)],
            assess_script=[StubAssessment(simple_assessment()) for _ in range(turns)],
        )
    )


def _compatible_locale(services) -> str:
    """ko ch1과 판정 계약이 같은 다른 언어 사본. 어떤 언어가 발행됐는지 고정하지 않는다."""

    ko = services.handle.current_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, locale="ko")
    for locale in SUPPORTED_CONTENT_LOCALES:
        if locale == "ko":
            continue
        try:
            other = services.handle.current_content(
                ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, locale=locale
            )
        except LocaleNotAvailable:
            continue
        if incompatibility(ko, other) is None:
            return locale
    raise AssertionError("no compatible locale copy of the active ch1")


def _open(services):
    return services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        voice_id="voice-ko",
    )["runId"]


def test_switch_keeps_the_run_and_generates_next_turn_from_the_new_locale_copy() -> None:
    services = _services()
    locale = _compatible_locale(services)
    run_id = _open(services)
    services.turns.send_message(run_id, "첫 말")
    drain_service_assessments(services)
    before = services.handle._repository.load_run(run_id)

    body = services.locale.switch(
        run_id, user_id=before.user_id, locale=locale, voice_id="voice-new"
    )

    assert body == {"runId": run_id, "locale": locale, "voiceId": "voice-new", "switched": True}
    after = services.handle._repository.load_run(run_id)
    target = services.handle.current_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, locale=locale)
    assert after.locale == locale
    assert after.voice_id == "voice-new"
    assert after.content.ref == target.ref
    assert after.content.ref.release_id == before.content.ref.release_id
    # 같은 판: 턴·평가 커서·대화·오프닝은 그대로다.
    assert after.snapshot.dialogue_turns == before.snapshot.dialogue_turns
    assert after.snapshot.assessed_through_turn == before.snapshot.assessed_through_turn
    assert after.snapshot.opening_dialogue == before.snapshot.opening_dialogue
    assert after.snapshot.evidence_ledger == before.snapshot.evidence_ledger

    factory = services.ctx.pipeline_factory
    factory.make_calls.clear()
    services.turns.send_message(run_id, "둘째 말")
    assert factory.make_calls[-1]["content"].ref == target.ref
    drain_service_assessments(services)
    assert services.query.get(run_id)["locale"] == locale
    assert services.query.get(run_id)["turn"]["used"] == 2


def test_repeating_the_same_switch_changes_nothing() -> None:
    services = _services()
    locale = _compatible_locale(services)
    run_id = _open(services)
    owner = services.handle._repository.load_run(run_id).user_id
    services.locale.switch(run_id, user_id=owner, locale=locale, voice_id="v2")

    again = services.locale.switch(run_id, user_id=owner, locale=locale, voice_id="v2")

    assert again["switched"] is False


def test_voice_only_change_keeps_content_pins() -> None:
    services = _services()
    run_id = _open(services)
    before = services.handle._repository.load_run(run_id)

    services.locale.switch(run_id, user_id=before.user_id, locale="ko", voice_id="voice-2")

    after = services.handle._repository.load_run(run_id)
    assert after.voice_id == "voice-2"
    assert after.content.ref == before.content.ref


def test_unassessed_turn_blocks_the_switch_and_keeps_the_old_pins() -> None:
    services = _services()
    locale = _compatible_locale(services)
    run_id = _open(services)
    services.turns.send_message(run_id, "첫 말")
    before = services.handle._repository.load_run(run_id)

    # 평가 입력 fingerprint는 content version ID를 해시한다 — 평가가 남은 턴이 있으면
    # pin을 바꾸지 않는다.
    with pytest.raises(RunLocaleSwitchBusy):
        services.locale.switch(run_id, user_id=before.user_id, locale=locale, voice_id=None)
    assert services.handle._repository.load_run(run_id).content.ref == before.content.ref

    drain_service_assessments(services)
    services.locale.switch(run_id, user_id=before.user_id, locale=locale, voice_id=None)
    assert services.handle._repository.load_run(run_id).locale == locale


def test_closed_run_is_not_switched() -> None:
    services = _services()
    locale = _compatible_locale(services)
    run_id = _open(services)
    owner = services.handle._repository.load_run(run_id).user_id
    services.abandon.abandon(run_id, user_id=owner)

    with pytest.raises(RunLocaleSwitchRejected):
        services.locale.switch(run_id, user_id=owner, locale=locale, voice_id=None)


def test_copies_that_judge_differently_are_incompatible() -> None:
    services = _services()
    ko = services.handle.current_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, locale="ko")
    contract = ko.chapter.contract
    assert incompatibility(ko, ko) is None

    def with_contract(**changes):
        chapter = replace(ko.chapter, contract=replace(contract, **changes))
        return replace(ko, chapter=chapter)

    assert incompatibility(ko, with_contract(turn_limit=(contract.turn_limit or 0) + 1)) == (
        "contract.turn_limit"
    )
    # 서사 문자열과 장면 키는 언어 사본마다 다를 수 있다.
    assert incompatibility(ko, with_contract(starting_relationship_canon=("other",))) is None
    assert incompatibility(ko, with_contract(scene_key="OTHER_SCENE")) is None

    assessment = ko.chapter.prompt_bundle.assessment
    other_bundle = replace(
        ko.chapter.prompt_bundle,
        assessment=replace(assessment, prompt_version=assessment.prompt_version + "-x"),
    )
    other = replace(ko, chapter=replace(ko.chapter, prompt_bundle=other_bundle))
    assert incompatibility(ko, other) == "assessment"


def test_incompatible_copy_raises_and_keeps_the_run(monkeypatch) -> None:
    services = _services()
    locale = _compatible_locale(services)
    run_id = _open(services)
    before = services.handle._repository.load_run(run_id)
    monkeypatch.setattr(
        "relationship_quest_chat.application.run_locale.incompatibility",
        lambda *_: "assessment",
    )

    with pytest.raises(LocaleSwitchIncompatible):
        services.locale.switch(run_id, user_id=before.user_id, locale=locale, voice_id=None)
    assert services.handle._repository.load_run(run_id).locale == "ko"
