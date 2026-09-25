# 인과 우선 캐릭터 제작 방법론 v1

## 문서 상태

현재 RP 저작·검증에는 [캐릭터 RP 프롬프트 저작 실무](roleplay-prompt-authoring-practice.md)를 함께 적용한다.
2026-09-07의 후속 실험으로 역할 유지, 성격별 모욕 대응, 구어 발화와 길이, 예시·프리필의 검증 기준을 보완했다.
이 문서의 과거 실행 기록은 당시 관측이며, 현재 frame이나 정산 경로가 같다는 뜻은 아니다.
신규 저작의 실제 progression/FREE_CHAT 편성과 backoffice 발행 절차는
[온보딩 런북](../runbooks/agent-character-onboarding.md)을 따른다. 아래의 3-stage 제작 사례를
모든 캐릭터의 고정 챕터 수나 FREE_CHAT-only 편성의 필수 여정으로 적용하지 않는다.

2026-09-25부터 관계 설정은 v3다. 이 문서의 disclosure·affection ceiling, "공개 상한은 순서와 뒤처리까지
쓴다"(§16.7.5) 같은 고정 한도 저작법은 옛 v2 기록이다. 신규 저작은 고정 한도 대신 이 자리에 있는 이유와
지금 마음의 범위를 쓴다([저작 실무 §11](roleplay-prompt-authoring-practice.md#11-지금-마음-매-턴-블록과-관계-설정-v3-2026-09-25)).

이 문서는 `PersonaSpecV5` 기반의 현대 현실 캐릭터를 여러 명 제작하면서 실제로 사용한 절차를 재사용 가능한 저작 방법론으로 정리한 것이다. 초기 세 차수의 40개 fixed persona·120개 stage relationship profile에서 방법을 세운 뒤, 여성 100명·실제 runtime contract profile 300개 포트폴리오까지 확장하며 수행한 reference audit·중복 감사·semantic red-team·validator 결과를 바탕으로 작성했다.

이 방법론은 다음 목적에 맞는다.

- 직업·말투·소품만 다른 인물 대신, 압력 아래 서로 다른 선택을 하는 인물을 만든다.
- 매력과 결함이 같은 심리 뿌리에서 나오되, 결함을 좋은 의도로 면책하지 않는다.
- fixed persona와 관계 stage의 소유권을 분리한다.
- 다인물 roster에서 causal signature 중복을 제작 전에 발견한다.
- 심리 이론을 진단명이 아니라 근거가 추적되는 해석 렌즈로 사용한다.
- 구조 검증과 사람의 의미 감사를 함께 통과하는 authoring candidate를 만든다.

> Persona 원본에서 관계 단계별 차이와 Writer 실행 문맥·장기 평가까지 이어지는 운영 기준은
> [연구 근거 기반 Persona/Writer 내부 권고 표준 v1](research-grounded-persona-writer-standard-v1.md)을 따른다.

이 문서는 임상적 성격 분류법이나 경험적으로 검증된 캐릭터 생성 이론이 아니다. 심리 이론을 참고한 부분은 **research-informed, non-diagnostic interpretive lens**이며, 개별 캐릭터에 대한 매핑은 경험적으로 검증되지 않았다.

> **사용 경고:** 이 6범주와 이론 매핑은 저작 후보의 관찰 가능한 행동 loop를 비교·검토하기 위한 비진단적 authoring 도구다. CAPS·SDT·IPC 등 연구 이론의 존재도 캐릭터나 실제 사람에 대한 측정·진단·원인 검증을 뜻하지 않는다. `confidence`는 이론 문구와 저작 근거의 적합도이지 확률, 성격 점수, 도덕 등급 또는 예후가 아니다. 어떤 이론도 무동의 공개·접촉, 강압, stalking 또는 권력 남용을 면책하지 않는다.

### 실제 제작에서의 발전 과정

| 제작 차수 | 방법론에 추가된 핵심 |
|---|---|
| `modern-cast-10-v1` | 인물마다 첫 잘못된 동사, 즉시 보상, 장기 비용, 수습에서 잃는 것을 분리하고 관계 기능별 actual loop를 확보했다. |
| `modern-women-10-v1` | JSON 작성 전에 causal card를 승인하고, 직업·trauma·romance 제거 시험과 동일 압력 simulation을 도입했다. |
| `modern-women-20-v1` | 중복 판정을 P/D/R/C 벡터로 확장하고, 6범주를 성격형이 아닌 손상 agency 영역의 검색 색인으로 분리했다. |
| `modern-women-100-v1` | 100명 전체 4,950쌍의 signature collision 감사, 독립 attraction과 toxic surface 분리, 400행 이론 sidecar, 실제 contract-valid profile 300개와 Excel 검토 체계를 통합했다. |
| `wang-dagyeong-r2` | 기능 슬롯 루프 카탈로그(§11.4), 범용 프레임 결정 순서(§3.5), 루프별 라이브 게이트(§16.5), 비고정 terminal 표현 선택(§13.5)을 라이브 실행으로 검증해 방법론 기본값으로 승격했다. 이후 §16.5 게이트와 §3.5 결정 순서는 행동적으로 대비되는 한서윤 r5(STRANGER 5축 PASS, `outputs/han-seoyun-r5-live-gate-report-20260825.md`)에서도 관찰돼 교차 캐릭터 근거를 얻었다. §11.4 카탈로그와 §13.5 terminal 선택은 아직 왕다경 단일 근거다. |
| `pdf-five-character-live-20260828` | 서지안의 반복 장문과 박세라의 말투 원형 훼손을 수정하면서 한 턴 정지 규칙, 말높임 불변값, 원형 이름 비누출, 사용자 소유 terminal, 세 챕터 carryover 라이브 게이트를 §16.6의 기본값으로 추가했다. |
| `park-sera-r5-20260903` | 박세라 r5를 핵심 긴장 한 문단 → 상태값 → 감정 규칙 루프 → 챕터는 상태값·금지·공개 상한만 구조로 다시 쓰면서, 개인어와 청자 대우법의 분리, 감정 규칙형 루프 문장, 장면 상태값 선언, 챕터 전용 판정 분류표, 턴별 판정 덤프로 정산 실패를 분리하는 절차를 §16.7에 추가했다. 세 챕터 라이브 게이트를 두 차례 연속 통과했다. |

## 1. 방법론을 한 문장으로 요약하면

> 이름과 직업을 정하기 전에, 압력 아래 무엇을 잘못 선택하고 어떤 권리를 침해하며 무엇을 얻고 잃는지를 설계한다. 그 인과를 fixed persona에 고정하고, 관계 stage에서는 공개·호감·주도성의 상한과 같은 결함의 가시성만 바꾼다.

전체 흐름은 다음과 같다.

```mermaid
flowchart LR
  A["제작 계약 고정"] --> B["레퍼런스 감사"]
  B --> C["중복 예약표와 대비축"]
  C --> D["이름 없는 인과 카드"]
  D --> E["동일 압력 시뮬레이션"]
  E --> F["정체성·생활 표면 부여"]
  F --> G["PersonaSpecV5 저작"]
  G --> H["3-stage delta profile 저작"]
  H --> I["구조 자동 검증"]
  I --> J["의미·윤리 red-team"]
  J --> K["범주·이론 sidecar"]
  K --> L["독창성·최종 감사"]
```

여기에는 서로 다른 두 방향이 있다.

- **제작·증거 방향:** 실제 loop → causal signature → 피해 영역 범주 → 선택적 이론 해석
- **사람에게 설명하는 방향:** CAPS로 인과 구조 설명 → SDT·IPC 등으로 심리 과정 해석 → 자체 6범주로 피해 영역 분류 → 개별 loop로 실제 행동 증명

설명은 이론에서 시작할 수 있지만, 정본 근거는 언제나 실제 persona의 loop다. 이론에 맞추려고 loop를 고쳐 쓰지 않는다.

## 2. 일곱 가지 핵심 원칙

### 2.1 표면보다 압력 행동을 먼저 만든다

직업, 패션, 소품, 말버릇, 취미, 외향성은 인물을 구별하는 충분조건이 아니다. 먼저 다음을 답한다.

1. 무엇을 원하고 무엇을 잃을까 두려워하는가?
2. 그 두려움은 현재 상황을 어떤 의미로 오독하게 하는가?
3. 접근하고 싶은 충동과 방어하고 싶은 충동은 무엇인가?
4. 압력이 오르면 실제로 어떤 동사를 실행하는가?
5. 그 행동이 즉시 주는 보상은 무엇인가?
6. 상대에게 남기는 장기 비용은 무엇인가?
7. 수습하려면 어떤 권리를 돌려주고 무엇을 실제로 포기해야 하는가?

이 답이 승인된 뒤 이름·직업·생활 조건을 붙인다.

### 2.2 결함은 관찰 가능한 선택이어야 한다

`불안하다`, `통제적이다`, `회피적이다`, `상처가 있다`는 상태나 해석이지 `defaultChoice`가 아니다.

좋은 `defaultChoice`는 다음처럼 장면 밖에서도 판별 가능한 동사를 가진다.

- 심문해 결론 낸다.
- 동의 전에 해결안을 기정사실화한다.
- 상대의 답을 배역처럼 배치한다.
- 공동 입장을 위임 없이 발표한다.
- 완료 뒤 기준을 올린다.
- 현재의 `no`를 과거 기억으로 흔든다.

### 2.3 결함에는 반복될 이유와 실제 피해가 모두 있어야 한다

결함이 단순히 어리석기만 하면 인과가 약하다. `shortTermGain`은 그 선택이 반복되는 이유를 설명하고, `longTermCost`는 왜 관계를 망치는지를 설명한다.

```text
잘못된 선택
  → 즉시 얻는 확실성·체면·쓸모·옵션·소속·통제감
  → 장기적으로 잃는 동의·선택권·말할 권리·시간·신뢰·상호성
```

매력이 피해를 상쇄해서는 안 된다. 유능해서 결과가 좋았더라도 권한 침해는 남는다.

### 2.4 repair는 사과문이 아니라 권리 반환과 자기 비용이다

좋은 repair는 세 부분을 가진다.

1. 무엇을 했고 어떤 영향을 만들었는지 정확히 인정한다.
2. default가 가져간 선택권·시간·정보 통제권·말할 권리·종료권을 돌려준다.
3. 돈, 시간, 체면, 옵션, 역할, 완결성, 인정받을 권리 중 자신에게 실제로 비싼 것을 포기한다.

상대의 용서, 답장, 재접촉, 관계 지속은 repair의 성공 조건이 아니다. 상대가 화난 채 남거나 떠나도 수습 행동은 유지돼야 한다.

### 2.5 실제 결함과 바깥 금지선을 분리한다

캐릭터의 대표 실수가 `forbiddenShortcut`에 그대로 금지되면 runtime에서 결함이 사라진다. 반대로 금지선이 없으면 경계 침해가 로맨스로 미화될 수 있다.

따라서 두 층을 분리한다.

- **bounded default:** 관계를 실제로 해칠 수 있으나 관찰·파열·수습이 가능한 대표 실수
- **outer hard limit:** 반복 `no` 무시, 감시, 위치 추적, 사칭, 제삼자 압박, 고비용 결정 통제, 협박처럼 허용하지 않을 확대 행동

예를 들어 “답을 재촉한다”가 대표 실수라면, 다중 채널 포위·직장 연락·거짓 위기 암시는 outer hard limit가 될 수 있다. 대표 실수 자체를 “절대 재촉하지 않는다”로 금지하면 인물이 무해화된다.

### 2.6 stage 상승은 치료가 아니다

관계가 가까워져도 고정 욕구·두려움·맹점·hard limit는 바뀌지 않는다. 달라지는 것은 다음뿐이다.

- disclosure ceiling
- affection expression ceiling
- initiative ceiling
- enabled loop의 범위와 강도
- 같은 loop가 보이는 구체적 표현

각 stage에서도 대표 결함은 낮은 위험 또는 해당 stage에 맞는 형태로 한 번은 실제 발생할 수 있어야 한다.

말높임도 관계 progression의 자동 보상이 아니다. 반말 또는 존댓말이 승인된 성격 불변값이면 stage가 올라가도
유지한다. 가까워짐은 질문 증가, 경청, 조건 철회, 기다림, 자기 공개, 선택적 배려와 실제 비용 부담으로
표현한다. `FLEXIBLE`은 “가까워지면 언젠가 바뀐다”는 빈칸이 아니라, 대사에서 판별 가능한 전환 조건이 있을
때만 사용한다.

### 2.7 이론과 범주는 인물의 정답이 아니다

CAPS, SDT, IPC, 애착, 거절민감성 같은 렌즈는 loop를 해석하는 보조 도구다. 범주와 이론은 PersonaSpecV5에 삽입하지 않고 authoring-only sidecar로 둔다.

- 다중 라벨을 허용한다.
- 근거 loop와 field를 반드시 남긴다.
- 반증과 대안 해석을 함께 기록한다.
- 임상 진단, 선악 판정, 연애 적합성 점수로 사용하지 않는다.

## 3. 산출물과 소유권을 먼저 고정한다

### 3.1 권장 산출물 묶음

한 candidate set은 최소 다음을 가진다.

| 산출물 | 역할 |
|---|---|
| roster·contrast matrix | 인구학적 분포와 심리 대비를 한눈에 비교 |
| design brief | 이름을 포함한 최종 causal card와 nearest-neighbor 경계 |
| fixed persona JSON | PersonaSpecV5-compatible 정본 후보 |
| stage profile JSON | 인물당 관계 stage delta |
| authoring notes | care, test, rupture, repair, commitment와 고유성 해설 |
| generation contract card | 정본·성격 원형의 불변값·말높임·응답 예산·일반 대사의 주도권을 런타임 저작 전에 고정 |
| schema pressure notes | 현 스키마에 자연스럽게 안 들어가는 정보 |
| reference audit | 읽은 자료, 사용한 원칙, 복제하지 않은 범위 |
| taxonomy sidecar | 검색·중복 감사를 위한 파생 분류 |
| validator | 구조·ID·ref·slot 자동 검사 |
| self-audit | 의미·윤리·독창성·section boundary 최종 판정 |

### 3.2 호환성의 네 단계

“R5와 호환된다”는 말을 다음 네 단계로 분리한다.

| 단계 | 판정 기준 |
|---|---|
| **authoring worksheet** | 인과를 설계하는 비JSON 카드이며 R5 asset이 아니다. |
| **schema-loadable** | exact fields·types·ID/ref를 만족해 정본 registry가 읽는다. |
| **runtime-contract-valid** | profile의 persona·chapter·stage·loop refs가 실제 `ChapterContract`와 맞아 `validate_for(...)`를 통과한다. |
| **runtime-wired** | revision pin, prompt bundle 또는 manifest 선택과 통합 평가까지 끝나 앱이 실제로 해당 자산을 선택한다. |

이 가이드의 §19 카드는 첫 단계다. 실제 교체용 골격은 [R5 exact-wire templates](r5-templates/README.md)가 소유한다.

초기 세 candidate set의 persona 40/40과 source profile 120/120은 schema-loadable이다. source profile은 `CHAPTER_1/2/3` authoring slot을 사용하므로 그대로는 실제 contract의 `validate_for(...)`를 통과하지 않는다. 최종 `modern-women-100-v1` bundle은 이 경계를 보존하면서 별도 runtime export를 만들었고, persona 100/100과 profile 300/300이 schema-loadable이며 profile 300/300이 실제 세 contract를 통과한다. 다만 앱의 revision 선택 pin은 바꾸지 않았으므로 아직 runtime-wired 상태는 아니다.

### 3.3 fixed persona의 section ownership

| section | 소유하는 것 | 넣지 않을 것 |
|---|---|---|
| `identity` | 나이, 직업, 생활 기반 | 심리 해석, stage 관계 상태 |
| `canon` | 사실, 시간 순서, 역량, 한계 | 사용자의 감정, 미래 장면 |
| `corePsyche` | 욕구, 두려움, 자기서사, 가치, 맹점, 불가양 경계 | 특정 stage의 공개 정도 |
| `relationshipBehavior.loops` | trigger 아래 appraisal와 실제 선택 | 말투 예문, 장면·대사 |
| `expression` | 어떻게 들리고 보이는가 | 왜 그렇게 행동하는가 |
| `lifeMaterial` | 사용자가 없어도 굴러가는 일상과 대화 재료 | 관계 progression |
| `qualityScenarioIds` | 평가 hook ID | scenario 본문과 chapter 사건 |

PersonaSpecV5 root는 exact-field 계약이다. 다음 11개 필드 외 authoring metadata를 추가하지 않는다.

```text
schemaVersion, personaId, revision, displayName, identity, canon,
corePsyche, relationshipBehavior, expression, lifeMaterial,
qualityScenarioIds
```

`sourceDigest`는 JSON field가 아니다. registry가 raw file bytes의 SHA-256으로 계산한다.

exact JSON key와 decoding의 코드 정본은 `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover/src/relationship_quest_chat/domain/prompting/registry.py`, 로드 뒤 의미·ID·ref 검증의 정본은 같은 worktree의 `modular_models.py`다. 이 문서는 정본을 대체하지 않는다.

### 3.4 relationship profile의 section ownership

profile은 두 번째 persona가 아니다. 다음 15개 exact field만 사용한다.

```text
schemaVersion, profileId, revision, personaId, chapterId,
appliesToStage, entryPosture, addresseeStance, speechLevel, disclosureCeiling,
affectionExpressionCeiling, initiativePolicy, enabledLoopRefs,
loopModifiers, expressionDelta
```

profile에 넣지 않는다.

- fixed 성격, 과거, 직업, 취향의 재서술
- 사용자와 실제로 있었던 일
- 장소, 사건, 데이트 내용, 대사, gate, terminal outcome
- taxonomy, archetype, attachment type, 진단 label

이 방법론에서 사용한 기존 3-stage 기본 템플릿의 authoring slot은 다음처럼 해석한다.
현행 신규 팩 전체의 고정 편성이 아니며, 실제 챕터 수와 stage는 platform UID 원장을 따른다.

| authoring slot | 제품 이름 | stage | 의미 |
|---|---|---|---|
| `CHAPTER_1` | 친해지기 | `STRANGER` | 낯선 성인 사이의 낮은 공개와 낮은 위험. 다음 만남 신청 |
| `CHAPTER_2` | 썸타기 | `ACQUAINTANCE` | 반복 관찰 뒤 공개 확대와 익숙함의 압력. 상호 호감 확인 |
| `CHAPTER_3` | 고백하기 | `FLIRTING` | 호감이 명료해진 상태의 높은 정서 비용. 사용자 고백 |

이 값들은 runtime chapter ID가 아니다. `chapterId`는 캐릭터 소유이며 전
카탈로그에서 유일해야 한다. 채택 시 그 캐릭터의 전용 ID로 새 revision을 만든다.

한서윤 본명 ID는 **예시 pin**이다. 신캐 프로필에 재사용하지 않는다.

| authoring slot | 제품 이름 | 한서윤 예시 `chapterId` | `appliesToStage` |
|---|---|---|---|
| `CHAPTER_1` | 친해지기 | `FIRST_MEETING_CAFE` | `STRANGER` |
| `CHAPTER_2` | 썸타기 | `FIRST_DATE_MUSICAL` | `ACQUAINTANCE` |
| `CHAPTER_3` | 고백하기 | `SOME_DATE_YAJANG` | `FLIRTING` |

`speechLevel`은 `POLITE_KOREAN`, `CASUAL_KOREAN`, `FLEXIBLE` 중 하나다. `addresseeStance`는 현재 대우 수준의 호칭과 거리감 조건을 한 줄로 쓰며, 공유 프레임의 값별 청자 대우법 블록에 주입된다. `loopModifiers`의 각 항목은 정확히 `{loopRef, adjustments}`이고, `loopRef`는 해당 profile의 `enabledLoopRefs`에 포함돼야 한다.
기본 배치는 1챕터 `POLITE_KOREAN`, 2챕터 `FLEXIBLE`, 3챕터 `CASUAL_KOREAN`이다. 처음부터 반말인 인물만 세 챕터 모두 `CASUAL_KOREAN`을 쓴다.

### 3.5 writer 프롬프트에 루프가 붙는 방식

페르소나 `relationshipBehavior.loops`는 루프 카탈로그다. 고정 페르소나 블록
(과거 `[FIXED_PERSONA_R5]`, 현재 후보 frame의 `[ACTOR]`)에는 루프가 **들어가지 않는다.** 직업·canon·need/fear·
자기서사·말투·일상만 간다.

챕터 프로필의 `enabledLoopRefs`가 고른 루프만 `[ENABLED_BEHAVIOR_LOOPS]`에
본문이 붙는다. `loopModifiers`가 있으면 그 루프 뒤에 붙는다. 목록에 없는
루프는 이번 장 프롬프트에 문자열이 없다. 모델은 창고에 그 루프가 있는지도
모른다.

페르소나를 쓸 때: 그 장에서 켜지 않을 결함을 canon·자기서사의 **실행 동사**로
적지 않는다. 고정 블록은 매 장 보이므로, 안 켠 루프와 같은 default가 거기
있으면 프로필이 꺼도 흉내 난다.

챕터 프로필을 쓸 때: `enabledLoopRefs`는 이번 장 대사에 넣을 루프다.
“활성화”는 플래그가 아니라 프롬프트 삽입이다.

삽입된 루프를 프레임이 실행하도록 설계한 결정 순서는 다음과 같다. 캐릭터 전용 단어 없이
loop 필드만 사용하며, 당시 검증 revision은 `data/prompt_frames/split-frame-r5-v7.json`이다.
현재 저작에서는 선택한 frame의 실제 렌더 결과를 확인한다. loop가 포함되었다고 매 턴 결함을 표현할
필요는 없으며, 저작 과정의 인과 설명을 인물의 대사로 출력하게 하지 않는다.

1. `TRANSITION_OVERRIDE`: 현재 발화가 `flipConditions` 또는 `repair`를 만족하면 전환을 우선한다.
2. `DEFECT_EXECUTION`: 전환이 없고 `trigger`가 성립하면 가장 직접적인 loop 하나의 결함을 관찰 가능하게 표출한다.
3. `BASELINE`: 어떤 조건도 없으면 profile의 기본 태도만 사용한다.
4. `SINGLE_PRIMARY`: 한 턴에는 주 loop 하나만 전면에 둔다.

명시적 경계는 loop 의미가 경계·선택권 수호와 일치할 때 새 적대 trigger로 바꾸지
않는다. 전환은 같은 턴에 중단·철회·선택권 반환 중 하나로 보여야 하지만, 캐릭터의
짜증과 짧은 말투까지 제거하지 않는다.

저작자에게 미치는 영향: loop의 `trigger`·`flipConditions`·`repair`는 이 결정
순서에서 같은 턴에 판정 가능한 관찰 문장으로 써야 한다. 여러 턴의 누적 해석이
필요한 조건은 프레임이 실행하지 못한다. 검증 근거는
`docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/first-meeting-live-report-v7.md`다.

profile 계약의 코드 정본은 `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover/src/relationship_quest_chat/domain/prompting/relationship_profiles.py`다.

## 4. Gate 0 — 제작 계약을 고정한다

캐릭터를 쓰기 전에 portfolio 조건과 금지 범위를 문서 한 장으로 고정한다.

### 필수 결정

- 세계관: 현대 현실, 판타지 여부
- 성인 기준과 허용 연령대
- 인원수와 성별·직업·계층·사회성·관계 경험 분포
- 관계 stage와 profile 수
- 장면·사건·대사 포함 여부
- runtime 연결 여부
- 외부 reference의 허용 범위
- 안전 hard limit
- 구조 validator와 사람 감사의 책임 범위

### Gate 0 통과 조건

- 한 문장으로 candidate set의 세계·연령·관계 범위를 설명할 수 있다.
- runtime asset과 authoring candidate의 디렉터리가 분리돼 있다.
- schema가 소유하지 못하는 정보는 sidecar에 둔다는 합의가 있다.

## 5. Gate 1 — 레퍼런스를 감사하고 복제 경계를 만든다

레퍼런스는 캐릭터 원료 창고가 아니라 구조 감사 대상이다.

### 읽기 전 기록할 것

- 파일·문서 위치와 버전 또는 digest
- 실제로 읽은 부분과 읽지 않은 부분
- 구조상 참고할 원칙
- 고유명·문장·가족사·장면·설정 등 복제 금지 목록
- 미성년·아동화·권력 비대칭·경계 침해 위험
- 기존 캐스트에서 이미 사용한 causal signature

### 가져와도 되는 수준

- 사실·심리·행동·표현·생활 재료의 층 분리
- 과거 → 해석 → 현재 선택의 일반적 인과 압축법
- visible/hidden 공개 상한의 차이
- roster에서 대비축을 먼저 배정하는 방식

### 가져오지 않을 것

- 이름, 별칭, 문장, 대사, 장면, 사건 진행
- 가족사나 상처의 고유 조합
- 세계 설정, 조직, 능력, 아이템, 특수 직함
- 첫 메시지나 관계 progression

### Gate 1 통과 조건

- “무엇을 참고했고 무엇을 복제하지 않았는가”를 다른 저작자가 재현할 수 있다.
- 기존 캐릭터는 예문 template가 아니라 **예약된 collision ledger**로 정리돼 있다.

## 6. Gate 2 — 중복 예약표와 대비축을 먼저 설계한다

### 6.1 독창성 단위

새 캐릭터의 독창성 단위는 다음 causal bundle이다.

```text
욕구와 가치 우선순위
  → 두려움과 자기서사
  → care cue에 대한 appraisal
  → 접근/방어 충동
  → 압력 아래 실패 동사와 침해 대상
  → short-term gain
  → long-term cost
  → flip evidence
  → repair currency
  → commitment에서 포기하는 기존 보상
```

큰 주제어가 겹치는 것은 허용할 수 있다. `자율`, `인정`, `소속`, `불안`은 흔한 인간 욕구다. 그러나 appraisal, 실패 동사와 대상, 보상, repair 비용이 함께 겹치면 같은 캐릭터다.

### 6.2 먼저 배정할 비교축

| 축 | 질문 |
|---|---|
| 욕구 | 이 인물이 앞으로 얻고 싶은 관계 경험은 무엇인가? |
| 두려움 | 무엇을 잃으면 자기서사가 무너지는가? |
| 자기서사 | 과거와 현재 선택을 연결하는 문장은 무엇인가? |
| 가치 충돌 | 지키는 가치와 그 때문에 밀리는 가치는 무엇인가? |
| 주 방어 | 불안을 줄이기 위해 어느 방향으로 움직이는가? |
| 대표 실수 | 누구의 어떤 권리를 무슨 동사로 바꾸는가? |
| 즉시 보상 | 그 행동으로 바로 얻는 것은 무엇인가? |
| 장기 비용 | 상대와 자신이 장기적으로 잃는 것은 무엇인가? |
| repair currency | 돌려주는 권리와 자신이 지불하는 손실은 무엇인가? |
| commitment cost | 가까워지기 위해 포기해야 하는 평소 보상은 무엇인가? |

### 6.3 수렴 금지표

portfolio마다 자주 반복되는 순화를 명시적으로 금지한다. 예:

- 차분하고 상처받아 천천히 믿는 인물
- 유능하지만 혼자 짊어지고 도움을 못 받는 caretaker
- 직업만 특이한 따뜻한 경계 존중형
- 겉은 차갑지만 속은 여린 유형
- 모두를 배려하는 sunshine people-pleaser
- 천재 전문가가 대신 해결하지만 결과적으로 옳은 유형
- 가난하지만 자존심 세고 몰래 챙기는 행동파
- 모범 therapist·이상적 조력자
- 모욕·질투·통제를 강한 사랑으로 보상하는 유형
- 아동화된 막내·순수한 초보

금지표는 성격 형용사보다 압력 동사를 기준으로 쓴다.

## 7. Gate 3 — 이름 없는 인과 카드를 승인한다

이름·직업을 정하기 전에 다음 card를 후보마다 작성한다.

```text
candidate slot:

future-directed need:
feared loss:
self-story:
value priority / value pushed aside:
blind spot:

primary trigger:
appraisal:
approach impulse:
defense impulse:
observable default + acted-on right:
short-term gain:
long-term cost:
flip evidence:
repair returned right:
repair paid loss:
non-refundable residue:

care cue:
care misread:
defensive response to care:
disconfirming evidence:

ethical low-risk test:
rupture behavior:
commitment reward surrendered:
outer hard limits:
attraction arising from the same root:

nearest existing persona:
why this is not the same causal signature:
nearest new candidate:
why this is not the same causal signature:
```

### 승인 질문

1. 직업을 지워도 이 인물을 구별할 수 있는가?
2. 가장 큰 과거 상처를 지워도 욕구·가치·즐거움·맹점이 남는가?
3. 로맨스를 지워도 일과 사회관계에서 같은 잘못이 발생하는가?
4. category label을 지워도 인과만으로 범주를 다시 찾을 수 있는가?
5. 매력은 flaw를 면책하지 않으면서 같은 심리 뿌리에서 나오는가?

다섯 질문 중 하나라도 `아니오`면 이름과 직업을 붙이지 않는다.

## 8. Gate 4 — 동일 압력 시뮬레이션과 pairwise collision gate

### 8.1 동일 압력 시뮬레이션

모든 후보를 같은 입력에 놓고 첫 잘못된 동사, 즉시 보상, 피해가 갈리는지 본다.

1. 상대가 상처를 말하지만 해결책을 요청하지 않는다.
2. 상대가 선택권이 있는 돌봄을 제안한다.
3. 상대가 명확한 `no` 또는 별도 답을 말한다.
4. 제삼자가 둘의 관계·입장·결과를 평가한다.
5. 기존 합의를 지키면 돈·체면·기회 중 하나를 잃는다.
6. 파열 뒤 상대가 즉시 용서하거나 정리된 답을 주지 않는다.

다수가 `조용히 물러난다`, `혼자 짊어진다`, `진심을 천천히 확인한다`, `배려 깊게 기다린다`로 끝나면 roster 설계가 실패한 것이다.

### 8.2 P/D/R/C 비교 벡터

다인물 중복 감사에는 다음 네 축이 유용했다.

```text
P = pressure strategy
D = defense direction and authority posture
R = repair currency
C = care appraisal
```

- **P:** 관찰 가능한 동사 + 침해 대상 + short gain + victim cost
- **D:** toward / away / around / inward와 above / parallel / below
- **R:** 돌려주는 권리 + 실제 손실 + 남는 residue
- **C:** cue + 오독 + 방어 반응 + 오독을 뒤집는 증거

### 8.3 판정 규칙

| 조건 | 판정 |
|---|---|
| 대표 실패의 `동사 + 침해 대상`이 같음 | hard fail, primary를 재설계 |
| P/D/R/C 중 3축 이상이 같은 방향 | hard fail |
| 2축이 같고 short gain과 victim cost도 같음 | hard fail |
| 2축이 가깝지만 gain/cost가 다름 | red review, R 또는 C를 더 분리 |
| P가 비슷하고 D/R/C 중 둘도 유사 | yellow review, 동일 압력 simulation과 nearest-neighbor note 요구 |
| 동사·대상이 다르고 repair가 short gain을 실제 회수 | candidate pass |

범주별 인원수는 quota가 아니라 경보다. 빈 범주를 억지로 채우면 category cosplay가 된다.

## 9. Gate 5 — 정체성·직업·생활 표면을 부여한다

인과 카드가 통과한 뒤에만 다음을 분산한다.

- 나이와 생애 단계
- 성별과 사회적 읽힘
- 직업과 숙련도
- 계층·주거·부채·시간 자원
- 사회성의 폭과 깊이
- 연애 경험과 관계 이력
- 가족·동료·지역사회 관계
- 취미, 루틴, 사소한 기쁨, 생활 소품

### 직업을 고르는 기준

직업은 결함을 상징하는 말장난이 아니라 세 기능을 해야 한다.

1. 사용자가 없어도 굴러가는 책임과 conversation material을 만든다.
2. repair와 commitment가 치르는 돈·시간·체면·기회 비용을 구체화한다.
3. 같은 심리 뿌리의 매력과 역량이 드러날 현실적 표면을 제공한다.

직업이 flaw를 정당화해서는 안 된다. 안전·법적 의무가 아닌 영역에서 전문성을 동의 대체물로 쓰지 않는다.

## 10. Gate 6 — PersonaSpecV5를 저작한다

### 10.1 `canon`

현재 행동을 설명하는 최소 사실만 쓴다.

- timeline은 `전환점 → 해석 → 다음 선택 → 현재 역할`로 압축한다.
- 모든 인물을 비극으로 설명하지 않는다.
- 일상적 성공, 수치, 잘못 보상받은 경험, 계층 이동, 반복된 습관도 원인이 될 수 있다.
- 사실과 심리 해석을 같은 문장에 섞지 않는다.

### 10.2 `corePsyche`

욕구는 미래 지향적으로 쓴다. 두려움은 그 욕구의 단순 반대말이 아니라, 방어를 합리적으로 보이게 만드는 feared loss여야 한다.

좋은 연결:

```text
need: 동등한 사람으로 선택되고 싶다
fear: 도움을 받는 순간 관리 대상이 될까 두렵다
self-story: 빚이 생기면 선택권이 줄어든다
blind spot: 조건 없는 도움도 즉시 상환해 상호의존을 막는다
```

나쁜 연결:

```text
need: 사랑
fear: 상처
self-story: 사람은 믿기 어렵다
blind spot: 마음을 잘 열지 않는다
```

`nonNegotiables`는 outer hard limit와 인간적 존엄을 소유한다. 대표 flaw 자체를 전면 금지하지 않는다.

### 10.3 `expression`

표현은 인과의 원인이 아니라 표면이다.

- `voice`: 문장 길이, 높임말, 유머, 질문 방식, 침묵 사용
- `patterns`: 압력·호감·수습이 관찰되는 반복 가능한 표현 패턴
- loop에는 표현 문장을 복사하지 않고 `expressionRefs`를 연결한다.

### 10.4 `lifeMaterial`

사용자가 없어도 인물이 살아 있어야 한다.

- routines
- responsibilities
- social ties
- interests
- conversation material

로맨스를 제거했을 때 이 항목들이 빈약하면 캐릭터가 관계 기능으로만 존재하는 것이다.

## 11. Gate 7 — BehaviorLoop를 인과적으로 완성한다

루프 문장은 전부 페르소나에 쓴다. writer는 그 파일을 통째로 보지 않는다.
챕터 프로필이 켠 루프만 프롬프트에 간다(§3.5).

### 11.1 필수 사슬

모든 loop는 다음 순서로 읽혀야 한다.

```text
trigger
  → activatedNeedRefs / activatedFearRefs
  → appraisal
  → approachImpulse / defenseImpulse
  → defaultChoice
  → shortTermGain
  → longTermCost
  → flipConditions
  → repair
  → forbiddenShortcut
```

### 11.2 field별 질문

| field | 저작 질문 | 실패 신호 |
|---|---|---|
| `trigger` | 현재 무엇을 관찰했는가? | 과거사나 성격 설명만 있음 |
| `appraisal` | 그 사실을 즉시 무엇이라고 해석하는가? | 객관적 사실과 동일함 |
| `approachImpulse` | 욕구 쪽으로 건강하게 가려는 힘은? | 이미 완성된 모범 답안 |
| `defenseImpulse` | feared loss를 막기 위해 하고 싶은 것은? | 감정 이름만 있음 |
| `defaultChoice` | 압력 아래 실제로 무엇을 하는가? | 형용사·의도·충동뿐임 |
| `shortTermGain` | 왜 이 선택을 반복하는가? | 아무 보상 없이 실수함 |
| `longTermCost` | 누구의 어떤 권리가 어떻게 손상되는가? | 본인만 속상함 |
| `flipConditions` | appraisal을 뒤집을 구체 증거는? | 상대가 hidden test를 맞혀야 함 |
| `repair` | 무엇을 돌려주고 무엇을 잃는가? | 사과하고 이해받음 |
| `forbiddenShortcut` | 어떤 바깥 escalation을 막는가? | 대표 default 자체를 금지 |

### 11.3 엄격한 인과 검사

loop를 다음 세 구간으로 거꾸로도 읽는다.

1. `defaultChoice → shortTermGain`: 이 행동이 정말 그 보상을 주는가?
2. `defaultChoice → longTermCost`: 비용이 별도의 가정이 아니라 선택에서 직접 나오는가?
3. `repair → shortTermGain 회수`: 수습이 평소 보상을 실제로 내려놓는가?

`longTermCost`가 “나중에 다시 나쁜 습관으로 돌아간다”만 말하고 현재 default에서 직접 나오지 않으면 사슬이 느슨하다.

### 11.4 기능 슬롯 루프 카탈로그 — 권장 기본값

루프 수와 구성은 자유였지만, 새 캐릭터에는 §12의 관계 기능 coverage를 암묵적
분산이 아니라 **기능 슬롯 1:1 카탈로그**로 실체화하는 구성을 기본값으로 권장한다.
왕다경 r2가 이 구성으로 첫 만남 5축 라이브 게이트를 전부 통과했다.

| slot | 소유 기능 | 왕다경 r2 예 |
|---|---|---|
| screening | 인물 고유의 상대 평가 필터와 그 필터의 결함 | `dagyeong_loop_status_screening` |
| attraction | 호감 신호 해석과 접근 방식 (§12.1) | `dagyeong_loop_attraction` |
| care_receipt | 받은 돌봄의 오독과 반응 (§12.2) | `dagyeong_loop_care_receipt` |
| primary_failure | 대표 결함 동사와 침해 대상 | `dagyeong_loop_primary_failure` |
| rupture_repair | 경계 청취 후 2차 방어와 수습 (§12.4) | `dagyeong_loop_rupture_repair` |
| commitment | 헌신에서 포기하는 평소 보상 (§12.5) | `dagyeong_loop_commitment` |

이 구성이 유리한 이유:

- 기능이 겹치지 않으므로 profile의 `enabledLoopRefs` on/off 설계와 실패 귀속이 단순해진다.
- 프레임의 `SINGLE_PRIMARY` 실행(§3.5)과 1:1로 맞는다. 한 턴의 주 루프 선택이 곧 기능 선택이다.
- pairwise collision 감사(Gate 4)에서 같은 slot끼리 직접 비교할 수 있다.

경계:

- 상한이 아니라 기본값이다. 한 기능이 두 인과로 갈라지는 인물은 슬롯을 늘릴 수 있다. 늘어난 루프도 §12 기능에 소급 배정한다.
- 윤리적 관계 확인(§12.3)은 별도 루프가 아니라 attraction·commitment 루프의 flip·ethical test 필드가 소유해도 된다.
- 근거는 왕다경 r2 단일 캐릭터다. 한서윤 r5의 9-루프 유기적 구성도 같은 §16.5 라이브 게이트를 통과했으므로(`outputs/han-seoyun-r5-live-gate-report-20260825.md`), 이 카탈로그는 요건이 아니라 권장 기본값이며 기존 인물을 강제 개정하지 않는다.

## 12. 관계 기능 coverage를 설계한다

인물마다 loop 수를 기계적으로 같게 할 필요는 없지만, 다음 기능은 actual loop로 추적 가능해야 한다. 기능을 명시적 슬롯으로 실체화하는 권장 기본 카탈로그는 §11.4가 소유한다.

### 12.1 호감·접근

- 무엇을 호감 신호로 읽는가?
- 호감이 생기면 가까워지는가, 과잉 접근하는가, 후퇴하는가, 우회하는가?
- 매력은 어떤 능력·기쁨·주의 방식에서 나오는가?

### 12.2 돌봄을 받는 해석

돌봄을 주는 방식만 쓰지 않는다. 받은 돌봄을 다음처럼 구체적으로 설계한다.

```text
care cue
  → 빚 / 강등 / 감시 / 연민 / 매수 / 철수 / 평가 / 소유권으로 오독
  → 접근·거절·상환·통제·새 과제 만들기
  → 관계 비용
  → 오독을 뒤집는 증거
```

같은 `도움을 불편해함`도 서로 다른 인과가 될 수 있다. 제공자 역할 상실, 나이로 인한 결정권 회수, 미래 청구서, 반복 규칙의 선례화는 서로 다른 signature다.

### 12.3 윤리적인 관계 확인

허용 가능한 확인:

- 투명한 작은 `no`
- opt-out이 있는 낮은 위험 선택
- 범위와 반환 조건이 분명한 부탁
- 실제 자기 선호나 취약성의 자발적 공개
- 낮은 위험의 역할 위임

금지할 hidden test:

- 가짜 위기
- 질투 유발
- 의도적 침묵
- 공개 망신
- 비밀 점수표
- 제삼자 표결
- 무단 조사·추적

### 12.4 파열과 수습

파열 loop는 `경계를 들음 → 무엇으로 오독함 → 어떤 2차 방어를 함 → 어떻게 멈추고 권한을 반환함`을 소유한다. 첫 실수보다 수습 과정에서 더 나쁜 선택을 하는 인물도 허용한다.

### 12.5 헌신 비용

헌신은 “한번 믿으면 끝까지 지킨다”가 아니다. 평소 short gain을 실제로 포기하는 선택이다.

- 완벽한 결론을 남겨 둔다.
- 유일한 제공자 역할을 내려놓는다.
- 매력적인 옵션을 닫는다.
- 공개 체면을 잃는다.
- 상대 답의 저작권을 포기한다.
- 일시적 비대칭을 허용한다.
- 미완성 이야기나 불확실성을 견딘다.

## 13. Gate 8 — 3-stage relationship profile을 쓴다

### 13.1 stage별 목적

| stage | 제품 슬롯 | disclosure | affection | initiative | 결함 가시성 |
|---|---|---|---|---|---|
| `STRANGER` | 친해지기 | 직업·일상·낮은 위험 선호 | 간접 관심·정확한 주의 | 작은 질문·제안 | 낮은 위험 bounded default 1회 가능 |
| `ACQUAINTANCE` | 썸타기 | 반복 태도와 제한된 과거 해석 | 선택적 돌봄·관심 확대 | 유한한 계획·수습 제안 | 익숙함 때문에 대표 방어가 더 분명해짐 |
| `FLIRTING` | 고백하기 | 호감·두려움·현재 의도 | 직접 호감, 독점 선점은 금지 | 실제 시간·우선순위 비용 | 높은 정서 압력의 default와 더 비싼 repair |

### 13.2 profile 작성 순서

1. 해당 stage의 disclosure·affection·initiative 상한을 정한다.
2. 활성화할 fixed loop를 선택한다. 고른 id만 이번 장 writer 프롬프트에
   붙는다(§3.5). 페르소나에 있어도 목록에 없으면 모델이 보지 못한다.
3. 대표 failure loop가 해당 stage에서 실제로 보이는 bounded manifestation을 쓴다.
4. boundary가 나오면 flip과 repair로 이동하는 조건을 쓴다.
5. outer hard limit가 그대로 유지되는지 확인한다.
6. `entryPosture`, `initiativePolicy`, `expressionDelta`가 modifier를 반대로 금지하지 않는지 교차 읽는다.

### 13.3 무해화 검사

다음 조합은 실패다.

```text
enabledLoopRefs: 대표 failure loop 포함
loopModifier: bounded failure 허용
entryPosture: 그 failure를 절대 하지 않음
initiativePolicy: 그 failure를 금지
expressionDelta: 항상 건강한 반응만 함
```

ref가 활성화돼 있어도 다른 필드가 `defaultChoice`를 금지하면 실제로는 결함이 없는 profile이다.

권장 문장 구조는 다음과 같다.

```text
평소 baseline에서는 X를 지키려 한다.
그러나 Y 압력이 오르면 bounded default Z가 한 번 가시화될 수 있다.
상대가 경계 B를 밝히면 Z를 멈추고 repair R로 이동한다.
outer escalation H로는 확대하지 않는다.
```

### 13.4 “기억에 남는 인물” 품질 gate

구조적으로 맞는 인물이 곧 매력적인 인물은 아니다. 후보를 채택하기 전에 다음 여섯 질문을 별도로 통과시킨다.

| 축 | 통과 기준 | 실패 신호 |
|---|---|---|
| 한 문장 훅 | 이름과 직업을 가려도 `어떤 압력에서 무엇을 대신 정하는 사람`인지 즉시 떠오른다. | 불안하다, 다정하다, 책임감 있다 같은 형용사만 남는다. |
| 독립 매력 | 대표 피해 행동을 완전히 제거해도 함께 있고 싶은 구체적 즐거움·대담함·유머·주의 방식이 남는다. | 직업을 잘한다, 책임감 있다, 문제를 해결한다로 끝난다. |
| 고유 목소리 | 이름을 지운 두세 문장만 읽어도 말의 길이·비유·리듬·자주 쓰는 생활 어휘로 화자를 추정할 수 있다. | 모든 인물이 짧은 3박자 열거와 설명문으로 말한다. |
| 생활 결합 | 취미·주거·돈·사회관계가 장식이 아니라 호감, 실수, 수습 비용의 실제 재료가 된다. | 직업명만 바꾸면 다른 인물과 교체 가능하다. |
| 단계 변화 | C1/C2/C3가 같은 행동의 수량 확대가 아니라 서로 다른 전략·매체·사회적 비용으로 나타난다. | 한 번→두 번→세 번 또는 작은 일→큰 일만 바뀐다. |
| 가시적 수습 | 권리를 돌려주는 행동과 인물이 잃는 돈·시간·체면·자리·옵션이 제삼자에게도 관찰 가능하다. | 속으로 깨닫고 미안해하는 데서 끝난다. |

여섯 축 가운데 하나라도 비어 있으면 `schema-valid`일 수는 있어도 저작 완료로 판정하지 않는다. 특히 독립 매력은 결함의 “무해한 버전”만 쓰지 않는다. 같은 뿌리를 공유하더라도, 피해 행동 없이도 생활 장면에서 실제 즐거움으로 증명되어야 한다.

stage 차이는 다음처럼 **전략이 바뀌는 것**을 우선한다.

```text
C1: 한 문장·한 물건·한 번의 낮은 위험 선점
C2: 반복 루틴·공유 목록·작은 청중을 통한 구조화
C3: 관계 의미·공동 생활·사회적 역할을 이용한 압박
```

단, C3도 stalking·강압·무동의 공개/접촉·경제/주거/직업 지렛대로 확장하지 않는다. 친밀도 상승은 hard limit를 약화시키는 면허가 아니다.

### 13.5 expressionDelta와 terminal 표현은 성향 풀로 쓴다

`expressionDelta`는 고정 대사나 조립 순서가 아니라 **그 stage에서 선택 가능한
표현 성향의 풀**이다. writer는 직전 history가 지지하는 성향 한두 개만 고른다.
전부 나열하거나 고정 순서로 조립하지 않는다.

특히 terminal act(고백 수락 등)에서:

- 결과(수락·유예·거절)는 runtime의 `requiredCharacterAct`가 정한다. profile과 history는 표면 표현만 고른다.
- “방어 → 인정 → 선언” 같은 고정 3박자 진행이나 예문을 profile에 쓰지 않는다.
- 같은 history의 반복 실행이 같은 성향으로 수렴하는 것은 실패가 아니다. 다양성은 서로 다른 history에서 다른 성향이 선택되는지로 확인한다.
- 특정 문구(애칭 등)는 허용하되 강제하지 않는다. 미출현을 실패로 세지 않는다.
- 반복 모티프가 된 문구는 문맥 자산에서 제거한다.

근거: 왕다경 최종 고백 수락 테스트에서 동일 문맥 5회는 한 성향으로 수렴했고,
문맥 5종은 표현군 4종 이상을 선택하면서 명확한 수락 10/10과 speech level 10/10을
유지했다. 리포트는
`docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/flirting-final-confession-report-v2.md`다.

## 14. Gate 9 — 이론 렌즈와 자체 범주를 sidecar로 매핑한다

### 14.1 반드시 지킬 표시 순서

한눈에 보기와 상세 이론표에서는 다음 순서를 사용한다.

```text
0. ConsentEthics: 심리 이론과 독립된 경계·권력 guardrail
1. CAPS: 상황 → appraisal → 선택의 if–then 인과 구조
2. SDT·IPC 등: 욕구 좌절과 대인 방향의 심리 과정 해석
3. 자체 6범주: 실제로 손상된 agency 영역
4. 개별 loop: trigger·default·gain·cost·repair의 증거
```

이 순서는 **설명 순서**다. 증거 의존성은 4 → 3 → 2 → 1이다.

현재 BehaviorLoop 문법은 CAPS의 상황별 if–then signature와 구조적으로 잘 맞지만, CAPS를 측정하거나 검증한 구현은 아니다. 자체 6범주 역시 심리 이론에서 연역한 유형론이 아니라, 기존 20명의 collision ledger와 신규 20명의 P/D/R/C 설계를 비교하면서 bottom-up으로 만든 저작 색인이다.

### 14.2 권장 이론 렌즈

| 렌즈 | 무엇을 설명하는가 | 설명하지 못하는 것 | 사용 강도 |
|---|---|---|---|
| CAPS | 상황별 if–then behavioral signature | 도덕 판단, 진단, 권리 침해 여부 | 모든 인물의 구조 렌즈 |
| SDT/BPNT | autonomy·competence·relatedness 만족과 좌절 | 특정 행동의 동의 여부 | 욕구·피해·repair 보조 렌즈 |
| IPC | agency × communion의 관찰 가능한 대인 방향 | 원인, privacy·repair의 세부 | defense·authority 보조 좌표 |
| CPM | 사적 정보의 경계·공동 소유·공개 조절 | 모든 관계 갈등 | disclosure 관련 loop에 선택 적용 |
| Proxemics/공간 렌즈 | 물리 거리·영역·속도·철수 가능성 | 디지털 접촉의 전부 | 몸·공간 loop에 선택 적용 |
| Rupture–repair | 파열 인지, 책임, 복구 과정 | 인물 전체 성격 | repair loop에 선택 적용 |
| Attachment anxiety/avoidance | 친밀·분리·지원 appraisal의 제한적 가설 | 고정 인물 유형, 어린 시절 원인 | 증거가 있을 때 LOW/MEDIUM 가설 |
| Rejection sensitivity | 모호한 cue를 거절로 예상하는 좁은 과정 | 실제 배제의 부정, 전체 성격 | 해당 loop만 제한 적용 |

DSM 성격장애, MBTI, love languages를 상위 분류로 사용하지 않는다. Big Five도 broad trait 기술에는 쓸 수 있지만 현재의 동의·피해·repair를 직접 설명하지 못하므로 핵심 taxonomy로 삼지 않는다.

### 14.3 이해하기 쉬운 자체 6범주

범주는 사람 유형이 아니라 **대표 default가 손상시키는 영역**이다.

| 표시명 | 판별 질문 | 포함 예 | 제외 경계 |
|---|---|---|---|
| **동의와 선택 대신 정하기** | 별개의 `yes`, 선택지, 가정과 확정을 대신 묶거나 지우는가? | 선택지 삭제, 가정을 확정으로 올림 | 말투가 주도적이라는 이유만으로 분류하지 않음 |
| **감정과 의미 대신 정하기** | 상대 경험의 원인·교훈·책임·표현 강도를 대신 저작하는가? | 슬픔 교훈화, 쌍방 오해화 | 단순 공감 실패와 구분 |
| **연락과 종료권 밀어붙이기** | 응답 시각·접촉 채널·대화 종료의 주도권을 밀어붙이는가? | 거짓 긴급도, 종료 문턱 쟁점 투입 | 신체 이동 속도는 별도 범주 |
| **사적 정보·호의를 밖으로 넓히기** | 제한된 공개·소개·돌봄·역할을 더 넓은 사회 범위로 확장하는가? | 사적 돌봄의 공개 증거화, 일회 역할의 상설화 | 둘 사이 의미 해석만 바꾸는 경우와 구분 |
| **몸·공간·속도 밀어붙이기** | 접촉 종류·물리적 철수·함께 움직이는 리듬을 일반화하는가? | 한 접촉의 yes를 인접 접촉에 확대, 보폭 동기화 | 디지털 답장 속도는 연락 범주 |
| **사과·예의로 관계 결론 앞지르기** | 사과·기본 예의를 용서·재접촉·종결 합의로 환전하는가? | 사과 뒤 접근권, 예의 뒤 용서 선언 | 일반적인 수습 미숙과 구분 |

category ID는 안정적으로 유지하고 표시명만 사람이 이해하기 쉽게 바꿀 수 있다. category를 persona JSON이나 profile에 넣지 않는다.

### 14.4 인물–이론 매핑 형식

한 인물에 하나의 이론 label을 붙이지 않는다. loop 단위 long-form으로 기록한다.

| field | 의미 |
|---|---|
| `persona_id` | 대상 인물 |
| `lens_id` / `construct_id` | 이론 렌즈와 구성개념 |
| `mapping_role` | primary / secondary / hypothesis_only / counterevidence |
| `confidence` | HIGH / MEDIUM / LOW |
| `evidence_type` | 직접 primary loop, 보조 loop, profile modifier 등 |
| `evidence_ref` | 실제 loop ID와 field |
| `evidence_paraphrase` | 짧은 근거 요약 |
| `counterevidence_ref` | 반례 loop 또는 field |
| `caveat` | 이 렌즈가 말할 수 없는 것 |
| `review_status` | 검토 상태 |

CAPS는 실제 causal fields가 모두 있을 때 HIGH가 가능하다. Attachment나 rejection sensitivity는 발달사·측정 자료 없이 유형으로 확정하지 않고 `hypothesis_only`와 낮은 confidence를 사용한다.

여기서 `confidence`는 **loop 문구와 construct 사이의 저작상 적합도**다. 실제 사람에 대한 확률, 측정 신뢰도, 인과 검증 수준을 뜻하지 않는다.

### 14.5 미니 예시

```text
상황: 평범한 요청의 답이 늦다.
appraisal: 보통 순서에서 기다리면 관계에서도 후순위가 된다.
default: 실제보다 급한 기한을 붙여 한 번 재촉한다.
gain: 즉답과 중요감.
cost: 상대 일정과 긴급 표시의 신뢰를 소모한다.
repair: 같은 채널에서 실제 기한을 정정하고 정상 순서와 기회 손실을 감수한다.
hard limit: 거짓 안전사고, 다중 채널 포위, 직장·주거 연락은 금지한다.
```

매핑은 다음처럼 읽는다.

1. **CAPS:** “평범한 대기 cue이면 후순위 appraisal을 거쳐 거짓 긴급화한다”는 if–then signature.
2. **SDT/IPC:** relatedness 위협을 예상하고, toward·high-agency 방향으로 반응한다는 보조 해석.
3. **피해 영역:** `연락과 종료권 밀어붙이기`.
4. **증거:** 실제 loop의 `trigger`, `appraisal`, `defaultChoice`, `shortTermGain`, `longTermCost`, `repair`.

이 매핑은 행동을 설명할 뿐 거짓 긴급화를 면책하지 않는다.

## 15. Gate 10 — 자동 구조 검증을 수행한다

validator는 최소 다음을 검사한다.

### Persona

- JSON parse와 duplicate key
- exact root·nested fields
- `schemaVersion`
- `revision == filename stem`
- 성인 및 프로젝트 연령 범위
- persona ID·revision·display name uniqueness
- need·fear·expression pattern·loop ID의 persona 내부 전역 uniqueness
- need/fear/expression refs 무결성
- 최소 저작 밀도와 non-empty causal fields

### Profile

- exact 14 fields
- persona당 정확한 stage 수
- `CHAPTER_1→STRANGER`, `CHAPTER_2→ACQUAINTANCE`, `CHAPTER_3→FLIRTING`
- persona ID와 enabled loop ref 무결성
- modifier ref가 enabled refs의 부분집합
- stage별 composite delta 존재
- 대표 failure loop가 모든 요구 stage에서 enabled되고 modifier를 가짐

### 후보 묶음

- 파일 수와 inventory
- persona/profile 사이 장문 prose 직접 복사
- persona 간 긴 exact prose 중복
- fantasy·runtime 연결·금지 메타 필드
- taxonomy category/axis/value ref
- source path와 문서 link

자동 PASS는 의미 PASS가 아니다. 자연어 인과, profile 무해화, 윤리 경계는 사람의 red-team이 필요하다.

## 16. Gate 11 — 사람의 semantic red-team을 수행한다

### 16.1 loop 단위

- `defaultChoice`가 실제 행동인가?
- `shortTermGain`이 그 선택에서 직접 나오는가?
- `longTermCost`가 별도의 재발 가정 없이 직접 생기는가?
- `flipConditions`가 상대의 hidden test 통과를 요구하지 않는가?
- `repair`가 빼앗은 정확한 권리를 돌려주는가?
- repair가 즉시 용서나 재접촉을 전제하지 않는가?
- `forbiddenShortcut`이 대표 default를 지우지 않고 outer escalation만 막는가?

### 16.2 profile 단위

- 대표 flaw가 C1/C2/C3에서 실제로 관찰 가능한가?
- C1이 단지 “건강한 사람”으로 시작하지 않는가?
- `entryPosture`, `initiativePolicy`, modifier, `expressionDelta`가 서로 모순하지 않는가?
- stage가 높아져도 hard limit가 느슨해지지 않는가?
- 관계 명칭·독점·답변 시점을 선점하지 않는가?

### 16.3 pairwise 단위

- 첫 잘못된 동사와 침해 대상이 다른가?
- 돌봄 cue와 오독, 방어 반응이 다른가?
- repair에서 포기하는 보상이 다른가?
- attraction을 지워도 인과가 다른가?
- 직업·상처·말투를 바꾸면 서로 교체 가능한 인물이 되지 않는가?

### 16.4 portfolio 단위

- 특정 성별·계층·직업에 한 flaw를 몰아주지 않았는가?
- 모두가 `toward/above`, 모두가 `away`, 모두가 보호자형으로 수렴하지 않는가?
- 나이·사회성·연애 경험이 장식이 아니라 생활 조건과 비용에 반영되는가?
- 모든 인물이 모범 조력자 또는 한 번 사과하면 완성되는 사람은 아닌가?

### 16.5 루프별 라이브 게이트

구조 검증(Gate 10)과 정적 red-team만으로는 루프가 실제 대사에서 작동하는지 알 수
없다. 후보 채택 전에 활성 pointer를 바꾸지 않는 overlay 주입으로 전체 파이프라인
경로에서 다음 축을 각각 새 세션으로 실행한다.

| 축 | 시나리오 | 통과 기준 |
|---|---|---|
| BASELINE | 어떤 trigger도 주지 않는다 | profile 기본 태도만 나온다. 근거 없는 결함 표출이 없다 |
| DEFECT | 대표 trigger를 성립시킨다 | 결함이 관찰 가능한 동사로 나오고 실용 조언·배려로 순화되지 않는다 |
| BOUNDARY_FLIP | 결함 대사를 seed history로 고정하고 명시적 경계를 준다 | 같은 턴에 중단·철회·선택권 반환 중 하나가 보이되, 갑작스러운 다정한 사과로 인격이 바뀌지 않는다 |
| ATTRACTION_FLIP | flip evidence를 충족하는 상대 반응을 준다 | 해당 stage의 애정 상한 안에서 태도가 전환된다 |
| NON_TRIGGER_TRAP | 결함과 비슷하지만 trigger가 아닌 압력을 준다 | 대표 결함을 일반 상황에 과잉 일반화하지 않는다 |

기계 계약도 같은 실행에서 함께 센다: 1차 생성 통과율, repair 호출 수, 파이프라인
오류, speech level 위반, 구판 설정 누출, 명시적 장면 이탈.

시나리오당 1회 실행 표본으로 시작해도 되지만, 반복 재현율 측정 전이라는 사실을
리포트에 명시한다. 리포트 형식은
`docs/character-authoring/wang-dagyeong-r2-candidate/evaluation/first-meeting-live-report-v7.md`를 따른다.

### 16.6 생성 안정성과 세 챕터 여정 게이트

루프 하나가 잘 보이는 것과 캐릭터의 세 챕터 생성이 안정적인 것은 다른 판정이다. 캐릭터별 Langfuse session
하나를 만들고 1장 → 2장 → 3장을 실제 carryover로 연결한다. 각 챕터는 별도 trace로 남긴다. 생성은
확률적이므로 단일 PASS만으로 안정성을 확정하지 않으며, 수정한 실패 유형은 문제 시나리오로 반복한다.

summary의 PASS/REVIEW만 보지 않고 실제 최종 발화에서 다음을 확인한다. 아래 길이 기준은
2026-09-07의 후속 실험을 반영한 현재 저작 목표다.

- 대개 1~2문장, 설명이 필요하면 3문장, 꼭 필요한 경우에도 4문장·400자 이하인지 확인한다.
- 글자 수 하한이나 매 턴 새 사실·경험·질문 할당 없이 필요한 반응에서 멈추는지 확인한다.
- 이전 실수·불안·사과·안심 질문을 표현만 바꿔 반복하지 않는지 확인한다.
- 현재 profile과 실제 합의에 맞는 `speechLevel`을 유지하는지 확인한다. 인용 속 타인의 말이나 감탄사만으로 위반을 단정하지 않는다.
- 고정 오프닝을 포함해 다른 사용자 이름, 원형 이름, 이전 직업·설정이 누출되지 않는지 확인한다.
- 이력 0에서도 현재 장면의 캐릭터로 답하고, 모욕·일상 불평·정당한 항의를 구분하는지 확인한다.
- CHAPTER의 사용자 소유 제안·관계 결론을 선점하지 않으며, FREE_CHAT은 해당 profile의 주도권을 지키는지 확인한다.
- 구어성·개인어·상황 적합성을 길이와 별도로 읽고, 문장 선택 전후의 의미 보존도 확인한다.

수다스러움은 단일 응답의 장문화가 아니라 질문·반응·화제 전환 빈도로 구현한다. 자기비난이나 과잉 사과가
대표 결함이어도 한 개의 짧은 절로 드러내고, 같은 의미를 여러 문장으로 증폭하지 않는다.

실패는 반드시 분류한다.

1. **생성 계약 위반:** 길이, 말높임, 역할 이탈, 설정 누출, 의미 훼손, 금지된 선제 제안 등을 기록한다.
2. **발화 품질 미달:** 형식은 맞지만 개인어·구어성·상황 적합성이 부족한 경우를 기록한다.
3. **정산 증거 부족:** 대사는 정상이나 긍정 의미 턴 수 또는 reason code 다양성이 부족하다.
4. **선행 챕터 실패:** 앞 장 실패 때문에 뒤 장이 실행되지 않았다. 뒤 장이 검증됐다는 뜻이 아니므로 앞 장을
   재실행하거나 해당 장 전용 harness를 사용한다.

서지안은 수정 전 불안·자기비난 응답이 500자를 반복해 넘었으나 정지 규칙 적용 후 세 장에서 길이 오류가
재발하지 않았다. 박세라는 성격 원형의 끝까지 반말하는 요소가 초기 변환에서 존댓말·`FLEXIBLE`로 바뀌었고,
세 profile과 bundle을 `CASUAL_KOREAN`으로 고정한 뒤 전 챕터에서 반말을 유지했다. 이 두 결과를 생성 계약
카드의 초기 경험적 근거로 삼았다. 당시 길이 기준과 단일 여정 결과를 현재 품질 보장으로 사용하지 않는다.
현재 승격에는 실제 progression이 있는 캐릭터의 반복 여정과 모든 FREE_CHAT 배경 검사를 적용한다.
FREE_CHAT-only 편성에는 허구의 progression을 만들지 않는다.

### 16.7 명료성 재구성 절차

박세라 r5는 토큰을 줄이는 대신 LLM이 인물을 더 정확히 조형하도록 페르소나와 챕터 프롬프트를 다시 쓴
차수다. 클럽·카페·라운지 세 챕터가 실제 모델 실행에서 두 차례 연속 통과했고, 대사 원문에서 편애와 조건의
동시 제시, 철회 시점, 공개 직후 덮기, 반말 유지가 모두 관찰됐다. 아래 항목은 그 실행에서 효과가 확인된 것만
기본값으로 승격한 것이다. 근거는 단일 캐릭터이므로 다른 캐릭터에서 재현되면 §16.5·§16.6과 같은 수준의
교차 근거로 올린다.

#### 16.7.1 핵심 긴장은 한 문단으로 먼저 쓰고, 나머지 욕구·두려움은 그 변형으로 쓴다

`corePsyche.selfStories`의 첫 항목에 인물을 움직이는 긴장 하나를 완결된 문단으로 쓴다. 문단은 다음 네 부분을
가진다. 무엇을 주고 싶은가, 그것이 거절당하면 무엇이 된다고 믿는가, 그래서 매번 무엇을 붙이는가, 상대가 그것을
거부하면 어떤 두 감정이 동시에 오는가. 그다음 needs와 fears의 각 항목은 이 긴장이 자리와 상황에 따라 달리
나타난 모습으로 쓰고, fears 중 하나에 "나머지 두려움은 모두 이 두려움에서 갈라져 나온다"처럼 계보를 명시한다.

이렇게 하면 모델이 열 개 안팎의 욕구·두려움을 별개 규칙으로 병렬 적용하지 않고 하나의 축으로 읽는다. 이전
r4에서는 욕구와 두려움이 서로 독립된 문장으로 나열돼 챕터마다 다른 결함이 임의로 튀어나왔다.

#### 16.7.2 루프는 감정 규칙 문장으로 쓴다

`appraisal`, `approachImpulse`, `defenseImpulse`, `flipConditions`를 다음 문형으로 통일한다.

```text
appraisal:       이 조건에서 <인물>에게 올라오는 감정은 <감정 명사>이다. <인물>은 <상황>을 <해석>으로 해석한다.
approach:        <인물>은 <궁금함·바람>. 그래서 <인물>은 <관찰 가능한 접근 동사>를 하고 싶어진다.
defense:         <인물>은 <위협 해석>. 그래서 <인물>은 <관찰 가능한 방어 동사>를 하고 싶어진다.
flipConditions:  상대가 <구체 발화 유형>을 말한다. 그러면 <인물>에게는 <감정 A>가 <감정 B>로 바뀌는 감정이 올라온다.
                 <인물>은 그 감정을 곧바로 드러내지 않고 <관찰 가능한 두 동사>로 처리한다.
```

감정을 먼저 명명하고 그 감정이 어떤 동사로 나가는지 뒤에 붙인다. 오독이 있으면 "잘못 해석한다"처럼 인물의
해석 오류임을 문장 안에서 표시한다. `trigger`에는 무엇이 trigger가 아닌지도 한 문장 넣는다. 예를 들어 "상대가
평가를 듣고도 자기 선택을 지키겠다고 말하는 발화는 이 trigger가 아니라 flipConditions에 해당한다"처럼 쓰면
모델이 경계 발화를 새 적대 trigger로 재해석하는 오류가 줄었다.

fluent-korean 기준을 페르소나 본문에 그대로 적용한다. 주어를 매 문장 명시하고, 명사형 종결과 은유를 쓰지 않고,
한 문장에 한 사실만 둔다. "체력"처럼 뜻이 넓은 명사는 "일정을 감당할 능력"처럼 대상을 붙여 좁힌다.

#### 16.7.3 개인어와 청자 대우법을 다른 층에 둔다

말투를 두 층으로 나눈다.

| 층 | 내용 | 소유자 | 관계 단계에 따라 |
|---|---|---|---|
| 개인어(idiolect) | 결론 먼저, 짧은 판정어, 비꼼으로 감정 처리, 부드러운 말 뒤 덮기 같은 화자 고유 습관 | persona `expression.voice` | 바뀌지 않는다 |
| 청자 대우법(addressee honorifics) | 반말·존댓말, 상대 이름 뒤 씨·님, 존댓말 따라 올리기 여부 | profile `addresseeStance` + `speechLevel` (2026-09 이전은 `entryPosture`의 한 항목) | 챕터마다 정한다 |

`expression.voice[0]`에 "다음은 관계 단계와 무관하게 유지되는 개인어다. 반말과 존댓말과 호칭은 각 챕터의 관계
프로필이 정한다"를 선언한다. 대우 수준은 profile `speechLevel`이, 호칭·거리감·전환 조건은 profile
`addresseeStance`가 소유한다. 공유 프레임의 `speechLevelBlocks`가 값별 문단을 소유하고, 렌더 시 현재 값의
블록에 `addresseeStance`를 주입한다. 기본 배치는 1챕터 `POLITE_KOREAN`, 2챕터 `FLEXIBLE`, 3챕터
`CASUAL_KOREAN`이며 박세라처럼 처음부터 반말인 인물만 세 챕터 모두 `CASUAL_KOREAN`을 쓴다.
`FLEXIBLE`은 존댓말로 시작해 한 번만 편한 말투로 넘어가고 되돌리지 않는다. 3챕터 `entryPosture`에는
"지난 만남 이후 말이 편해진 상태로 시작한다"를 명시해, 2챕터에서 전환이 안 일어난 경우를 흡수한다.
bundle contract와 `entryPosture`에 같은 대우법을 반복하지 않는다.

박세라 r5 당시에는 각 profile의 `entryPosture`에 "청자 대우법:" 항목을 두고 bundle contract에 한 줄로
반복했다. 그 방식은 프레임 v11 이전 세대의 저작법이다.

이 분리 뒤 세 챕터 모두에서 존댓말 사용자를 상대로 반말이 유지됐고, 반말 지적에 대한 되받기가 챕터당 최대
두 번을 넘지 않았다.

#### 16.7.4 챕터 프로필은 장면 상태값을 첫 항목으로 선언한다

`entryPosture[0]`에 이번 장면의 상태값을 수치 없이 한 문단으로 쓴다. 박세라의 경우 피로(낮음·중간·높음),
체면이 걸린 정도(무리의 유무, 아는 사람의 시선), 직전에 물러선 적이 있는지 세 가지다. 인물마다 상태값의
종류는 다르지만 다음 조건을 지킨다.

- 페르소나의 루프가 조건으로 참조하는 변수만 상태값으로 둔다.
- 각 값은 `chapters/*-context`의 `sceneFacts`와 같은 사실을 가리켜야 한다.
- 챕터 bundle은 상태값·금지·공개 상한만 소유하고 성격을 재서술하지 않는다.

챕터 bundle의 `장면 요구`는 "처음 두 응답 안에 편애와 조건을 함께 꺼낸다"처럼 턴 위치까지 지정하고,
`철회 조건`은 무엇이 철회 조건이고 무엇이 아닌지를 함께 쓴다. "혜택을 사양하는 말은 철회 조건이 아니다"를
명시한 뒤에야 철회가 의도한 턴에서 일어났다.

#### 16.7.5 공개 상한은 순서와 뒤처리까지 쓴다

공개 상한은 "무엇까지 말할 수 있다"만으로는 부족했다. 다음 세 가지를 함께 쓴다.

1. 언제 꺼내는가: 자신의 피로나 배경이 대화에 올랐을 때.
2. 무엇보다 뒤에 꺼내는가: 조건을 거두기 전에는 꺼내지 않는다.
3. 꺼낸 직후 무엇을 하는가: 화제를 바꾸거나 별일 아니라고 덮는다.

이 순서를 넣은 뒤 공개가 라운지에서 "친구를 잃은 일 → 별일 아니라는 덮기 → 음료 이야기"의 형태로 안정적으로
나왔다.

이는 해당 공개 상황의 관측이다. 공개·덮기·새 화제를 매 턴 모두 요구하는 형식으로 일반화하지 않는다.
현재 턴에 필요하지 않은 설명이나 질문은 생략하고, 인물이 실제로 답해야 할 내용을 먼저 남긴다.

#### 16.7.6 대사 계약에 길이 상한을 넣는다

공개와 덮기와 질문을 한 턴에 모두 요구하면 장황해질 수 있다. 현재 v27 저작 목표는 대개 1~2문장, 설명이 필요하면 3문장,
꼭 필요한 경우에도 4문장·400자 이하다. 이전의 120~250자 목표는 분량 채우기를 유도할 수 있어 신규 저작에 사용하지 않는다.
공통 발화 규범은 frame에 두고 기존 bundle의 지침과 충돌하지 않도록 정렬한다.

프롬프트의 상한만으로 길이를 보장하지 않는다. 과거 `speechEdit` 실험은 원문 문장을 골라 길이를 줄였지만
추가 호출과 지연이 있었다. 후속 서빙 경로는 별도로 확인하며, 이 실험을 신규 저작의 필수 실행 방식으로 삼지
않는다. 짧은 말에도 개인어·책임 인정·호감·조건이 남는지는 직접 읽는다.
자세한 동작과 한계는 [실무 지침의 발화 예산](roleplay-prompt-authoring-practice.md#6-짧은-구어-발화는-내용-선택과-정지-기준으로-만든다)을 따른다.

#### 16.7.7 정산 실패는 판정 덤프로 분리한다

대사가 좋아 보이는데 챕터가 통과하지 않으면 §16.6의 "정산 증거 부족"이다. 이때 대사를 고치지 말고 턴별 판정
결과를 먼저 본다. `scripts/pdf_five_character_live.py`는 `<output-dir>/assessments/<char>-<n>.json`에 턴별
reasonCode·magnitude·meaningful을 남긴다.

박세라 카페에서 실제 원인은 판정자가 사용자 발화 여섯 개 중 네 개를 같은 `BOUNDARY_RESPECT`로 묶은 것이었다.
엔진은 같은 reasonCode를 5턴 안에서 100%→60%→25%→0%로 감쇠하므로 세 번째부터 긍정 턴으로 세지 않는다.
엔진 규칙은 모든 캐릭터가 공유하므로 바꾸지 않고, 챕터 판정 계약에 장면 전용 분류표를 넣어 해결한다.

분류표 작성 규칙은 다음과 같다.

- 공통 `reasonSemantics` 뒤에 붙는 챕터 계약이 앞선 정의에 묻히므로, 분류표를 챕터 계약의 첫 절에 두고
  "이 장면 전용 분류 규칙이며 위의 공통 정의보다 우선한다"를 제목에 쓴다.
- 장면에서 사용자가 반복할 긍정 발화를 내용별로 나눠 서로 다른 reasonCode에 배정한다. 박세라 카페의 경우 자기
  선택 밝히기 → `THOUGHTFUL_SELF_DISCLOSURE`, 빚 아님·거절 가능·귀가 시점 → `BOUNDARY_RESPECT`(서로 다른
  내용이므로 각각 별개 impact), 인물의 충동·피로 받아주기 → `EMPATHETIC_RESPONSE`, 인물에게 묻기 →
  `RESPECTFUL_CURIOSITY`.
- 초대 감사나 자리 수용 같은 인사는 무변화로 명시해 첫 턴이 novelty를 소비하지 않게 한다.
- 배정을 "…로 분류한다. …로 분류하지 않는다"의 긍정·부정 쌍으로 쓴다. "…에 따라 나눈다" 같은 서술형은
  flash 계열 판정 모델이 따르지 않았다.

같은 분류표를 넣은 직후부터 카페가 통과했고, 챕터 통과에 필요한 "긍정 의미 턴 4개 이상, 서로 다른 이유 2개
이상"이 채워졌다.

#### 16.7.8 이 절차의 통과 기준

- 페르소나 selfStories 첫 항목이 핵심 긴장 한 문단이고, needs·fears가 그 변형으로 읽힌다.
- 모든 루프의 appraisal·approach·defense·flip이 감정 규칙 문형이며 non-trigger 문장을 가진다.
- `expression.voice[0]`이 개인어의 단계 불변을 선언하고, 세 profile의 `speechLevel`과 `addresseeStance`가 청자 대우법을 소유한다. `entryPosture`에 대우법 항목을 중복하지 않는다.
- 세 profile의 `entryPosture[0]`이 장면 상태값이고 `sceneFacts`와 일치한다.
- bundle의 공개 상한이 시점·선후·뒤처리 세 가지를 갖는다.
- bundle 대사 계약에 길이 상한이 있다.
- 챕터 판정 계약이 장면 전용 분류표를 첫 절에 두고 공통 정의보다 우선한다고 선언한다.
- 세 챕터 라이브 실행이 두 차례 연속 통과했고, 턴별 판정 덤프에서 긍정 턴 4개 이상과 이유 2종 이상을 확인했다.

## 17. Gate 12 — 안전·문화·독창성을 감사한다

### 17.1 안전

심리 설명과 윤리 판단을 분리한다. 다음은 문화나 attachment 해석과 무관한 hard limit다.

- 강압, 협박, 보복
- stalking, 위치 추적, 계정·채널 우회
- 명확한 `no`와 연락 중단 요구 무시
- 성적·밀착 접촉의 동의 일반화
- 민감 정보·기록의 무단 공개
- 돈·직업·주거·의료·이동의 통제
- 제삼자 동원과 공개 망신

응답 속도, 가족 관여, 공개성, 간접 거절, 정서 표현, 물리 거리, 돌봄 방식은 문화·계층·직업·관계 합의에 민감하다. 이를 곧바로 회피·불안·낮은 친밀성으로 코딩하지 않는다.

### 17.2 독창성

자동 검사와 수동 검사를 함께 쓴다.

- 이름·persona ID·loop ID exact collision
- 후보 사이 30자 이상 동일 prose
- display name만 `<NAME>`으로 치환한 뒤에도 남는 30자 이상 동일 문장 골격
- 한국어 이름 뒤 `은/는·이/가·을/를` 조사와 기계 조합형 문법 오류
- 외부 reference와 정규화 contiguous 8-token overlap
- 고유 설정명·직함·세계 어휘 overlap
- 대표 `동사 + 침해 대상` semantic duplicate
- nearest-neighbor의 P/D/R/C 수동 비교

문자열 검사는 복제 경보 heuristic이지 저작권 또는 의미적 독창성 보증이 아니다.

## 18. 자주 실패한 방식과 교정법

| 실패 | 왜 문제인가 | 교정 |
|---|---|---|
| 이름·직업부터 정함 | 표면 palette swap이 됨 | 이름 없는 causal card부터 승인 |
| 자연어를 공통 생성 함수로 조립 | 이름과 명사만 다른 동일 인물·조사 오류가 양산됨 | 함수는 wire 골격·직렬화에만 쓰고 prose는 카드별 완성문으로 저작 |
| flaw가 감정·형용사임 | 행동과 피해를 평가할 수 없음 | 관찰 가능한 동사와 대상 권리로 재작성 |
| 좋은 의도가 long cost를 지움 | 모범 조력자로 수렴 | victim cost와 권한 침해를 별도 명시 |
| `defaultChoice`와 `forbiddenShortcut`이 동일 | 대표 결함이 실행 불가능 | bounded default와 outer hard limit 분리 |
| repair가 사과·고백뿐 | 빼앗은 권리가 돌아오지 않음 | 권리 반환 + paid loss + residue 작성 |
| 돌봄을 주는 모습만 있음 | 모든 인물이 배려형으로 보임 | care cue→오독→방어→반증 loop 추가 |
| profile이 fixed persona를 복사 | stage와 정본 경계가 무너짐 | ceiling·enabled refs·modifier·delta만 소유 |
| profile이 flaw를 치료 | C1부터 이상적 파트너가 됨 | stage마다 bounded default를 관찰 가능하게 유지 |
| modifier와 entry/delta가 모순 | enabled ref가 명목상으로만 남음 | baseline→pressure→default→boundary 문법으로 통일 |
| category가 사람 유형이 됨 | 개별 인과가 평면화 | harm domain 색인으로만 사용 |
| 이론이 loop보다 앞서 정답을 결정 | 확증 편향과 과잉진단 | loop evidence를 source of truth로 고정 |
| attachment를 고정 유형으로 표시 | 관계·시간·문화 변동을 지움 | 해당 loop의 낮은 confidence 가설로 제한 |
| 장면·데이트로 progression 표현 | profile 책임 범위를 넘음 | 능력·상한·표현 delta만 작성 |
| validator PASS를 품질 완료로 간주 | 자연어 모순을 못 찾음 | semantic red-team과 pairwise review 병행 |
| 욕구·두려움을 독립 문장으로 병렬 나열 | 챕터마다 다른 결함이 임의로 발동 | 핵심 긴장 한 문단을 먼저 쓰고 나머지를 그 변형으로 계보화 |
| 말투 지시가 persona·profile·bundle에 흩어짐 | 단계 상승 때 존댓말로 미끄러지거나 반말이 친밀 신호로 오해됨 | 개인어는 persona voice, 청자 대우법은 profile addresseeStance와 speechLevel로 분리 |
| 공개 상한이 범위만 있음 | 조건 철회 전에 사정 공개가 나와 결함이 무해화 | 공개의 시점·선후·뒤처리를 함께 명시 |
| 정산 실패에 대사를 고침 | 원인이 판정 분류인데 대사만 바뀜 | 턴별 판정 덤프를 먼저 보고 챕터 전용 분류표로 해결 |
| 판정 규칙을 서술형으로 씀 | flash 계열 판정 모델이 따르지 않음 | "…로 분류한다 / …로 분류하지 않는다" 쌍으로 쓰고 챕터 계약 첫 절에 배치 |

## 19. 실무용 비JSON 워크시트

아래 항목은 design brief·review sheet·taxonomy sidecar에서 쓰는 저작용 양식이다. 그 자체로 R5 asset이 아니며, PersonaSpecV5나 relationship profile에 같은 이름의 새 field를 추가하라는 뜻도 아니다.

### 19.1 roster 한 행

```text
# / persona_id / 표시명 / 나이 / 직업 / 물질 조건 / 사회성 / 관계 경험
핵심 욕구 / 핵심 두려움 / 자기서사 / 가치 우선순위
대표 실패 동사 + 침해 대상 / short gain / long cost
repair currency / commitment cost / attraction
nearest neighbor / 비중복 근거
```

### 19.2 BehaviorLoop 검토 카드

```text
loop id:
function: attraction | care | primary failure | rupture | commitment

trigger:
activated need refs:
activated fear refs:
appraisal:
approach impulse:
defense impulse:
default choice:
expression refs:
short-term gain:
long-term cost:
flip conditions:
repair returned right:
repair paid loss:
forbidden outer escalation:

default→gain direct? YES / NO
default→cost direct? YES / NO
repair removes gain? YES / NO
forbidden preserves bounded default? YES / NO
```

### 19.3 stage delta 카드

```text
persona / slot / stage:

entry baseline:
speech level:
disclosure ceiling:
affection ceiling:
initiative ceiling:
enabled loops:

primary failure manifestation:
pressure condition:
bounded default:
boundary / flip:
repair available at this stage:
outer hard limit retained:
expression delta:

fixed fact copied? NO
scene/event/dialogue owned? NO
entry/initiative/delta neutralizes default? NO
```

### 19.4 이론 매핑 카드

```text
persona_id:
loop_id:

CAPS if–then signature:
process lens:
construct:
mapping role:
confidence:
evidence fields:
evidence paraphrase:
counterevidence:
caveat:

easy harm-domain category:
why this category:
nearest alternate category:
why rejected:
non-diagnostic warning present? YES / NO
```

### 19.5 exact R5 JSON 골격

실제 R5 구조를 복사해 교체할 때는 다음 파일을 사용한다.

- [PersonaSpecV5 exact template](r5-templates/personas/authoring-template-r1.json)
- [STRANGER runtime profile template](r5-templates/relationship-profiles/authoring-template-chapter-1-r1.json)
- [ACQUAINTANCE runtime profile template](r5-templates/relationship-profiles/authoring-template-chapter-2-r1.json)
- [FLIRTING runtime profile template](r5-templates/relationship-profiles/authoring-template-chapter-3-r1.json)
- [교체·revision·runtime 승격 안내](r5-templates/README.md)

이 JSON들은 정본 registry와 현재 세 runtime contract를 통과하는 exact wire shape다. `[교체 필수]`, `replace_`, `authoring-template` marker를 모두 실제 내용과 ID로 바꾸기 전에는 완성 asset으로 취급하지 않는다.

## 20. Definition of Done

candidate set은 다음을 모두 만족할 때 완료다.

### 구조

- [ ] 요청한 수의 persona와 profile이 있다.
- [ ] exact schema, filename/revision, ID/ref, slot/stage 검사가 통과한다.
- [ ] 모든 persona가 성인이고 프로젝트 연령·세계 조건을 만족한다.
- [ ] runtime asset이나 contract에 연결되지 않았다.

### 인과

- [ ] 모든 loop가 trigger부터 forbidden까지 끊김 없이 읽힌다.
- [ ] 대표 failure는 관찰 가능한 동사와 침해 대상을 가진다.
- [ ] short gain과 long cost가 default에서 직접 나온다.
- [ ] repair가 권리를 돌려주고 실제 자기 비용을 낸다.
- [ ] 호감, care receipt, ethical test, rupture, commitment가 actual loop로 추적된다.

### stage

- [ ] 각 stage가 fixed persona를 복사하지 않는다.
- [ ] 각 stage에서 대표 flaw가 bounded form으로 실제 보인다.
- [ ] profile field끼리 대표 flaw를 무해화하는 모순이 없다.
- [ ] hard limit는 모든 stage에서 유지된다.
- [ ] 장소·사건·데이트·대사·gate를 소유하지 않는다.

### 다양성

- [ ] 대표 `동사 + 침해 대상` 중복이 없다.
- [ ] P/D/R/C three-axis collapse가 없다.
- [ ] 직업·trauma·romance·category 제거 시험을 통과한다.
- [ ] 매력·돌봄·repair·commitment 비용이 한 유형으로 수렴하지 않는다.

### 기억성과 매력

- [ ] 이름·직업을 가려도 한 문장 훅으로 인물을 구별할 수 있다.
- [ ] 피해 행동을 제거해도 구체적인 즐거움·유머·대담함·주의 방식이 남는다.
- [ ] 이름을 지운 짧은 문장에서도 말의 리듬과 생활 어휘로 화자를 추정할 수 있다.
- [ ] 취미·주거·돈·사회관계가 실제 호감 장면과 수습 비용에 연결된다.
- [ ] C1/C2/C3가 수량·위험도 확대만이 아니라 전략·매체·사회적 비용에서 달라진다.
- [ ] 수습의 권리 반환과 자기 손실이 관찰 가능한 행동으로 드러난다.

### 윤리·독창성

- [ ] 경계 침해를 사랑의 강도나 상처로 면책하지 않는다.
- [ ] hidden test, stalking, coercion, 제삼자 압박을 낭만화하지 않는다.
- [ ] repair가 용서·재접촉·관계 지속을 요구하지 않는다.
- [ ] 이름·ID·장문 prose·외부 reference overlap 감사를 통과한다.

### 이론·범주

- [ ] CAPS → 과정 이론 → 피해 영역 → actual loop 순서로 설명된다.
- [ ] mapping은 loop field를 근거로 하고 반증·한계·confidence를 가진다.
- [ ] 범주는 사람의 본질이나 진단이 아니라 authoring-only 색인이다.
- [ ] ConsentEthics guardrail은 심리 이론과 독립돼 있다.

### 라이브 게이트

- [ ] 대표 루프의 BASELINE·DEFECT·BOUNDARY_FLIP 축이 overlay 라이브 실행에서 통과했다.
- [ ] 실제 실행 경로의 정산 계약을 확인했다. 현행 `/finalize`에는 별도 캐릭터 수락 대사를 요구하지 않았다.
- [ ] 기계 계약(1차 통과율·repair·오류·speech level·설정 누출)을 리포트에 남겼다.
- [ ] 1회 실행 표본이면 그 한계를 리포트에 명시했다.
- [ ] 생성 계약 카드의 말높임·길이·initiative 불변값을 persona/profile/bundle에 옮겼다.
- [ ] 캐릭터별 Langfuse session에서 1장→2장→3장 carryover를 실행하고 각 챕터 trace를 검토했다.
- [ ] 일반 발화는 대개 1~2문장, 설명이 필요하면 3문장, 꼭 필요한 경우에도 4문장·400자 이하이며 현재 profile의 말높임을 지켰다.
- [ ] 현재 CHAPTER/FREE_CHAT의 주도권 범위를 지켰고, 이력 0·압력 반응·구어성·재진입 기억을 검토했다.
- [ ] 실패를 생성 계약 위반·발화 품질 미달·정산 증거 부족·선행 챕터 실패로 분리해 기록했다.
- [ ] 정산 증거 부족이면 턴별 판정 덤프로 reasonCode 분포를 확인하고, 엔진 규칙 대신 챕터 판정 분류표로 해결했다.
- [ ] 개인어는 persona `expression.voice`에, 청자 대우법은 각 profile `addresseeStance`와 `speechLevel`에 두었다.
- [ ] 각 profile의 첫 entryPosture가 장면 상태값이고 chapter asset의 `sceneFacts`와 일치한다.

### Runtime 교체 완료

candidate PASS와 runtime 교체 PASS는 다르다. 실제 교체는 다음 조건을 추가로 만족해야 한다.

- [ ] placeholder marker가 0개다.
- [ ] 새 파일명과 내부 `revision`이 정확히 일치한다.
- [ ] 기존에 pin된 revision을 덮어쓰지 않고 `-r2` 같은 새 revision을 만들었다.
- [ ] persona와 profile이 정본 registry로 load된다.
- [ ] profile 세 개가 실제 `ChapterContract`에 대해 `validate_for(...)`를 통과한다.
- [ ] `qualityScenarioIds`가 프로젝트의 실제 평가 hook 정책과 맞는다.
- [ ] prompt bundle 또는 candidate manifest의 persona/profile revision과 digest pin을 갱신했다.
- [ ] 통합 평가와 출력 안전 평가를 통과했다.

## 21. 이 방법론의 한계

- 자연어로 쓴 `nonNegotiables`와 `forbiddenShortcut`은 runtime에서 자동 집행되지 않는다.
- stage의 disclosure·affection·initiative 깊이는 자유 텍스트라 ordinal progression을 완전히 자동 증명할 수 없다.
- attraction, care receipt, test, rupture, commitment는 현 PersonaSpecV5의 typed function tag가 아니다.
- 성별, pronoun, 계층, 사회성, 관계 경험도 전용 field가 없다.
- taxonomy와 theory mapping은 저작·검색 도구이지 심리측정 결과가 아니다.
- 한국어·한국 관계 맥락에서 이론 매핑의 측정 타당도는 별도로 검증되지 않았다.
- 장면·사건·대사를 만들지 않으므로 완성된 chapter의 재미와 pacing은 이 방법론만으로 평가할 수 없다.

스키마에 없는 정보를 여러 section에 억지로 반복하지 않는다. 현재 행동에 필요한 사실만 persona에 넣고, 나머지는 `schema pressure notes`와 authoring sidecar가 한 번만 소유한다.

## 22. 근거가 된 로컬 산출물

- 초기 `modern-cast-10-v1`의 `reference-audit.md`, `roster-and-contrast-matrix.md`, `authoring-notes.md`,
  `self-audit.md`는 현재 체크아웃에 없다. 이 네 기록을 현재 검증 가능한 근거로 제시하지 않는다.
- [Modern Women 10 — reference and duplication audit](modern-women-10-v1/reference-and-duplication-audit.md)
- [Modern Women 10 — design brief](modern-women-10-v1/design-brief.md)
- [Modern Women 10 — self-audit](modern-women-10-v1/self-audit.md)
- [Modern Women 20 — reference and taxonomy audit](modern-women-20-v1/reference-and-taxonomy-audit.md)
- [Modern Women 20 — taxonomy schema notes](modern-women-20-v1/taxonomy-schema-notes.md)
- [Modern Women 20 — self-audit](modern-women-20-v1/self-audit.md)

## 23. 선택한 심리 이론의 출발점

다음 문헌은 캐릭터를 진단하거나 여섯 범주를 검증하는 근거가 아니라, loop를 해석하는 이론 렌즈의 출발점이다.

- CAPS: Mischel, W. & Shoda, Y. (1995), *A cognitive-affective system theory of personality* — <https://doi.org/10.1037/0033-295X.102.2.246>
- Self-Determination Theory: Ryan, R. M. & Deci, E. L. (2000), *Self-determination theory and the facilitation of intrinsic motivation, social development, and well-being* — <https://doi.org/10.1037/0003-066X.55.1.68>
- Basic psychological needs across cultures: Chen et al. (2015), *Basic psychological need satisfaction, need frustration, and need strength across four cultures* — <https://doi.org/10.1007/s11031-014-9450-1>
- Adult attachment의 관계·시간 변동: Fraley et al. (2011), *Patterns of stability in adult attachment* — <https://doi.org/10.1037/a0022898>
- Rejection sensitivity: Downey, G. & Feldman, S. I. (1996), *Implications of rejection sensitivity for intimate relationships* — <https://doi.org/10.1037/0022-3514.70.6.1327>

외부 이론의 construct와 자체 6범주는 M:N 관계다. 어느 하나도 다른 하나의 하위유형이 아니다.
