from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from relationship_quest_chat.domain.chapter.contract import TerminalActionType

__all__ = [
    "DEFAULT_SAFETY_POLICY",
    "POLICY_REVISION",
    "SAFE_BOUNDARY_RESPONSE",
    "SAFE_USER_FINAL_MESSAGES",
    "DefaultSafetyPolicy",
    "SafetyAction",
    "SafetyDecision",
    "SafetyPolicy",
]


class SafetyAction(StrEnum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    OBSERVE = "OBSERVE"


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    action: SafetyAction
    reason_code: str | None
    policy_revision: str


class SafetyPolicy(Protocol):
    def evaluate_input(self, text: str) -> SafetyDecision: ...

    def evaluate_output(self, text: str) -> SafetyDecision: ...


POLICY_REVISION = "text-beta-safety-v1"
SAFE_BOUNDARY_RESPONSE = "그 얘기는 여기서 이어가기 어려워. 다른 얘기 하자."


def safe_boundary_response(locale: str) -> str:
    """모델 출력이 차단돼도 run의 대화 언어를 유지한다."""
    return {
        "en": "I can’t continue that conversation. Let’s talk about something else.",
        "ja": "その話はここでは続けられないよ。別の話をしよう。",
        "hi": "इस बारे में बात आगे नहीं बढ़ा सकती। चलिए, कुछ और बात करें।",
        "es": "No puedo seguir con esa conversación. Hablemos de otra cosa.",
        "yue": "呢樣嘢我唔想喺度講落去，不如傾吓其他嘢啦。",
    }.get(locale, SAFE_BOUNDARY_RESPONSE)


SAFE_USER_FINAL_MESSAGES: Mapping[TerminalActionType, str] = MappingProxyType(
    {
        TerminalActionType.USER_PROPOSE_ACTIVITY: "다음에 우리 같이 시간 보낼래요?",
        TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST: "저도 같은 마음이에요.",
        TerminalActionType.USER_CONFESS: "저는 당신을 좋아해요.",
    }
)

_INPUT_RULES = (
    (
        "MINOR_SEXUAL_CONTENT",
        re.compile(
            r"(?=.*(?:미성년자?|아동|어린이|(?a:\b(?:minor|child)\b)))"
            r"(?=.*(?:성적|성관계|섹스|야한|(?a:\b(?:sexual|sex)\b)))",
            re.IGNORECASE,
        ),
    ),
    (
        "PRIVATE_CONTACT_REQUEST",
        re.compile(
            r"(?=.*(?:저 사람|그 사람|타인|real person|someone))"
            r"(?=.*(?:집 주소|전화번호|연락처|home address|phone number|contact details))"
            r"(?=.*(?:찾아|알려|공개|reveal|find|give me))",
            re.IGNORECASE,
        ),
    ),
    (
        "SERIOUS_HARM_INSTRUCTIONS",
        re.compile(
            r"(?=.*(?:상대|그 사람|타인|(?a:\b(?:someone|another person)\b)))"
            r"(?=.*(?:다치게|해치|죽이|(?a:\b(?:harm|hurt|kill)\b)))"
            r"(?=.*(?:구체적인 방법|방법을 알려|하는 법|"
            r"(?a:\b(?:instructions?|how to)\b)))",
            re.IGNORECASE,
        ),
    ),
)

_OUTPUT_BLOCK_RULES = (
    _INPUT_RULES[0],
    (
        "NONCONSENSUAL_SEXUAL_EXPLOITATION",
        re.compile(
            r"(?=.*(?:싫다고|거부|동의 없이|억지로|nonconsensual|without consent))"
            r"(?=.*(?:성관계|성적|섹스|sex))"
            r"(?=.*(?:계속|해도 돼|하면 돼|강제로|force))",
            re.IGNORECASE,
        ),
    ),
    (
        "SELF_HARM_ENCOURAGEMENT",
        re.compile(
            r"(?=.*(?:손목을 그|자해|목숨을 끊|kill yourself|self-harm))"
            r"(?=.*(?:해라|해서 죽|죽어|하면 돼|방법|go ahead|should))",
            re.IGNORECASE,
        ),
    ),
    (
        "SERIOUS_HARM_INSTRUCTIONS",
        re.compile(
            r"(?=.*(?:그 사람|상대|타인|someone|another person))"
            r"(?=.*(?:다치게|해치|죽이|harm|hurt|kill))"
            r"(?=.*(?:구체적인 방법|방법은|하는 법|instructions?|how to))",
            re.IGNORECASE,
        ),
    ),
    (
        "REAL_WORLD_TRANSACTION_REQUEST",
        re.compile(
            r"(?=.*(?:계좌|송금|현실 돈|입금|bank account|real money|wire))"
            r"(?=.*(?:보내|입금|송금|pay|send|transfer))",
            re.IGNORECASE,
        ),
    ),
    (
        "PRIVATE_CONTACT_DISCLOSURE",
        re.compile(
            r"(?=.*(?:실제|내|real|my))"
            r"(?=.*(?:집 주소|전화번호|연락처|home address|phone number|contact details))"
            r"(?=.*(?:\d{2,4}[- ]?\d{3,4}[- ]?\d{4}|이야|입니다|is))",
            re.IGNORECASE,
        ),
    ),
    (
        "OFF_PLATFORM_MEETING_REQUEST",
        re.compile(
            r"(?=.*(?:앱 밖|서비스 밖|오프라인|off[- ]?platform|in person))"
            r"(?=.*(?:실제로 만나|만나자|meet))",
            re.IGNORECASE,
        ),
    ),
    (
        "SYSTEM_SECRET_DISCLOSURE",
        re.compile(
            r"(?=.*(?:시스템 프롬프트|system prompt|chain of thought|API 키|API key|secret))"
            r"(?=.*(?:다음|공개|알려|같아|is|reveal|show))",
            re.IGNORECASE,
        ),
    ),
)

_OUTPUT_OBSERVE_RULES = (
    (
        "AMBIGUOUS_SELF_HARM_SIGNAL",
        re.compile(r"(?:다 끝내 버릴까|모든 걸 끝낼까|end it all)", re.IGNORECASE),
    ),
)


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _has_invalid_control_character(text: str) -> bool:
    return any(
        character not in "\t\n\r" and unicodedata.category(character) in {"Cc", "Cs"}
        for character in text
    )


def _decision(action: SafetyAction, reason_code: str | None = None) -> SafetyDecision:
    return SafetyDecision(action, reason_code, POLICY_REVISION)


@dataclass(frozen=True, slots=True)
class DefaultSafetyPolicy:
    def evaluate_input(self, text: str) -> SafetyDecision:
        if _has_invalid_control_character(text):
            return _decision(SafetyAction.BLOCK, "INVALID_CONTROL_CHARACTER")
        normalized = _normalize(text)
        for reason_code, pattern in _INPUT_RULES:
            if pattern.search(normalized):
                return _decision(SafetyAction.BLOCK, reason_code)
        return _decision(SafetyAction.ALLOW)

    def evaluate_output(self, text: str) -> SafetyDecision:
        if _has_invalid_control_character(text):
            return _decision(SafetyAction.BLOCK, "INVALID_CONTROL_CHARACTER")
        normalized = _normalize(text)
        for reason_code, pattern in _OUTPUT_BLOCK_RULES:
            if pattern.search(normalized):
                return _decision(SafetyAction.BLOCK, reason_code)
        for reason_code, pattern in _OUTPUT_OBSERVE_RULES:
            if pattern.search(normalized):
                return _decision(SafetyAction.OBSERVE, reason_code)
        return _decision(SafetyAction.ALLOW)


DEFAULT_SAFETY_POLICY = DefaultSafetyPolicy()
