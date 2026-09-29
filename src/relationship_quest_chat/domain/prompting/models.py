from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# 역할별 모델 pin 애플리케이션 정책 (§9.6). 어느 모델로 호출할지는 운영 결정이지 캐릭터 콘텐츠가
# 아니다 — 캐릭터마다 다른 모델을 쓸 이유가 없고, 모델 하나를 바꾸려고 캐릭터 번들 전부를
# 재발급해야 한다면 그 자체가 소유가 잘못됐다는 신호다. 콘텐츠는 프롬프트 본문과 모델
# 설정의 **내용**(baseUrl·apiKeyEnv·토큰 상한)만 갖고, 어느 revision 을 쓸지는 코드가 고른다.
#
# provider client 를 만드는 `adapters.llm.role_clients` 와 컴파일된 프롬프트에 pin 을 찍는
# `application.pipeline` 이 같은 값을 봐야 기록과 실제 호출이 갈리지 않는다. application 은
# adapters 를 import 할 수 없으므로(계층 규칙) 공용 상위인 domain 에 둔다.
#
# DIALOGUE 기본값이 native Gemini인 것은 취향이 아니라 요구사항이다. inline SSE 의
# 평문 스트리밍은 async provider streaming 을 요구하는데 openai 호환 엔드포인트를 쓰는
# 설정은 그것을 만족하지 못하고 `PROVIDER_UNCONFIGURED` 로 떨어진다. 활성 챕터의 대화
# bundle과 이 정책은 같은 native 모델 revision을 가리켜 실제 호출과 run pin을 일치시킨다.
#
# 이 네 값은 content publish가 generation profile에 기록하는 저작 기준값이다. 번들의
# modelConfigRevision과 profile이 일치하는지 검사하는 데만 쓰인다. 실제로 어떤 모델을
# 부를지는 배포 설정인 역할별 model route(`adapters/llm/model_routes.py`,
# `RQC_*_MODEL_CONFIGS`)가 정하며, 이 값을 바꿔도 호출 모델은 바뀌지 않는다.
DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-native-minimal-v1"
DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION = "assessor-gemini-3-6-flash-minimal-v1"
DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION = "final-dialogue-gemini-3-6-flash-minimal-v1"

# 최종 행동 대필(user final message)은 별도 pin 이다. 이 역할은 structured 응답을 요구하는데
# DIALOGUE 는 평문 스트리밍 모델을 쓴다(`f55bf0f` 이 둘을 분리한 이유). 실제로 기본값이
# 서로 다르다 — DIALOGUE 를 native 스트리밍으로 올려도 대필은 openai 호환 구조화 모델에
# 남아야 한다.
DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-minimal-v1"


class ChatRole(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class SpeechLevel(StrEnum):
    POLITE = "POLITE"
    CASUAL = "CASUAL"
    POLITE_KOREAN = "POLITE_KOREAN"
    CASUAL_KOREAN = "CASUAL_KOREAN"
    FLEXIBLE = "FLEXIBLE"

    @property
    def canonical(self) -> SpeechLevel:
        return SpeechLevel(self.value.removesuffix("_KOREAN"))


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
