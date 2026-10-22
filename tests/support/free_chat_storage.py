"""FREE_CHAT 저장소 테스트가 공유하는 조립 헬퍼.

`tests/test_poc_store_persistence.py`의 "저장소를 직접 쓴다" 패턴을 따른다 — HTTP store를
거치지 않고 `ChapterRunRepository` 포트만 두드린다. 콘텐츠는 실제 `data/` 트리를 컴파일해
얻으므로(`CompiledContentRepository`) 박세라 4챕터의 발행 계약이 그대로 관통한다.

adapter가 자기 `content_repository`를 갖고 있으면(PostgreSQL) 그걸 쓰고, 없으면
(in-memory) 컴파일된 릴리스를 쓴다 — 한 헬퍼가 두 lane을 모두 태운다.
"""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from uuid import UUID

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.content.aggregates import (
    GenerationModelConfigSelection,
    RunContentBundle,
)
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import NewRun
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.paths import DATA_DIR
from tests.support.proposals import impact

DATA = DATA_DIR

# ch1(`PARK_SERA_FIRST_MEETING_CLUB`)의 게이트는 prerequisite 없이 `affinity` 하나다
# (SDD 09 §5). 목표는 50이므로 관심·배려·매력·진심을 고루 쌓아 66점을 만든다. 같은 코드를
# 반복하면 novelty가 깎이고 한 카테고리만 쌓으면 상한 40에 걸리므로 코드를 매 턴 바꾼다.
_PASS_STEPS = (
    (
        "안녕하세요, 여기 분위기 좋네요.",
        "그쵸? 저도 이 자리 마음에 들어요.",
        TurnAssessment(
            impacts=(
                impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
                impact(RelationshipAxis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            meaningful=True,
        ),
    ),
    (
        "평소에도 이런 자리 자주 오세요?",
        "가끔요. 오늘은 좀 특별하네요.",
        TurnAssessment(
            impacts=(impact(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    ),
    (
        "사실 저는 이런 자리가 처음이라 조금 긴장했어요.",
        "티 안 나던데요. 편하게 있어도 돼요.",
        TurnAssessment(
            impacts=(
                impact(RelationshipAxis.TRUST, "THOUGHTFUL_SELF_DISCLOSURE"),
                impact(RelationshipAxis.FAMILIARITY, "THOUGHTFUL_SELF_DISCLOSURE"),
            ),
            meaningful=True,
        ),
    ),
    (
        "오늘 피곤하셨을 텐데 이야기 들어줘서 고마워요.",
        "그렇게 말해주니 저도 좋네요.",
        TurnAssessment(
            impacts=(impact(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),),
            meaningful=True,
        ),
    ),
    (
        "아까 그 말투 진짜 웃겼어요. 저도 지지 않을 건데요.",
        "오, 받아치는 거 보니 재밌겠는데요.",
        TurnAssessment(
            impacts=(impact(RelationshipAxis.ATTRACTION, "PLAYFUL_BANTER"),),
            meaningful=True,
        ),
    ),
    (
        "다음엔 좀 더 조용한 데서 이야기해요.",
        "그거 좋네요. 여긴 소리가 너무 커서.",
        TurnAssessment(
            impacts=(impact(RelationshipAxis.FAMILIARITY, "THOUGHTFUL_PROPOSAL"),),
            meaningful=True,
        ),
    ),
)

_PROPOSAL = "다음에 저랑 따로 한 번 더 볼래요?"
_PROPOSAL_EVIDENCE = "따로 한 번 더 볼래요"
_FINAL_LINE = "좋아요. 그때는 좀 더 조용한 데서 봐요."


@lru_cache(maxsize=1)
def _compiled_repository() -> CompiledContentRepository:
    compiled = AggregateCompiler(DATA).compile(
        load_data_tree(DATA), GenerationModelConfigSelection.defaults()
    )
    return CompiledContentRepository(compiled)


def _content_repository(repository):
    """adapter가 들고 있는 콘텐츠 저장소가 있으면 그것, 없으면 컴파일된 릴리스."""

    return getattr(repository, "content_repository", None) or _compiled_repository()


def chapter_content(
    repository, chapter_uid: UUID, *, release_id: str | None = None
) -> RunContentBundle:
    return _content_repository(repository).run_content(
        character_uid=PARK_SERA_CHARACTER_UID,
        chapter_uid=chapter_uid,
        release_id=release_id,
        locale="ko",
    )


def gated_content(
    repository,
    chapter_uid: UUID = PARK_SERA_CH1_UID,
    *,
    release_id: str | None = None,
) -> RunContentBundle:
    """gate_table이 있는(= 기존 규칙이 그대로 걸리는) 박세라 챕터 콘텐츠."""

    return chapter_content(repository, chapter_uid, release_id=release_id)


def free_chat_content(repository, *, release_id: str | None = None) -> RunContentBundle:
    """gate_table이 없는 통화 챕터 콘텐츠 — 저장소 분기의 판별자다."""

    return chapter_content(repository, PARK_SERA_VIDEO_CALL_UID, release_id=release_id)


def _start(run_id: str, content: RunContentBundle):
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=content.chapter.contract,
        assets=content.chapter.assets,
        initial_state=content.chapter.definition.initial_state,
    )
    return runtime, snapshot


def new_run(
    repository,
    run_id: str,
    content: RunContentBundle,
    *,
    background: str | None = None,
    carryover_from_run_id: str | None = None,
    user_id: str = "u1",
    meeting_context: str | None = None,
):
    """`content`가 고정한 챕터로 run 하나를 연다. 만들어진 초기 스냅샷을 돌려준다."""

    runtime, snapshot = _start(run_id, content)
    repository.create_run(
        NewRun(
            run_id=run_id,
            user_id=user_id,
            character_uid=PARK_SERA_CHARACTER_UID,
            chapter_uid=content.chapter.chapter_uid,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            content=content,
            background=background,
        ),
        initial_snapshot=snapshot,
    )
    return snapshot


def passed_gate_run(
    repository,
    *,
    user_id: str = "u1",
    release_id: str | None = None,
    content: RunContentBundle | None = None,
    run_id: str = "run_ch1_pass",
) -> str:
    """PASS로 완주한 게이트 run 하나를 만들고 그 run id를 돌려준다.

    통화가 이어 붙을 사슬의 앞칸이다. 콘텐츠를 고르는 방법은 두 가지다.

    - `content=`: 이 번들로 ch1 run을 연다. **실제로 발행된 다른 릴리스**를 쓰는 PG
      테스트가 이 경로를 쓴다(`_insert_content_snapshot`의 exact-selection이 통과해야 하므로
      ref를 손으로 조작할 수 없다).
    - `release_id=`: `AggregateVersionRef.release_id`만 갈아끼운다. typed aggregate는
      그대로이므로 `validate_run_content_bundle`은 통과한다 — 릴리스를 두 개 발행할 필요가
      없는 in-memory 테스트용이다.
    """

    if content is None:
        content = gated_content(repository, PARK_SERA_CH1_UID)
        if release_id is not None:
            content = replace(content, ref=replace(content.ref, release_id=release_id))

    snapshot = new_run(
        repository,
        run_id,
        content,
        user_id=user_id,
        meeting_context="CHANCE_ENCOUNTER",
    )
    runtime = ChapterRuntime()
    version = repository.load_run(run_id).state_version

    for turn_no, (user_message, dialogue, assessment) in enumerate(_PASS_STEPS, start=1):
        before = snapshot
        snapshot = runtime.commit_dialogue(
            before, user_message=user_message, character_dialogue=dialogue
        )
        version = repository.commit_turn(
            run_id,
            expected_state_version=version,
            before=before,
            after=snapshot,
            client_message_id=None,
            enqueue_assessment=False,
        )
        before = snapshot
        snapshot = runtime.submit_assessment(before, turn_no=turn_no, assessment=assessment)
        repository.record_assessment(run_id, turn_no=turn_no, before=before, after=snapshot)

    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before, user_message=_PROPOSAL, evidence=_PROPOSAL_EVIDENCE
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=before, after=snapshot
    )

    before = snapshot
    snapshot = runtime.settle(before)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS, snapshot.settlement
    version = repository.record_settlement(
        run_id, expected_state_version=version, before=before, after=snapshot
    )

    before = snapshot
    snapshot = runtime.complete(before, final_character_dialogue=_FINAL_LINE)
    repository.record_completion(
        run_id,
        expected_state_version=version,
        before=before,
        after=snapshot,
    )
    return run_id




def start_free_chat_runtime(chapter_uid):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    content = resolve_quest_chapter(source, quest, chapter_uid)
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "run_x",
        contract=content.contract,
        initial_state=content.definition.initial_state,
        assets=content.assets,
    )
    return runtime, snapshot
