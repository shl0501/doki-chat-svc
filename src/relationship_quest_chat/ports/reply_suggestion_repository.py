"""Persistence port for reply suggestions (design §7).

한 세트는 **캐릭터 응답 하나**에 붙는다. `based_on_turn_no = 0`은 확정 opening이고,
`based_on_turn_no = N (N ≥ 1)`은 그 run의 N번째 확정 캐릭터 응답이다. 그래서 세트가
유효한 구간은 "기준 턴이 아직 그 run의 `current_turn_no`이고, 다음 사용자 턴이 아직
접수되지 않았으며, run이 입력 가능(ACTIVE)한 동안"뿐이다. 사용자가 다음 메시지를
접수하는 순간 이전 세트는 `STALE`이 된다 — 과거 성공 결과를 새 턴에 노출하지 않는다.

계약의 중심은 세 가지다.

1. 세트의 identity는 `(run_id, based_on_turn_no)` 하나뿐이다(DB UNIQUE). 그래서 세트는
   "이미 있으면 replay"로 수렴하고, 같은 세트를 두 번 만들지 않는다.
2. 실행 소유권은 짧은 transaction 안에서만 잡는다. provider 호출 동안 connection이나
   row lock을 쥐지 않는다 — `claim`은 세트를 `GENERATING`으로 마킹하고 즉시 반환한다.
3. 결과 저장은 `claim_token`과 `attempt`로 fence한다. lease가 만료돼 다른 프로세스가
   attempt 2를 claim했다면, 이전 attempt의 `finish`는 아무것도 덮어쓰지 못한다.

이 모듈은 순수 계약이다 — 런타임 파이프라인·prompt·provider 객체를 복제하지 않는다.
prompt 입력 조립은 application이 하고, 저장은 그 입력이 무엇이었는지(`input_digest`)와
무엇에 답하는지(`response_digest`)만 기록한다. pin 참조(`ReplySuggestionPins`)는
호출자가 immutable 값으로 넘긴다.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef, RunContentBundle
from relationship_quest_chat.domain.reply_suggestions import (
    validate_based_on_turn_no,
    validate_reply_texts,
)

#: 한 세트는 정확히 세 발화이거나 아무것도 아니다(spec §1).
REPLY_SUGGESTION_COUNT = 3
#: 발화 하나의 최대 길이(Unicode 문자). prompt 계약·response schema와 같은 값이다.
REPLY_SUGGESTION_MAX_LENGTH = 80
#: crash lease 만료 뒤 한 번만 재claim한다(spec §7).
REPLY_SUGGESTION_MAX_ATTEMPTS = 2

#: 고정 실패 어휘. 저장소가 스스로 쓰는 코드는 둘뿐이고, 나머지는 호출자가 `fail`에
#: 넘긴다. 공개 응답의 `reasonCode`로 그대로 노출하지 않는다 — api 계층이 어휘를 정한다.
FAILURE_SUPERSEDED = "SUPERSEDED"
FAILURE_RUN_CLOSED = "RUN_CLOSED"
FAILURE_EXECUTION_LOST = "EXECUTION_LOST"

_SHA256_HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
_FAILURE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}", re.ASCII)


class ReplySuggestionStatus(StrEnum):
    """저장 행이 가질 수 있는 상태. 전이는 없음→GENERATING→READY|UNAVAILABLE|STALE뿐이다."""

    GENERATING = "GENERATING"
    READY = "READY"
    UNAVAILABLE = "UNAVAILABLE"
    STALE = "STALE"


class ReplySuggestionNotFound(RuntimeError):
    """run이 없거나 이 user의 것이 아니다 — 두 경우는 구분하지 않는다(소유권 숨김)."""


class ReplySuggestionStale(RuntimeError):
    """기준 턴이 더 이상 유효하지 않다: 턴이 전진했거나, run이 입력 불가능하거나,
    다음 사용자 generation이 접수됐거나, 저장된 기준 텍스트의 digest가 달라졌다.

    `failure_code`는 저장소가 판단한 이유다. 호출자는 세트를 만들지 않고 stale로
    응답한다(spec §6: stale → 200, 빈 목록).
    """

    def __init__(self, message: str, *, failure_code: str = FAILURE_SUPERSEDED) -> None:
        super().__init__(message)
        self.failure_code = failure_code


def validate_lease_seconds(lease_seconds: float) -> float:
    duration = float(lease_seconds)
    if duration <= 0 or not math.isfinite(duration):
        raise ValueError("lease_seconds must be a positive finite number")
    return duration


def _is_identifier(value: object, *, limit: int = 128) -> bool:
    return isinstance(value, str) and 1 <= len(value.strip()) <= limit


def _require_nonnegative_int(value: object, field_name: str) -> None:
    validate_based_on_turn_no(value)


def _require_digest(value: object, field_name: str) -> None:
    if not isinstance(value, str) or _SHA256_HEX.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase sha256 hex digest")


def reply_suggestion_response_digest(text: str) -> str:
    """기준 텍스트(확정 캐릭터 응답 원문)의 digest.

    opening과 일반 응답이 같은 함수를 쓴다. 저장된 문자열을 그대로 해싱하므로, 나중에
    같은 턴의 텍스트를 다시 읽어 비교하면 "그때 답한 말이 아직 그대로인가"를 확인할 수 있다.
    """

    if not isinstance(text, str) or not text:
        raise ValueError("response text must be a non-empty string")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reply_suggestion_item_id(set_id: str, index: int) -> str:
    """세트 안 항목의 안정 ID — replay 때도 같은 값이 나온다(spec §7)."""

    if not _is_identifier(set_id):
        raise ValueError("set_id must be a bounded non-blank string")
    if (
        isinstance(index, bool)
        or not isinstance(index, int)
        or not 0 <= index < REPLY_SUGGESTION_COUNT
    ):
        raise ValueError("index must be an integer in [0, 3)")
    return str(uuid5(NAMESPACE_URL, f"{set_id}:{index}"))


def validate_reply_suggestion_replies(replies: object) -> tuple[str, str, str]:
    """DB check constraint와 같은 모양을 미리 강제한다.

    의미 검증(중복·안전 정책·내부 코드 노출)은 domain validator의 몫이다. 여기서는
    저장이 실패하지 않을 만큼만 본다: 정확히 세 개, 비어 있지 않고 80자 이하이며
    제어 문자(개행·NUL 포함)가 없다.
    """

    if not isinstance(replies, tuple) or len(replies) != REPLY_SUGGESTION_COUNT:
        raise ValueError(f"replies must be a tuple of exactly {REPLY_SUGGESTION_COUNT} strings")
    return validate_reply_texts({"replies": list(replies)})


@dataclass(frozen=True, slots=True)
class ReplySuggestionItem:
    """세트의 한 항목. `id`는 서버가 발급하고 모델에 맡기지 않는다."""

    id: str
    text: str

    def __post_init__(self) -> None:
        if not _is_identifier(self.id):
            raise ValueError("item id must be a bounded non-blank string")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("item text must be a non-blank string")


@dataclass(frozen=True, slots=True)
class ReplySuggestionPins:
    """이 세트를 만든 고정 설정 참조.

    호출자가 run의 pin된 콘텐츠에서 읽어 **immutable 값**으로 넘긴다. 저장소는 이것을
    기록만 한다 — 다시 조회하거나 재컴파일하지 않는다. 추천 설정이 없는 구 profile의
    run은 세트를 만들지 않는다(호출자가 disabled로 응답한다).
    """

    generation_profile_version_id: int
    prompt_version: str
    input_policy_version: str
    model_config_revision: str

    def __post_init__(self) -> None:
        if (
            isinstance(self.generation_profile_version_id, bool)
            or not isinstance(self.generation_profile_version_id, int)
            or self.generation_profile_version_id <= 0
        ):
            raise ValueError("generation_profile_version_id must be a positive integer")
        for name in ("prompt_version", "input_policy_version", "model_config_revision"):
            if not _is_identifier(getattr(self, name)):
                raise ValueError(f"{name} must be a bounded non-blank string")


@dataclass(frozen=True, slots=True)
class PreparedReplySuggestion:
    request: object
    client: object | None
    pins: ReplySuggestionPins
    forbidden_codes: frozenset[str] = frozenset()
    failure_code: str | None = None


@dataclass(frozen=True, slots=True)
class ReplySuggestionRecord:
    """저장된 한 세트와 그 provenance.

    `status`는 **읽은 시점의 유효 상태**다. 저장된 상태가 `READY`여도 기준 턴이 더 이상
    현재가 아니면 `STALE`로 보고한다 — stale 판정이 저장 상태보다 우선한다(spec §7).
    `suggestions`는 `READY`일 때만 세 항목이고 그 외에는 빈 튜플이다.
    """

    set_id: str
    run_id: str
    based_on_turn_no: int
    status: ReplySuggestionStatus
    attempt: int
    response_digest: str
    input_digest: str
    pins: ReplySuggestionPins
    suggestions: tuple[str, ...] = ()
    failure_code: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not _is_identifier(self.set_id):
            raise ValueError("set_id must be a bounded non-blank string")
        if not _is_identifier(self.run_id):
            raise ValueError("run_id must be a bounded non-blank string")
        _require_nonnegative_int(self.based_on_turn_no, "based_on_turn_no")
        if not isinstance(self.status, ReplySuggestionStatus):
            raise TypeError("status must be a ReplySuggestionStatus")
        if (
            isinstance(self.attempt, bool)
            or not isinstance(self.attempt, int)
            or not 1 <= self.attempt <= REPLY_SUGGESTION_MAX_ATTEMPTS
        ):
            raise ValueError("attempt must be 1 or 2")
        _require_digest(self.response_digest, "response_digest")
        _require_digest(self.input_digest, "input_digest")
        if not isinstance(self.pins, ReplySuggestionPins):
            raise TypeError("pins must be a ReplySuggestionPins")
        if not isinstance(self.suggestions, tuple) or any(
            not isinstance(item, str) for item in self.suggestions
        ):
            raise TypeError("suggestions must be a tuple of strings")
        expected = REPLY_SUGGESTION_COUNT if self.status is ReplySuggestionStatus.READY else 0
        if len(self.suggestions) != expected:
            raise ValueError(f"{self.status.value} sets carry exactly {expected} suggestions")
        if self.status is ReplySuggestionStatus.READY:
            validate_reply_suggestion_replies(self.suggestions)
        if self.failure_code is not None and (
            not isinstance(self.failure_code, str)
            or _FAILURE_CODE.fullmatch(self.failure_code) is None
        ):
            raise ValueError("failure_code must be an uppercase token")

    @property
    def items(self) -> tuple[ReplySuggestionItem, ...]:
        """안정 ID가 붙은 항목들 — 응답 DTO가 그대로 쓴다."""

        return tuple(
            ReplySuggestionItem(reply_suggestion_item_id(self.set_id, index), text)
            for index, text in enumerate(self.suggestions)
        )


@dataclass(frozen=True, slots=True)
class ReplySuggestionClaim:
    """이 프로세스가 지금 실행을 소유한다는 증거.

    `claim_token`과 `attempt`가 fence다. provider 호출 동안 유지할 lock은 없고, 이
    값만 들고 나갔다가 `finish`/`fail`로 돌아온다. `lease_expires_at`은 DB 시각이다.
    """

    run_id: str
    set_id: str
    based_on_turn_no: int
    attempt: int
    claim_token: str
    response_digest: str
    input_digest: str
    lease_expires_at: datetime

    def __post_init__(self) -> None:
        if not _is_identifier(self.run_id):
            raise ValueError("run_id must be a bounded non-blank string")
        if not _is_identifier(self.set_id):
            raise ValueError("set_id must be a bounded non-blank string")
        _require_nonnegative_int(self.based_on_turn_no, "based_on_turn_no")
        if (
            isinstance(self.attempt, bool)
            or not isinstance(self.attempt, int)
            or not 1 <= self.attempt <= REPLY_SUGGESTION_MAX_ATTEMPTS
        ):
            raise ValueError("attempt must be 1 or 2")
        if not _is_identifier(self.claim_token):
            raise ValueError("claim_token must be a bounded non-blank string")
        _require_digest(self.response_digest, "response_digest")
        _require_digest(self.input_digest, "input_digest")
        if not isinstance(self.lease_expires_at, datetime) or self.lease_expires_at.tzinfo is None:
            raise ValueError("lease_expires_at must be a timezone-aware datetime")


@dataclass(frozen=True, slots=True)
class ReplySuggestionContext:
    """Cheap owner/eligibility read, without prompt construction or a model client.

    content_ref is pinned; admission_closed follows the existing execution read,
    including lifecycle commands and turn limits, not only the ACTIVE status.
    """

    run_id: str
    user_id: str
    based_on_turn_no: int
    current_turn_no: int
    status: ChapterStatus
    response_digest: str | None
    content_ref: AggregateVersionRef
    admission_closed: bool
    generation_pending: bool = False
    supported: bool = False

    def __post_init__(self) -> None:
        if not _is_identifier(self.run_id):
            raise ValueError("run_id must be a bounded non-blank string")
        if not _is_identifier(self.user_id):
            raise ValueError("user_id must be a bounded non-blank string")
        _require_nonnegative_int(self.based_on_turn_no, "based_on_turn_no")
        _require_nonnegative_int(self.current_turn_no, "current_turn_no")
        if not isinstance(self.status, ChapterStatus):
            raise TypeError("status must be a ChapterStatus")
        if self.response_digest is not None:
            _require_digest(self.response_digest, "response_digest")
        if not isinstance(self.content_ref, AggregateVersionRef):
            raise TypeError("content_ref must be an AggregateVersionRef")
        if not isinstance(self.admission_closed, bool):
            raise TypeError("admission_closed must be a bool")
        if not isinstance(self.generation_pending, bool):
            raise TypeError("generation_pending must be a bool")

    @property
    def eligible(self) -> bool:
        """지금 이 기준 턴에 세트를 만들거나 노출해도 되는가.

        네 조건이 모두 참이어야 한다: run이 `ACTIVE`, 기준 턴 == `current_turn_no`,
        다음 사용자 generation 미접수, 그 턴의 확정 응답 존재. 마지막 턴(`RESOLVING`)과
        닫힌 run은 여기서 걸러진다.
        """

        return (
            self.status is ChapterStatus.ACTIVE
            and not self.admission_closed
            and self.based_on_turn_no == self.current_turn_no
            and not self.generation_pending
            and self.response_digest is not None
        )

    @property
    def stale_failure_code(self) -> str | None:
        """`eligible`이 아닐 때 저장소가 쓸 이유 코드."""

        if self.eligible:
            return None
        if self.status is not ChapterStatus.ACTIVE or self.admission_closed:
            return FAILURE_RUN_CLOSED
        return FAILURE_SUPERSEDED


@dataclass(frozen=True, slots=True)
class ReplySuggestionSource:
    """Bounded prompt inputs; no full run rehydration or dialogue client construction."""

    content: RunContentBundle
    locale: str
    character_reply: str
    user_message: str | None
    recent_pairs: tuple[tuple[str, str], ...] = ()
    carryover_pairs: tuple[tuple[str, str], ...] = ()
    reason_codes_by_turn: tuple[frozenset[str], ...] = ()
    assessed_through_turn: int = 0
    background: str | None = None


class ReplySuggestionRepository(Protocol):
    """저장 계약. 각 method는 저마다 하나의 짧은 transaction이다."""

    def owner_id(self, run_id: str) -> str:
        """Internal committed-response hook lookup; never a public authorization path."""
        ...

    def context(
        self,
        *,
        run_id: str,
        user_id: str,
        based_on_turn_no: int,
    ) -> ReplySuggestionContext:
        """소유권을 확인하고 run의 현재 상태를 읽어 세트 요청 context를 만든다.

        run이 없거나 이 user의 것이 아니면 `ReplySuggestionNotFound`다. 유효하지 않은
        기준 턴도 예외가 아니라 `eligible == False`인 context로 돌려준다 — 호출자가
        GET/POST에 따라 다르게 응답하기 때문이다. 쓰기는 하지 않는다.
        """
        ...

    def source(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> ReplySuggestionSource:
        """Read pinned content and bounded dialogue; never used by GET/READY replay."""
        ...

    def read(
        self,
        *,
        run_id: str,
        user_id: str,
        based_on_turn_no: int,
    ) -> ReplySuggestionRecord | None:
        """저장된 세트를 읽는다. 없으면 `None`(not_requested)이다.

        실행·재실행·lease 회수를 하지 않는다. 다만 유효성은 다시 본다: 기준 턴이 더 이상
        현재가 아니거나 run이 입력 불가능하면 저장된 `READY`도 `STALE`로 보고하고,
        lease가 만료된 `GENERATING`은 `UNAVAILABLE/EXECUTION_LOST`로 보고한다.
        """
        ...

    def claim(
        self,
        *,
        context: ReplySuggestionContext,
        pins: ReplySuggestionPins,
        input_digest: str,
        lease_seconds: float,
    ) -> ReplySuggestionClaim | ReplySuggestionRecord:
        """실행 소유권을 잡는다. 받은 context를 믿지 않고 transaction 안에서 다시 본다.

        반환이 `ReplySuggestionClaim`이면 호출자가 provider를 부른다. `ReplySuggestionRecord`면
        이번 호출은 아무것도 시작하지 않았다는 뜻이다 — 이미 `READY`/`UNAVAILABLE`/`STALE`로
        끝난 세트의 replay이거나, 다른 프로세스가 쥔 살아 있는 lease다. `READY` 행은 어떤
        경우에도 덮어쓰지 않는다. 기준 턴이 무효면 `ReplySuggestionStale`이다.
        """
        ...

    def finish(self, *, claim: ReplySuggestionClaim, replies: tuple[str, str, str]) -> bool:
        """검증된 세 발화를 저장하고 `READY`로 마감한다.

        `claim_token`·`attempt`가 더 이상 현재가 아니면 `False`(fenced out)다. 기준 턴이나
        확정 응답이 그 사이 무효해졌으면 세트를 `STALE`로 마감하고 `False`를 돌려준다 —
        이미 접수된 사용자 입력 뒤에 도착한 결과를 저장하지 않는다.
        """
        ...

    def fail(self, *, claim: ReplySuggestionClaim, failure_code: str) -> bool:
        """실패를 안정된 결과로 마감한다(`UNAVAILABLE`).

        정상 실패는 replay된다 — 다음 `claim`은 같은 `UNAVAILABLE`을 돌려주고 provider를
        다시 부르지 않는다. fencing 규칙은 `finish`와 같다.
        """
        ...


__all__ = [
    "FAILURE_EXECUTION_LOST",
    "FAILURE_RUN_CLOSED",
    "FAILURE_SUPERSEDED",
    "REPLY_SUGGESTION_COUNT",
    "REPLY_SUGGESTION_MAX_ATTEMPTS",
    "REPLY_SUGGESTION_MAX_LENGTH",
    "ReplySuggestionClaim",
    "ReplySuggestionContext",
    "ReplySuggestionItem",
    "ReplySuggestionNotFound",
    "ReplySuggestionPins",
    "ReplySuggestionRecord",
    "ReplySuggestionRepository",
    "ReplySuggestionSource",
    "ReplySuggestionStale",
    "ReplySuggestionStatus",
    "reply_suggestion_item_id",
    "reply_suggestion_response_digest",
    "validate_lease_seconds",
    "validate_reply_suggestion_replies",
]
