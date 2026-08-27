"""The one definition of what a settlement reason code may look like.

A settlement's reason codes are authored in chapter content, decided by the judge, and
then emitted on the `chapter.finalized` operational event. That event is a bounded
schema: it rejects a code whose shape or count is out of range. Because the event is
emitted **after** the completion write, a code that only fails there would turn an
already-settled `/finalize` into a 500 — the chapter is closed, but the caller sees a
server error and cannot tell that it worked.

So the rule lives here, in the domain, and both sides import it: the content parser
refuses to activate authored content that violates it, and the operational event
validates against the same primitive. Two independent regexes would be free to drift,
and the drift would only show up in production on the first chapter that used a code
one side accepted and the other did not.
"""

from __future__ import annotations

import re
from typing import Final

# Uppercase, digits, and underscores, starting with a letter, up to 64 characters.
REASON_CODE_PATTERN: Final = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")

# A settlement names a handful of gate outcomes, never a transcript.
MAX_REASON_CODES: Final[int] = 16


def is_reason_code(value: object) -> bool:
    """True when `value` is a string the settlement event can carry verbatim."""

    return isinstance(value, str) and REASON_CODE_PATTERN.fullmatch(value) is not None


__all__ = ["MAX_REASON_CODES", "REASON_CODE_PATTERN", "is_reason_code"]
