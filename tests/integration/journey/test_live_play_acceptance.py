"""Task 7 — 통합 수용 테스트: 3챕터 오프라인 완주 + 실제 ChapterModelPipeline 배선.

Task 1-6은 stub-pipeline(테스트 더블)로 각 계층을 검증했다. 여기서는 대신 실제
`ChapterModelPipeline`을 `PipelineFactory`/`RoleClients`로 조립하고, 세 역할
(dialogue/assessor/final)에 `StubStructuredAuthorClient`(`tests/test_split_chapter_live.py`가
이미 쓰는 결정론적 큐 fake)를 주입해 실제 prompt 컴파일 → validator → repair loop →
guard → 엔진 commit/project → settlement 전체 경로를 오프라인으로 왕복시킨다.

시나리오(모두 오프라인, 스크립트는 이 파일에 고정):

1. ch1 PASS(뮤지컬 취향 공개 + 4턴 이상/2종 이상 reason) → ACCEPT_WITH_CONDITION
2. carryover-options에 1의 run이 eligible로 노출
3. ch2(1의 run에서 기억 이어받음) — 턴4 OPTION_SELECTED → 턴5 WITH_SELECTION,
   호감 공개 후 confirm → PASS/ACCEPT/FLIRTING, ch1 archive가 실제 dialogue prompt
   입력(compiled request)에 실렸는지 확인
4. ch3(3의 run에서 자동 ch1+ch2 체인) — 취약성 공개 + 고백 → PASS/ACCEPT/DATING
5. 부정 경로: 기억 없이 PASS한 ch2 run은 ch3 carryover에서 ineligible / 취향 공개
   없는 ch1 제안은 FAIL/DECLINE

게이트 수치는 `domain/chapter/contract.py`의 GateTable을 그대로 따른다 — ch1/ch2는
positiveMeaningfulTurns>=4·distinctReasons>=2, ch3는 >=5·>=3(+THOUGHTFUL_SELF_DISCLOSURE
필수). 제안/확인/고백 발화는 라우터가 확실히 통과하도록 pinned Golden 시나리오
(`data/evaluation/core-split-chapter-golden-v5.3.1`, `core-first-date-golden-v0.2.0`,
`core-some-date-golden-v0.2.0`)의 실제 터미널 발화를 그대로 가져온다.
"""

from __future__ import annotations

import json

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.frame import render_field
from tests.support.acceptance_play import (
    CH1_PASS_MESSAGES,
    CH1_PROPOSAL,
    CH2_CONFIRM,
    CH2_MESSAGES,
    CH3_MESSAGES,
    HAN,
    HAN_CH1,
    HAN_CH2,
    HAN_CH3,
    acceptance_store,
    assessment_payload,
    ch1_pass_assess_payloads,
    ch1_pass_dialogue_payloads,
    ch2_pass_assess_payloads,
    ch2_pass_dialogue_payloads,
    ch3_pass_assess_payloads,
    ch3_pass_dialogue_payloads,
    dialogue_payload,
    final_payload,
    impact_payload,
    message_texts,
    run_ch1_pass,
    run_ch2_pass,
    run_ch3_pass,
    scripted_role_factory,
)
from tests.support.chapter_unlock import seed_chapter_unlock
from tests.support.content import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
    quest_spec,
)
from tests.support.paths import REPO_ROOT

REPO = REPO_ROOT

# 이 스위트는 아카이브된 한서윤 팩의 저작 런타임 의미를 고정한다 — 공개 활성 pointer가
# 아니라 그 exact revision으로 해석하는 overlay 위에서 돈다.
_ARCHIVED_HAN_QUEST = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)
_RUNTIME_QUEST = quest_spec(HAN)
_ARCHIVED_HAN_SOURCE = FileContentSource(REPO / "data")


# ---------------------------------------------------------------------------
# Payload builders — raw JSON dicts matching the three schemas in
# `domain/chapter_output_contracts.py` exactly (schemaVersion + required fields), so the
# real `ChapterModelPipeline`'s validators run against them unmodified.
# ---------------------------------------------------------------------------


def test_archived_han_assertions_read_the_exact_quest_revision() -> None:
    assert _ARCHIVED_HAN_QUEST.quest_revision == ARCHIVED_HAN_QUEST_REVISION
    assert [
        archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_key).definition.chapter_key
        for chapter_key in ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG")
    ] == ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"]


# ---------------------------------------------------------------------------
# Terminal-action phrases — verbatim from pinned Golden scenarios so the local
# high-precision routers (FinalProposalRouter / MutualInterestConfirmRouter /
# ConfessRouter) accept them without ambiguity.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Chapter 1 script — 4 normal turns (musical preference disclosed on turn 2)
# then the pinned proposal.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Chapter 2 script — 5 normal turns (OPTION_SELECTED on turn 4, beat trigger on
# turn 5, AFFECTION_DISCLOSED on turn 3) then the pinned confirm.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Chapter 3 script — 5 normal turns (VULNERABILITY_DISCLOSED on turn 3,
# THOUGHTFUL_SELF_DISCLOSURE user turn 4) then the pinned confession.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Scenarios 1-4: one chained store, ch1 -> ch2(memory) -> ch3(memory chain).
# ---------------------------------------------------------------------------


def test_three_chapter_offline_chain_with_real_split_pipeline() -> None:
    factory, clients = scripted_role_factory(
        dialogue_payloads=[
            *ch1_pass_dialogue_payloads(),
            *ch2_pass_dialogue_payloads(),
            *ch3_pass_dialogue_payloads(),
        ],
        assess_payloads=[
            *ch1_pass_assess_payloads(),
            *ch2_pass_assess_payloads(),
            *ch3_pass_assess_payloads(),
        ],
        final_payloads=[
            final_payload("ACCEPT_WITH_CONDITION", "좋아요. 작품이랑 일정은 같이 정해요."),
            final_payload("ACCEPT", "저도 그래요. 앞으로 더 자주 봐요."),
            final_payload("ACCEPT", "저도 좋아해요. 우리 이제 연인이에요."),
        ],
    )
    store = acceptance_store(factory)

    # --- Scenario 1: ch1 PASS -----------------------------------------
    ch1_dto = run_ch1_pass(store)
    assert ch1_dto["settlement"]["outcome"] == "PASS"
    assert ch1_dto["settlement"]["requiredCharacterAct"] == "ACCEPT_WITH_CONDITION"
    assert ch1_dto["settlement"]["metrics"]["positiveMeaningfulTurns"] >= 4
    assert len(ch1_dto["settlement"]["metrics"]["distinctPositiveReasons"]) >= 2
    assert ch1_dto["settlement"]["metrics"]["prerequisiteSatisfied"] is True
    # 엔진은 다음 챕터를 지목하지 않는다(api-svc ADR-0017).
    assert ch1_dto["unlockedChapterUid"] is None
    assert ch1_dto["characterDialogue"] == "좋아요. 작품이랑 일정은 같이 정해요."
    ch1_run_id = ch1_dto["runId"]
    ch1_rec = store._handle.require(ch1_run_id)
    assert ch1_rec.pass_archive is not None
    assert ch1_rec.pass_archive.resulting_stage.value == "ACQUAINTANCE"

    # --- Scenario 2: carryover-options lists the ch1 run as eligible ---
    ch2_options = store.carryover_options(HAN, HAN_CH2)
    eligible = {option["runId"]: option for option in ch2_options["options"]}
    assert ch1_run_id in eligible
    assert eligible[ch1_run_id]["resultingStage"] == "ACQUAINTANCE"
    assert eligible[ch1_run_id]["eligible"] is True
    # 일반 턴 쌍 + terminal proposal 쌍 하나.
    assert eligible[ch1_run_id]["turnCount"] == len(CH1_PASS_MESSAGES) + 1

    # --- Scenario 3: ch2 WITH memory, PASS ------------------------------
    ch2_dto, ch2_run_id = run_ch2_pass(store, carryover_from_run_id=ch1_run_id)
    assert ch2_dto["settlement"]["outcome"] == "PASS"
    assert ch2_dto["settlement"]["requiredCharacterAct"] == "ACCEPT"
    assert ch2_dto["settlement"]["targetStage"] == "FLIRTING"
    assert ch2_dto["settlement"]["metrics"]["prerequisiteSatisfied"] is True
    # 엔진은 다음 챕터를 지목하지 않는다(api-svc ADR-0017).
    assert ch2_dto["unlockedChapterUid"] is None
    assert ch2_dto["characterDialogue"] == "저도 그래요. 앞으로 더 자주 봐요."
    assert ch2_dto["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterUids": [str(HAN_CH1)],
    }

    # The ch1 archive must have actually reached ch2's compiled dialogue
    # prompt input — not merely been threaded through `prior_archives` in
    # Python. 일반 턴마다 dialogue 호출이 하나씩이므로(terminal 턴은 final writer가
    # 받는다) ch2의 첫 dialogue 호출은 ch1 일반 턴 수 다음 자리다.
    dialogue_client = clients.dialogue
    assert len(dialogue_client.requests) >= len(CH1_PASS_MESSAGES) + len(CH2_MESSAGES)
    ch2_first_request = dialogue_client.requests[len(CH1_PASS_MESSAGES)]
    metadata = dict(ch2_first_request.metadata)
    assert json.loads(metadata["priorChapterUids"]) == [str(HAN_CH1)]
    # And the actual ch1 transcript text — not just its chapter id — is
    # present verbatim in the compiled prompt sent to the provider.
    combined_text = "\n".join(message_texts(ch2_first_request))
    assert CH1_PROPOSAL in combined_text
    assert "좋아요. 작품이랑 일정은 같이 정해요." in combined_text

    # --- Scenario 4: ch3 auto-chained from the ch2 run, PASS -----------
    ch3_dto, ch3_run_id = run_ch3_pass(store, carryover_from_run_id=ch2_run_id)
    assert ch3_dto["settlement"]["outcome"] == "PASS"
    assert ch3_dto["settlement"]["requiredCharacterAct"] == "ACCEPT"
    assert ch3_dto["settlement"]["targetStage"] == "DATING"
    assert ch3_dto["settlement"]["metrics"]["positiveMeaningfulTurns"] >= 5
    assert len(ch3_dto["settlement"]["metrics"]["distinctPositiveReasons"]) >= 3
    assert ch3_dto["settlement"]["metrics"]["prerequisiteSatisfied"] is True
    # Ch3 is the last authored chapter (its definition resolves to
    # `next_chapter_id=None` — "PASS advances the stage but names no
    # successor"), so `unlockedChapterUid` stays None even on PASS: there is
    # no chapter 4 to unlock.
    assert ch3_dto["unlockedChapterUid"] is None
    assert ch3_dto["debug"]["carryover"] == {
        "fromRunId": ch2_run_id,
        "priorChapterUids": [str(HAN_CH1), str(HAN_CH2)],
    }
    ch3_rec = store._handle.require(ch3_run_id)
    assert ch3_rec.pass_archive is not None
    assert ch3_rec.pass_archive.resulting_stage.value == "DATING"

    # Every provider call queued for this chain was consumed exactly once —
    # confirms the script lined up with the real call count end to end.
    normal_turns = len(CH1_PASS_MESSAGES) + len(CH2_MESSAGES) + len(CH3_MESSAGES)
    assert len(clients.dialogue.requests) == normal_turns
    assert len(clients.assessor.requests) == normal_turns
    assert len(clients.final.requests) == 3


# ---------------------------------------------------------------------------
# Scenario 5a: 조상을 지정하지 않고 연 ch2 도 ch1 을 이어받으므로 ch3 의 조상이 된다.
#
# 회차가 사라지기 전에는 "기억 없는 ch2 PASS"가 만들어질 수 있었고 그 run 은 ch3 에
# 이어붙일 수 없었다. 이제 `create` 가 조상 없는 재시도에서도 소유자의 PASS 전사를 다시
# 모으므로(ADR-0017 4단계) 그런 run 자체가 생기지 않는다 — 반대 명제를 고정한다.
# ---------------------------------------------------------------------------


def test_ch2_opened_without_carryover_still_becomes_a_ch3_ancestor() -> None:
    factory, _clients = scripted_role_factory(
        dialogue_payloads=ch2_pass_dialogue_payloads(),
        assess_payloads=ch2_pass_assess_payloads(),
        final_payloads=[final_payload("ACCEPT", "저도 그래요. 앞으로 더 자주 봐요.")],
    )
    store = acceptance_store(factory)

    # 시드가 저장소에 진짜 ch1 PASS 를 남기고, ch2 는 조상 인자 없이도 그것을 이어받는다.
    seed_chapter_unlock(store, HAN, HAN_CH2)
    run = store.create(character_uid=HAN, chapter_uid=HAN_CH2)
    for message in CH2_MESSAGES:
        store.send_message(run["runId"], message)
    final = store.send_message(run["runId"], CH2_CONFIRM)
    assert final["settlement"]["outcome"] == "PASS"
    ch2_run_id = final["runId"]

    ch3_options = store.carryover_options(HAN, HAN_CH3)
    eligible = {entry["runId"] for entry in ch3_options["options"]}
    assert ch2_run_id in eligible
    assert [
        archive.chapter_uid for archive in store._handle.require(ch2_run_id).prior_archives
    ] == [HAN_CH1]


# ---------------------------------------------------------------------------
# Scenario 5b: ch1 without a musical-preference disclosure + a proposal ->
# FAIL/DECLINE (the disclosure prerequisite gate is checked before the
# readiness thresholds, so a short, otherwise-positive conversation still
# fails outright).
# ---------------------------------------------------------------------------


def test_ch1_low_readiness_defers() -> None:
    dialogue_payloads = [
        dialogue_payload("네, 반가워요. 오늘 하루 어떠셨어요."),
        dialogue_payload("그러셨군요. 저도 요즘 비슷한 일이 많았어요."),
    ]
    assess_payloads = [
        assessment_payload(
            [impact_payload("RESPECTFUL_CURIOSITY", "FAMILIARITY", "만나서 반가워요")]
        ),
        assessment_payload(
            [impact_payload("RESPECTFUL_CURIOSITY", "FAMILIARITY", "오늘 하루 어떠셨어요")]
        ),
    ]
    factory, _clients = scripted_role_factory(
        dialogue_payloads=dialogue_payloads,
        assess_payloads=assess_payloads,
        final_payloads=[final_payload("DEFER", "조금 더 이야기한 뒤에 정해도 될까요?")],
    )
    store = acceptance_store(factory)

    run = store.create(character_uid=HAN, chapter_uid=HAN_CH1)
    store.send_message(run["runId"], "안녕하세요, 만나서 반가워요.")
    store.send_message(run["runId"], "오늘 하루 어떠셨어요?")

    dto = store.send_message(run["runId"], CH1_PROPOSAL)

    assert dto["settlement"]["outcome"] == "FAIL"
    assert dto["settlement"]["requiredCharacterAct"] == "DEFER"
    assert dto["settlement"]["reasonCodes"] == ["FAIL_RELATIONSHIP_READINESS_UNMET"]
    assert dto["unlockedChapterUid"] is None
    assert dto["characterDialogue"] == "조금 더 이야기한 뒤에 정해도 될까요?"

    rec = store._handle.require(run["runId"])
    assert rec.pass_archive is None


# ---------------------------------------------------------------------------
# Writer v3 register + POC placeholder user profile name, proven
# through the REAL `PipelineFactory`/`SplitPromptCompiler` wiring (not just the
# compiler unit tests): every dialogue/final call the POC pipeline actually sends
# to the provider carries the actor-identity contract, current relationship
# profile's authored speech-level block, prompt version, and "차성우" partner name.
# ---------------------------------------------------------------------------


def test_poc_dialogue_and_final_prompts_use_writer_register_v3_with_poc_display_name() -> None:
    factory, clients = scripted_role_factory(
        dialogue_payloads=ch1_pass_dialogue_payloads(),
        assess_payloads=ch1_pass_assess_payloads(),
        final_payloads=[
            final_payload("ACCEPT_WITH_CONDITION", "좋아요. 작품이랑 일정은 같이 정해요.")
        ],
    )
    store = acceptance_store(factory)

    dto = run_ch1_pass(store)
    assert dto["settlement"]["outcome"] == "PASS"

    dialogue_request = clients.dialogue.requests[0]
    dialogue_wire = "\n".join(message_texts(dialogue_request))
    assert "차성우" in dialogue_wire
    assert "[ACTOR_IDENTITY]" in dialogue_wire
    source = FileContentSource(REPO / "data")
    content = resolve_quest_chapter(source, _RUNTIME_QUEST, HAN_CH1)
    persona = resolve_persona_v5(source, _RUNTIME_QUEST.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    speech_level = profile.speech_level.value
    speech_level_marker = f"[ACTIVE_SPEECH_LEVEL: {speech_level}]"
    speech_level_instruction = render_field(
        content.prompt_frame.context.character_context.speech_level_block(speech_level),
        character_name=persona.display_name,
        addressee_stance=profile.addressee_stance,
    )
    assert content.prompt_bundle.writer_register == "v3"
    assert speech_level_marker in dialogue_wire
    assert speech_level_instruction in dialogue_wire
    assert (
        dict(dialogue_request.metadata)["promptVersion"]
        == content.prompt_bundle.dialogue.prompt_version
    )

    final_request = clients.final.requests[0]
    final_wire = "\n".join(message_texts(final_request))
    assert "차성우" in final_wire
    assert "[ACTOR_IDENTITY]" in final_wire
    assert speech_level_marker in final_wire
    assert speech_level_instruction in final_wire
    assert (
        dict(final_request.metadata)["promptVersion"]
        == content.prompt_bundle.final_dialogue.prompt_version
    )
