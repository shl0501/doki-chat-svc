from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.application.errors import BadRequest
from relationship_quest_chat.application.pipeline import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterStatus, MeetingContext
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    ChapterContent,
    RunContentBundle,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import R5Persona
from relationship_quest_chat.domain.prompting.split import r5_prompt_version_for
from relationship_quest_chat.domain.relationship.affinity import (
    AffinityCategory,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
    TurnAffinity,
)
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.relationship.mood import MoodStep, mood_step
from relationship_quest_chat.domain.turn_output import GenerationJob, public_generation_status

LOGGER = logging.getLogger("relationship_quest_chat.application.run_support")

# Final-proposal assessment barrier (spec §6): how long settlement waits for the
# assessment worker to project every ordinary turn up to the cutoff.
DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS: float = 10.0
FINAL_BARRIER_POLL_SECONDS: float = 0.25

# 한 quest session이 동시에 가질 수 있는 열린 run은 하나뿐이다 — 스키마의
# `uq_chapter_runs_open` 부분 유니크 인덱스 술어와 같은 집합.
OPEN_STATUSES = frozenset({ChapterStatus.ACTIVE, ChapterStatus.RESOLVING})

# 계보가 이미 열린 run에 점유돼 있을 때의 단일 메시지. 저장소의 `OpenRunExists`는
# ChapterRepositoryError라 세션 경로에서 SessionCreateFailed(503)로 갈 수 있으므로,
# 이 조건은 반드시 BadRequest(400)로 바꿔서 내보낸다.
CARRYOVER_LINEAGE_OPEN = "carryover lineage already has an open run"

# 후속 챕터는 선행 PASS가 있을 때만 연다. carryover를 고르지 않은 「기억 없이
# 시작」도 이 문을 통과해야 한다 — 잠금은 기억 부착이 아니라 선행 클리어다.
CHAPTER_LOCKED = "chapter is locked: required predecessors have not been cleared"

# 통화가 `create_run`에서 열린 run에 졌을 때의 메시지. 게이트 챕터의
# `CARRYOVER_LINEAGE_OPEN`과 나눈다 — 통화의 계보는 호출자가 고르는 것이 아니라
# 서버가 계산하므로, "carryover 계보가 점유됐다"는 진단은 사용자가 할 수 있는 일을
# 잘못 가리킨다. 통화에서 이 경합의 올바른 처방은 그냥 재시도다.
FREE_CHAT_ALREADY_OPEN = "a free chat run is already open; retry"

# The owner a request is attributed to when it carries no identity. Local mode has no
# gateway to fill `X-User-Id` (spec §2 assumes one), so app.py resolves a missing header
# to this fixed local user and every store entry point defaults its `user_id` to it —
# which is also what keeps every pre-identity call site (tests, scripts) working
# unchanged. Runs created before this task were stored under exactly this id.
DEFAULT_LOCAL_USER_ID = "local-dev-user"

# The serving r5 wire: `PipelineFactory` compiles every prompt with
# `SplitPromptCompiler(writer_register="v2")` and the default assessor vocabulary.
# The two knobs are handed to the compiler's own version resolver below rather than
# re-typing the resulting names here — a run's stored pin cannot drift from the wire
# that actually compiled its prompts.
WRITER_REGISTER = "v2"
ASSESSOR_VOCABULARY = "v2"

# quest-v1 compatibility defaults. quest-v2 takes all three revisions from its pinned
# split prompt bundle.
MODEL_CONFIGS: dict[str, str] = {
    "dialogue": DIALOGUE_MODEL_CONFIG_VERSION,
    "assessor": ASSESSOR_MODEL_CONFIG_VERSION,
    "final": FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
}

# 생성 오프닝이 provider·safety 실패로 넘어졌을 때 쓰는 결정적 폴백 문구(`source=fallback`).
# 저작된 첫 마디의 정본은 챕터 콘텐츠(`chapterDefinition.opening`)이지 이 상수가 아니다.
CHAPTER_OPENING_LINE = "안녕하세요, 반가워요."


def chapter_opening_line(locale: str) -> str:
    """생성 실패 시 run이 pin한 언어로 첫 마디를 보존한다."""
    return {
        "en": "Hello, nice to meet you.",
        "ja": "こんにちは、お会いできてうれしいです。",
        "hi": "नमस्ते, आपसे मिलकर अच्छा लगा।",
        "es": "Hola, mucho gusto.",
        "yue": "你好，好開心識到你。",
    }.get(locale, CHAPTER_OPENING_LINE)


def history_from_turns(turns: tuple[Any, ...]) -> tuple[ChatMessage, ...]:
    """Committed dialogue turns as an alternating user/character `ChatMessage`
    tuple — the same shape `evaluation/split_chapter_live.py`'s turn loop builds
    for `DialoguePromptInput.history`/`AssessmentPromptInput.history`."""

    messages: list[ChatMessage] = []
    for turn in turns:
        messages.append(ChatMessage(ChatRole.USER, turn.user_message))
        messages.append(ChatMessage(ChatRole.ASSISTANT, turn.character_dialogue))
    return tuple(messages)


def history_with_opening(snapshot: ChapterSnapshot) -> tuple[ChatMessage, ...]:
    """Ordinary-turn prompt history, with a pinned opening as the first assistant line."""

    turns = history_from_turns(snapshot.dialogue_turns)
    if not snapshot.opening_dialogue:
        return turns
    return (ChatMessage(ChatRole.ASSISTANT, snapshot.opening_dialogue), *turns)


def _spoken(text: str) -> str:
    return " ".join(text.split())


def chapter_session_history(
    snapshot: ChapterSnapshot, *, generated_text: str
) -> tuple[dict[str, str], ...]:
    """This chapter run's dialogue so far, excluding the new character line.

    Turn 0 therefore omits the opening itself; later turns start with the opening
    character line.
    """

    messages: list[dict[str, str]] = []
    if snapshot.opening_dialogue:
        messages.append({"role": "character", "text": snapshot.opening_dialogue})
    for turn in snapshot.dialogue_turns:
        messages.append({"role": "user", "text": turn.user_message})
        messages.append({"role": "character", "text": turn.character_dialogue})
    spoken = _spoken(generated_text)
    if messages and messages[-1]["role"] == "character" and _spoken(messages[-1]["text"]) == spoken:
        messages.pop()
    return tuple(messages)


@dataclass
class RunRecord:
    """A request-owned projection of one persisted run.

    Everything here is either rebuilt from canonical UIDs plus `chapter_key` (pipeline,
    persona) or reconstructed from the repository (snapshot, lineage archives).
    A subsequent request rebuilds the projection from the repository instead of
    sharing this mutable record.
    """

    run_id: str
    character_uid: UUID
    chapter_uid: UUID
    chapter_key: str
    # Authoritative copy lives in the repository; this field is the value loaded for
    # the current request, advanced in step with each successful port write.
    snapshot: ChapterSnapshot
    # Required so each projection states its pipeline explicitly.
    pipeline: ChapterModelPipeline | None
    persona: R5Persona
    meeting_context: MeetingContext | None
    character_slug: str | None = None
    chapter_slug: str | None = None
    # Durable owner identity, also used for owner-scoped lineage reads.
    # The default matches the local-user default on the service methods.
    user_id: str = DEFAULT_LOCAL_USER_ID
    # 음성 채널의 voice-service Voice UUID pin (chapter_runs.voice_id 사본).
    # None이면 이 run의 발화는 자막 폴백이다.
    voice_id: str | None = None
    # 캐릭터가 부를 사용자 이름 (chapter_runs.user_display_name 사본).
    user_display_name: str | None = None
    # 이 run이 pin한 콘텐츠 언어 (chapter_runs.locale 사본).
    locale: str = DEFAULT_CONTENT_LOCALE
    # Lineage (계보): the archives of chapters this run's quest session already
    # completed, and — once this run itself completes — the archive this run
    # contributes to lineage. Neither is stored: both are pure projections of the
    # runs' own transcripts (`lineage_archive_of`), rebuilt on rehydration.
    prior_archives: tuple[ChapterDialogueArchive, ...] = ()
    # 이 run이 계보에 기여하는 archive(이름은 역사적이다). 게이트가 있는 챕터는 PASS
    # 정산 전사이고, 게이트가 없는 통화는 실제로 주고받은 일반 턴 전사다. 어느 쪽도
    # 아니면(미완·PASS 아님·턴 없는 통화) None이다.
    pass_archive: ChapterDialogueArchive | None = None
    carryover_from_run_id: str | None = None
    # `chapter_runs.state_version` as of the last load/write — passed back as
    # `expected_state_version` on the next transition (optimistic lock).
    state_version: int = 0
    # Immutable content persisted with the run; no runtime source lookup is needed.
    content: RunContentBundle | None = None
    chapter_content: ChapterContent | None = None
    character_display_name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.character_uid, UUID):
            raise TypeError("character_uid must be a UUID")
        if not isinstance(self.chapter_uid, UUID):
            raise TypeError("chapter_uid must be a UUID")
        if not self.chapter_key.strip():
            raise ValueError("chapter_key must not be empty")

    @property
    def pending_final(self) -> bool:
        """Whether a committed final proposal is still missing its character line.

        Derived, not stored, and covers **both** ways the terminal turn can stop
        halfway, because the proposal must never be resubmitted either way:

        * settlement written, `generate_final_dialogue` failed — the common case;
        * settlement NOT written, because `begin_final` and `record_settlement` are two
          atomic writes and the second one failed. Without this, such a run has a
          proposal but no settlement, is no longer ACTIVE, and every later message
          answers `CHAPTER_NOT_ACTIVE` forever.

        Either way the next `send_message` (with ANY message) resumes through
        `_retry_final`, which settles first when the settlement is the missing piece.
        Because this reads the persisted snapshot, a restarted process resumes too.
        """

        snapshot = self.snapshot
        if snapshot is None:  # carryover-bookkeeping-only record
            return False
        return (
            snapshot.status is ChapterStatus.RESOLVING
            and snapshot.final_proposal is not None
            and snapshot.final_character_dialogue is None
        )


def lineage_chain(rec: RunRecord) -> tuple[ChapterDialogueArchive, ...]:
    """This run's predecessors plus its own lineage archive.

    계보에 기여하는 run은 두 모양이다 — PASS로 완료된 게이트 챕터와, 실제로 대화가
    오간 뒤 끊긴 통화. 둘 다 `pass_archive`에 투영돼 있다(`lineage_archive_of`).
    """

    if rec.pass_archive is None:
        raise ValueError("carryover run has no lineage archive")
    return (*rec.prior_archives, rec.pass_archive)


def close_without_settlement(handle: Any, rec: RunRecord) -> RunRecord:
    """정산 없이 run을 닫고 계보 archive까지 확정한다 — 통화 끊기 한 곳.

    두 호출자가 같은 전이를 쓴다: 사용자가 명시적으로 끊는 `ChapterEnd.end`와, 다음
    접속이 남아 있던 ACTIVE 통화를 먼저 정리하는 journey의 자동 닫기. 손으로 두 벌을
    적으면 한쪽만 archive를 갱신하는 식으로 갈라진다.

    이미 COMPLETED면 저장소를 다시 쓰지 않는다(멱등). 닫힌 run의 `pass_archive`는
    이 시점에 다시 투영한다 — 통화는 정산이 아니라 **실제로 오간 일반 턴**이 계보에
    들어가고, 한 턴도 없이 끊긴 통화는 아무것도 남기지 않는다.
    """

    # 함수 안에서 import한다: `assessment_input`이 모듈 최상단에서 `run_support`의
    # `history_from_turns`를 가져오므로, 여기서 최상단 import를 쓰면 순환이 된다.
    from relationship_quest_chat.application.assessment_input import lineage_archive_of

    before = rec.snapshot
    ended = handle._runtime.end_without_settlement(before)
    if ended is not before:
        rec.state_version = handle._repository.record_completion(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=ended,
            client_message_id=None,
        )
        rec.snapshot = ended
    rec.pass_archive = lineage_archive_of(rec.snapshot, chapter_uid=rec.chapter_uid)
    return rec


def stored_dialogue(snapshot: ChapterSnapshot, turn_no: int) -> str | None:
    """The character line committed for `turn_no`, normal turn or terminal turn.

    The terminal turn is not in the snapshot's `dialogue_turns` — it is the proposal
    plus the final line — so it is matched separately here. Its key is written by
    `record_completion` rather than `commit_turn`, but the lookup is the same one.
    """

    for turn in snapshot.dialogue_turns:
        if turn.turn_no == turn_no:
            return turn.character_dialogue
    if (
        snapshot.final_proposal is not None
        and snapshot.final_proposal.turn_no == turn_no
        and snapshot.final_character_dialogue is not None
    ):
        return snapshot.final_character_dialogue
    return None


def prompt_version_pins(
    contract: ChapterContract, bundle: SplitPromptBundle | None = None
) -> dict[str, dict[str, str]]:
    """The three prompt versions this run's generation will actually compile with.

    Resolved through the compiler's own version resolver from the chapter's dialogue
    policy id plus the two fixed wire knobs, so the stored pin cannot name a wire the
    service does not run. The `hash` key the port allows is deliberately absent: compile-time
    prompt hashes are observability work this task does not do.
    """

    if bundle is not None:
        # 계약이 없는 역할(자유 통화의 assessor·final)은 pin할 wire가 없으므로 뺀다.
        pins = {"dialogue": {"version": bundle.dialogue.prompt_version}}
        if bundle.assessment is not None:
            pins["assessor"] = {"version": bundle.assessment.prompt_version}
        if bundle.final_dialogue is not None:
            pins["final"] = {"version": bundle.final_dialogue.prompt_version}
        return pins
    policy_id = contract.dialogue_policy_id
    return {
        "dialogue": {
            "version": r5_prompt_version_for(
                policy_id, kind="dialogue", writer_register=WRITER_REGISTER
            )
        },
        "assessor": {
            "version": r5_prompt_version_for(
                policy_id, kind="assessment", vocabulary=ASSESSOR_VOCABULARY
            )
        },
        "final": {
            "version": r5_prompt_version_for(
                policy_id, kind="final", writer_register=WRITER_REGISTER
            )
        },
    }


def model_config_pins(
    chapter_content: ChapterContent | None,
) -> dict[str, str]:
    if chapter_content is None:
        return dict(MODEL_CONFIGS)
    bundle = chapter_content.prompt_bundle
    pins = {"dialogue": bundle.dialogue.model_config_revision}
    if bundle.assessment is not None:
        pins["assessor"] = bundle.assessment.model_config_revision
    if bundle.final_dialogue is not None:
        pins["final"] = bundle.final_dialogue.model_config_revision
    return pins


def generation_payload(job: GenerationJob) -> dict[str, str]:
    """Translate worker-internal states to the compact run DTO contract."""

    return {
        "generationJobId": job.job_id,
        "status": public_generation_status(job.status),
    }


def session_run_id(
    *, user_id: str, character_uid: UUID, chapter_uid: UUID, idempotency_key: str
) -> str:
    """Stable opaque aggregate id for a durable session-open command replay."""

    if not isinstance(character_uid, UUID):
        raise TypeError("character_uid must be a UUID")
    if not isinstance(chapter_uid, UUID):
        raise TypeError("chapter_uid must be a UUID")
    material = "\x1f".join((user_id, str(character_uid), str(chapter_uid), idempotency_key))
    return f"run_{hashlib.sha256(material.encode('utf-8')).hexdigest()[:24]}"


def resolve_meeting_context(
    chapter_key: str,
    raw: str | None,
    *,
    authored_contexts: tuple[tuple[str, str], ...] | None = None,
) -> MeetingContext | None:
    """Keep a meeting-context fact only when this chapter authored one.

    Authored `meetingContexts` (any first-meeting definition, including Wang) win.
    The `FIRST_MEETING_CAFE` id is the legacy module-path fallback. Unspecified
    first-meeting runs default to a chance encounter. Chapters with an empty
    map (ch2/ch3) pass `None` through.
    """

    if authored_contexts is not None:
        if not authored_contexts:
            return None
        if raw is None:
            return MeetingContext.CHANCE_ENCOUNTER
        if raw not in dict(authored_contexts):
            raise BadRequest(f"unknown meetingContext: {raw}")
        return MeetingContext(raw)
    if chapter_key != "FIRST_MEETING_CAFE":
        return None
    if raw is None:
        return MeetingContext.CHANCE_ENCOUNTER
    try:
        return MeetingContext(raw)
    except ValueError as exc:
        raise BadRequest(f"unknown meetingContext: {raw}") from exc


# 차감 reason code의 한국어 표시명(SDD 09 §7 "표시명 문자열은 chat-svc 상수").
# 긍정 쪽 표시명은 카테고리가 갖고 있지만(AffinityCategory.display_name) 차감 코드에는
# 카테고리가 없어서 그 짝이 여기 있다. 칩 문구는 표현이라 application이 소유한다 —
# 앱이 이 문자열을 자기 것으로 다시 매핑해도 계약은 깨지지 않는다. 어휘가 늘었는데
# 표시명을 빠뜨리면 칩에 코드 문자열이 그대로 노출되므로,
# tests/application/test_run_query_affinity.py가 이 표와 규칙표의 코드 집합을 맞춘다.
PENALTY_DISPLAY_NAMES: Mapping[str, str] = MappingProxyType(
    {
        "PRESSURE_OR_HOSTILITY": "압박",
        "DISENGAGED_RESPONSE": "무성의",
        "SELF_ABSORBED": "자기중심",
        "RUSHED_INTIMACY": "과속",
        "DISMISSIVE": "무시",
        "AWKWARD_OVERSTEP": "눈치 없음",
        "INCONSISTENT": "번복",
    }
)

#: 점수가 움직이지 않은 턴의 칩 문구.
NO_CHANGE_LABEL = "변화 없음"


def reaction(
    state: RelationshipState,
    assessment: TurnAssessment,
    *,
    turn_affinity: TurnAffinity | None = None,
    rules: AffinityRules | None = None,
) -> dict[str, Any]:
    """이 턴 하나를 요약한 칩(SDD 09 §7).

    공략도 게이트가 있는 계약에서는 그 턴 합(turn_total)의 부호 하나가 극성·카테고리·
    문구를 모두 정한다. 셋을 같은 부호에 묶는 것이 이 함수의 규칙이다 — 카테고리 상한에
    걸려 gain이 전부 0이 된 턴은 top_category가 남아 있어도 점수가 움직이지 않았으므로,
    "관심"이라고 적힌 칩이 오르지 않은 점수를 가리키는 일이 없어야 한다.

    게이트가 없는 계약(공략도를 저작하지 않은 아카이브 정의)에는 그 턴 합이 없다. 예전에는
    그때 4축 변화 합을 읽었는데 축이 사라졌으므로 셀 것이 남지 않았다 — 극성은 중립이고
    category·turnTotal은 비운다. 그런 run은 DTO의 affinity도 null이다. 축이 굳은 뒤로
    이 합은 이미 언제나 0이었으므로 극성은 예전과 같은 값이다.
    """
    reasons = [proposal.reason_code for proposal in (*assessment.impacts, *assessment.reasons)]
    if turn_affinity is None:
        return {
            "polarity": _polarity(0),
            "category": None,
            "turnTotal": None,
            "label": NO_CHANGE_LABEL,
            "reasonCodes": reasons,
        }
    if rules is None:
        # 차감 표는 규칙 버전에 핀돼 있다. 버전을 추측해서 고른 코드는 다른 표의 최대
        # 차감을 가리킬 수 있으므로, 원장을 매긴 그 규칙을 부르는 쪽이 함께 넘겨야 한다.
        raise ValueError("affinity reaction requires the rules the ledger was scored with")
    total = turn_affinity.turn_total
    category = turn_affinity.top_category if total > 0 else None
    return {
        "polarity": _polarity(total),
        "category": category.value if category is not None else None,
        "turnTotal": total,
        "label": _affinity_label(turn_affinity, reasons, rules),
        "reasonCodes": reasons,
    }


def _polarity(total: int) -> str:
    if total > 0:
        return "POSITIVE"
    if total < 0:
        return "NEGATIVE"
    return "NEUTRAL"


def _affinity_label(
    turn_affinity: TurnAffinity,
    reason_codes: Sequence[str],
    rules: AffinityRules,
) -> str:
    total = turn_affinity.turn_total
    if total > 0:
        category = turn_affinity.top_category
        if category is not None:
            return category.display_name
        return "호감 상승" if rules.version == "affinity-rules-v2" else NO_CHANGE_LABEL
    if total < 0:
        code = _largest_penalty_code(reason_codes, rules)
        if code is None:
            return "호감 하락" if rules.version == "affinity-rules-v2" else NO_CHANGE_LABEL
        return PENALTY_DISPLAY_NAMES.get(code, code)
    return NO_CHANGE_LABEL


def _largest_penalty_code(reason_codes: Sequence[str], rules: AffinityRules) -> str | None:
    """이 턴에서 가장 크게 깎은 코드. 동점이면 코드 문자열 정렬 앞이 이긴다.

    같은 턴을 몇 번 읽어도 같은 문구가 나와야 하므로 assessor가 준 코드 순서에 기대지
    않는다 — 정렬한 뒤 첫 최대값을 고르는 것이 그 결정성이다.
    """

    penalties = [
        (code, rules.penalty_by_code[code])
        for code in sorted(set(reason_codes))
        if code in rules.penalty_by_code
    ]
    if not penalties:
        return None
    return max(penalties, key=lambda item: item[1])[0]


def affinity_ledger(
    snapshot: ChapterSnapshot,
) -> tuple[AffinityLedger, AffinityGate, AffinityRules] | None:
    """이 run의 공략도를 evidence 원장에서 다시 계산한다(SDD 09 §9).

    점수는 저장하지 않는다. 챕터 구간은 열 턴 이하라 재계산이 싸고, 저장하면 원장과
    점수가 어긋난 run을 만들 수 있다 — 같은 원장·게이트·규칙이면 언제나 같은 값이다.
    게이트 표가 없는 계약(자유 통화)과 공략도를 저작하지 않은 계약은 None이다.
    """

    gate_table = snapshot.contract.gate_table
    gate = gate_table.affinity if gate_table is not None else None
    if gate is None:
        return None
    rules = AffinityRules.for_version(gate.rules_version)
    ledger = AffinityLedger.from_evidence(snapshot.evidence_ledger, gate=gate, rules=rules)
    return ledger, gate, rules



def dialogue_mood(snapshot: ChapterSnapshot) -> MoodStep | None:
    """이번 대사에 넣을 지금 마음 단계. 공략도가 없는 계약(자유 통화)은 None이다.

    평가가 끝난 턴까지만 원장에 있으므로 직전 턴 평가가 아직이면 한 턴 늦게 따라온다.
    점수를 못 읽는 run이어도 대사는 막지 않는다 — 시작 단계로 렌더되도록 None을 낸다.
    """

    try:
        resolved = affinity_ledger(snapshot)
    except RelationshipRuleViolation as exc:
        LOGGER.warning("dialogue mood omitted for run %s: %s", snapshot.run_id, exc)
        return None
    if resolved is None:
        return None
    ledger, gate, _ = resolved
    return mood_step(ledger, gate)


def mood_from_turn_reasons(
    contract: ChapterContract,
    run_id: str,
    turns: tuple[tuple[int, frozenset[str]] | tuple[int, frozenset[str], int | None], ...],
) -> MoodStep | None:
    """실행 상태 경로용. evidence 원장 대신 턴별 이유 코드로 같은 단계를 낸다."""

    gate_table = contract.gate_table
    gate = gate_table.affinity if gate_table is not None else None
    if gate is None:
        return None
    try:
        rules = AffinityRules.for_version(gate.rules_version)
        ledger = AffinityLedger.from_turn_reasons(run_id, turns, gate=gate, rules=rules)
    except RelationshipRuleViolation as exc:
        LOGGER.warning("dialogue mood omitted for run %s: %s", run_id, exc)
        return None
    return mood_step(ledger, gate)

def affinity_payload(snapshot: ChapterSnapshot) -> dict[str, Any] | None:
    """DTO의 affinity 블록(SDD 09 §7). 공략도가 없는 계약이면 None.

    lastTurn은 원장이 기록한 그대로다 — topCategory는 gain이 상한에 걸려 0이 되어도
    남는다. 사용자에게 보이는 문구는 reaction이 정하고, 여기는 그 근거를 싣는다.

    원장이나 게이트가 이 코드가 모르는 이유 코드·점수표를 담고 있으면(어휘가 앞서 나간 run,
    아직 배포되지 않은 rulesVersion) 표시용 블록만 None으로 내리고 경고를 남긴다. 조회는
    읽기다 — 대본·정산·4축이 멀쩡한 run을 점수 하나 때문에 통째로 500으로 돌려주지 않는다.
    정산 경로(`domain/chapter/settlement.py`)는 반대로 그 예외를 그대로 올린다: 거기서는
    틀린 점수가 오류보다 나쁘다.
    """

    try:
        resolved = affinity_ledger(snapshot)
    except RelationshipRuleViolation as exc:
        LOGGER.warning("affinity block omitted for run %s: %s", snapshot.run_id, exc)
        return None
    if resolved is None:
        return None
    ledger, gate, _ = resolved
    last = ledger.turns[-1] if ledger.turns else None
    return {
        "score": ledger.score,
        "target": gate.target,
        "rulesVersion": ledger.rules_version,
        "categoryTotals": {
            category.value: ledger.category_totals[category] for category in AffinityCategory
        },
        "lastTurn": None
        if last is None
        else {
            "turnNo": last.turn_no,
            "turnTotal": last.turn_total,
            "topCategory": last.top_category.value if last.top_category is not None else None,
            "gains": [[code, points] for code, points in last.gains],
            "penalty": last.penalty,
        },
    }


def assessment_ready_payload(
    snapshot: ChapterSnapshot,
    *,
    turn_no: int,
    assessment: TurnAssessment,
) -> dict[str, Any] | None:
    """평가가 원장에 반영된 직후 그 턴 하나를 요약한 전달용 블록(SDD 09 §7).

    공략도 게이트가 없는 계약은 None이다 — 그런 run에는 보낼 칩이 없고 DTO의 affinity도
    null이다. reaction에 넘기는 prev가 빈 dict인 것은 생략이 아니라 계약이다: 게이트가 있는
    분기는 4축 변화 합을 읽지 않고 turn_affinity만 보며, 게이트가 없는 분기는 이 함수가
    이미 위에서 None으로 빠져나간 뒤라 도달하지 않는다.
    """

    resolved = affinity_ledger(snapshot)
    if resolved is None:
        return None
    ledger, _gate, rules = resolved
    turn = next((item for item in ledger.turns if item.turn_no == turn_no), None)
    if turn is None:
        return None
    return {
        "turnNo": turn_no,
        "affinity": affinity_payload(snapshot),
        "reaction": reaction(snapshot.state, assessment, turn_affinity=turn, rules=rules),
    }


# quest-v1 compatibility copies of each chapter's evaluation response context.
# quest-v2 reads these strings from its pinned split prompt bundle.
#
# Byte-verbatim copies of each chapter's own evaluation-runner response-context
# source. HTTP adapter code must not import `relationship_quest_eval.*`,
# so these are duplicates, not re-exports —
# `packages/relationship-quest-eval/tests/test_response_context_parity.py`'s
# `test_response_context_matches_evaluation_source_ch{1,2,3}` import each evaluation
# original (in a test only) and assert byte-identical output, so the three cannot
# silently drift.
#
# The three dicts are genuinely different, not one shared source split three ways:
# ch1's `pass_act` is ACCEPT_WITH_CONDITION (no ACCEPT entry), while ch2 and ch3 both
# use ACCEPT — but ch2 and ch3 still carry their own distinct wording, confirmed by
# reading both evaluation modules directly (they are not the same dict reused).
#
# ch1 source: `evaluation.split_chapter_live._response_context`'s inline dict
# (split_chapter_live.py:1065-1074).
_CH1_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT_WITH_CONDITION: (
        "제안은 반갑게 받아들이되 작품과 구체적인 일정은 함께 정하도록 선택권을 남긴다."
    ),
    ObjectiveAct.DEFER: (
        "제안을 비난하지 않되 아직 이르다는 뜻을 분명히 하고 약속을 확정하지 않는다."
    ),
    ObjectiveAct.DECLINE: ("불편한 이유를 장황하게 설교하지 않고 이번 제안을 분명히 거절한다."),
}

# ch2 source: `evaluation.first_date_chapter_live._FIRST_DATE_RESPONSE_CONTEXTS`
# (first_date_chapter_live.py:61-73).
_CH2_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT: (
        "서로의 마음이 같다는 것을 분명하고 따뜻하게 받아들이고, 과장된 선언 없이 더 "
        "자주 보고 싶다는 뜻을 전한다."
    ),
    ObjectiveAct.DEFER: (
        "확인 발화를 비난하지 않되 아직 서로를 더 알아가야 한다는 뜻을 분명히 하고 "
        "관계를 확정하지 않는다."
    ),
    ObjectiveAct.DECLINE: (
        "정중하지만 분명하게 마음이 같지 않다는 뜻을 전하고 관계 진전을 거절한다."
    ),
}

# ch3 source: `evaluation.some_date_chapter_live._SOME_DATE_RESPONSE_CONTEXTS`
# (some_date_chapter_live.py:53-65).
_CH3_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT: (
        "고백을 분명하고 따뜻하게 받아들이고, 술기운이나 분위기 탓으로 돌리지 않은 채 "
        "서로 연인이 되자는 뜻을 전한다."
    ),
    ObjectiveAct.DEFER: (
        "고백을 비난하지 않되 지금 바로 관계를 확정하지 않고 더 천천히 확인하자는 뜻을 "
        "분명히 전한다."
    ),
    ObjectiveAct.DECLINE: (
        "정중하지만 분명하게 같은 마음이 아니라는 뜻을 전하고 연인 관계 진전을 거절한다."
    ),
}

_RESPONSE_CONTEXTS_BY_CHAPTER: dict[str, dict[ObjectiveAct, str]] = {
    "FIRST_MEETING_CAFE": _CH1_RESPONSE_CONTEXTS,
    "FIRST_DATE_MUSICAL": _CH2_RESPONSE_CONTEXTS,
    "SOME_DATE_YAJANG": _CH3_RESPONSE_CONTEXTS,
}


def response_context(
    chapter_key: str,
    settlement: FinalSettlementDecision,
    chapter_content: ChapterContent | None = None,
) -> str:
    """Chapter-aware response-context resolver — dispatches to the chapter's own
    verbatim-copied dict by authored `chapter_key`. A single ch1-only dict cannot serve every
    chapter: ch2/ch3's `pass_act` is `ACCEPT`, which does not exist in ch1's
    ACCEPT_WITH_CONDITION/DEFER/DECLINE dict and would `KeyError`."""
    if chapter_content is not None:
        assert settlement.required_character_act is not None
        return chapter_content.prompt_bundle.final_dialogue.response_context_for(
            settlement.required_character_act.value
        )
    return _RESPONSE_CONTEXTS_BY_CHAPTER[chapter_key][settlement.required_character_act]


# Underscore aliases so moved method bodies keep the original local names.
_history_from_turns = history_from_turns
_stored_dialogue = stored_dialogue
_prompt_version_pins = prompt_version_pins
_model_config_pins = model_config_pins
_generation_payload = generation_payload
_session_run_id = session_run_id
_resolve_meeting_context = resolve_meeting_context
_reaction = reaction
_lineage_chain = lineage_chain
