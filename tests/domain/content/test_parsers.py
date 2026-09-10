"""IO 없이 payload만으로 스펙을 만드는 순수 파서 (설계 §8.1).

파일 adapter는 파일 stem을, pg adapter는 `(kind, revision)`의 revision을 `key`로 넘긴다.
두 경로가 **같은 함수**를 타야 legacy persona 필드 집합 판별(`_LEGACY_FIELD_SETS`)과
"파일명 == revision" 검사가 양쪽에서 동일하게 동작한다.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.definitions import (
    ChapterDefinitionError,
    ChapterMode,
    parse_chapter_definition,
)
from relationship_quest_chat.domain.model_config import parse_model_config
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from tests.support.content import ACTIVE_CHARACTER_UIDS, active_chapter_count
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
R5 = DATA / "personas" / "han-seoyun-musical-r5.json"
R4 = DATA / "personas" / "han-seoyun-musical-r4.json"
R3 = DATA / "personas" / "han-seoyun-musical-r3.json"
PROFILE = DATA / "relationship_profiles" / "han-seoyun-first-meeting-r1.json"
MODEL = DATA / "models" / "dialogue-gemini-3-6-flash-minimal-v1.json"
V2_CHAPTER = DATA / "chapter_definitions" / "first-date-musical-v5.json"


def chapter_definition_payload_v2() -> dict:
    return json.loads(V2_CHAPTER.read_text(encoding="utf-8"))


def _payload_and_digest(path: Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def _valid_model_config() -> dict:
    return {
        "configVersion": "dialogue-model-v1",
        "provider": "google-gemini",
        "endpoint": "openai-chat-completions",
        "baseUrl": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "apiKeyEnv": "GEMINI_API_KEY",
        "model": "gemini-3.6-flash",
        "reasoningEffort": "minimal",
        "temperature": None,
        "maxOutputTokens": 600,
        "timeoutSeconds": 60,
        "maxRetries": 0,
        "store": False,
    }


def test_parse_persona_v5_matches_the_file_registry() -> None:
    payload, digest = _payload_and_digest(R5)

    parsed = parse_persona("han-seoyun-musical-r5", payload, digest)

    assert isinstance(parsed, PersonaSpecV5)
    assert parsed == LocalPersonaRegistry(DATA / "personas").resolve("han-seoyun-musical-r5")
    assert parsed.source_digest == digest


def test_parse_persona_still_accepts_legacy_flat_revisions() -> None:
    payload, digest = _payload_and_digest(R4)

    parsed = parse_persona("han-seoyun-musical-r4", payload, digest)

    assert not isinstance(parsed, PersonaSpecV5)
    assert parsed.revision == "han-seoyun-musical-r4"
    assert parsed == LocalPersonaRegistry(DATA / "personas").resolve("han-seoyun-musical-r4")
    assert parsed.source_digest == digest


def test_parse_persona_matches_the_file_registry_for_the_older_flat_schema() -> None:
    """r1-r3는 `relationshipExpressionPolicy` 단일 필드 스키마라 `_FIELDS_V4`(r4)와는 다른
    legacy 서브 분기를 탄다 — 이 분기는 `_stage_bullet_map`/`_stage_reaction_rule_map`을 타지
    않고 `relationship_expression_common`만 채우므로 별도로 field-level parity를 확인한다."""

    payload, digest = _payload_and_digest(R3)

    parsed = parse_persona("han-seoyun-musical-r3", payload, digest)

    assert not isinstance(parsed, PersonaSpecV5)
    assert parsed == LocalPersonaRegistry(DATA / "personas").resolve("han-seoyun-musical-r3")
    assert parsed.source_digest == digest


def test_parse_persona_rejects_a_key_that_differs_from_the_payload_revision() -> None:
    payload, digest = _payload_and_digest(R5)

    with pytest.raises(ValueError, match="file name and revision differ"):
        parse_persona("han-seoyun-musical-r5-typo", payload, digest)


def test_parse_relationship_profile_matches_the_file_registry() -> None:
    payload, digest = _payload_and_digest(PROFILE)

    parsed = parse_relationship_profile("han-seoyun-first-meeting-r1", payload, digest)

    assert parsed == LocalRelationshipProfileRegistry(
        DATA / "relationship_profiles"
    ).resolve("han-seoyun-first-meeting-r1")
    assert parsed.source_digest == digest


def test_parse_relationship_profile_rejects_a_mismatched_key() -> None:
    payload, digest = _payload_and_digest(PROFILE)

    with pytest.raises(ValueError, match="file name and revision differ"):
        parse_relationship_profile("han-seoyun-first-meeting-r2", payload, digest)


def test_parse_model_config_matches_the_file_registry() -> None:
    from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry

    payload, digest = _payload_and_digest(MODEL)

    parsed = parse_model_config("dialogue-gemini-3-6-flash-minimal-v1", payload, digest)

    assert parsed == LocalModelConfigRegistry(DATA / "models").resolve(
        "dialogue-gemini-3-6-flash-minimal-v1"
    )
    assert parsed.api_key_env == "GEMINI_API_KEY"
    assert parsed.source_digest == digest


def test_model_config_accepts_gemini_native_generate_content() -> None:
    payload = _valid_model_config()
    payload.update(
        {
            "configVersion": "dialogue-gemini-native-v1",
            "provider": "google-gemini",
            "endpoint": "generate-content",
            "baseUrl": None,
        }
    )

    parsed = parse_model_config("dialogue-gemini-native-v1", payload, "digest")

    assert parsed.endpoint == "generate-content"


def test_generate_content_endpoint_rejects_non_gemini_provider() -> None:
    payload = _valid_model_config()
    payload.update(
        {
            "configVersion": "dialogue-native-v1",
            "provider": "xai",
            "endpoint": "generate-content",
        }
    )

    with pytest.raises(ValueError, match="generate-content.*google-gemini"):
        parse_model_config("dialogue-native-v1", payload, "digest")


def test_parse_model_config_rejects_a_mismatched_key() -> None:
    payload, digest = _payload_and_digest(MODEL)

    with pytest.raises(ValueError, match="file name and configVersion differ"):
        parse_model_config("dialogue-gemini-3-6-flash-minimal-v2", payload, digest)


def test_chapter_definition_v2_parses_the_reissued_document() -> None:
    payload = chapter_definition_payload_v2()

    parsed = parse_chapter_definition(payload["chapterRevision"], payload, "digest")

    assert parsed.schema_version == "chapter-definition-v2"
    assert parsed.gate.readiness_failure_code == "FAIL_RELATIONSHIP_READINESS_UNMET"
    assert parsed.gate.no_proposal_failure_code == "FAIL_NO_USER_PROPOSAL"
    assert parsed.gate.phase_gate is None


def test_active_chapter_definitions_omit_retired_runtime_fields() -> None:
    """현재 서빙되는 저작 문서는 턴 예산과 고정 beat를 선언하지 않는다.

    두 값의 정본은 코드이므로, 문서가 이를 다시 선언하면 저작자가 서빙 동작을
    바꿀 수 있다고 오해하게 된다. 은퇴한 옛 revision은 발행된 원본 그대로
    보존되므로 검사 대상이 아니다.
    """

    pointers = json.loads(
        (DATA / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    active_quests = [
        pointer["revision"]
        for pointer in pointers["pointers"]
        if pointer["kind"] == "quest" and pointer["state"] == "ACTIVE"
    ]
    assert active_quests

    checked = 0
    free_chat = 0
    for quest_revision in active_quests:
        quest = json.loads(
            (DATA / "quests" / f"{quest_revision}.json").read_text(encoding="utf-8")
        )
        for binding in quest["chapters"]:
            revision = binding["chapterRevision"]
            payload = json.loads(
                (DATA / "chapter_definitions" / f"{revision}.json").read_text(
                    encoding="utf-8"
                )
            )
            runtime = payload["runtime"]
            assert "turnLimit" not in runtime, revision
            assert "beats" not in runtime, revision

            parsed = parse_chapter_definition(revision, payload, "digest")

            # 턴 예산의 정본은 코드다. FREE_CHAT 챕터만 예산 자체가 없다(값의 부재).
            if parsed.mode is ChapterMode.FREE_CHAT:
                assert parsed.turn_limit is None
                free_chat += 1
            else:
                assert parsed.turn_limit == 10
                checked += 1

    assert free_chat == len(ACTIVE_CHARACTER_UIDS)
    assert checked == active_chapter_count() - free_chat


def test_chapter_definition_legacy_turn_limit_is_ignored() -> None:
    """이미 발행된 옛 문서는 `runtime.turnLimit`을 남긴 채로도 계속 읽힌다.

    999를 선언해도 서빙 예산은 코드가 소유하는 10턴이다."""

    payload = chapter_definition_payload_v2()
    payload["runtime"]["turnLimit"] = 999

    parsed = parse_chapter_definition(payload["chapterRevision"], payload, "digest")

    assert parsed.turn_limit == 10


def test_chapter_definition_ignores_nonempty_legacy_beats() -> None:
    """이미 발행된 옛 문서가 남긴 beat는 도메인으로 들어오지 않는다."""

    payload = chapter_definition_payload_v2()
    payload["runtime"]["beats"] = [
        {"beatId": "SHOW_BEGINS", "triggerResponseNo": 5, "fallbackCandidateId": "old"}
    ]

    parsed = parse_chapter_definition(payload["chapterRevision"], payload, "digest")

    assert not hasattr(parsed, "beats")


def test_chapter_definition_v2_rejects_v1() -> None:
    payload = chapter_definition_payload_v2()
    payload["schemaVersion"] = "chapter-definition-v1"

    with pytest.raises(ChapterDefinitionError, match="unsupported chapter definition schema"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


def test_chapter_definition_v2_rejects_hold_fields() -> None:
    payload = chapter_definition_payload_v2()
    gate = payload["runtime"]["gate"]
    gate["holdReadinessCode"] = gate.pop("readinessFailureCode")

    with pytest.raises(ChapterDefinitionError, match="fields differ"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


def test_chapter_definition_v2_rejects_a_hold_phase_gate_field() -> None:
    payload = chapter_definition_payload_v2()
    payload["runtime"]["gate"]["phaseGate"] = {
        "maxProposalTurn": 5,
        "holdReasonCode": "FAIL_BEFORE_SHOW",
    }

    with pytest.raises(ChapterDefinitionError, match="fields differ"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


# 저작된 사유 코드는 정산 뒤 `chapter.finalized` 운영 이벤트로 그대로 흘러간다. 그
# 이벤트는 bounded 스키마라서 코드 모양이나 개수가 어긋나면 emit이 `ValueError`를 낸다.
# 완료 쓰기 **뒤에** emit하므로 그때 터지면 이미 정산된 finalize가 500이 된다. 따라서
# 파서가 콘텐츠를 활성화하기 전에 같은 규칙으로 거절해야 한다 — 운영 이벤트와 같은
# primitive를 공유해 두 정규식이 갈라지지 않게 한다.
@pytest.mark.parametrize(
    "code",
    [
        "lowercase_code",
        "HAS SPACE",
        "1LEADING_DIGIT",
        "TRAILING-DASH",
        "코드",
        "C" * 65,
    ],
)
def test_chapter_definition_rejects_reason_codes_the_ops_event_cannot_carry(
    code: str,
) -> None:
    payload = chapter_definition_payload_v2()
    payload["runtime"]["gate"]["passCodes"] = [code]

    with pytest.raises(ChapterDefinitionError, match="reason code"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


@pytest.mark.parametrize(
    "field",
    [
        "failBlockerCode",
        "failPrerequisiteCode",
        "readinessFailureCode",
        "noProposalFailureCode",
        "requiredReasonCode",
    ],
)
def test_chapter_definition_rejects_a_malformed_code_in_every_reason_field(
    field: str,
) -> None:
    """`passCodes`만 검사하면 FAIL 경로의 코드가 그대로 새어 나간다 — 정산은 실패
    사유도 같은 이벤트에 싣는다."""

    payload = chapter_definition_payload_v2()
    payload["runtime"]["gate"][field] = "not a code"

    with pytest.raises(ChapterDefinitionError, match="reason code"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


def test_chapter_definition_rejects_a_malformed_phase_gate_reason_code() -> None:
    payload = chapter_definition_payload_v2()
    payload["runtime"]["gate"]["phaseGate"] = {
        "maxProposalTurn": 5,
        "failureReasonCode": "not a code",
    }

    with pytest.raises(ChapterDefinitionError, match="reason code"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


def test_chapter_definition_rejects_more_pass_codes_than_the_event_carries() -> None:
    """개수 상한도 같은 이유로 파서가 막는다 — 이벤트가 17개째에서 거절한다."""

    payload = chapter_definition_payload_v2()
    payload["runtime"]["gate"]["passCodes"] = [f"CODE_{index}" for index in range(17)]

    with pytest.raises(ChapterDefinitionError, match="reason code"):
        parse_chapter_definition(payload["chapterRevision"], payload, "digest")


def test_authored_pass_codes_stay_within_the_event_bound() -> None:
    """현행 저작 콘텐츠는 이미 규칙을 만족한다 — 이 검사는 새 게이트가 기존 팩을
    거절하지 않음을 고정한다."""

    payload = chapter_definition_payload_v2()

    parsed = parse_chapter_definition(payload["chapterRevision"], payload, "digest")

    assert 0 < len(parsed.gate.pass_codes) <= 16
