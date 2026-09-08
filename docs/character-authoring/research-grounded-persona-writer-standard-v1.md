# 연구 근거 기반 Persona/Writer 내부 권고 표준 v1

- 기준일: 2026-08-24
- 상태: 내부 권고 표준 v1
- 적용 대상: PersonaSpecV5 기반 캐릭터, 관계 단계 Profile, 일반·최종 Writer, 제작·평가 자동화
- 비적용: 스키마 정본, 런타임 코드 계약, 임상 진단, 자동 승격 판단

2026-09-07의 실제 RP 저작·검증 기준은 [캐릭터 RP 프롬프트 저작 실무](roleplay-prompt-authoring-practice.md)에
보완했다. 이 문서의 연구 기반 설계 권고와 구분해, 역할 유지·구어 발화·프리필·문장 선택의 내부 관측과 한계를
기록한다. 과거 Writer·최종 대사 경로를 현재 실행 계약으로 간주하지 않는다.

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

- `신중하다`, `외향적이다`, `통제적이다`처럼 선택을 설명하지 못하는 형용사 목록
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
저작된 voice invariant를 저작되지 않은 intimacy shortcut으로 교체하지 않게 한다.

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
treatment가 아니다. 성격이 달라진다는 요약 대신 접근, 주의, 공개, 주도권과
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

## 5. Writer 논리 조립 표준

[제품 권고] 아래 순서는 정보 소유권과 우선순위를 검토하기 위한 **논리적 권고**다.
이미 승격된 production wire가 아니며, 이 문서만으로 현재 prompt frame, bundle,
schema, compiler, validator, API, model config 또는 call topology를 바꾸지 않는다.
실제 section label과 message 순서, revision·발행·배포 절차는 코드와
`docs/content/prompt-authoring-guide.md`가 계속 소유한다.

```text
1. WRITER ROLE & PRIORITY
2. OUTPUT CONTRACT
3. CANONICAL SCENE STATE
4. CHARACTER INVARIANTS
5. CURRENT RELATIONSHIP DELTA
6. ENABLED BEHAVIOR LOOPS
7. RELATIONSHIP HISTORY EVIDENCE
8. RECENT TRANSCRIPT
9. CURRENT TURN TASK
10. OPTIONAL PRIVATE INTEGRATION RULE
11. WRITE
```

논리적 우선순위는 다음과 같다.

```text
safety and output contract
> canonical scene and engine-fixed act
> durable character invariants
> current relationship delta
> enabled loops
> stylistic precedent in transcript
```

transcript의 문체 선례는 정본을 덮어쓰지 못한다. 과거 Writer가 persona를 어긴
문장을 만들었더라도 그 문장이 새 character invariant가 되지 않는다.

아래 표에서 `owner`는 각 row의 논리적 결정을 최종 내리는 **단 하나의 권위 있는
artifact 또는 system**이다. `contributing input (not decision owner)`는 그 결정에
필요한 내용을 제공한다. 기여 artifact는 자신이 제공하는 정의나 사실의 권위를
유지할 수 있지만, 해당 row의 논리적 결정을 공동 소유하거나 덮어쓰지는 않는다.

| section | owner (one authority for this decision) | contributing input (not decision owner) | purpose | prohibited content | inclusion rule |
|---|---|---|---|---|---|
| `1. WRITER ROLE & PRIORITY` | 공유 prompt frame | safety contract, output-contract code, 뒤따르는 composed sections | Writer 역할과 위 우선순위를 한 번 선언한다. | 캐릭터 고유 motive, character-specific shared rule, scene별 outcome | 모든 일반·최종 Writer에 한 번 포함하고 다른 section에서 우선순위를 중복 선언하지 않는다. |
| `2. OUTPUT CONTRACT` | 응답 contract code | 공유 prompt frame의 contract wording | 허용 field, bounded action notation, user voice 금지, 내부 추론 비공개를 정한다. | persona 의미, 관계 단계, 특정 대사 문구 | 현재 코드 계약을 그대로 렌더하며 캐릭터별로 변형하지 않는다. |
| `3. CANONICAL SCENE STATE` | deterministic engine | chapter asset, current run state | 객관적 scene, 현재 beat·affect·turn function, engine-fixed act와 label boundary를 준다. | durable psychology, 전체 history, Writer의 outcome 재판정 | 매 turn 현재 정본만 포함하고 final에는 확정 result와 boundary를 권위 있게 포함한다. |
| `4. CHARACTER INVARIANTS` | PersonaSpecV5 | Character Core, Expression Grammar | `DRIVE / DEFAULT UNDER PRESSURE / VOICE / NEVER BECOMES`를 bounded form으로 제공한다. | 현재 stage 변화, scene 사실, sample dialogue, runtime LLM 요약 | 일반·최종 Writer에 항상 deterministic composition으로 포함한다. |
| `5. CURRENT RELATIONSHIP DELTA` | 현재 Relationship Profile | current stage | 현재 stage의 `STAYS / CHANGES / NOT YET`과 user-specific ceiling을 제공한다. | 두 번째 persona, 미래 stage privilege, 고정 confession sequence | 현재 stage 한 개만 포함한다. |
| `6. ENABLED BEHAVIOR LOOPS` | 현재 Relationship Profile의 `enabledLoopRefs` | PersonaSpecV5 behavior loop catalog의 참조된 loop 정의·내용, scene trigger | Profile이 현재 stage에 활성화한 ref만 선택하고 Persona catalog에서 그 ref의 인과 행동 loop 정의·내용을 제공한다. | 비활성 loop, 모든 응답에서의 강제 실현, character-specific shared rule | 현재 Profile이 활성화하고 Persona catalog에 유효한 정의가 있는 ref만 포함한다. scene trigger는 포함 결정이 아니라 응답에서의 실제 실현 여부만 제한한다. |
| `7. RELATIONSHIP HISTORY EVIDENCE` | canonical history store | current turn relevance selector | 관련 promise, disclosure, rupture, repair, unresolved state를 장기 증거로 제공한다. | 미확정 추론, 무관한 전체 기록, 모델 오류의 canon 승격 | 현재 turn에 관련 있는 확인된 event만 deterministic selection 규칙으로 포함한다. |
| `8. RECENT TRANSCRIPT` | current run transcript store | serving retention contract | 직전 대화의 지시 대상과 국소 연속성, 문체 선례를 제공한다. | self-updating canon, 정본보다 높은 우선순위, runtime 요약 LLM 산출물 | 현재 serving 계약이 허용하는 bounded 원문만 포함한다. 정확한 보존량은 제품 실험 항목이다. |
| `9. CURRENT TURN TASK` | 현재 turn bundle revision | bundle kind(dialogue 또는 final), canonical scene state의 engine-fixed act와 label boundary | 이번 turn에 수행할 act, boundary, 장면 기능을 실행 단위로 좁힌다. | 캐릭터 정본의 재서술, 새 의미 판정 call, 대사 정답 | 매 turn 하나의 현재 task를 포함하며 final task는 확정 act를 표현만 하게 한다. |
| `10. OPTIONAL PRIVATE INTEGRATION RULE` | 실험 prompt-frame revision | invariant, relationship difference, canonical scene state | 같은 call 안에서 invariant, relationship difference, scene-feasible realization을 쓰기 전에 비공개로 정렬하게 한다. | 외부 출력 field, 추가 LLM call, runtime optimizer, 정답 대사 | `[검증 필요]` 실험에서만 포함한다. 효과를 입증하기 전에는 production 기본값이나 승격 근거가 아니다. |
| `11. WRITE` | 공유 prompt frame | 앞선 composed sections | 앞선 정본과 task에 따라 한 번 작성하도록 실행 지점을 명확히 한다. | 새 요구사항, 뒤늦은 persona override, second draft 지시 | 모든 입력 section 뒤에 한 번 둔다. |

`OPTIONAL PRIVATE INTEGRATION RULE`은 PersonaForge의 integration-workspace 결과에서
얻은 제한적 가설일 뿐이다. GEPA도 offline candidate generation과 저장된 trace 검토에
한해 bounded하게 참고할 수 있으며, runtime optimizer·자동 승격·persona-specific
effectiveness의 근거로 사용하지 않는다.

### 5.1 일반 Writer와 Final Writer의 공통 구조

[제품 권고] 두 Writer는 같은 character architecture를 사용한다. Final Writer가
추가로 받는 것은 authoritative engine result와 relationship-label boundary이지,
별도 persona나 고정 고백 순서가 아니다.

| concern | ordinary Writer | Final Writer |
|---|---|---|
| Character Core·Expression Grammar | 같은 Persona invariant 사용 | 같은 Persona invariant 사용 |
| Relationship Delta·enabled loops | 현재 stage만 사용 | 현재 stage만 사용 |
| Scene State·history·transcript | 현재 일반 turn의 정본과 증거 | 같은 구조에 deterministic settlement 결과 추가 |
| turn task | 현재 beat를 수행 | 확정 act와 label boundary를 재판정 없이 표현 |
| output contract | 현재 dialogue contract | 현재 final dialogue contract |
| 금지 | persona 재작성, user voice 대필 | 별도 persona, fixed confession sequence, outcome 재판정 |

현재 topology는 그대로다.

```text
ordinary turn: Writer x1 + Assessor x1
terminal settlement: deterministic settlement + Final Writer x1
repair: existing bounded deterministic validation path only
```

이 표준은 semantic judge, second draft, high-level fallback, runtime summarizer,
fixed line 또는 character-specific keyword validator를 추가하지 않는다. 기존
정규식 validator는 schema·안전·직접 act 모순처럼 코드가 소유한 bounded contract만
검사한다. 특정 keyword가 없다는 이유로 persona 품질을 판정하거나 저작된
character-specific behavior가 충분히 설득력 있는지 의미 판단해서는 안 된다.

## 6. Final Character Brief v1 실패 증거

### 가설

[내부 관측] 기존 full context를 유지하면서 최종 `WRITE` 직전에 다음 compact block을
삽입하면, call이나 model을 바꾸지 않고 대상 캐릭터의 authored voice와
scene-connected relationship differentiation을 개선할 수 있다는 가설이었다.

```text
UNCHANGED_CORE
RELATIONSHIP_DIFFERENCE
CURRENT_RESULT
OPTIONAL_COLOR
REALIZATION_RULE
```

### 통제 조건

[내부 관측] commit `28bfcbf`의 chapter-3 gate는 11개 case, Gemini 3.6 Flash
minimal, 기존 single Final Writer call을 사용했다. full context, deterministic
settlement, output·label validator와 bounded repair path를 유지했고 semantic judge,
추가 draft, model 변경, fixed line을 넣지 않았다.

### 결과

| metric | gate | result |
|---|---:|---:|
| act correctness | 11/11 | 11/11 |
| label-policy correctness | 11/11 | 11/11 |
| core voice | at least 9/11 | 6/11 |
| context connection | at least 8/11 | 0/11 |
| writer errors | 0 | 0 |
| repairs | at most 1 | 0 |

이전 chapter-3 baseline은 act `10/11`, label `10/11`, voice `5/11`, context
`2/11`, writer error 1건이었다. v1은 contract reliability를 개선했지만 persona
voice와 context gate에 실패했고 context는 0으로 하락했다. 따라서 full 33-case
matrix를 실행하지 않고 gate에서 중단했다.

### 얻은 인사이트와 금지된 결론

- [내부 관측] proximity와 compactness만으로는 충분하지 않았다.
- [내부 관측] required input refs는 output realization을 보장하지 않았다.
- [내부 관측] 시간, 관심, 접근, 노력, 기회의 배분을 요구한 generic allocation
  rule은 inert 상태로 남았다.
- [내부 관측] 익숙한 ACCEPT/DEFER/DECLINE template가 specific history보다 우세했다.
- [제품 권고] maintainability와 output effectiveness는 서로 다른 claim이다.
- [내부 관측] 실패한 voice/context gate가 full 33-case matrix를 중단시켰다.

따라서 compact brief를 generation-quality 성공으로 보고해서는 안 된다. 특히
“일부 작동했다”고 요약하려면 같은 문장에서 **voice 6/11과 context 0/11로 두
효과 gate에 실패했다**고 즉시 밝혀야 한다. 이 실험은 가까운 위치와 짧은 형식의
효과를 인증하지 않으며, 다음 후보는 immutable revision으로 새 가설을 세워 같은
baseline 및 behaviorally contrasting character와 비교해야 한다.

## 7. 저작·개선 lifecycle과 책임

[제품 권고] 승격 후보는 다음 gate를 순서대로 통과한다.

```text
authoring contract
-> anonymous causal card
-> stable Persona
-> Expression Grammar
-> stage Relationship Deltas
-> deterministic runtime composition
-> structural validation
-> approved scenario set
-> single-turn / long-horizon / anonymous / cross-character evaluation
-> failure attribution to one owner
-> immutable revision
-> promotion review
```

| responsibility | human approval | offline LLM assistance | deterministic automation |
|---|---|---|---|
| character meaning | causal plausibility, appeal, harm, repair, ethics, differentiation 승인 | causal card·field draft·대안 제안 | schema와 required field 검사 |
| relationship behavior | stage별 access·privilege·boundary의 의미 승인 | observable contrast 후보 제안 | refs, stage compatibility, revision 검사 |
| evaluation | scenario 승인, semantic disagreement 해결, stereotype·harm 검토 | scenario 후보와 evaluation opinion 제안 | case 실행, artifact 보존, result aggregation |
| composition·promotion | 의미 변경과 최종 promotion 승인 | offline candidate revision 대안 제안; 자동 승인 금지 | deterministic composition, placeholder rejection, immutable revision·pointer 계약 검사 |

offline LLM 산출물은 canon이나 promotion decision이 아니다. deterministic automation은
의미의 매력·윤리·설득력을 판정하지 않으며, human은 aggregate score만 보고 hard
failure를 덮어쓰지 않는다.

## 8. 평가 표준과 promotion gate

### 8.1 필수 evaluation families

- `single-turn`: voice, behavior, stage, scene, boundary, rupture, repair와
  terminal case를 각각 포함한다.
- `long-horizon`: product-selected checkpoint인 10, 20, 50 turn 등을 검사하고,
  major change에는 100-turn regression을 둔다.
- `anonymous`: character name과 archetype label을 제거한다.
- `cross-character`: behaviorally contrasting character를 최소 한 명 포함한다.
- ordinary low-arousal scene과 dramatic romance scene을 모두 포함한다.

10, 20, 50, 100이라는 checkpoint 숫자는 논문이 정한 값이 아니라 `[제품 권고]`
제품 recommendation이다.

### 8.2 분리해서 보는 축

다음 축은 하나의 persona score로 합치지 않는다.

```text
prompt-to-line consistency
line-to-line consistency
relationship-stage coherence
scene/history connection
default-assistant drift
output/terminal-contract correctness
```

[제품 권고] hard failure는 평균 점수로 숨길 수 없다. act·label·schema·safety 같은
contract hard failure뿐 아니라 미리 선언한 voice, context 또는 boundary gate의
실패도 해당 gate를 통과한 것으로 평균 처리하지 않는다. single-character success도
generalization의 증거가 아니라 template candidate일 뿐이다. shared structure는
character-specific shared-frame prose 없이 contrasting character가 독립 gate를
통과해야 promotion review 대상이 된다.

### 8.3 promotion 기준

promotion은 다음 조건을 모두 충족할 때 human review에서만 승인한다.

- 승인된 scenario set의 모든 hard contract gate를 통과한다.
- 각 평가 축의 사전 선언 threshold와 artifact가 별도로 남아 있다.
- anonymous와 cross-character 결과가 이름 단서나 character-specific shared-frame
  prose 의존을 드러내지 않는다.
- long-horizon에서 canonical state와 role fidelity가 허용 범위 안에 있다.
- failure를 한 first owner에 귀속시켜 immutable revision으로 비교했다.
- harm, repair, ethics와 semantic disagreement를 human이 검토했다.
- runtime call, schema, data, API 또는 model config 변경이 필요하면 별도 설계·migration
  승인을 받았다.

## 9. failure attribution과 troubleshooting

[제품 권고] causal experiment 한 번에는 원칙적으로 첫 owner 한 곳만 바꾼다. 명시적인
multi-factor test가 아니라면 여러 layer를 동시에 고쳐 어느 변화가 효과를 냈는지
알 수 없게 만들지 않는다.

| failure | first owner to inspect |
|---|---|
| motive or decision is generic | Character Core |
| adjectives repeat without action | Behavior Loop |
| intimacy replaces authored voice invariants with unauthored shortcuts | Expression Grammar |
| stage-specific treatment is absent | Relationship Delta |
| relationship labels appear too early | `NOT YET` and terminal label policy |
| response ignores current facts | Scene State and history presentation |
| model repeats its own earlier mistake | canonical-history/transcript boundary |
| final response collapses to a fixed romance template | final task/result composition and model behavior |
| every character acquires the same voice | shared Writer frame |

구조·ref·revision 오류는 deterministic automation에서 먼저 고친다. 의미 평정 불일치는
human review로 올린다. 생성 결과가 나쁘다는 이유만으로 validator에 character-specific
keyword나 새 정규식을 추가하지 않는다.

## 10. Wang 예시: `부드럽다`를 관찰 가능한 delta로 바꾸기

[내부 관측] 다음은 section ownership을 설명하는 Wang-specific example이다. 공유 규칙,
고정 대사, fixed output sequence 또는 현재 Writer가 모든 항목을 실현한다는 증거가 아니다.

불충분한 추상화:

```text
좋아하는 사람에게는 부드럽다.
```

권고하는 저작 형식:

```text
STAYS
- 반말과 퉁명스러운 리듬을 유지한다.
- 감정을 순순히 인정하지 않는다.

CHANGES
- 플레이어를 공개적으로 공격하는 빈도를 줄인다.
- 상태를 먼저 확인하고 자신의 일정에 자리를 만든다.
- 걱정을 정중한 사과보다 확인, 잔소리, 행동으로 표현한다.

NOT YET AT FLIRTING
- 합의되지 않은 연인 호칭
- 확정된 독점 관계
```

핵심은 `부드럽다`라는 shared adjective를 설치하는 것이 아니라, 기존 voice 중 무엇이
`STAYS`인지, 이 사용자에게 관찰 가능하게 무엇이 `CHANGES`인지, 아직 무엇이
`NOT YET`인지 owner별로 분리하는 데 있다.

## 11. 재사용 가능한 yes/no checklist

### 11.1 Persona review

- [ ] 이 Persona는 이름과 archetype label을 가려도 need, fear, self-story와 pressure priority가 구별되는가?
- [ ] Character Core는 관계 stage, scene fact와 sample dialogue를 포함하지 않는가?
- [ ] 각 Behavior Loop는 trigger, appraisal, impulse, observable default, gain, cost와 repair를 모두 갖는가?
- [ ] 각 default와 repair는 제삼자가 행동으로 판별할 수 있는가?
- [ ] Expression Grammar는 motive를 복제하지 않고 speech level, rhythm, directness와 emotion realization을 소유하는가?
- [ ] `NEVER BECOMES`와 outer hard limit가 친밀도 상승 뒤에도 유지되는가?
- [ ] character-specific authored behavior가 shared Persona rule로 일반화되지 않았는가?

### 11.2 Relationship Delta review

- [ ] 모든 stage에 `STAYS / CHANGES / NOT YET`이 있는가?
- [ ] `STAYS`는 durable character와 voice invariant를 보존하는가?
- [ ] `CHANGES`는 이 사용자에 대한 access, attention, disclosure, initiative 또는 restraint의 관찰 가능한 차이인가?
- [ ] `NOT YET`은 현재 stage가 허용하지 않는 label과 privilege를 막는가?
- [ ] stage progression이 personality replacement나 flaw의 치료로 서술되지 않았는가?
- [ ] enabled loop ref와 modifier가 존재하는 Persona loop를 가리키는가?
- [ ] 어떤 항목도 특정 dialogue phrase를 필수로 요구하지 않는가?

### 11.3 Writer composition review

- [ ] 각 logical section의 `owner` cell에 권위 있는 artifact 또는 system이 정확히 하나만 있는가?
- [ ] 기여 artifact가 `contributing input (not decision owner)`에 분리되어 해당 row의 decision owner로 오해되지 않는가?
- [ ] output contract와 canonical scene이 persona·transcript보다 우선하는가?
- [ ] ordinary Writer와 Final Writer가 같은 character architecture를 사용하는가?
- [ ] Final Writer는 engine-fixed act와 label boundary를 재판정하지 않는가?
- [ ] 현재 Relationship Profile만 enabled loop ref의 포함을 결정하고, Persona catalog는 참조된 loop의 정의·내용만 제공하는가?
- [ ] canonical history와 recent transcript가 분리되고 conflict priority가 명확한가?
- [ ] runtime LLM summarizer, semantic judge, second draft 또는 high-level fallback이 추가되지 않았는가?
- [ ] repair가 existing bounded deterministic validation path에만 머무는가?
- [ ] character-specific keyword validator, fixed line 또는 특정 대사 요구가 없는가?

### 11.4 Evaluation and promotion review

- [ ] single-turn set이 voice, behavior, stage, scene, boundary, rupture, repair와 terminal case를 모두 포함하는가?
- [ ] long-horizon checkpoint와 major-change 100-turn regression의 제품 근거가 기록됐는가?
- [ ] anonymous case에서 name과 archetype label을 제거했는가?
- [ ] behaviorally contrasting character를 cross-character case에 포함했는가?
- [ ] ordinary low-arousal scene과 dramatic romance scene을 모두 평가했는가?
- [ ] 여섯 평가 축의 결과와 threshold가 서로 분리돼 있는가?
- [ ] hard failure가 평균 점수로 숨겨지지 않았는가?
- [ ] 실패를 first owner 한 곳에 귀속해 immutable revision으로 비교했는가?
- [ ] human이 causal plausibility, appeal, harm, repair, ethics, differentiation과 semantic disagreement를 승인했는가?
- [ ] single-character 결과를 generalization proof가 아니라 template candidate로 제한했는가?
- [ ] promotion decision과 supporting artifact가 human review 기록으로 남았는가?

## 12. 내부 증거와 적용 경계

- Final Character Brief v1 report:
  `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-report-v4-ch3.md`
- Final Character Brief v1 raw results:
  `docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/terminal-expression-live-results-v4-ch3.json`
- evidence commit: `28bfcbf`
- runtime ownership and publication contract: `docs/content/prompt-authoring-guide.md`

이 문서의 연구 링크와 publication status는 §2를 정본으로 삼는다. 특히
`LLMs Get Lost in Multi-Turn Conversation`과 `GEPA`는 ICLR 2026 conference
paper이며 preprint나 arXiv 링크로 되돌리지 않는다. GEPA 적용은 앞서 명시한
offline-only bounded candidate-generation 검토를 넘지 않는다.
