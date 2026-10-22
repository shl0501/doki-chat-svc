"""assessor 입력 fingerprint의 재현성(SDD 09 §8.2)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.application.assessment_fingerprint import (
    assessment_input_fingerprint,
)
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    build_pending_assessment_prompt_input,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.domain.content.aggregates import (
    GenerationModelConfigSelection,
)
from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput
from relationship_quest_chat.ports.chapter_run_repository import PersistedRun
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.paths import REPO_ROOT
from tests.support.pointer_manifest import load_ko_tree

_USER_MESSAGE = "오늘 커피 맛이 어때요?"
_CHARACTER_DIALOGUE = "생각보다 산미가 강하네요."


def default_content_repository() -> CompiledContentRepository:
    """adapters.http를 거치지 않고 같은 계약의 저장소를 만든다.

    tests/application은 adapters.http를 import할 수 없다(tests/architecture의 계층 규칙).
    모델 설정 선택은 adapters.http.service.default_content_repository와 같은
    application_policy()여야 한다 — fingerprint 핀이 modelConfigRevision에 걸려 있다.
    """

    import json
    from dataclasses import replace

    frozen = json.loads(
        (REPO_ROOT / "tests/fixtures/prompt_hashes/legacy-speech-wire.json").read_text()
    )
    tree = replace(
        load_ko_tree(REPO_ROOT / "data"), pointers=tuple(tuple(p) for p in frozen["pointers"])
    )
    compiled = AggregateCompiler(REPO_ROOT / "data").compile(
        tree,
        GenerationModelConfigSelection.application_policy(),
    )
    return CompiledContentRepository(compiled)


def _persisted() -> PersistedRun:
    content = default_content_repository().run_content(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        locale="ko",
    )
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "assessment-fingerprint-run",
        contract=content.chapter.contract,
        initial_state=content.chapter.definition.initial_state,
        assets=content.chapter.assets,
    )
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message=_USER_MESSAGE,
        character_dialogue=_CHARACTER_DIALOGUE,
    )
    assessment_pin = content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    return PersistedRun(
        run_id=snapshot.run_id,
        user_id="assessment-fingerprint-user",
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context=None,
        carryover_from_run_id=None,
        state_version=1,
        assessor_version=assessment_pin.prompt_version,
        snapshot=snapshot,
        content=content,
    )


@pytest.fixture
def persisted_run() -> PersistedRun:
    return _persisted()


@pytest.fixture
def committed_input(persisted_run: PersistedRun) -> AssessmentPromptInput:
    return build_assessment_prompt_input(
        persisted_run.snapshot,
        turn_no=1,
        meeting_context=None,
    )


def test_committed_input_fingerprint_is_unchanged(persisted_run, committed_input):
    """Phase A 이전에 저장된 잡의 input_fingerprint가 그대로 재현돼야 복구가 산다."""
    # 이 핀은 `pins.contentRef.releaseId`를 타고 활성 콘텐츠 릴리스 전체에 걸려 있어
    # 재발급이 있을 때마다 움직인다. 저장된 잡의 재현성은 그 잡이 자기 contentRef를
    # 함께 들고 있어서 성립하고, 이 값은 "지금 발행된 릴리스의 ch1"을 고정한다.
    # 마지막 이동: 2026-09-19 locale 스탬프가 membership material에 들어가면서
    # release id가 이동했다(migration 0025). 그 전 이동: 2026-09-17 축 없는
    # `initialState`로 활성 정의 재발급.
    assert assessment_input_fingerprint(persisted_run, 1, committed_input) == (
        "0a727224361a5ca68bde85f8d8706ac615c434782627343b115f6c1fefa9a031"
    )


def test_pending_and_retry_fingerprints_match(persisted_run):
    """같은 사용자 메시지·같은 history면 재시도가 이전 결과를 재사용할 수 있다."""
    first = build_pending_assessment_prompt_input(
        persisted_run.snapshot, user_message=_USER_MESSAGE, meeting_context=None
    )
    second = build_pending_assessment_prompt_input(
        persisted_run.snapshot, user_message=_USER_MESSAGE, meeting_context=None
    )
    assert assessment_input_fingerprint(persisted_run, 1, first) == (
        assessment_input_fingerprint(persisted_run, 1, second)
    )


def test_pending_fingerprint_differs_from_committed(persisted_run, committed_input):
    """대사가 빠진 것 **하나만**으로 fingerprint가 갈린다.

    `build_pending_assessment_prompt_input`을 그대로 부르면 history까지 함께 달라져서,
    대사가 동일해도 이 테스트가 통과해 버린다. 그래서 커밋된 입력에서 대사만 `None`으로
    바꿔 변수를 하나로 고정한다 — 이것이 커밋 직전 순간의 입력이기도 하다.
    """

    without_dialogue = replace(committed_input, character_dialogue=None)

    assert without_dialogue.history == committed_input.history
    assert without_dialogue.current_user_message == committed_input.current_user_message
    assert committed_input.character_dialogue == _CHARACTER_DIALOGUE
    assert assessment_input_fingerprint(persisted_run, 1, without_dialogue) != (
        assessment_input_fingerprint(persisted_run, 1, committed_input)
    )
