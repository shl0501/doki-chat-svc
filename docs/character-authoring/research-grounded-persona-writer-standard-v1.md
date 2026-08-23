# 연구 근거 기반 Persona/Writer 내부 권고 표준 v1

- 기준일: 2026-08-24
- 상태: 내부 권고 표준 v1
- 적용 대상: PersonaSpecV5 기반 캐릭터, 관계 단계 Profile, 일반·최종 Writer, 제작·평가 자동화
- 비적용: 스키마 정본, 런타임 코드 계약, 임상 진단, 자동 승격 판단

## 1. 문서의 권위와 읽는 법

이 문서는 캐릭터 제작부터 Writer 조립과 승격 평가까지 연결하는 내부 권고 표준이다.
코드·스키마·발행 계약과 충돌하면 해당 정본이 우선한다.

- `[연구 근거]`: 인용한 연구가 일반 결과를 직접 지지한다.
- `[제품 권고]`: 연구 결과를 현재 서비스 제약에 적용한 판단이다.
- `[내부 관측]`: 저장된 프로젝트 실험에서 관찰한 결과다.
- `[검증 필요]`: 아직 다른 캐릭터·모델로 일반화되지 않은 가설이다.

논문은 이 프로젝트의 정확한 field 이름, prompt 순서, threshold, 한국어 표현,
call topology, model 또는 Wang persona를 검증하지 않았다. 이 항목들은 연구의
직접 결론이 아니라 별도의 제품 선택 또는 프로젝트 내부 검증 대상이다.

### 1.1 정본과 정보 소유권

[제품 권고] 한 사실에는 하나의 권위 있는 소유자만 둔다. `PersonaSpecV5`는
안정적인 심리, 표현, 생활 소재와 behavior loop catalog를 소유한다. 현재 관계
단계의 Relationship Profile은 그 단계의 ceiling과 delta, enabled loop reference를
소유한다. chapter와 engine은 장면의 객관적 사실, 현재 beat, outcome과 terminal
act를 소유한다. 이 표준은 이 경계를 설명하는 권고 문서이며, 코드와 기존 가이드가
스키마·조립·발행 계약의 정본이다.

## 2. 연구에서 규칙으로 가는 지도

동료 평가를 거친 학회 논문과 preprint를 구분한다. 각 연구의 직접 결과와 이
프로젝트에서의 적용 판단도 분리한다.

| source | publication status | direct finding | project use | not claimed |
|---|---|---|---|---|
| [ACL 2026: Beyond Static Persona Consistency](https://aclanthology.org/2026.acl-long.1336/) | 동료 평가 학회 논문 | [연구 근거] 정체성 안정성과 history-dependent adaptation은 분리해 평가해야 한다. | [제품 권고] 안정적인 character identity, relationship state, current affect를 분리한다. | 이 연구의 runtime critic/corrector call을 채택하거나 현재 call topology의 효과를 입증했다고 주장하지 않는다. |
| [Findings ACL 2026: PersonaForge](https://aclanthology.org/2026.findings-acl.386/) | 동료 평가 Findings 논문 | [연구 근거] 실험한 시스템에서 더 직교적인 성격 차원과 integration workspace가 장기 대화 drift를 줄였다. | [제품 권고] 형용사 목록보다 겹치지 않는 행동 차원을 우선한다. | 같은 call 안의 private integration이 이 프로젝트에서도 효과가 있다고 보장하지 않는다. |
| [EACL 2026: Persistent Personas?](https://aclanthology.org/2026.eacl-long.246/) | 동료 평가 학회 논문 | [연구 근거] 긴 상호작용에서 persona fidelity가 저하되며, role fidelity와 task following이 경쟁할 때 특히 취약하다. | [제품 권고] long-horizon drift와 default-assistant regression을 별도 평가한다. | 특정 persona, 모델 또는 한국어 대화의 장기 일관성을 보장한다고 주장하지 않는다. |
| [SIGDIAL 2026: Rethinking Role-Playing Evaluation](https://aclanthology.org/2026.sigdial-1.15/) | 동료 평가 학회 논문 | [연구 근거] character name이 암묵적인 인식 단서를 제공해 role-play 결과를 부풀릴 수 있다. | [제품 권고] 이름과 archetype label을 제거한 anonymous test를 둔다. | 현재 평가 점수의 편향 크기나 anonymous test threshold를 연구가 정했다고 주장하지 않는다. |
| [ICML 2025: NoLiMa](https://proceedings.mlr.press/v267/modarressi25a.html) | 동료 평가 학회 논문 | [연구 근거] 관련 정보와 질문 사이 literal overlap이 부족하면 긴 context에서 retrieval이 저하된다. | [제품 권고] 현재 실행 제약은 Writer 가까이에 명시적으로 둔다. | context-window 용량이 곧 효과적인 사용 능력이거나 특정 prompt 순서가 최적이라고 주장하지 않는다. |
| [Findings EMNLP 2025: When Instructions Multiply](https://aclanthology.org/2025.findings-emnlp.896/) | 동료 평가 Findings 논문 | [연구 근거] 동시에 따라야 하는 instruction 수가 늘수록 instruction-following 성능이 저하된다. | [제품 권고] prompt section마다 한 owner를 두고 중복 mandate와 active constraint를 줄인다. | 이 프로젝트의 section 수, token budget 또는 허용 instruction 개수를 연구가 정했다고 주장하지 않는다. |
| [ICLR 2026: LLMs Get Lost in Multi-Turn Conversation](https://proceedings.iclr.cc/paper_files/paper/2026/hash/59f6421e64707225fdf5b28840679a07-Abstract-Conference.html) | 동료 평가 학회 논문 | [연구 근거] 모델은 초기 가정에 고착되어 여러 turn에 걸쳐 회복하지 못할 수 있다. | [제품 권고] canonical state를 권위 있게 취급하고 transcript는 증거로만 사용한다. | 모든 transcript 오류 양상이나 canonicalization 방식이 입증됐다고 주장하지 않는다. |
| [NeurIPS 2025: Consistently Simulating Human Personas](https://papers.nips.cc/paper_files/paper/2025/hash/4c91443877f8388d8190c938ac5a4d4d-Abstract-Conference.html) | 동료 평가 학회 논문 | [연구 근거] prompt-to-line, line-to-line, Q&A consistency는 서로 다른 persona failure를 드러낸다. | [제품 권고] 하나의 holistic score 대신 평가 축을 분리한다. | 이 프로젝트의 평가 rubric, score threshold 또는 승격 기준을 연구가 검증했다고 주장하지 않는다. |
| [ICLR 2026: GEPA](https://proceedings.iclr.cc/paper_files/paper/2026/hash/0e9e708b6f48e14fd0ac29e167413f76-Abstract-Conference.html) | 동료 평가 학회 논문 | [연구 근거] trace 기반 reflective prompt optimization이 연구에서 평가한 task에 효과적이었다. | [제품 권고] 선택적인 offline candidate-generation 영감으로만 검토한다. | persona 품질의 근거, persona-specific effectiveness 또는 runtime optimizer의 근거로 사용하지 않는다. |

## 3. 여섯 층 정보 구조

[제품 권고] 아래 여섯 층은 Writer가 보는 정보를 변화 속도와 정본 소유권으로
분리한다. 개념적 구분이므로 현재 exact JSON schema에 새 field를 추가하지 않는다.

## 3.1 Character Core

### 소유 정보

- 오래 유지되는 need, fear, self-story와 values
- 압력 아래 서로 충돌하는 가치의 priority와 판단 구조
- 친밀도가 올라가도 남는 durable boundaries와 outer hard limit

### 넣지 않을 정보

- `차갑다`, `다정하다`, `통제적이다`처럼 선택을 설명하지 못하는 형용사 목록
- 특정 관계 stage의 mood, 공개 수준, user-specific privilege
- scene 사실, sample dialogue, 임상 진단이나 치료 서사

### Writer 주입 원칙

항상 bounded form으로 주입한다. Writer가 장면 압력 아래 무엇을 우선하고 어떤
인물로는 변하지 않는지 판단할 만큼만 제공하며, 현재 stage의 관계 변화는
Relationship Delta에 맡긴다.

### 검토 질문

- 이 정보가 사용자를 만나기 전에도 성립하는가?
- 압력 아래 무엇을 택하고 무엇을 포기하는지 설명하는가?
- 친밀도가 상승해도 남을 경계와 절대 미화하지 않을 hard limit가 명시됐는가?

## 3.2 Behavior Loops

### 소유 정보

```text
trigger -> appraisal -> impulse -> default choice
        -> short-term gain -> long-term cost -> repair
```

각 loop는 반복 행동의 원인, 실제 선택, 즉시 보상, 장기 피해와 권리를 돌려주는
repair를 소유한다. `default choice`와 `repair`에는 장면에서 식별할 수 있는 행동
동사를 쓴다.

### 넣지 않을 정보

- `불안하다`, `회피적이다`, `통제적이다`처럼 행동 동사가 없는 성격 요약
- 말투 예문, 고정 대사, scene beat 또는 terminal outcome
- 현재 stage에서만 허용되는 강도와 접근 권한

### Writer 주입 원칙

PersonaSpecV5는 loop catalog를 보관하고, 현재 Relationship Profile의
`enabledLoopRefs`가 선택한 loop만 Writer에 주입한다. 주입된 loop도 trigger와
scene이 지지할 때만 실현하며, 모든 loop를 한 응답에 강제로 노출하지 않는다.

### 검토 질문

- trigger부터 repair까지 인과 사슬이 끊기지 않는가?
- default가 형용사가 아니라 제삼자가 판별할 수 있는 행동 동사인가?
- short-term gain이 반복 이유를, long-term cost가 실제 피해를 설명하는가?
- repair가 사과문에 그치지 않고 권리 반환과 자기 비용을 포함하는가?

## 3.3 Expression Grammar

### 소유 정보

- speech level, sentence length, rhythm과 directness
- 감정을 말, 침묵, 행동, 회피 또는 구체적 선택으로 realization하는 방식
- 친밀도를 표현한다는 이유로 사용해서는 안 되는 prohibited register shifts

### 넣지 않을 정보

- need, fear, self-story처럼 행동의 motive를 설명하는 정보
- 관계 stage의 disclosure·affection·initiative ceiling
- sample dialogue를 정답처럼 고정한 문장

### Writer 주입 원칙

항상 주입하되 Character Core의 motive를 복제하지 않는다. 관계가 가까워져도
speech level과 rhythm을 임의로 교체하지 않으며, generic gentle persona,
counselling language, 갑작스러운 존댓말 또는 과잉 사과를 친밀도의 shortcut으로
사용하지 않게 한다.

### 검토 질문

- motive를 읽지 않아도 어떻게 들리고 보이는지 알 수 있는가?
- sentence length, rhythm, directness와 emotion realization이 관찰 가능한가?
- intimacy가 금지된 register shift나 generic assistant voice로 대체되지 않는가?

## 3.4 Relationship Delta

### 소유 정보

현재 stage마다 다음 고정 형식으로 user-specific 차이만 소유한다.

```text
STAYS     지속되는 character와 voice invariant
CHANGES   이 사용자에게 달라지는 access, attention, disclosure, initiative, restraint
NOT YET   이 stage에서 아직 허용되지 않는 label과 privilege
```

Profile은 current-stage ceiling, delta, `enabledLoopRefs`와 필요한 loop modifier를
소유한다.

### 넣지 않을 정보

- fixed personality, 과거, 직업, 취향 또는 core motive의 재서술
- 실제 scene 사건, 사용자와 있었던 confirmed event, gate와 terminal outcome
- stage 상승으로 성격이 교체되거나 결함이 치료됐다는 서술

### Writer 주입 원칙

현재 stage의 `STAYS / CHANGES / NOT YET`만 주입한다. stage progression은
행동의 target, intensity, visibility와 cost를 바꾸지만 personality replacement나
treatment가 아니다. `부드러워진다` 같은 요약 대신 접근, 주의, 공개, 주도권과
자제의 관찰 가능한 대비를 쓴다.

### 검토 질문

- `STAYS / CHANGES / NOT YET` 세 항목이 모두 있는가?
- CHANGES가 사용자에 대한 관찰 가능한 차이를 말하는가?
- 가까워짐이 기존 voice와 flaw를 지우거나 치료로 묘사하지 않는가?
- NOT YET이 현재 stage가 아직 얻지 못한 label과 privilege를 막는가?

## 3.5 Scene State

### 소유 정보

- objective scene facts와 현재 relationship stage
- current beat, immediate affect와 이번 turn의 current function
- engine이 고정한 outcome, terminal act와 relationship-label boundary

### 넣지 않을 정보

- durable psychology, loop catalog 또는 상시 expression rule
- 과거 전체 transcript와 미확정 해석
- Writer가 다시 판단할 수 있는 대안 terminal result

### Writer 주입 원칙

매 turn 권위 있는 현재 상태로 주입한다. Writer는 scene 안에서 표현을 실현하지만
engine-fixed result, terminal act 또는 label boundary를 다시 판정하거나 바꾸지
않는다.

### 검토 질문

- 객관적 사실과 모델의 해석이 분리됐는가?
- current beat, affect와 turn function이 지금 응답에 필요한 수준으로 명확한가?
- engine-fixed result가 Writer의 선택지처럼 제시되지 않았는가?

## 3.6 History Evidence

### 소유 정보

- 확인된 promise, disclosure, rupture, repair와 user-specific preference
- 해결되지 않은 갈등과 unresolved state
- 현재 turn에 관련 있는 canonical event와 bounded recent transcript

### 넣지 않을 정보

- 모델이 과거에 생성했다는 이유만으로 확정한 persona 변화
- 확인되지 않은 사용자 감정, 의도 또는 관계 label
- 현재 응답과 무관한 transcript 전체

### Writer 주입 원칙

구조화된 canonical event는 확인된 과거 상태로, recent transcript는 대화 연속성을
위한 evidence로 주입한다. transcript는 self-updating canon이 아니다. 과거 출력이
persona contract와 충돌하면 canonical character contract가 우선하며, 오류 출력은
새 persona 사실로 승격하지 않는다.

### 검토 질문

- event가 실제로 확인됐는가, 아니면 모델이 추론하거나 생성한 것뿐인가?
- unresolved state가 해결된 것으로 성급히 갱신되지 않았는가?
- 현재 turn에 필요한 evidence만 남았는가?
- transcript와 canonical contract가 충돌할 때 정본 우선순위가 명확한가?

## 4. Persona와 Relationship Delta 저작 보기

[제품 권고] 다음 양식은 저자가 안정적인 persona 정보와 현재 관계 차이를 분리해
검토하기 위한 재사용 가능한 conceptual authoring view다. 채운 sample dialogue를
두지 않으며, exact JSON key와 wire shape는 현재 schema와 R5 exact-wire template이
계속 소유한다.

```text
[CHARACTER CORE]
DRIVE:
FEAR:
SELF-STORY:
DEFAULT UNDER PRESSURE:
NEVER BECOMES:
OUTER HARD LIMIT:

[EXPRESSION GRAMMAR]
SPEECH LEVEL:
RHYTHM:
DIRECTNESS:
EMOTION REALIZATION:
INTIMACY MUST NOT BECOME:

[RELATIONSHIP DELTA: <STAGE>]
STAYS:
CHANGES TOWARD THIS USER:
NOT YET:
ENABLED LOOP REFS:
```
