"""열린 run의 콘텐츠 언어를 다음 턴부터 바꾼다.

계정 언어를 바꾼 사용자가 하던 판으로 돌아오면 같은 run(턴·평가·공략도)을 이어가되
다음 대사부터 새 언어로 말해야 한다. 같은 릴리스 안에서 같은 chapter/character UID의
다른 언어 사본으로 snapshot pin(character/chapter/generation-profile version)과
`locale`·`voiceId`만 갈아 끼운다. 지난 대화·오프닝(turn 0)·평가 결과는 그대로 둔다.

판정 계약이 같은 사본만 받는다. 언어 사본끼리 달라도 되는 것은 서사 문자열인
`starting_relationship_canon`과 장면 키 `scene_key`뿐이고, 그 밖의 계약 필드(턴 한도·
게이트·정산 규칙)와 평가기 pin(prompt/schema/model/rule set)이 하나라도 다르면
`LocaleSwitchIncompatible`로 거절한다 — 호출자는 기존 언어로 이어간다.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from relationship_quest_chat.application.errors import (
    LocaleSwitchIncompatible,
    RunNotFound,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun

#: 언어 사본끼리 달라도 판정에 영향이 없는 계약 필드.
_LOCALIZED_CONTRACT_FIELDS = frozenset({"starting_relationship_canon", "scene_key"})


def _assessment_pin(content: RunContentBundle) -> tuple[Any, ...] | None:
    pin = content.chapter.prompt_bundle.assessment
    if pin is None:
        return None
    return (
        pin.prompt_version,
        pin.response_schema_version,
        pin.model_config_revision,
        pin.relationship_rule_set_version,
    )


def incompatibility(current: RunContentBundle, target: RunContentBundle) -> str | None:
    """두 언어 사본이 한 run 안에서 이어질 수 없는 이유. 이어질 수 있으면 None."""

    for field in dataclasses.fields(current.chapter.contract):
        if field.name in _LOCALIZED_CONTRACT_FIELDS:
            continue
        if getattr(current.chapter.contract, field.name) != getattr(
            target.chapter.contract, field.name
        ):
            return f"contract.{field.name}"
    if _assessment_pin(current) != _assessment_pin(target):
        return "assessment"
    return None


class RunLocaleSwitch:
    def __init__(self, handle: RunHandle) -> None:
        self._handle = handle

    def switch(
        self, run_id: str, *, user_id: str, locale: str, voice_id: str | None
    ) -> dict[str, Any]:
        repository = self._handle._repository
        try:
            persisted = repository.load_run(run_id, user_id=user_id)
        except UnknownRun as exc:
            raise RunNotFound(run_id) from exc
        if persisted.locale == locale and persisted.voice_id == voice_id:
            return _body(run_id, locale, voice_id, switched=False)
        if persisted.locale == locale:
            target = persisted.content
        else:
            # 같은 릴리스의 그 언어 사본. 없으면 LocaleNotAvailable(409) 그대로 올라간다.
            target = self._handle.current_content(
                persisted.character_uid,
                persisted.chapter_uid,
                release_id=persisted.content.ref.release_id,
                locale=locale,
            )
            reason = incompatibility(persisted.content, target)
            if reason is not None:
                raise LocaleSwitchIncompatible(f"locale copy differs in {reason}")
        try:
            repository.switch_run_locale(
                run_id,
                user_id=user_id,
                expected_ref=persisted.content.ref,
                content=target,
                locale=locale,
                voice_id=voice_id,
            )
        except UnknownRun as exc:
            raise RunNotFound(run_id) from exc
        return _body(run_id, locale, voice_id, switched=True)


def _body(run_id: str, locale: str, voice_id: str | None, *, switched: bool) -> dict[str, Any]:
    return {"runId": run_id, "locale": locale, "voiceId": voice_id, "switched": switched}


__all__ = ["RunLocaleSwitch", "incompatibility"]
