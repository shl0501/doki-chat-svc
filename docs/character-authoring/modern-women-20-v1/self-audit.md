# Modern Women 20 v1 — self-audit

## 결론

이 독립 authoring candidate 세트는 현재 저작·구조·분류 범위에서 **PASS**다.

- 현실과 같은 현대 세계의 여성 성인 20명에게 PersonaSpecV5-compatible fixed persona 20개와 `chapter-relationship-profile-v1` profile 60개를 만들었다.
- 나이는 22–35세로 전원 요청 범위 20–35세 안에 있다.
- 각 persona는 `CHAPTER_1 → STRANGER`, `CHAPTER_2 → ACQUAINTANCE`, `CHAPTER_3 → FLIRTING` authoring profile을 정확히 하나씩 가진다.
- 100개 BehaviorLoop가 causal field를 모두 채우고 need·fear·expression ref를 유효하게 해소한다.
- 20개의 대표 failure loop는 세 stage 모두에서 활성화되고 modifier를 가진다. stage가 flaw를 삭제하지 않으며, 낮은 위험의 관찰 가능한 default와 outer hard limit를 분리했다.
- 6개 primary causal category와 5개 secondary axis로 20명을 분류했다. 같은 규칙으로 이전 여성 10명까지 포함한 30명 crosswalk도 만들었다.
- 독립 validator와 읽기 전용 정본 registry 구조 load가 모두 통과했다.
- 후보는 이 디렉터리에만 있고 application/runtime asset, registry, prompt bundle, chapter contract에는 연결하지 않았다.

이 PASS는 runtime 채택 승인이나 자연어 윤리 경계의 기계적 집행을 뜻하지 않는다. 실제 채택 시 human redline, 실제 contract에 맞춘 새 revision, 출력 안전 평가가 별도로 필요하다.

## 1. Inventory와 기본 무결성

감사 시점의 source inventory는 94개 파일이다. 실행 부산물인 `__pycache__`는 세지 않는다.

| 종류 | 수 | 역할 |
|---|---:|---|
| `personas/*.json` | 20 | 인물마다 고정 PersonaSpecV5 후보 1개 |
| `relationship-profiles/*.json` | 60 | 인물마다 authoring slot 3개 |
| 지원 Markdown | 12 | 안내, roster, design brief, 4개 notes, reference/taxonomy/schema 감사와 이 보고서 |
| taxonomy sidecar JSON | 1 | authoring-only causal category assignment |
| 독립 validator | 1 | 후보 디렉터리만 읽는 표준 라이브러리 검사기 |

집계 결과는 다음과 같다.

| 항목 | 전체 | 인물별 최소–최대 |
|---|---:|---:|
| needs | 85 | 4–5 |
| fears | 85 | 4–5 |
| BehaviorLoop | 100 | 5–5 |
| expression patterns | 173 | 6–10 |
| quality scenario hook | 110 | 5–6 |
| profile enabled loop ref | 290 | profile당 4–5 |
| profile modifier | 164 | profile당 2–4 |

Stage별 profile 수는 `STRANGER` 20, `ACQUAINTANCE` 20, `FLIRTING` 20이다. Slot별로도 `CHAPTER_1`, `CHAPTER_2`, `CHAPTER_3`이 각각 20개다. 모든 파일의 `revision`은 파일명 stem과 일치하고 persona/profile/ref 집합에 dangling 또는 중복이 없다.

개별 파일은 [roster와 범주 매트릭스](roster-and-category-matrix.md), [persona 20개](personas/), [profile 60개](relationship-profiles/)에서 찾을 수 있다. 20명의 full causal card는 [design brief](design-brief.md), 실제 loop 기반 저작 근거는 [01–05](notes-01-05.md), [06–10](notes-06-10.md), [11–15](notes-11-15.md), [16–20](notes-16-20.md)에 있다.

## 2. 여성·성인·현대 현실 조건

PersonaSpecV5의 `identity` exact field는 `age`, `occupation`, `homeBase`뿐이고 typed gender 필드가 없다. 따라서 **여성 20명**이라는 cohort 계약은 roster와 design brief가 소유한다. 스키마를 깨는 `gender`, `pronoun`, `tags` 필드를 JSON에 추가하거나 같은 정보를 corePsyche 여러 곳에 중복하지 않았다.

- 나이: 22–35세
- 평균: 29.45세
- 중앙값: 29.5세
- 20대: 10명
- 30대: 10명
- 미성년자·아동형 외모·교복·보호자 의존 코딩: 0명

직업은 플랫폼 제휴 운영, 서점 유통, 안전 서류, 협동조합 기획, 고객의견 분석, 재활용 교육, 건설 견적, 공연 조명, 의류 운영, 식품 생산, 유지보수 상담, 안경 렌즈 가공·판매, 점검 일정조정, 영화관 운영, 급여신고, 무대 안전, 대여품 회수·세척, 조경, 제조 품질검사, 제빵으로 분산했다. 거주와 생활 조건도 월세·셰어·전세·대출·자가, 교대·현장·감정노동·프리랜서·사무 노동을 섞었다.

후보 JSON에는 초능력·판타지 세계나 Alternate Hunters 고유 설정이 없다. 현실의 직업·주거·비용은 인물의 선택 비용을 구체화하지만 계층을 도덕성이나 연애 적합성과 동일시하지 않는다.

## 3. 범주화 가능성에 대한 결론

### 가능하지만, 단일 성격형이 아니라 causal vector여야 한다

범주화는 검색·배치·중복 감사에 유용했다. 다만 MBTI, 애착유형, 직업군, `좋은 사람/나쁜 사람`, 연애 적합성처럼 한 인물을 설명하는 단일 type으로 쓰면 실제 causal signature가 평평해졌다. 그래서 primary category를 다음 질문으로 정했다.

> 압력 아래 이 인물이 단기 안도를 얻기 위해 상대의 어떤 agency를 어떤 방식으로 다시 배치하는가?

신규 20명의 분포는 다음과 같다.

| Primary causal category | 판별 대상 | 인원 |
|---|---|---:|
| 동의의 입도·선택 구조 | 별개 yes·선택지·가정과 확정의 경계 | 4 |
| 감정·의미의 해석 주권 | 감정 원인·교훈·책임·표현 강도의 저작권 | 4 |
| 시간·접촉 속도 | 요청 queue·종료 시각·접촉 채널 수 | 3 |
| 공개 범위·사회적 역할 | 사적 돌봄·소개·정보·일회 노동의 범위 | 4 |
| 몸·공간·리듬 | 접촉 종류·물리적 철수 가능성·별도 보폭 | 3 |
| 수습·종료 주권 | 사과·예의를 재접촉·용서·종결로 바꾸는가 | 2 |

각 assignment는 다시 다섯 보조축을 정확히 하나씩 가진다.

1. `defense_direction`: toward / away / around / inward
2. `authority_posture`: above / parallel / below
3. `rupture_tempo`: immediate / cumulative / delayed / oscillating
4. `repair_currency`: 돌려주는 권리와 실제 잃는 돈·시간·체면·옵션·역할·접근권
5. `care_misread`: 받은 cue를 어떤 위임·우선권·승인·종결 약속으로 오독하는가

[taxonomy manifest](taxonomy-manifest.json)는 20 persona assignment와 100개의 유효 axis ref를 가진다. 범주 분포는 4/4/3/4/3/2로 한 범주에 과도하게 몰리지 않는다. [30인 crosswalk](taxonomy-and-30-crosswalk.md)는 이전 `modern-women-10-v1`의 10명도 같은 판별 질문으로 비교한다.

### 범주 내부 중복 gate

같은 category에 속해도 다음이 같으면 palette swap으로 기각했다.

- `대표 실패 동사 + 침해 대상`이 같으면 hard fail
- pressure strategy, defense direction, care appraisal, repair currency 중 3축 이상이 같으면 hard fail
- 2축이 가까우면 short-term gain 또는 repair의 실제 자기 비용을 별도로 확인
- 직업·외형·소품·말투·과거 상처·호감 표현을 지운 뒤에도 구분되지 않으면 hard fail
- category를 지운 뒤 욕구·두려움·자기서사·맹점·생활과 매력이 남지 않으면 type 의존형으로 기각

최종 20명 내부에는 같은 `대표 동사 + 대상` 또는 3축 hard collision이 없다. 가장 가까운 pair도 침해 대상, 돌봄 오독, repair currency 가운데 적어도 하나 이상이 갈린다. 범주는 flaw를 설명하거나 면책하는 진단명이 아니며 PersonaSpecV5/profile JSON에는 넣지 않았다. 상세 계약과 한계는 [taxonomy schema notes](taxonomy-schema-notes.md)에 기록했다.

## 4. BehaviorLoop 인과와 대표 실패의 stage 가시성

100/100 loop는 아래 연결을 모두 가진다.

```text
trigger
  → activated need / fear
  → appraisal
  → approach impulse / defense impulse
  → default choice
  → short-term gain
  → long-term cost
  → flip conditions
  → repair
  → forbidden shortcut
```

모든 loop는 최소 하나 이상의 유효 need, fear, expression ref를 가진다. `defaultChoice`는 형용사가 아니라 동의를 묶기, 선택지를 지우기, 조건을 증식해 veto하기, 가정을 확정으로 올리기, 중립 감정을 자기 verdict로 귀속하기, 상실을 교훈화하기, 비대칭 피해를 대칭화하기, 감정 강도를 끌어올리기, 평범한 요청을 긴급화하기, 종료 직전에 큰 쟁점을 넣기, 침묵을 여러 채널로 포위하기처럼 관찰 가능한 선택이다.

대표 failure loop는 20명 × 3 stage, 총 60/60 profile에서 모두 enabled되고 각 stage modifier를 가진다. 사람 손으로 다음 네 경계를 다시 읽었다.

- `defaultChoice → shortTermGain → longTermCost`가 직접 이어지는가
- C1의 낮은 위험 제한이 flaw를 완전히 금지하지 않고 bounded default 한 번을 남기는가
- `entryPosture`, `initiativePolicy`, `expressionDelta`가 enabled loop를 반대로 무해화하지 않는가
- `forbiddenShortcut`과 `nonNegotiables`가 대표 실수 자체가 아니라 더 바깥의 반복·강압·비가역 escalation을 막는가

최종 결과는 primary enabled+modifier 60/60, bounded semantic chain 60/60, default와 hard limit의 직접 충돌 0, profile field에 의한 대표 flaw 무해화 0이다. Stage 상승은 인물을 치료하지 않는다. 친숙함·호감·상실 압력이 trigger의 확신과 repair 비용을 키우지만, 학대·추적·감시·반복 no 침해는 어느 stage에서도 허용하지 않는다.

## 5. Profile section boundary

60개 profile은 exact 14-field 계약만 사용한다. schema상 필수인 `entryPosture`와 `speechLevel`은 현재 관계 자세와 말높임만 소유한다. 나머지는 disclosure/affection/initiative ceiling, enabled loop, modifier, expression delta의 stage 변화다.

감사 결과:

- persona의 identity/canon/corePsyche/relationshipBehavior/expression/lifeMaterial root를 profile에 재삽입: 0건
- persona occupation exact string을 profile에 복사: 0건
- 구체 장소·chapter 사건·데이트 내용·직접 대사·gate·terminal outcome·runtime chapter ID: 0건
- profile의 `category`, `archetype`, `taxonomy`, `tags`: 0건
- `CHAPTER_1/2/3 → STRANGER/ACQUAINTANCE/FLIRTING` mapping 오류: 0건
- persona/profile/ref와 modifier subset 오류: 0건

`CHAPTER_1/2/3`는 실제 runtime contract가 아니라 authoring slot이다. 따라서 기존 runtime `ChapterContract`에 대한 `validate_for()` 성공을 주장하지 않는다. 실제 채택 시 contract ID와 stage를 소유하는 새 profile revision이 필요하다.

## 6. 실제 flaw와 경계 침해 비낭만화

20명은 모두 관계를 망칠 수 있는 대표 flaw를 가진다. 좋은 의도나 매력은 피해를 상쇄하지 않는다. 각 loop는 즉시 얻는 보상, 상대가 치르는 장기 비용, flip 조건, 선택권을 돌려주는 repair, 더 바깥의 금지 escalation을 함께 둔다.

주요 outer hard limit는 다음과 같다.

- 항목 하나의 yes를 다른 접촉·공개·일정·비용 동의로 일반화하기
- 명확한 no 뒤 재시도, 새 계정·새 번호·다른 채널·제3자·직장·주거로 접촉 우회하기
- 성적·밀착 접촉, 잠듦·취함·freeze·침묵을 동의로 해석하기
- 상대 이름의 정확한 답안·용서·관계 명칭·공동 입장을 작성하거나 발표하기
- 의료·법률·재정·직업·주거·이동의 고비용·비가역 결정을 대신하거나 떠넘기기
- 민감 정보·기록·사진·돌봄을 공개, 수익화, 평판 압박, 관계 증거로 쓰기
- 소지품·노동·소개자 역할·업데이트 권한을 철수 불가능한 상설 지위로 만들기
- 사과·기본 예의·한 번의 응답을 용서, 재접촉권, 관계 재개, 종결 합의로 환전하기
- 자기위해·이별 위협·위기 암시·질투 유발·공개 망신으로 답이나 안심을 강요하기

repair는 용서, 재접촉, 관계 유지, 상대의 즉시 안심을 전제하지 않는다. 삭제·정정·비용 부담·접근 중단·역할 철수·시간 손실 같은 자기 비용을 먼저 낸다. 피해 상대는 화난 채 남거나 거리를 두거나 관계를 끝낼 수 있다.

## 7. 중복·독창성·레퍼런스 감사

신규 20명은 앞서 만든 `modern-cast-10-v1`과 `modern-women-10-v1`의 20명 전체를 예약 ledger로 삼아 비교했다.

- personaId, display name, given name, loop ID exact collision: 0건
- 신규 JSON 내부 30자 이상 동일 leaf prose: 0건
- 기존 20명과 신규 20명 사이 30자 이상 동일 leaf prose: 0건
- 기존 대표 failure와 신규 대표 `동사 + 침해 대상` semantic duplicate: 0건
- 직업·상처·호감 표현·category를 제거했을 때 구분되지 않는 인물: 0명

`Alternate Hunters V2.charx`는 읽기 전용 구조 참고로만 사용했다. 감사 대상 SHA-256은 `a88a380e17f7bf7b7f41d9cf7dc48d1b446b19286acf76efe4cff6e0093564ca`다. 이름·설정·문장·사건·관계 진행을 가져오지 않았다.

- 감사한 사람형 이름/alias와 신규 display name overlap: 0건
- 카드 고유 조직·세계·능력 어휘와 후보 overlap: 0건
- `card.json` description·lorebook content와 신규 후보 JSON 사이 contiguous 8-token overlap: 0건

문자열 검사는 복제 징후를 낮추는 heuristic이며 법률적 독창성 보증은 아니다. 레퍼런스 범위와 제외 근거, 기존 20명 예약 ledger는 [reference and taxonomy audit](reference-and-taxonomy-audit.md)에 기록했다.

## 8. Validator와 정본 registry load

Repository root에서 독립 검사기를 실행했다.

```bash
PYTHONDONTWRITEBYTECODE=1 python docs/character-authoring/modern-women-20-v1/validate_candidates.py
```

결과:

```text
Candidate validation passed: 20 personas, 60 relationship profiles, 3 authoring slots per persona, ages 20..35.
```

검사기는 JSON duplicate key, exact root/nested fields, schema version, 타입과 non-empty 조건, 파일명–revision, 20–35세, 전역 ID uniqueness, need/fear/expression ref, profile persona/loop ref와 modifier subset, 20/60 count, slot→stage mapping, 저작 밀도, prose 중복, 현대성 금지어, 대표 failure의 3-stage enabled+modifier, taxonomy exact fields/assignment/category/axis/value/crosswalk를 확인한다.

읽기 전용 carryover source의 `LocalPersonaRegistry`와 `LocalRelationshipProfileRegistry`로도 20개 persona와 60개 profile을 구조 load하고 모든 enabled loop ref가 해당 persona loop의 부분집합인지 확인했다.

```text
Canonical registry passed: 20 personas, 60 profiles; all profile loop refs resolve.
```

검사기 정적 점검과 whitespace 검사도 통과했다.

```text
ruff: PASS
trailing-whitespace / final-newline scan: PASS
Markdown relative links: PASS
```

## 9. Schema pressure와 runtime 비연결

현재 schema에 담기 어려운 정보는 JSON에 새 필드를 억지로 넣지 않고 [schema pressure notes](schema-pressure-notes.md)에 기록했다.

1. **typed gender 부재:** 여성 cohort는 roster/design/audit가 소유한다.
2. **계층·사회성·연애 경험 필드 부재:** 비교 정보는 design brief에 두고 현재 선택에 필요한 사실만 canon/lifeMaterial에 넣었다.
3. **causal category 부재:** taxonomy는 authoring-only sidecar다. 정본 persona나 runtime prompt tag가 아니다.
4. **대표 failure·care·repair currency typed field 부재:** 실제 loop ID와 notes로 감사하며 corePsyche에 같은 설명을 복제하지 않는다.
5. **윤리 규칙 실행 부재:** natural-language hard limit는 출력 차단 장치가 아니다. 반복 연락, 동의 일반화, 기록·평판·노동·접근권에 대한 response evaluation이 필요하다.
6. **quality scenario 미연결:** 110개 ID는 candidate 품질 hook이며 runtime scenario asset 존재를 주장하지 않는다.
7. **authoring slot 비결합:** 후보 revision을 runtime 경로로 옮기거나 실제 chapter contract ID처럼 취급하지 않는다.

Repository 검색에서 이 candidate revision이나 set ID를 `src/`, runtime `data/`, application, tests, prompt bundle, registry가 참조하는 사례는 0건이다. 이 세트는 계속 독립 authoring candidate 상태다.
