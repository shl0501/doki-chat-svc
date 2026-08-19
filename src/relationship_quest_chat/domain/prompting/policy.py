from __future__ import annotations

from relationship_quest_chat.domain.chapter.models import MeetingContext


def meeting_context_fact(context: MeetingContext) -> str:
    if context is MeetingContext.ARRANGED_INTRODUCTION:
        return (
            "두 사람은 소개를 통해 이 카페에서 처음 만나기로 약속했다. 서로의 이름은 알고 "
            "있지만, 상대의 성격이나 사생활을 이미 안다고 가정하지 않는다."
        )
    if context is MeetingContext.CHANCE_ENCOUNTER:
        return (
            "두 사람은 이 카페에서 우연히 처음 대화를 시작했다. 사용자가 직접 말하지 않은 "
            "이름, 약속, 공통 지인이나 사전 정보를 만들어 내지 않는다."
        )
    raise ValueError(f"unsupported meeting context: {context}")
