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
    parse_chapter_definition,
)
from relationship_quest_chat.domain.model_config import parse_model_config
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)

DATA = Path(__file__).parents[1] / "data"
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


def test_chapter_definition_legacy_turn_limit_does_not_control_serving() -> None:
    """`runtime.turnLimit`은 호환 필드일 뿐 서빙 권위가 아니다 — 발행본이 999를
    선언해도 서빙 예산은 코드가 소유하는 10턴이다."""

    payload = chapter_definition_payload_v2()
    payload["runtime"]["turnLimit"] = 999

    parsed = parse_chapter_definition(payload["chapterRevision"], payload, "digest")

    assert parsed.turn_limit == 10


def test_chapter_definition_ignores_nonempty_legacy_beats() -> None:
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
