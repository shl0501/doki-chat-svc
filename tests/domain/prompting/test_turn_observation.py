"""턴 카메라 관찰 — 계약 어휘 사본, 방어적 재검증, 언어별 렌더, 대화 프롬프트 자리."""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.content.aggregates import SUPPORTED_CONTENT_LOCALES
from relationship_quest_chat.domain.prompting.models import ChatRole
from relationship_quest_chat.domain.prompting.modular_models import R5_PERSONA_TYPES
from relationship_quest_chat.domain.prompting.observation import (
    MAX_BLOCK_LINES,
    ObservationItem,
    is_observation_block,
    observation_vocabulary,
    parse_turn_observation,
    render_observation_block,
)
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.mood import MoodStep
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.support.paths import FIXTURES_DIR, REPO_ROOT

_CONTRACT = json.loads(
    (FIXTURES_DIR / "observation" / "observation-contract-v1.json").read_text(encoding="utf-8")
)
_EXAMPLE = _CONTRACT["wire"]["example"]["observation"]


# --- vendored vocabulary ---------------------------------------------------------------


def test_vendored_vocabulary_covers_every_contract_key_verbatim() -> None:
    vocabulary = observation_vocabulary()
    assert vocabulary["v"] == _CONTRACT["v"]
    assert set(vocabulary["keys"]) == set(_CONTRACT["keys"])
    for key, spec in _CONTRACT["keys"].items():
        vendored = vocabulary["keys"][key]
        assert vendored["kind"] == spec["kind"], key
        assert vendored["confidence"] == spec["confidence"], key
        assert vendored.get("countable", False) == spec.get("countable", False), key
        assert vendored.get("fields", []) == spec.get("fields", []), key
        assert vendored["text"] == spec["text"], key


def test_vendored_enums_and_templates_match_the_contract() -> None:
    vocabulary = observation_vocabulary()
    enums = _CONTRACT["enums"]
    assert vocabulary["camera"] == enums["camera"]
    assert vocabulary["side"] == {key: value["text"] for key, value in enums["side"].items()}
    assert vocabulary["where"] == {key: value["text"] for key, value in enums["where"].items()}
    templates = {k: v for k, v in _CONTRACT["render_templates"].items() if k != "rules"}
    assert vocabulary["render_templates"] == templates
    limits = _CONTRACT["wire"]["limits"]
    for name in ("max_items", "ago_s_max", "for_s_max"):
        assert vocabulary["limits"][name] == limits[name]


def test_every_served_locale_has_every_phrase() -> None:
    vocabulary = observation_vocabulary()
    groups = {key.split(".", 1)[0] for key in vocabulary["keys"]}
    assert groups <= set(vocabulary["group_priority"])
    phrase_tables = [
        vocabulary["guidance"],
        *vocabulary["render_templates"].values(),
        *vocabulary["side"].values(),
        *vocabulary["where"].values(),
        *(spec["text"] for spec in vocabulary["keys"].values()),
    ]
    for table in phrase_tables:
        assert set(SUPPORTED_CONTENT_LOCALES) <= set(table)
        assert all(table[locale].strip() for locale in SUPPORTED_CONTENT_LOCALES)


# --- defensive parsing -----------------------------------------------------------------


def test_contract_example_parses() -> None:
    items = parse_turn_observation(_EXAMPLE)
    assert {item.key for item in items} == {
        "face.mouth_open",
        "hand.open_palm",
        "head.nod",
        "presence.returned",
    }
    palm = next(item for item in items if item.key == "hand.open_palm")
    assert (palm.side, palm.where, palm.for_s) == ("right", "on_mouth", 1.1)
    returned = next(item for item in items if item.key == "presence.returned")
    assert returned.gap_s == 12


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "observation",
        [_EXAMPLE],
        42,
        {},
        {**_EXAMPLE, "v": 2},
        {**_EXAMPLE, "v": "1"},
        {**_EXAMPLE, "v": True},
        {**_EXAMPLE, "v": 1.0},
        {key: value for key, value in _EXAMPLE.items() if key != "v"},
        {**_EXAMPLE, "camera": "off"},
        {**_EXAMPLE, "camera": "denied"},
        {**_EXAMPLE, "camera": None},
        {**_EXAMPLE, "items": "face.smile"},
        {**_EXAMPLE, "items": {"key": "face.smile"}},
        {**_EXAMPLE, "items": [{"key": "face.smile", "ago_s": 0}] * 200},
        {**_EXAMPLE, "items": []},
    ],
)
def test_invalid_or_empty_observation_is_ignored(raw: object) -> None:
    assert parse_turn_observation(raw) == ()


def test_bad_items_are_dropped_one_by_one() -> None:
    raw = {
        "v": 1,
        "camera": "on",
        "items": [
            {"key": "face.smile", "ago_s": 0.0, "for_s": 3.0},
            {"key": "face.unknown", "ago_s": 0.0},
            {"key": "face.frown"},
            {"key": "face.frown", "ago_s": 21.0},
            {"key": "face.frown", "ago_s": -1},
            {"key": "face.frown", "ago_s": True},
            {"key": "face.frown", "ago_s": float("nan")},
            {"key": 7, "ago_s": 0.0},
            "head.nod",
            None,
            {"key": "face.smile", "ago_s": 1.0},
        ],
    }
    assert parse_turn_observation(raw) == (ObservationItem("face.smile", 0.0, for_s=3.0),)


def test_misplaced_fields_are_dropped_and_extras_ignored() -> None:
    raw = {
        "v": 1,
        "camera": "on",
        "extra": {"anything": True},
        "items": [
            # 이벤트에는 지속 시간이 없고, 손 키가 아니면 side/where가 없다.
            {"key": "head.nod", "ago_s": 3.0, "for_s": 9.0, "side": "left", "where": "on_eyes"},
            # countable이 아닌 키의 count_5m, 범위 밖 값, 모르는 enum, 모르는 필드.
            {"key": "face.smile", "ago_s": 0.0, "count_5m": 3, "emotion": "happy"},
            {"key": "eyes.closed", "ago_s": 0.0, "count_5m": 99},
            {"key": "hand.v_sign", "ago_s": 0.0, "side": "up", "where": "on_nose"},
            {"key": "presence.returned", "ago_s": 1.0, "gap_s": 2},
            {"key": "hand.fist", "ago_s": 0.0, "for_s": 9999.0, "weak": "yes"},
        ],
    }
    items = {item.key: item for item in parse_turn_observation(raw)}
    assert items["head.nod"] == ObservationItem("head.nod", 3.0)
    assert items["face.smile"].count_5m is None
    assert items["eyes.closed"].count_5m is None
    assert (items["hand.v_sign"].side, items["hand.v_sign"].where) == (None, None)
    assert items["presence.returned"].gap_s is None
    assert items["hand.fist"].for_s == 600.0
    assert items["hand.fist"].weak is False


def test_multiple_people_silences_everything_else() -> None:
    raw = {
        "v": 1,
        "camera": "on",
        "items": [
            {"key": "face.smile", "ago_s": 0.0},
            {"key": "status.multiple_people", "ago_s": 0.0, "for_s": 4.0},
            {"key": "hand.wave", "ago_s": 1.0, "side": "left"},
        ],
    }
    assert [item.key for item in parse_turn_observation(raw)] == ["status.multiple_people"]


def test_absent_drops_body_items_but_keeps_sound_and_scene() -> None:
    raw = {
        "v": 1,
        "camera": "on",
        "items": [
            {"key": "presence.absent", "ago_s": 0.0, "for_s": 5.0},
            {"key": "face.smile", "ago_s": 0.0},
            {"key": "hand.fist", "ago_s": 0.0},
            {"key": "sound.laugh", "ago_s": 2.0},
        ],
    }
    assert [item.key for item in parse_turn_observation(raw)] == [
        "presence.absent",
        "sound.laugh",
    ]


def test_duplicate_key_and_side_keeps_the_first() -> None:
    raw = {
        "v": 1,
        "camera": "on",
        "items": [
            {"key": "hand.fist", "ago_s": 0.0, "side": "left"},
            {"key": "hand.fist", "ago_s": 4.0, "side": "left"},
            {"key": "hand.fist", "ago_s": 0.0, "side": "right"},
        ],
    }
    assert [(item.side, item.ago_s) for item in parse_turn_observation(raw)] == [
        ("left", 0.0),
        ("right", 0.0),
    ]


# --- rendering -------------------------------------------------------------------------


def test_korean_example_block() -> None:
    block = render_observation_block(parse_turn_observation(_EXAMPLE), "ko")
    assert block == "\n".join(
        [
            "[카메라 관찰 — 참고용, 틀릴 수 있음. 외모는 언급하지 말 것]",
            observation_vocabulary()["guidance"]["ko"],
            "- 화면에 돌아옴, 8초 전, 12초 동안 안 보였음",
            "- 손바닥을 폄 (오른손, 코·입 앞)",
            "- 고개를 위아래로 끄덕임처럼 보임, 3초 전",
            "- 입을 크게 벌림, 2초째, 최근 5분에 2번째",
        ]
    )


def test_english_example_block() -> None:
    block = render_observation_block(parse_turn_observation(_EXAMPLE), "en")
    assert block == "\n".join(
        [
            "[Camera observation — for reference, may be wrong. Do not comment on appearance]",
            observation_vocabulary()["guidance"]["en"],
            "- came back into view, 8s ago, was out of view for 12s",
            "- open palm (right hand, in front of the nose/mouth)",
            "- looks like: nodded (head moved down and back up), 3s ago",
            "- mouth wide open, for 2s, 2 times in the last 5 min",
        ]
    )


@pytest.mark.parametrize("locale", SUPPORTED_CONTENT_LOCALES)
def test_every_locale_states_the_block_is_not_the_users_words(locale: str) -> None:
    vocabulary = observation_vocabulary()
    block = render_observation_block(parse_turn_observation(_EXAMPLE), locale)
    assert block is not None
    lines = block.splitlines()
    assert lines[0] == vocabulary["render_templates"]["block_header"][locale]
    assert lines[1] == vocabulary["guidance"][locale]
    assert is_observation_block(block)
    hedge = vocabulary["render_templates"]["hedge"][locale]
    nod = vocabulary["keys"]["head.nod"]["text"][locale]
    assert hedge.format(x=nod) in block


def test_guidance_says_probabilistic_not_words_no_emotion_or_appearance() -> None:
    guidance = observation_vocabulary()["guidance"]
    assert all(word in guidance["ko"] for word in ("확률", "말이 아님", "감정", "외모", "매번"))
    assert all(
        word in guidance["en"]
        for word in ("probabilistic", "not the user's words", "emotions", "appearance")
    )


def test_weak_item_is_hedged_and_short_durations_are_omitted() -> None:
    items = (
        ObservationItem("face.smile", 0.0, for_s=1.9, weak=True),
        ObservationItem("hand.thumbs_up", 0.4, for_s=2.9, side="left"),
    )
    block = render_observation_block(items, "ko")
    assert block is not None
    assert block.splitlines()[2:] == ["- 웃는 표정처럼 보임", "- 엄지를 세움 (왼손), 2초째"]


def test_unknown_locale_falls_back_to_korean() -> None:
    items = (ObservationItem("face.smile", 0.0),)
    assert render_observation_block(items, "fr") == render_observation_block(items, "ko")


def test_block_never_exceeds_the_line_budget() -> None:
    vocabulary = observation_vocabulary()["keys"]
    keys = [key for key, spec in vocabulary.items() if spec["kind"] == "state"]
    raw = {
        "v": 1,
        "camera": "on",
        "items": [{"key": key, "ago_s": 0.0, "for_s": 3.0} for key in keys[:12]],
    }
    items = parse_turn_observation(raw)
    assert len(items) == 12
    block = render_observation_block(items, "ko")
    assert block is not None and len(block.splitlines()) == MAX_BLOCK_LINES


def test_no_items_renders_nothing() -> None:
    assert render_observation_block((), "ko") is None


# --- dialogue prompt placement ---------------------------------------------------------

_QUEST = quest_spec(ACTIVE_CHARACTER_UID)
_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)


def _compile(**changes):
    persona = LocalPersonaRegistry(REPO_ROOT / "data" / "personas").resolve(
        _QUEST.persona_revision
    )
    assert isinstance(persona, R5_PERSONA_TYPES)
    contract = _CONTENT.contract
    return compiler_for_bundle(
        _CONTENT.prompt_bundle, _CONTENT.prompt_frame, chapter_definition=_CONTENT.definition
    ).compile_dialogue(
        persona=persona,
        relationship_profile=LocalRelationshipProfileRegistry(
            REPO_ROOT / "data" / "relationship_profiles"
        ).resolve(_CONTENT.binding.profile_revision),
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="안녕하세요.",
            **changes,
        ),
        contract=contract,
        assets=_CONTENT.assets,
        required_predecessors=(),
    )


def test_observation_block_sits_after_mood_right_before_the_user_message() -> None:
    plain = _compile(mood=MoodStep.START)
    observed = _compile(
        mood=MoodStep.START, observation=parse_turn_observation(_EXAMPLE), observation_locale="ko"
    )
    assert len(observed.messages) == len(plain.messages) + 1
    assert observed.messages[-1] == plain.messages[-1]
    assert observed.messages[-1].role is ChatRole.USER
    block = observed.messages[-2]
    assert block.role is ChatRole.SYSTEM
    assert block.content == render_observation_block(parse_turn_observation(_EXAMPLE), "ko")
    # 지금 마음 블록과 그 앞의 긴 접두는 관찰과 무관하게 같다(캐시).
    assert observed.messages[:-2] == plain.messages[:-1]
    assert observed.prompt_hash != plain.prompt_hash


def test_without_observation_the_wire_is_unchanged() -> None:
    plain = _compile()
    for raw in (None, {**_EXAMPLE, "camera": "off"}, {**_EXAMPLE, "v": 2}):
        same = _compile(observation=parse_turn_observation(raw), observation_locale="en")
        assert same.messages == plain.messages
        assert same.prompt_hash == plain.prompt_hash
    assert not any(is_observation_block(message.content) for message in plain.messages)


def test_prompt_input_rejects_a_non_item_observation() -> None:
    with pytest.raises(ValueError):
        _compile(observation=({"key": "face.smile"},))

def test_asides_attach_to_the_same_action_or_stand_alone() -> None:
    raw = {
        "v": 1,
        "camera": "on",
        "items": [{"key": "hand.finger_heart", "ago_s": 2.0}, {"key": "face.smile", "ago_s": 0.0}],
        "asides": [
            {"key": "hand.finger_heart", "ago_s": 2.0, "text": '어? "하트"?\n'},
            {"key": "hand.wave", "ago_s": 9.0, "text": "안녕~"},
            {"key": "made.up", "ago_s": 1.0, "text": "x"},
            {"key": "hand.ok", "ago_s": 1.0, "text": ""},
        ],
    }
    items = parse_turn_observation(raw)
    reacted = {item.key: item.reacted for item in items if item.reacted}
    assert reacted == {"hand.finger_heart": "어? '하트'?", "hand.wave": "안녕~"}
    # 먼저 건넨 말이 있는 항목이 앞에 선다.
    assert [item.reacted is not None for item in items] == [True, True, False]
    block = render_observation_block(items, "ko")
    assert "어? '하트'?" in block and "되풀이하지" in block


def test_asides_survive_a_camera_that_is_now_off() -> None:
    raw = {"v": 1, "camera": "off", "asides": [{"key": "hand.wave", "ago_s": 5.0, "text": "안녕~"}]}
    parsed = parse_turn_observation(raw)
    assert [(item.key, item.reacted) for item in parsed] == [("hand.wave", "안녕~")]
