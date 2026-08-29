from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# 역할별 모델 pin (§9.6). 어느 모델로 호출할지는 운영 결정이지 캐릭터 콘텐츠가 아니다 —
# 캐릭터마다 다른 모델을 쓸 이유가 없고, 모델 하나를 바꾸려고 캐릭터 번들 전부를
# 재발급해야 한다면 그 자체가 소유가 잘못됐다는 신호다. 콘텐츠는 프롬프트 본문과 모델
# 설정의 **내용**(baseUrl·apiKeyEnv·토큰 상한)만 갖고, 어느 revision 을 쓸지는 코드가 고른다.
#
# provider client 를 만드는 `adapters.llm.role_clients` 와 컴파일된 프롬프트에 pin 을 찍는
# `application.pipeline` 이 같은 값을 봐야 기록과 실제 호출이 갈리지 않는다. application 은
# adapters 를 import 할 수 없으므로(계층 규칙) 공용 상위인 domain 에 둔다.
DIALOGUE_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-minimal-v1"
ASSESSOR_MODEL_CONFIG_VERSION = "assessor-gemini-3-6-flash-low-v1"
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = "final-dialogue-gemini-3-6-flash-minimal-v1"

# 최종 행동 대필(user final message)은 DIALOGUE 와 값이 같지만 별도 pin 이다.
# 이 역할은 structured 응답을 요구하는데 DIALOGUE 는 평문 스트리밍 모델로 갈 수 있다
# (`f55bf0f` 이 둘을 분리한 이유). 번들이 모델을 고르던 시절에는 DIALOGUE 상수가 우연히
# 안전지대였지만, 이제 pin 을 코드가 고르므로 DIALOGUE 를 평문 모델로 바꾸면 대필까지
# 끌려간다. 같은 값을 공유하더라도 이름을 나눠 두어야 그 변경이 여기서 멈춘다.
USER_FINAL_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-minimal-v1"


class ChatRole(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class SpeechLevel(StrEnum):
    POLITE_KOREAN = "POLITE_KOREAN"
    CASUAL_KOREAN = "CASUAL_KOREAN"
    FLEXIBLE = "FLEXIBLE"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: ChatRole
    content: str

    def __post_init__(self) -> None:
        if not self.content.strip():
            raise ValueError("chat message content must not be empty")

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role.value, "content": self.content}


@dataclass(frozen=True, slots=True)
class ReactionRule:
    trigger: str
    appraisal: str
    impulse: str
    expression: str
    softening_conditions: tuple[str, ...]
    forbidden_shortcut: str

    def __post_init__(self) -> None:
        required = (
            self.trigger,
            self.appraisal,
            self.impulse,
            self.expression,
            self.forbidden_shortcut,
        )
        if any(not value.strip() for value in required):
            raise ValueError("reaction rule text must not be empty")


@dataclass(frozen=True, slots=True)
class PersonaSpec:
    persona_id: str
    revision: str
    display_name: str
    identity_and_background: str
    profile_details: tuple[str, ...]
    speech_level_by_stage: tuple[tuple[str, SpeechLevel], ...]
    values_and_preferences: tuple[str, ...]
    voice_spec: tuple[str, ...]
    relationship_expression_common: tuple[str, ...]
    relationship_expression_by_stage: tuple[tuple[str, tuple[str, ...]], ...]
    latent_conflicts: tuple[str, ...]
    conversation_drivers: tuple[str, ...]
    reaction_rules: tuple[ReactionRule, ...]
    reaction_rules_by_stage: tuple[tuple[str, tuple[ReactionRule, ...]], ...]
    forbidden_shortcuts: tuple[str, ...]
    quality_scenario_ids: tuple[str, ...]
    source_digest: str

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (
                self.persona_id,
                self.revision,
                self.display_name,
                self.identity_and_background,
            )
        ):
            raise ValueError("persona identity fields must not be empty")
        if not 3 <= len(self.reaction_rules) <= 5:
            raise ValueError("PersonaSpec requires 3 to 5 reaction rules")

    def speech_level_for(self, stage: str) -> SpeechLevel | None:
        return dict(self.speech_level_by_stage).get(stage)
