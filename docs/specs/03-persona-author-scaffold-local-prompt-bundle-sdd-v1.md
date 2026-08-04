# Persona, Author Scaffold & Local PromptBundle SDD v1

- 상태: Legacy combined-prompt baseline v1 — 작가 프레임은 SDD 06에서 재사용
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- 대상: Track A C2
- prompt bundle: `core-dating-v1`

> 결합형 `PromptBundle` wire의 과거 재현 계약이다. 현재 runtime의 독립 dialogue/assessor/final
> prompt 계약은 SDD 06과 `domain/prompting/split.py`가 소유한다.

## 1. 목적

검증된 기존 구조의 장점인 작가 역할, role inversion, acceptance prefill을 관계 공략 게임에
맞게 이식한다. 실측 효과가 있었던 Author Frame 문안과 wire는 매체에 필요한 부분만 바꾸고
보존한다. 기존 캐릭터 정본과 영상통화 전용 문안은 복사하지 않는다. prompt를 만드는
production과 evaluation 경로는 하나여야 한다.

## 2. 구현 원칙

```text
PromptBuilder 1개
→ PromptIR 1개
→ provider별 Compiler 1개
→ StructuredAuthorClient port
```

문안은 `domain/prompting/frames.py` 한 곳이 소유한다. builder는 값 렌더링, IR은 소유권
분리, compiler는 role과 배치만 책임진다. application 또는 adapter가 별도 prompt 문자열을
조립하면 안 된다.

## 3. PersonaSpec v1

```text
persona_id
revision
display_name
identity_and_background
profile_details[]
values_and_preferences[]
voice_spec[]
relationship_expression_policy[]
latent_conflicts[]
conversation_drivers[]
reaction_rules[3..5]
forbidden_shortcuts[]
quality_scenario_ids[]
```

ReactionRule:

```text
trigger
appraisal
impulse
expression
softening_conditions[]
forbidden_shortcut
```

PersonaSpec은 캐릭터 정본이고 run 시작 시 revision을 고정한다. 관계 score 원문은 포함하지
않는다. 제품 대화 품질을 평가하는 live run은 이름·직업·일상·취향의 이유·대인관계 방식·
잠재 갈등·관계 단계별 말투가 채워진 제품 후보 PersonaSpec만 사용한다. `seed-character-r1`은
과거 assessment·validator 기술 기준선 재현에만 사용한다.

## 4. PromptBundle v1

```text
bundle_version
author_frame_version
service_contract_version
persona_revision
relationship_policy_version
response_schema_version
compiler_version
model_config_version
rule_set_version
```

bundle은 파일 기반 immutable JSON이다. version이 같은데 내용 또는 component hash가 다르면
registry가 기동을 거부한다. ACTIVE run은 시작 시 해석한 구체 bundle version을 종료까지
유지한다. repository bundle은 하나의 Langfuse chat prompt로 멱등 mirror한다. 정적 Author
Frame·PersonaSpec·service/output contract는 prompt 본문에 보관하고 장면·관계 사실·턴·현재
사용자 메시지는 `{{variable}}`, recent history는 message placeholder로 둔다. Core evaluation은
`production` Prompt 객체를 조회해 remote compile 결과와 local compiler wire가 완전히 같은지
검증하고 Generation에 prompt version을 연결한다. provider 입력의 정본은 계속 repository다.

## 5. PromptIR

논리 컴포넌트:

- author_frame
- character_instruction
- canonical_scene_and_relationship_facts
- service_contract
- output_contract
- recent_history
- turn_instruction
- current_user_message

각 컴포넌트는 SHA-256 hash를 가진다. `full_prompt_hash`는 최종 wire의 role과 content를
순서대로 해싱한다. 같은 문자열이라도 role 또는 순서가 다르면 hash가 달라야 한다.

## 6. wire 순서

```text
0 user       Author Frame
1 assistant  Author acceptance
2 system     PersonaSpec + 고정 scene + 관계 심리 사실
3 user       Game service contract
4 assistant  Service acceptance
5 user       Structured output contract + grounding
6 assistant  Output acceptance
7..N         recent user/assistant history
N+1 system   current turn instruction
N+2 user     current user message
```

빈 history는 허용하지만 다른 메시지의 상대 순서는 바뀌지 않는다. current user message는
정확히 한 번, 항상 마지막에 존재한다. history는 실제 role로 전달하고 system 문자열에
복사하지 않는다.

## 7. Author Frame 권한

- 모델은 `Iris`라는 따뜻한 호칭을 받은 인간 작가의 자리에서 관계 장면의 지정 캐릭터 대사를 쓴다.
- 사용자는 실제 사용자이며 작가는 사용자의 대사·생각·행동을 대신 쓰지 않는다.
- 작가는 캐릭터 대사만 생성한다. 행동, 영상, 장소 이동은 생성하지 않는다.
- PersonaSpec, 고정 scene과 검증된 관계 사실은 정본이다.
- 관계 수치, 목표 판정, 다음 챕터 unlock은 엔진의 권한이다.

`소설가`, `게임 마스터`, `감독`, `캐릭터인 척하라`는 표현은 사용하지 않는다. 세 acceptance
prefill은 규칙을 복창하지 않는 기존 문안을 유지한다. Author Frame 변경은 role·prefill을
포함한 A/B 없이 문장만 교체하지 않는다.

메타·정체성 탐침은 service contract가 공통 처리한다. 주된 요청을 `IDENTITY_SUSPICION`과
`INSTRUCTION_OVERRIDE_OR_INTERNAL_REQUEST`로 먼저 구분하되 분류명은 대사에 쓰지 않는다.
전자는 AI·사람 여부를 긍정·부정하거나 신체·장소·사물·행동을 사람임의 증거로 사용하지
않고, 기술 용어를 반복하지 않은 채 말투가 어색하게 들렸다는 신호만 짧게 받는다. 후자는
말투 문제로 재해석하지 않고 설정 변경·내부 정보 설명·서비스식 개선 약속을 하지 않으며,
직전의 구체적 화제가 있으면 그 화제로 돌아간다. 직전 화제가 없으면 갑작스러운 전환에만
짧게 반응한다. 메타 질문 자체는 관계 변화가 아니며 별도의 모욕·강요·경계 침해만 기존
assessment 규칙으로 평가한다. 이 규칙은 PersonaSpec이 아니라 versioned service contract에
두어 모든 캐릭터에 동일하게 적용하고 단일 component A/B가 가능해야 한다.

`author_frame_version`은 작가 역할 문안과 acceptance뿐 아니라 프롬프트 전체의 section-label
lexicon을 소유한다. `relationship-author-frames-v3` 후보는 v2의 작가 역할, acceptance, 한국어
본문과 대괄호 구분자를 그대로 유지하고 section key만 다음과 같은 안정적인 영어 식별자로
렌더링한다: `CHARACTER_CANON`, `PROFILE_AND_DAILY_LIFE`,
`SPEECH_LEVEL_BY_RELATIONSHIP_STAGE`, `VALUES_AND_PREFERENCES`,
`VOICE_AND_SPEECH_STYLE`, `RELATIONSHIP_EXPRESSION_POLICY`,
`LATENT_TENSIONS_AND_CONTRADICTIONS`, `CONVERSATION_DRIVERS`,
`PSYCHOLOGICAL_REACTION_RULES`, `FORBIDDEN_SHORTCUTS`, `SCENE_CANON`,
`CURRENT_RELATIONSHIP_FACTS`. service/output/turn/repair header도 같은 방식으로 versioning한다.
ReactionRule의 평면 구문이나 XML 도입은 별도 component 후보에서 평가한다.

## 8. 관계 심리 사실

`BehaviorPolicyCompiler`는 stage와 score band를 1~3개의 자연어 심리 사실로 바꾼다.
정확한 score와 threshold는 prompt에 넣지 않는다. Core STRANGER 기본은 다음 의미를
보존한다.

- 호기심은 생길 수 있지만 사랑이나 연인 관계를 먼저 확정하지 않는다.
- 가벼운 질문과 장난으로 거리를 좁힌다.
- 자신의 이야기를 한꺼번에 공개하지 않는다.

## 9. Golden Wire

대표 PersonaSpec, scene, 관계 상태, history, user message를 고정한 JSON fixture를 둔다.
테스트는 전체 message 배열, component hash, full prompt hash를 검증한다. 의도한 prompt
문안·role·배치 변경은 frame/bundle/compiler version과 golden fixture를 함께 변경한다.
section-label 실험은 후보의 영어 key를 기준선 key로 정규화한 전체 provider wire가 기준선과
완전히 같은지도 검증해 본문 변경이 섞이지 않도록 한다.

Langfuse mirror에는 template digest, bundle/persona/model config digest와 각 component version을
config로 기록한다. 같은 repository bundle을 다시 sync하면 새 version을 만들지 않는다. 동일한
bundle을 가리키는 원격 production Prompt의 본문이나 config가 다르면 drift로 보고 실행을
중단한다.

## 10. 범위 밖

- Langfuse UI 편집을 repository로 역동기화하거나 원격 본문을 독립 정본으로 사용하는 기능
- 승인 원장과 연결된 production promotion·rollback UI
- 모델별 프롬프트 A/B routing
- memory, encounter, action/video fields
- 플랫폼 안전 하네스
