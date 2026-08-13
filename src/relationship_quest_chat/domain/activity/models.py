"""Storage-neutral authored activity definition (`activity-v1`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ACTIVITY_SCHEMA_VERSION = "activity-v1"

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "activityRevision",
        "activityId",
        "displayName",
        "aliases",
        "participationTerms",
        "invitationEndings",
    }
)


class ActivityDefinitionError(ValueError):
    """An authored activity definition violates its schema."""


@dataclass(frozen=True, slots=True)
class ActivityDefinition:
    schema_version: str
    activity_revision: str
    activity_id: str
    display_name: str
    aliases: tuple[str, ...]
    participation_terms: tuple[str, ...]
    invitation_endings: tuple[str, ...]
    source_digest: str


def parse_activity_definition(key: str, payload: dict[str, Any], digest: str) -> ActivityDefinition:
    _require_exact_fields(payload, _ROOT_FIELDS, "activity")
    if payload["schemaVersion"] != ACTIVITY_SCHEMA_VERSION:
        raise ActivityDefinitionError(f"unsupported activity schema: {payload['schemaVersion']}")
    revision = _text(payload["activityRevision"], "activityRevision")
    if revision != key:
        raise ActivityDefinitionError("activity file name and activityRevision differ")
    return ActivityDefinition(
        schema_version=ACTIVITY_SCHEMA_VERSION,
        activity_revision=revision,
        activity_id=_text(payload["activityId"], "activityId"),
        display_name=_text(payload["displayName"], "displayName"),
        aliases=_text_tuple(payload["aliases"], "aliases"),
        participation_terms=_text_tuple(payload["participationTerms"], "participationTerms"),
        invitation_endings=_text_tuple(payload["invitationEndings"], "invitationEndings"),
        source_digest=_text(digest, "digest"),
    )


def _text_tuple(value: object, path: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ActivityDefinitionError(f"{path} must be a non-empty list")
    items = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(value))
    if len(items) != len(set(items)):
        raise ActivityDefinitionError(f"{path} must not contain duplicates")
    return items


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ActivityDefinitionError(f"{path} must be non-empty text")
    return value


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        raise ActivityDefinitionError(
            f"{path} fields differ; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


__all__ = [
    "ACTIVITY_SCHEMA_VERSION",
    "ActivityDefinition",
    "ActivityDefinitionError",
    "parse_activity_definition",
]
