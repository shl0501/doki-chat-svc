from __future__ import annotations

import re
from dataclasses import dataclass

OK = "OK"
SPEC_CITED = "SPEC_CITED"
INFERRED = "INFERRED"
SPEC_CITED_INVALID = "SPEC_CITED_INVALID"
UNPARSEABLE = "UNPARSEABLE"

_LABEL = re.compile(r"^\s*LABEL:\s*(OK|SPEC_CITED|INFERRED)\s*$", re.MULTILINE)
_FIELD = re.compile(r'^\s*(SPEC|OUTPUT|BASIS):\s*(?:"([^"]*)"|(.*?))\s*$', re.MULTILINE)


@dataclass(frozen=True, slots=True)
class ParsedReasoning:
    label: str
    spec_quote: str | None = None
    output_quote: str | None = None
    basis: str | None = None


def parse_reasoning(text: str) -> ParsedReasoning:
    """Read the judge's structured reasoning.

    Anything that does not carry a LABEL is UNPARSEABLE rather than OK. A judge that
    answered in free prose has not made a verdict this report can act on, and treating it
    as a clean result would hide exactly what the label was introduced to expose.
    """
    match = _LABEL.search(text or "")
    if match is None:
        return ParsedReasoning(UNPARSEABLE)
    label = match.group(1)
    fields: dict[str, str] = {}
    for field_match in _FIELD.finditer(text):
        key = field_match.group(1)
        value = field_match.group(2) if field_match.group(2) is not None else field_match.group(3)
        fields.setdefault(key, (value or "").strip())
    return ParsedReasoning(
        label=label,
        spec_quote=fields.get("SPEC"),
        output_quote=fields.get("OUTPUT"),
        basis=fields.get("BASIS"),
    )


def classify_reasoning(parsed: ParsedReasoning, *, observation_input: str) -> str:
    """Turn a parsed verdict into its final bucket.

    Only SPEC_CITED is checkable: it claims a sentence exists in the prompt, so the claim
    is verified against the prompt. INFERRED claims no such sentence and is deliberately
    left unchecked — the persona has gaps the writer is meant to fill, and forcing a quote
    would only pressure the judge into inventing one.
    """
    if parsed.label != SPEC_CITED:
        return parsed.label
    quote = (parsed.spec_quote or "").strip()
    if not quote or quote not in observation_input:
        return SPEC_CITED_INVALID
    return SPEC_CITED
