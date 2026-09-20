from dataclasses import replace

import pytest

from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef
from relationship_quest_chat.ports.reply_suggestion_repository import (
    ReplySuggestionContext,
    validate_reply_suggestion_replies,
)


def context(**kwargs):
    values = dict(
        run_id="run",
        user_id="user",
        based_on_turn_no=2,
        current_turn_no=2,
        status=ChapterStatus.ACTIVE,
        response_digest="a" * 64,
        content_ref=AggregateVersionRef("release", 1, 2, 3),
        admission_closed=False,
    )
    values.update(kwargs)
    return ReplySuggestionContext(**values)


def test_active_run_with_closed_admission_is_not_eligible():
    assert context().eligible
    assert not context(admission_closed=True).eligible
    assert context(admission_closed=True).stale_failure_code == "RUN_CLOSED"


def test_context_is_available_without_rendering_prompt():
    current = context()
    assert current.eligible
    assert not replace(current, generation_pending=True).eligible
    assert not replace(current, based_on_turn_no=1).eligible
    assert not replace(current, response_digest=None).eligible


@pytest.mark.parametrize("text", ["hello\u2028world", "\nhello", "same"])
def test_storage_does_not_weaken_domain_reply_validation(text):
    with pytest.raises(ValueError):
        validate_reply_suggestion_replies((text, "same", "different"))
