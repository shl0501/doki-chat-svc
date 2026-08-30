"""Strict canonical identity types for public HTTP boundaries."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator


def _canonical_uuid(value: object) -> UUID:
    if not isinstance(value, str):
        raise ValueError("UUID identity must use canonical string syntax")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ValueError("UUID identity must use canonical string syntax") from exc
    if value != str(parsed):
        raise ValueError("UUID identity must use lowercase hyphenated canonical syntax")
    return parsed


CanonicalUUID = Annotated[UUID, BeforeValidator(_canonical_uuid)]

__all__ = ["CanonicalUUID"]
