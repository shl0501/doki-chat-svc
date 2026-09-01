from pathlib import Path

from relationship_quest_chat.domain.objective.models import ObjectiveActivity
from tests.content_contracts import archived_chapter_content, archived_quest_spec

DATA = Path(__file__).resolve().parents[1] / "data"


def test_wang_quest_v3_closes_photo_not_musical() -> None:
    quest_revision = "wang-dagyeong-quest-v7"
    quest = archived_quest_spec(quest_revision)
    assert [b.chapter_slug for b in quest.chapters] == [
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    ]
    ch1 = archived_chapter_content(quest_revision, "WANG_FIRST_MEETING_NIGHT_STORE")
    assert ch1.contract.objective_activity is ObjectiveActivity.PHOTO
    assert ch1.contract.gate_table.prerequisite_kind is None
    assert ch1.definition.display.title == "친해지기"
    assert ch1.definition.display.goal_summary == "대화를 나누고 다음 만남을 신청해 수락받는다"
    accept = ch1.prompt_bundle.final_dialogue.response_context_for("ACCEPT_WITH_CONDITION")
    assert "작품" not in accept
    assert "사진 부스" in accept and "시간" in accept
    ch2 = archived_chapter_content(quest_revision, "WANG_FIRST_DATE_PHOTO_BOOTH")
    assert ch2.definition.display.title == "썸타기"
