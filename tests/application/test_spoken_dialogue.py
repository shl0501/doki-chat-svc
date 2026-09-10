from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.spoken_dialogue import (
    SpeechEditInvalidAfterRepair,
    apply_speech_edit,
    apply_speech_edit_async,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrameError, parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import ChatRole
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.prompting.spoken_dialogue import (
    SpeechEditPolicy,
    count_spoken_sentences,
    parse_speech_edit_policy,
    required_speech_level_sentence_ids,
    speech_selection_response_schema,
    split_spoken_sentences,
    validate_speech_selection_payload,
)
from relationship_quest_chat.ports.author import (
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)
from tests.support.content import ARCHIVED_HAN_QUEST_REVISION, archived_chapter_content
from tests.support.paths import DATA_DIR

DATA = DATA_DIR / "prompt_frames"
INSTRUCTION = (
    "캐릭터 대사 초안에서 지금 상대에게 말할 문장을 고른다. 원문의 문장을 그대로 선택한다. "
    "보통 2~3문장, 짧게 답할 수 있으면 1문장으로 끝낸다. 꼭 필요한 말이 남을 때만 4문장을 쓴다. "
    "상대가 물은 것에 대한 답, 캐릭터의 감정과 태도, 대화의 다음 행동을 결정하는 말을 우선한다. "
    "잘못을 인정하는 말과 사과, 호감에 화답하는 말, 거절·보류·동의·약속·말 놓기 제안은 "
    "그 뜻과 조건이 온전히 남도록 고른다. 감정의 이유를 길게 풀이하거나 같은 뜻을 반복하는 "
    "문장, 새 화제를 덧붙이는 질문은 먼저 덜어 낸다. 반박을 사과만 남기는 식으로 줄이지 않는다. "
    "지시어·접속어·부정·조건 때문에 앞 문장이 필요한 경우에는 함께 남긴다. 선택한 문장만 "
    "이어 읽었을 때 실제로 말하는 짧은 대화가 되어야 한다. 원문 순서대로 중복 없이 고른 "
    "문장의 번호를 sentence_ids 배열에 넣는다."
)


def _policy_payload() -> dict[str, object]:
    return {
        "instruction": INSTRUCTION,
        "targetSentenceCount": 3,
        "targetCharacters": 120,
        "maxSentenceCount": 4,
        "maxCharacters": 400,
    }


def _policy() -> SpeechEditPolicy:
    return parse_speech_edit_policy(_policy_payload())


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("", 0),
        ("가격은 3.14만 원이에요. 괜찮죠?", 2),
        ("잠깐... 그게 아니라, 내 말은 이거야.", 1),
        ("왜 그래… 진짜 놀랐잖아!", 1),
        ("좋아요.그럼 내일 봐요!", 2),
        ("\"좋아요.\" '정말요?'", 2),
        ("첫 문단이에요\n\n둘째 문단이에요", 2),
    ),
)
def test_count_spoken_sentences_handles_real_korean_boundaries(text: str, expected: int) -> None:
    assert count_spoken_sentences(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("가격은 3.14예요.정말 싸죠?", ("가격은 3.14예요.", "정말 싸죠?")),
        ("음... 그게 아니라, 이거야.", ("음... 그게 아니라, 이거야.",)),
        ('"좋아요."\n\n그럼 갈게요!', ('"좋아요."', "그럼 갈게요!")),
        ("마지막엔 문장 부호가 없어도 돼", ("마지막엔 문장 부호가 없어도 돼",)),
    ),
)
def test_split_spoken_sentences_preserves_source_text_and_terminal_punctuation(
    text: str, expected: tuple[str, ...]
) -> None:
    assert split_spoken_sentences(text) == expected


def test_policy_parser_accepts_only_the_pinned_contract() -> None:
    policy = parse_speech_edit_policy(_policy_payload())

    assert policy.instruction == INSTRUCTION
    assert policy.target_sentence_count == 3
    assert policy.target_characters == 120
    assert policy.max_sentence_count == 4
    assert policy.max_characters == 400


@pytest.mark.parametrize(
    "mutate",
    (
        lambda value: value.update(extra=True),
        lambda value: value.pop("instruction"),
        lambda value: value.update(targetSentenceCount=True),
        lambda value: value.update(targetSentenceCount=5),
        lambda value: value.update(targetCharacters=401),
        lambda value: value.update(maxSentenceCount=5),
        lambda value: value.update(maxCharacters=401),
        lambda value: value.update(instruction=" "),
    ),
)
def test_policy_parser_rejects_drift_from_the_tested_contract(mutate) -> None:
    payload = _policy_payload()
    mutate(payload)

    with pytest.raises(ValueError):
        parse_speech_edit_policy(payload)


def test_frame_parser_carries_optional_speech_edit_policy_without_changing_old_frames() -> None:
    old_payload = json.loads((DATA / "split-frame-r5-v12.json").read_text())
    old = parse_prompt_frame("split-frame-r5-v12", old_payload, "digest")
    assert old.writer.speech_edit_policy is None

    enabled_payload = json.loads((DATA / "split-frame-r5-v12.json").read_text())
    enabled_payload["writer"]["speechEdit"] = _policy_payload()
    enabled = parse_prompt_frame("split-frame-r5-v12", enabled_payload, "digest")
    assert enabled.writer.speech_edit_policy == _policy()


def test_frame_parser_reports_invalid_speech_edit_as_a_frame_error() -> None:
    payload = json.loads((DATA / "split-frame-r5-v12.json").read_text())
    payload["writer"]["speechEdit"] = {**_policy_payload(), "maxCharacters": 401}

    with pytest.raises(PromptFrameError, match="writer.speechEdit"):
        parse_prompt_frame("split-frame-r5-v12", payload, "digest")


def test_dialogue_compiler_carries_policy_outside_an_unchanged_actor_wire() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    persona = LocalPersonaRegistry(DATA.parent / "personas").resolve("han-seoyun-musical-r5")
    profile = LocalRelationshipProfileRegistry(DATA.parent / "relationship_profiles").resolve(
        "han-seoyun-first-meeting-r1"
    )
    prompt_input = DialoguePromptInput(
        chapter_key=content.contract.chapter_key,
        scene_key=content.contract.scene_key,
        meeting_context=None,
        history=(),
        current_user_message="오늘은 어땠어요?",
    )
    baseline = compiler_for_bundle(
        content.prompt_bundle,
        content.prompt_frame,
        chapter_definition=content.definition,
    ).compile_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=prompt_input,
        contract=content.contract,
        assets=content.assets,
        required_predecessors=(),
    )
    enabled_frame = replace(
        content.prompt_frame,
        writer=replace(content.prompt_frame.writer, speech_edit_policy=_policy()),
    )
    enabled = compiler_for_bundle(
        content.prompt_bundle,
        enabled_frame,
        chapter_definition=content.definition,
    ).compile_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=prompt_input,
        contract=content.contract,
        assets=content.assets,
        required_predecessors=(),
    )

    assert baseline.speech_edit_policy is None
    assert enabled.speech_edit_policy == _policy()
    assert enabled.messages == baseline.messages
    assert enabled.prompt_hash == baseline.prompt_hash


def test_selection_schema_bounds_ids_to_the_actual_source_sentences() -> None:
    schema = speech_selection_response_schema(("하나.", "둘.", "셋."), _policy())

    assert schema == {
        "type": "object",
        "additionalProperties": False,
        "required": ["sentence_ids"],
        "properties": {
            "sentence_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": 4,
                "items": {"type": "integer", "enum": [1, 2, 3]},
            }
        },
    }


@pytest.mark.parametrize(
    "payload",
    (
        {"sentence_ids": [1], "extra": True},
        {"sentence_ids": []},
        {"sentence_ids": [True]},
        {"sentence_ids": [1, "2"]},
        {"sentence_ids": [1, 1]},
        {"sentence_ids": [2, 1]},
        {"sentence_ids": [5]},
    ),
)
def test_selection_payload_rejects_non_integer_duplicate_unordered_or_unknown_ids(
    payload: object,
) -> None:
    with pytest.raises(ValueError):
        validate_speech_selection_payload(
            payload,
            policy=_policy(),
            source_sentences=("하나.", "둘.", "셋.", "넷."),
            required_sentence_ids=(),
        )


def test_selection_payload_reconstructs_only_original_sentences() -> None:
    source = ("야장이라 잘 안 들렸어.", "그래도 네 말은 알겠어.", "이제 갈게.")
    assert (
        validate_speech_selection_payload(
            {"sentence_ids": [1, 3]},
            policy=_policy(),
            source_sentences=source,
            required_sentence_ids=(),
        )
        == "야장이라 잘 안 들렸어. 이제 갈게."
    )


def test_selection_payload_rejects_missing_required_speech_level_sentence() -> None:
    source = ("작품은 좋네요.", "우리 이제 말 놓을까요?", "고마워요.")
    required = required_speech_level_sentence_ids(source)
    assert required == (2,)

    with pytest.raises(ValueError):
        validate_speech_selection_payload(
            {"sentence_ids": [1, 3]},
            policy=_policy(),
            source_sentences=source,
            required_sentence_ids=required,
        )


def test_required_speech_level_ids_use_only_the_narrow_negotiation_terms() -> None:
    source = (
        "말투가 조금 달라졌네요.",
        "존댓말로 계속할까요?",
        "반말도 괜찮아요.",
        "우리 이제 말을 놓을까요?",
    )

    assert required_speech_level_sentence_ids(source) == (2, 3, 4)


def test_required_ids_include_direct_negative_imperatives() -> None:
    source = (
        "근데 저기 지나가는 사람 아는 체할 수도 있으니까, 너무 티 내지는 마.",
        "그런 말은 하지 마세요.",
        "그 얘기는 꺼내지 말아줘.",
        "사진은 올리지 말아 주세요.",
    )

    assert required_speech_level_sentence_ids(source) == (1, 2, 3, 4)


def test_required_ids_do_not_match_negative_imperative_substrings() -> None:
    source = (
        "하지만 그건 달라.",
        "마음대로 해.",
        "말투가 조금 달라졌네.",
        "하지 말아줘서 고마워.",
        "거짓말하지마음이 편해질 거야.",
    )

    assert required_speech_level_sentence_ids(source) == ()


def test_selection_payload_rejects_a_selected_source_over_the_character_ceiling() -> None:
    with pytest.raises(ValueError):
        validate_speech_selection_payload(
            {"sentence_ids": [1]},
            policy=_policy(),
            source_sentences=("가" * 401,),
            required_sentence_ids=(),
        )


class _UnexpectedClient:
    def __getattr__(self, name: str):
        raise AssertionError(f"short passthrough must not inspect client capability: {name}")


def test_short_draft_is_byte_identical_without_requiring_structured_capability() -> None:
    draft = "  그건 좀 의외네.\n그래도 나쁘진 않아.  "

    result = apply_speech_edit(
        policy=_policy(),
        client=_UnexpectedClient(),
        current_user_message="너도 이런 거 좋아해?",
        draft=draft,
        model_config_version="dialogue-model-v1",
    )

    assert result.text == draft
    assert result.completions == ()
    assert result.requests == ()
    assert result.prompt_hashes == ()
    assert result.repaired is False


def test_long_draft_sends_numbered_source_candidates_and_returns_only_selected_text() -> None:
    client = StubStructuredAuthorClient([{"sentence_ids": [1, 4]}])
    draft = "첫째 문장이다. 둘째 문장이다. 셋째 문장이다. 넷째 문장이다."

    result = apply_speech_edit(
        policy=_policy(),
        client=client,
        current_user_message="왜 그렇게 예민해?",
        draft=draft,
        model_config_version="dialogue-model-v1",
    )

    assert result.text == "첫째 문장이다. 넷째 문장이다."
    assert result.completions[0].payload == {"sentence_ids": [1, 4]}
    assert result.requests == tuple(client.requests)
    request = result.requests[0]
    assert request.response_schema == speech_selection_response_schema(
        split_spoken_sentences(draft), _policy()
    )
    assert request.response_schema_version == "character-dialogue-selection-v1"
    assert request.model_config_version == "dialogue-model-v1"
    assert request.operation_name == "select-spoken-dialogue"
    assert request.messages[0].role is ChatRole.SYSTEM
    assert request.messages[0].content == INSTRUCTION
    assert request.messages[1].role is ChatRole.USER
    expected_user = {
        "상대의 말": "왜 그렇게 예민해?",
        "대사 후보": [
            {"id": 1, "text": "첫째 문장이다."},
            {"id": 2, "text": "둘째 문장이다."},
            {"id": 3, "text": "셋째 문장이다."},
            {"id": 4, "text": "넷째 문장이다."},
        ],
    }
    assert request.messages[1].content == json.dumps(expected_user, ensure_ascii=False)
    assert "persona" not in request.messages[1].content.lower()
    assert result.prompt_hashes == (dict(request.metadata)["promptHash"],)


def test_missing_required_speech_level_id_gets_one_bounded_repair() -> None:
    client = StubStructuredAuthorClient(
        [
            {"sentence_ids": [1, 4]},
            {"sentence_ids": [1, 2, 4]},
        ]
    )
    draft = "작품은 좋네요. 우리 이제 말 놓을까요? 설명은 길어요. 고마워요."

    result = apply_speech_edit(
        policy=_policy(),
        client=client,
        current_user_message="정리해서 말해 줘.",
        draft=draft,
        model_config_version="dialogue-model-v1",
    )

    assert result.text == "작품은 좋네요. 우리 이제 말 놓을까요? 고마워요."
    assert len(result.requests) == 2
    assert result.requests[1].operation_name == "select-spoken-dialogue.repair"
    user_payload = json.loads(result.requests[0].messages[1].content)
    assert user_payload["required_sentence_ids"] == [2]
    assert result.validation_codes == (("SPEECH_SELECTION_REQUIRED_ID_MISSING",), ())
    assert result.prompt_hashes[0] != result.prompt_hashes[1]
    assert result.repaired is True


def test_missing_required_negative_imperative_gets_one_bounded_repair() -> None:
    client = StubStructuredAuthorClient(
        [
            {"sentence_ids": [1, 3]},
            {"sentence_ids": [1, 2, 3]},
        ]
    )
    boundary = "너무 티 내지는 마."
    draft = f"여기 있어도 괜찮아. {boundary} 그냥 조용히 있자. 더 할 말은 없어."

    result = apply_speech_edit(
        policy=_policy(),
        client=client,
        current_user_message="여기서 손잡아도 돼?",
        draft=draft,
        model_config_version="dialogue-model-v1",
    )

    assert result.text == f"여기 있어도 괜찮아. {boundary} 그냥 조용히 있자."
    assert json.loads(result.requests[0].messages[1].content)["required_sentence_ids"] == [2]
    assert result.validation_codes == (("SPEECH_SELECTION_REQUIRED_ID_MISSING",), ())
    assert result.repaired is True


def test_missing_required_negative_imperative_twice_fails_closed() -> None:
    client = StubStructuredAuthorClient(
        [
            {"sentence_ids": [1, 3]},
            {"sentence_ids": [1, 3, 4]},
        ]
    )

    with pytest.raises(SpeechEditInvalidAfterRepair):
        apply_speech_edit(
            policy=_policy(),
            client=client,
            current_user_message="여기서 손잡아도 돼?",
            draft=("여기 있어도 괜찮아. 너무 티 내지는 마. 그냥 조용히 있자. 더 할 말은 없어."),
            model_config_version="dialogue-model-v1",
        )

    assert len(client.requests) == 2


def test_second_invalid_edit_fails_closed() -> None:
    client = StubStructuredAuthorClient(
        [
            {"sentence_ids": [1, 4]},
            {"sentence_ids": [1, 3, 4]},
        ]
    )

    with pytest.raises(SpeechEditInvalidAfterRepair):
        apply_speech_edit(
            policy=_policy(),
            client=client,
            current_user_message="짧게 말해.",
            draft="작품은 좋네요. 우리 이제 말 놓을까요? 설명은 길어요. 고마워요.",
            model_config_version="dialogue-model-v1",
        )

    assert len(client.requests) == 2


class _AsyncStructuredClient:
    def __init__(self, payloads: list[dict[str, object]]) -> None:
        self.payloads = payloads
        self.requests: list[StructuredAuthorRequest] = []

    async def complete_structured_async(
        self, request: StructuredAuthorRequest
    ) -> StructuredAuthorCompletion:
        self.requests.append(request)
        await asyncio.sleep(0)
        return StructuredAuthorCompletion(
            payload=self.payloads.pop(0), provider="stub", model="stub-v1"
        )


def test_async_edit_matches_sync_contract() -> None:
    async def scenario() -> None:
        client = _AsyncStructuredClient([{"sentence_ids": [1, 4]}])
        result = await apply_speech_edit_async(
            policy=_policy(),
            client=client,
            current_user_message="너무 길어.",
            draft="하나. 둘. 셋. 넷.",
            model_config_version="dialogue-model-v1",
        )
        assert result.text == "하나. 넷."
        assert result.requests == tuple(client.requests)

    asyncio.run(scenario())
