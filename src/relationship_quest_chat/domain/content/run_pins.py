"""Versioned, normalized content-pin contract for persisted chapter runs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

PIN_SLOT_KINDS: dict[str, str] = {
    "quest": "quest",
    "persona": "persona",
    "relationship_profile": "relationship_profile",
    "chapter_definition": "chapter_definition",
    "chapter_asset": "chapter_asset",
    "scene_activity": "activity",
    "terminal_activity": "activity",
    "prerequisite_activity": "activity",
    "split_prompt_bundle": "split_prompt_bundle",
    "dialogue_model_config": "model_config",
    "assessor_model_config": "model_config",
    "final_model_config": "model_config",
    "prompt_frame": "prompt_frame",
}

REQUIRED_V2_SLOTS = frozenset(
    {
        "quest",
        "persona",
        "relationship_profile",
        "chapter_definition",
        "chapter_asset",
        "split_prompt_bundle",
        "dialogue_model_config",
        "assessor_model_config",
        "final_model_config",
    }
)

GENERATION_MODEL_SLOTS = {
    "dialogue": "dialogue_model_config",
    "assessor": "assessor_model_config",
    "final": "final_model_config",
}


class RunPinContractError(ValueError):
    """A normalized run has incomplete or internally inconsistent provenance."""


def validate_run_pin_contract(
    *,
    content_pin_version: int,
    content_release_id: str | None,
    content_revisions: Mapping[str, str],
    generation_pins: Mapping[str, Mapping[str, Any]],
) -> None:
    if content_pin_version == 1:
        return
    if content_pin_version != 2:
        raise RunPinContractError(f"unsupported content pin version: {content_pin_version}")
    if not content_release_id:
        raise RunPinContractError("v2 run must pin a content release")

    slots = frozenset(content_revisions)
    unknown = slots - PIN_SLOT_KINDS.keys()
    missing = REQUIRED_V2_SLOTS - slots
    if unknown or missing:
        raise RunPinContractError(
            f"v2 content slots differ; missing={sorted(missing)}, unknown={sorted(unknown)}"
        )
    for slot, revision in content_revisions.items():
        if not isinstance(revision, str) or not revision.strip():
            raise RunPinContractError(f"v2 content pin is empty: {slot}")

    roles = frozenset(generation_pins)
    expected_roles = frozenset(GENERATION_MODEL_SLOTS)
    if roles != expected_roles:
        raise RunPinContractError(
            "v2 generation roles differ; "
            f"missing={sorted(expected_roles - roles)}, unknown={sorted(roles - expected_roles)}"
        )
    for role, model_slot in GENERATION_MODEL_SLOTS.items():
        pin = generation_pins[role]
        expected_fields = {
            "prompt_version",
            "response_schema_version",
            "validator_rule_set_version",
            "model_config_slot",
        }
        if set(pin) != expected_fields:
            raise RunPinContractError(f"v2 generation pin fields differ: {role}")
        if pin["model_config_slot"] != model_slot:
            raise RunPinContractError(f"v2 generation model slot differs: {role}")
        for field in ("prompt_version", "response_schema_version"):
            value = pin[field]
            if not isinstance(value, str) or not value.strip():
                raise RunPinContractError(f"v2 generation pin is empty: {role}.{field}")
        rule_set = pin["validator_rule_set_version"]
        if role == "assessor":
            if not isinstance(rule_set, str) or not rule_set.strip():
                raise RunPinContractError("v2 assessor must pin a validator rule set")
        elif rule_set is not None:
            raise RunPinContractError(f"v2 {role} must not pin a validator rule set")


__all__ = [
    "GENERATION_MODEL_SLOTS",
    "PIN_SLOT_KINDS",
    "REQUIRED_V2_SLOTS",
    "RunPinContractError",
    "validate_run_pin_contract",
]
