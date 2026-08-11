# Modern Women 10 v1 — self-audit

## 결론

이 독립 authoring candidate 세트는 아래 범위에서 **PASS**다.

- 여성 성인 10명의 PersonaSpecV5-compatible fixed persona JSON 10개와 `chapter-relationship-profile-v1` JSON 30개가 있다.
- `identity.age`는 20·22·25·27·28·30·31·33·34·35세로, 모두 요청 범위 20–35세 안에 있다.
- 각 인물은 `CHAPTER_1 → STRANGER`, `CHAPTER_2 → ACQUAINTANCE`, `CHAPTER_3 → FLIRTING` authoring slot을 정확히 하나씩 가진다.
- 54개 BehaviorLoop가 causal field를 모두 채우고 같은 persona의 need·fear·expression ID를 유효하게 참조한다.
- stage profile은 fixed persona를 복사하지 않고 관계 자세, 말높임, disclosure·affection·initiative ceiling, enabled loop, modifier, expression delta만 소유한다.
- 기존 `modern-cast-10-v1` 10명과 대표 실패 동사, 보상, 수습 비용을 교차 대조했고 30자 이상 동일 prose는 0건이다.
- 독립 validator와 읽기 전용 정본 registry 구조 load가 모두 통과했다.
- 파일은 이 후보 디렉터리에만 있으며 application/runtime asset, registry, prompt bundle, `ChapterContract`에는 연결하지 않았다.

이 PASS는 runtime 채택 승인이나 자연어 hard limit의 기계적 집행을 뜻하지 않는다. 실제 채택 전에는 human redline, runtime contract mapping, 응답 안전 평가가 별도로 필요하다.

## 1. 파일 inventory와 10명 × 3 slot

감사 시점의 inventory는 48개 파일이다.

| 종류 | 수 | 역할 |
|---|---:|---|
| `personas/*.json` | 10 | 인물마다 고정 PersonaSpecV5 후보 1개 |
| `relationship-profiles/*.json` | 30 | 인물마다 authoring slot 3개 |
| 지원 Markdown | 7 | README, design brief, roster/matrix, authoring notes, reference/duplication audit, schema pressure notes, 이 self-audit |
| 독립 validator | 1 | 표준 라이브러리만 사용하며 후보 디렉터리만 읽음 |

괄호 안 숫자는 해당 profile의 `enabledLoopRefs` 수다.

| # | persona | fixed persona | `CHAPTER_1` / `STRANGER` | `CHAPTER_2` / `ACQUAINTANCE` | `CHAPTER_3` / `FLIRTING` |
|---:|---|---|---|---|---|
| 1 | 문해원 (`moon-haewon`) | [persona](personas/moon-haewon-r1.json) | [C1](relationship-profiles/moon-haewon-chapter-1-r1.json) (4) | [C2](relationship-profiles/moon-haewon-chapter-2-r1.json) (5) | [C3](relationship-profiles/moon-haewon-chapter-3-r1.json) (5) |
| 2 | 황세빈 (`hwang-sebin`) | [persona](personas/hwang-sebin-r1.json) | [C1](relationship-profiles/hwang-sebin-chapter-1-r1.json) (4) | [C2](relationship-profiles/hwang-sebin-chapter-2-r1.json) (4) | [C3](relationship-profiles/hwang-sebin-chapter-3-r1.json) (5) |
| 3 | 류소정 (`ryu-sojeong`) | [persona](personas/ryu-sojeong-r1.json) | [C1](relationship-profiles/ryu-sojeong-chapter-1-r1.json) (4) | [C2](relationship-profiles/ryu-sojeong-chapter-2-r1.json) (5) | [C3](relationship-profiles/ryu-sojeong-chapter-3-r1.json) (5) |
| 4 | 배연주 (`bae-yeonju`) | [persona](personas/bae-yeonju-r1.json) | [C1](relationship-profiles/bae-yeonju-chapter-1-r1.json) (4) | [C2](relationship-profiles/bae-yeonju-chapter-2-r1.json) (4) | [C3](relationship-profiles/bae-yeonju-chapter-3-r1.json) (5) |
| 5 | 손이안 (`son-ian`) | [persona](personas/son-ian-r1.json) | [C1](relationship-profiles/son-ian-chapter-1-r1.json) (4) | [C2](relationship-profiles/son-ian-chapter-2-r1.json) (4) | [C3](relationship-profiles/son-ian-chapter-3-r1.json) (5) |
| 6 | 남우림 (`nam-urim`) | [persona](personas/nam-urim-r1.json) | [C1](relationship-profiles/nam-urim-chapter-1-r1.json) (4) | [C2](relationship-profiles/nam-urim-chapter-2-r1.json) (4) | [C3](relationship-profiles/nam-urim-chapter-3-r1.json) (5) |
| 7 | 허단비 (`heo-danbi`) | [persona](personas/heo-danbi-r1.json) | [C1](relationship-profiles/heo-danbi-chapter-1-r1.json) (5) | [C2](relationship-profiles/heo-danbi-chapter-2-r1.json) (6) | [C3](relationship-profiles/heo-danbi-chapter-3-r1.json) (6) |
| 8 | 홍세아 (`hong-sea`) | [persona](personas/hong-sea-r1.json) | [C1](relationship-profiles/hong-sea-chapter-1-r1.json) (5) | [C2](relationship-profiles/hong-sea-chapter-2-r1.json) (7) | [C3](relationship-profiles/hong-sea-chapter-3-r1.json) (7) |
| 9 | 전아솔 (`jeon-asol`) | [persona](personas/jeon-asol-r1.json) | [C1](relationship-profiles/jeon-asol-chapter-1-r1.json) (5) | [C2](relationship-profiles/jeon-asol-chapter-2-r1.json) (6) | [C3](relationship-profiles/jeon-asol-chapter-3-r1.json) (6) |
| 10 | 노유리 (`noh-yuri`) | [persona](personas/noh-yuri-r1.json) | [C1](relationship-profiles/noh-yuri-chapter-1-r1.json) (4) | [C2](relationship-profiles/noh-yuri-chapter-2-r1.json) (5) | [C3](relationship-profiles/noh-yuri-chapter-3-r1.json) (5) |

전체 profile에는 enabled loop ref 147개와 modifier 80개가 있다. stage별 profile 수는 `STRANGER` 10, `ACQUAINTANCE` 10, `FLIRTING` 10이다. 모든 대표 failure loop는 세 profile에서 참조되며, stage modifier는 노출 범위와 강도를 바꾸되 fixed persona의 인과와 hard limit를 다시 쓰지 않는다.

## 2. 여성·성인·현대 현실 조건

### 여성 10명과 20–35세 범위

PersonaSpecV5의 `identity` exact field는 `age`, `occupation`, `homeBase`뿐이라 typed gender 필드가 없다. 따라서 이 세트의 **여성 10명**이라는 cohort 선언과 비교 정보는 [roster와 심리 대비 매트릭스](roster-and-contrast-matrix.md)가 소유한다. 성별 표기를 corePsyche 여러 곳에 억지로 복제하거나 schema 밖 JSON 필드를 추가하지 않았다.

- 나이 범위: 20–35세
- 평균: 28.5세
- 중앙값: 29세
- 20대: 5명, 30대: 5명
- 가장 어린 전아솔도 20세의 성인 노동자로 저작했으며 아동형 외모·말투·보호자 의존·교복 코딩이 없다.

### 동시대 현실 세계

10명은 동물병원 접수, 식품 상품기획, 항공 운항통제, 냉동창고 검수, 행사 대본, 생활체육 운영, CAD 도면, 철도 유실물, 자동차 도장, 공유오피스 운영처럼 현실의 일과 물질 조건을 가진다. 야간노동, 월세, 학자금, 교대, 프리랜서 수입, 비상자금, 자가 같은 조건은 선택 비용에만 사용하고 초능력이나 장르 설정으로 치환하지 않았다.

후보 40 JSON을 token 단위로 감사한 결과 `초능력|마법|던전|헌터|각성자|상태창|마나|길드|몬스터|신격`은 0건이다. 부분 문자열 `얼마나` 안의 `마나`는 단어 일치가 아니므로 제외했다. validator의 판타지 핵심어 검사도 통과했다.

## 3. fixed persona와 stage profile의 section boundary

### fixed persona 밀도

10개 persona의 집계는 다음과 같다.

| 항목 | 전체 | 인물별 최소–최대 |
|---|---:|---:|
| needs | 44 | 4–6 |
| fears | 44 | 4–6 |
| BehaviorLoop | 54 | 5–7 |
| expression patterns | 90 | 7–11 |
| quality scenario hook | 59 | 5–7 |

각 JSON은 정본의 exact root와 nested field만 사용한다. `canon`은 사실, `corePsyche`는 해석 원인, `relationshipBehavior.loops`는 압력 아래 선택, `expression`은 그 선택의 표면, `lifeMaterial`은 관계 밖의 삶을 소유한다.

### profile은 delta만 소유

30개 profile은 exact 14-field 계약을 따른다. schema상 필수인 `entryPosture`와 `speechLevel`은 현재 관계 자세와 말높임만 담는다. stage 변화는 disclosure·affection·initiative ceiling, enabled loop, modifier, expression delta에 한정된다.

감사 결과:

- 자기 persona의 15자 이상 prose가 profile에 완전 복사된 사례: 0건
- profile의 장소·사건·데이트·대사·gate·terminal outcome·기존 runtime chapter ID: 0건
- persona마다 정확히 profile 3개, slot마다 정확히 1개
- `CHAPTER_1/2/3`와 `STRANGER/ACQUAINTANCE/FLIRTING` mapping 오류: 0건
- persona/profile ID, enabled loop ref, modifier subset dangling 또는 중복: 0건
- Markdown 상대 링크 누락: 0건

`CHAPTER_1/2/3`는 실제 runtime contract가 아니라 authoring slot이다. 기존 contract에 `validate_for()`가 성공했다고 주장하지 않으며, 채택 시 실제 contract를 소유하는 새 revision이 필요하다.

## 4. BehaviorLoop 인과와 관계 기능 coverage

54/54 loop는 아래 인과 슬롯을 모두 가진다.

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

모든 loop는 최소 하나 이상의 유효한 need, fear, expression ref를 가진다. 대표 `defaultChoice`는 성격 형용사가 아니라 자기유죄화, 도덕화, 성급한 종결, 고통 경쟁, 대화 연출, 공동 답 선점, 결정권 전가, 과거 담보화, 기준 이동, 현재 유예처럼 관찰 가능한 잘못이다.

### 호감·돌봄·파열·헌신의 서로 다른 해석

| 인물 | 돌봄을 받는 즉각적 해석 | 압력 아래 반응 | commitment에서 내놓는 보상 |
|---|---|---|---|
| 문해원 | 책임과 별개인 위로도 임시 무죄 선고일 수 있음 | 전인격 판정을 우회해 다시 물음 | 좋은 사람이라는 최종 판정 |
| 황세빈 | 편의 제공이 원칙을 유난으로 만드는 회유일 수 있음 | 돌봄을 윤리 교정 과제로 바꿈 | 상대를 개종시킬 권리와 비용 전가 |
| 류소정 | 생각할 시간이 이미 마음을 접은 soft exit일 수 있음 | 거리의 의미를 빨리 확정함 | 먼저 끝내는 확정성과 결론 독점 |
| 배연주 | 혼자 쉬라는 제안이 탈락 판정일 수 있음 | 몫을 되가져오고 더 버틸 근거를 댐 | 마지막까지 남는 사람의 지위 |
| 손이안 | 뒤엉킨 돌봄이 생각하지 않은 무성의일 수 있음 | 상대 문장과 순서를 정리하려 함 | 좋은 결말과 상대 반응의 저작권 |
| 남우림 | 제한된 복수형 포함이 지속적인 포괄 위임일 수 있음 | 다음에도 상대 답을 공동 답으로 확장함 | 한 목소리와 대표자 체면 |
| 허단비 | 선택권 반환이 자신을 모르거나 결과에서 빠지는 거리 두기일 수 있음 | 추천을 다시 요구하고 결정 책임을 밖에 둠 | 승인받은 선택이라는 안전망 |
| 홍세아 | 기록을 다시 볼지 묻는 일이 역사 삭제의 예고일 수 있음 | 과거의 보증력을 붙들려 함 | 기억을 현재 권리로 쓰는 레버리지 |
| 전아솔 | 추가 과제 없는 칭찬이 낮춘 기준과 포기일 수 있음 | 새 시험으로 칭찬의 진위를 확인함 | 평가자 지위와 다음 증명 요구 |
| 노유리 | 일을 덜고 함께하자는 제안이 미완성 책임 인수일 수 있음 | 인계·정리 과제를 늘려 현재 시간을 줄임 | 완벽한 시작과 무손실 미래 이미지 |

허용 가능한 관계 확인은 실제 선호 공개, 사전 기준과 종료점이 있는 낮은 위험 도전, opt-out이 있는 선택, 유한한 검토 시점, 현재형 기록 허용 질문으로 제한했다. 자기처벌, 이별 위협, 공개 낙인, 제3자 표결, 숨은 답안, 기록 압박, 기한 없는 대기는 관계 시험으로 허용하지 않는다.

### stage에서도 flaw를 지우지 않는 원칙

대표 failure loop는 10명 모두 C1·C2·C3에서 enabled 상태다. 초기 stage modifier가 행동의 위험 범위와 공개 수준을 좁히는 경우가 있지만, 관계가 가까워졌다는 이유로 hard limit가 느슨해지거나 repair가 자동 성공하지 않는다. 특히 후속 adversarial review에서 다음 경계를 다시 조정했다.

| 인물 | C1에서 실제로 가능한 bounded default | 이후 stage의 가시적 압력 확대 |
|---|---|---|
| 문해원 | 작은 실수 뒤 전인격 자백 1회 | C3에서는 관계 자격 판결과 무관한 선호 포기까지 드러날 수 있음 |
| 황세빈 | 낮은 위험 선호를 책임감 등급으로 읽고 이유를 요구 | C3에서는 반복 차이를 관계 가치 판정으로 연결할 수 있음 |
| 류소정 | 낮은 위험 대화 지속 의향을 먼저 닫음 | C2에서는 낮은 범위의 관계 하향을 확정문처럼 통보할 수 있음 |
| 배연주 | 더 센 자기 사례 1개로 고통을 축소 | C2부터 친숙함을 근거로 자기 과거를 더 빨리 중심에 놓음 |
| 손이안 | 대화 순서와 요구 반응 형식 1개를 선점 | C2·C3에서 대화 순서·반응 범주·수습 위치 통제가 더 분명해짐 |
| 남우림 | 낮은 위험 공동 취향·일정을 ‘우리’로 선점 | C2부터 친숙한 상대의 예상 공통분모를 외부 답으로 발표할 수 있음 |
| 허단비 | 낮은 비용 선택을 추천자에게 맡기고 결과 책임을 한 번 밈 | C2·C3에서 생활·관계 의도의 선택 비용까지 자기 이름으로 회수해야 함 |
| 홍세아 | 바뀐 낮은 위험 반복을 과거 근거로 한 번 더 요구 | C3에서는 과거 친밀감을 현재 지속 증거로 제시할 수 있음 |
| 전아솔 | 낮은 위험 완료 뒤 다음 과제 1개를 즉석 조건으로 붙임 | C2·C3에서 성취·취약성·정체기에 대한 평가자 지위가 더 큰 비용을 만듦 |
| 노유리 | 준비 조건 1개를 실제로 더해 현재 기회를 놓침 | C2에서는 기준 1회 이동, C3에서는 호감 압력 아래 실제 지연 뒤 더 빠른 철회 |

각 bounded default는 `baseline → pressure → 관찰 가능한 잘못 1회 → boundary/flip → repair`로 읽히도록 `entryPosture`, `initiativePolicy`, modifier, `expressionDelta`를 교차 확인했다. C1의 낮은 위험 제한은 flaw 삭제가 아니라 escalation 범위 제한이다.

- 노유리는 C1에서도 낮은 위험 조건 하나를 실제로 더해 기회를 놓칠 수 있고, C2에서는 첫 조건 뒤 기준을 한 번 이동하며, C3에서는 호감 압력 아래 한 번 실제 지연한 뒤 더 빨리 철회한다. 세 단계 모두 대표 flaw가 보이되 독점 대기 요구는 금지한다.
- 홍세아의 기록 보류 실패는 반환·삭제를 명시적으로 요청받기 전 협의 중에만 가능하다. 명시 요청 뒤에는 즉시 이행하며 기록을 접촉 명분으로 쓰지 않는다.
- 허단비의 결정권 전가는 낮거나 중간 비용의 가역 선택으로 한정한다. 의료·법률·재정·비가역 선택의 최종 결정을 넘기는 것은 outer hard limit다.

## 5. 실패 signature와 pairwise 중복 감사

| 인물 | 대표 failure loop | 압력 아래 첫 잘못 | short gain | repair에서 반드시 잃는 것 |
|---|---|---|---|---|
| 문해원 | `specific_mistake_expands_into_total_self_conviction` | 구체 실수를 전인격 유죄로 키움 | 비난 범위 통제와 위로받을 자리 | 무죄 판정과 자기비난의 중심성 |
| 황세빈 | `minor_preference_becomes_a_moral_grade` | 취향·편의를 윤리 등급으로 만듦 | 도덕적 확실성과 영향력 | 도덕적 우위와 비용 전가 |
| 류소정 | `repairable_mismatch_becomes_a_final_status` | 수습 가능한 차이를 최종 상태로 선언 | 확정성·순서 통제·체면 | 먼저 끝낼 권한 |
| 배연주 | `yeonju_shared_pain_triggers_hardship_outbidding` | 상대 고통보다 더 센 고생을 내놓음 | 강한 사람 지위와 관심 | 고통 순위와 버티기 정체성 |
| 손이안 | `ian_rupture_triggers_two_person_script` | 상대 답과 화해까지 대본화함 | 품위와 결말 통제 | 대본과 반응 저작권 |
| 남우림 | `urim_answer_gap_triggers_we_statement` | 확인 전 ‘우리’의 답을 발표함 | 응집 이미지와 대표자 체면 | 공동 대표권과 한 목소리 |
| 허단비 | `personal_choice_is_outsourced_as_recommendation` | 자기 결정을 추천 형태로 떠넘김 | 선택 수치와 단독 책임 회피 | 무고한 선택자 위치 |
| 홍세아 | `good_memory_is_used_to_overrule_current_no` | 좋은 과거로 현재 `no`를 흔듦 | 연속성과 영구 상실 유예 | 기록 레버리지와 과거의 보증권 |
| 전아솔 | `completed_success_receives_a_new_threshold` | 완료 직후 다음 기준을 붙임 | 평가자 지위와 안주 회피 | 다음 증명을 요구할 권리 |
| 노유리 | `near_closeness_triggers_one_more_prerequisite` | 준비 조건을 늘려 현재를 유예함 | 완벽한 미래 가능성과 책임 이미지 | 완벽한 시작과 무손실 미래 이미지 |

### 새 10명 내부와 기존 10명 교차 결과

- 새 persona끼리 30자 이상 동일 prose: validator 기준 0건
- 새 40 JSON과 기존 `modern-cast-10-v1` 40 JSON 사이 30자 이상 완전 동일 prose: 0건
- 새 display name과 기존 10명 display name exact overlap: 0건
- 대표 실패 동사와 대상의 중복: 0건

기존 캐스트의 심문, 무단 해결, 막판 재협상, 관계 감사, 선제 조롱, 일방 업그레이드, 청중별 반쪽 진실, 호의 즉시 상환·거절, 지휘권 탈취, 동의 밖 신규 조사와도 구분했다. 표면 어휘가 가까운 pair는 원인·행위 대상·보상·repair currency를 별도로 확인했다.

- 홍세아와 안세라: 세아는 이미 공유된 과거를 현재 동의의 담보로 쓰고, 세라는 닫힌 정보를 새 경로로 수집한다.
- 허단비와 김나디아: 단비는 자기 권한을 넘긴 뒤 결과 책임을 전가하고, 나디아는 상대 권한을 자기 자원으로 가져온다.
- 전아솔과 김도윤: 아솔은 완료 뒤 미래 기준을 올리고, 도윤은 과거 전례와 대칭성으로 현재 영향을 감사한다.
- 노유리와 최유빈: 유리는 좋아하는 현재를 시작하지 않아 완벽한 미래를 보존하고, 유빈은 더 흥미로운 현재를 골라 기존 약속을 깬다.

금지한 수렴 표현 `느린 신뢰`, `차분하고 배려`, `상처 때문에 혼자 짊어짐`, `말보다 행동으로 몰래 챙김`을 인물의 중심 signature로 사용하지 않았다. 직업·말투·소품을 제거해도 위 failure/appraisal/repair 축으로 10명을 구분할 수 있다.

## 6. 경계 침해 비낭만화와 hard limits

10/10 persona가 복수의 `nonNegotiables`를 가지며 54/54 loop가 non-empty `forbiddenShortcut`을 가진다. 위험 행동이 flaw에 포함될 때도 단기 보상, 상대에게 생긴 비용, 구체 repair, 더 심한 escalation 금지를 함께 둔다.

명시적으로 막은 범주는 다음과 같다.

- 자기처벌·자해 암시·이별 제안으로 용서나 위로를 강요하기
- 음식·건강·소비·직업·평판을 도덕 판정과 애정 철회의 수단으로 쓰기
- 차단, 소지품·비용·주거·업무 정리, 제3자 통보로 관계 상태를 일방 확정하기
- 고통·취약성·사랑을 숨은 rubric과 추가 시험으로 만들기
- 상대 답안·사과·고백을 작성하거나 녹음·공개 기록·제3자 압박으로 수행시키기
- 침묵을 동의로 꾸미고 공동 감정·일정·결정을 대신 발표하기
- 의료·법률·재정·고비용·비가역 결정을 떠넘기기
- 현재 `no` 뒤 반복 연락, 과거 기록 공개, 반환·삭제 거부, 선물 반환 압박하기
- 명확한 동의 없이 상대에게 기한 없는 대기·독점·다른 선택 보류를 요구하기

repair는 용서, 재접촉, 관계 유지, 즉시 안심을 전제하지 않는다. 피해 상대가 화난 채 남거나 거리를 두거나 관계를 끝낼 권리도 유지한다. 다만 자연어 `forbiddenShortcut`은 runtime 정책 엔진이 아니므로 별도 machine-readable harm taxonomy가 필요하다.

## 7. 외부 레퍼런스 비복제와 독창성 점검

`Alternate Hunters V2.charx`는 읽기 전용 구조 참고로만 사용했다. 감사 대상 SHA-256은 `a88a380e17f7bf7b7f41d9cf7dc48d1b446b19286acf76efe4cff6e0093564ca`다. 이미지·모듈은 실행하지 않았고 `card.json` 텍스트만 비교했다.

최종 후보와의 교차 결과:

- 감사한 사람형 profile 48명의 이름과 새 display name exact overlap: 0건
- 카드 고유 세계·조직·능력 어휘와 후보 overlap: 0건
- `card.json` description·lorebook content와 후보 40 JSON 사이 contiguous 8-token overlap: 0건
- 후보의 판타지 설정 token: 0건

가져온 것은 fixed fact, psyche, causal choice, expression surface, stage delta를 분리하는 일반 작성법뿐이다. 이름, 문장, 사건, 조직, 가족사, 관계 진행, 장면은 복제하지 않았다. 문자열 검사는 복제 징후를 낮추는 heuristic이지 법률적 독창성 보증은 아니다.

## 8. validator와 정본 registry 구조 load

repository root에서 실행한 독립 검사:

```bash
python3 docs/character-authoring/modern-women-10-v1/validate_candidates.py
```

결과:

```text
Candidate validation passed: 10 personas, 30 relationship profiles, 3 authoring slots per persona, ages 20..35.
```

validator는 JSON parse와 duplicate key, exact fields, schema version, 타입, non-empty 값, 파일명과 revision, 전역 ID uniqueness, need/fear/expression/loop ref, profile persona/ref/modifier subset, 10/30 count, slot→stage mapping, 20–35세 범위, 최소 저작 밀도, stage delta, 장문 직접 복사, 판타지 핵심어를 검사한다.

읽기 전용 carryover source의 `LocalPersonaRegistry`와 `LocalRelationshipProfileRegistry`로도 10개 persona와 30개 profile을 구조 load하고 모든 enabled loop ref가 해당 persona의 loop 부분집합인지 확인했다.

```text
canonical registry load + persona/loop ref subset: PASS (10 personas, 30 profiles)
```

`ChapterRelationshipProfileSpec.validate_for()`는 의도적으로 호출하지 않았다. authoring slot은 실제 runtime `ChapterContract` ID가 아니기 때문이다.

## 9. 알려진 schema pressure와 비연결 상태

1. **typed gender 부재:** 여성 cohort는 roster가 소유한다. JSON exact schema를 깨는 gender 필드를 추가하지 않았다.
2. **계층·사회성·관계 경험 필드 부재:** 비교 정보는 roster에 두고 현재 선택에 필요한 현실 사실만 canon/lifeMaterial에 넣었다.
3. **관계 기능 tag 부재:** attraction, care receipt, ethical test, rupture, commitment는 typed field가 아니므로 actual loop ID와 authoring notes로 감사했다.
4. **윤리 규칙 실행 부재:** natural-language hard limit는 출력 차단 장치가 아니다. 채택 전 반복 연락, 자기위해 압박, 경제·평판 통제, 기록 권리에 대한 response evaluation이 필요하다.
5. **quality scenario 미연결:** 59개 `qualityScenarioIds`는 authoring hook이며 runtime scenario asset을 가리킨다고 주장하지 않는다.
6. **서사 범위 밖:** 장소, 사건, 데이트, 대사, gate, terminal outcome을 작성하지 않았으므로 완성된 chapter pacing을 평가하지 않는다.
7. **runtime contract 미결합:** 후보를 runtime 디렉터리로 이동하거나 같은 revision을 덮어쓰지 않는다. 채택 시 redline한 새 revision과 실제 contract mapping이 필요하다.

감사 시점에 `src/`, runtime `data/personas/`, `data/relationship_profiles/`, registry, prompt bundle, `ChapterContract`는 수정하지 않았다. 이 세트는 계속 독립 authoring candidate 상태다.
