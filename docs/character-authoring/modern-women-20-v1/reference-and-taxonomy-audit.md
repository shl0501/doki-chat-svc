# Modern Women 20 v1 — reference and taxonomy audit

## 문서 상태와 목적

이 문서는 추가 여성 성인 20명의 roster·persona JSON·relationship profile JSON을 만들기 **전**에 적용할 읽기 전용 감사와 분류 계약이다. 기존 두 세트의 20명은 예시 문장이나 이름을 가져올 template가 아니라, 이미 사용한 causal signature를 예약하는 collision ledger다.

이 문서에서 말하는 taxonomy는 사람의 본질, 애착 유형, 임상 진단, 도덕 등급이 아니다. 저작자가 서로 다른 직업과 말투 아래 같은 인과를 반복하지 않았는지 찾는 검색용 좌표다. 분류 결과가 인물의 결함을 설명하거나 면책해서는 안 되며, 관계 단계가 올라간다고 범주나 hard limit가 사라져서도 안 된다.

분류 단위는 다음 causal bundle이다.

```text
future need / feared loss / self-story
  → care cue와 그 의미에 대한 appraisal
  → approach impulse / defense impulse
  → 압력 아래 관찰 가능한 defaultChoice
  → short-term gain / long-term relational cost
  → flip evidence
  → repair에서 돌려주는 권리와 자신이 치르는 비용
  → commitment에서 포기하는 기존 보상
```

새 이름, 직업, 생활 소품은 이 묶음이 승인된 뒤에만 차별화 자료로 쓴다. 이 문서는 새 20명의 이름이나 구성안을 선점하지 않으며 JSON을 만들지 않는다.

## 읽기 전용 reference 범위와 검증 상태

### Modern Cast 10 v1

읽은 범위:

- [roster와 대비 매트릭스](../modern-cast-10-v1/roster-and-contrast-matrix.md)
- [authoring notes](../modern-cast-10-v1/authoring-notes.md)
- [self-audit](../modern-cast-10-v1/self-audit.md)
- [reference audit](../modern-cast-10-v1/reference-audit.md)
- `../modern-cast-10-v1/personas/*.json` 10개
- `../modern-cast-10-v1/relationship-profiles/*.json` 30개

로컬 validator 결과는 persona 10개, profile 30개, 인물별 세 authoring slot 모두 `PASS`다.

### Modern Women 10 v1

읽은 범위:

- [approved design brief](../modern-women-10-v1/design-brief.md)
- [authoring notes](../modern-women-10-v1/authoring-notes.md)
- [reference and duplication audit](../modern-women-10-v1/reference-and-duplication-audit.md)
- [schema pressure notes](../modern-women-10-v1/schema-pressure-notes.md)
- `../modern-women-10-v1/personas/*.json` 10개
- `../modern-women-10-v1/relationship-profiles/*.json` 30개

로컬 validator 결과는 persona 10개, profile 30개, 인물별 세 authoring slot, 연령 20–35 모두 `PASS`다.

두 세트를 합치면 감사 대상은 성인 persona 20개와 profile 60개다. 기존 최종 독창성 재감사에서 두 세트의 40 JSON씩을 비교한 30자 이상 exact prose, display name, persona ID, 전체 loop ID, primary failure loop ID 교집합은 모두 0건이었다. 이 결과는 새 세트가 기존 두 세트 중 하나를 다시 써도 된다는 허가가 아니라, 후속 저작의 baseline이다.

### Alternate Hunters V2

읽기 전용 정본:

- `/Users/johnhuh619/Downloads/Alternate Hunters V2.charx`
- SHA-256: `a88a380e17f7bf7b7f41d9cf7dc48d1b446b19286acf76efe4cff6e0093564ca`

컨테이너는 앞부분 이미지 뒤 ZIP payload가 붙은 형식이다. 실행하거나 작업 트리에 풀지 않고 `card.json`의 description과 lorebook content만 구조 감사에 사용한다. 기존 감사에서 확인한 사람형 profile 48명, 신격 5명, 카드·세계·조직·지명·상점·아이템·능력의 고유명과 문장은 모두 복제 금지다.

허용하는 것은 다음과 같은 일반 저작 원칙뿐이다.

- 외부 사실, 심리 해석, 압력 행동, 표현 표면, 생활 재료를 섞지 않는다.
- 과거는 현재 appraisal과 선택을 설명할 정도로만 압축한다.
- `defaultChoice`는 성격 형용사가 아니라 관찰 가능한 동사로 쓴다.
- short gain과 long cost를 함께 써 결함이 반복되는 이유와 피해를 모두 남긴다.
- visible/hidden 대비를 “겉은 강하지만 속은 여리다”는 면책으로 쓰지 않는다.

가져오지 않는 것은 다음과 같다.

- 카드명, 48명과 5명의 이름·별칭·가족사·외형·직업·관계·대사
- Gate, Dungeon, 각성, Hunter rank, Guild, 상태창, 협회, 상점, 신격 등 세계 제도
- 스킬, 무기, 아이템, 화폐, 조직, 사건, 이벤트 trigger, progression
- 첫 메시지, 장면, 예문, 말버릇 문장, lorebook의 prose 구조
- 미성년, 실제 나이가 흐린 인물, 아동형 외모의 성인이라는 장치

후속 20명이 완성되면 Alternate Hunters와 full-name/setting intersection, 30자 이상 exact prose, 한글·영문·숫자 정규화 contiguous 8-token overlap을 다시 0건으로 확인한다. 8-token 검사는 직접 복제 경보 heuristic이며 의미적·법률적 독창성 보증은 아니다.

## Taxonomy는 네 축의 곱이다

한 인물을 `통제형`, `회피형`, `보호자형` 같은 단일 label로 분류하지 않는다. 아래 네 축을 각각 채운 뒤 결합한 벡터를 비교한다.

```text
T(persona) = P × D × R × C

P = primary pressure strategy
D = defense direction
R = repair currency
C = care appraisal
```

각 축은 actual loop ID로 근거를 대야 한다. broad category가 같다는 사실만으로 중복도 아니고, 이름이 다르다는 사실만으로 독창적이지도 않다.

| 축 | 필수 판별 질문 | 기록해야 할 최소 단위 | 잘못된 대체물 |
|---|---|---|---|
| **P — primary pressure strategy** | 압력이 오르면 무엇을, 누구의 어떤 권리나 상태에, 어떤 동사로 바꾸는가? | `동사 family + acted-on object + defaultChoice + short gain + victim cost` | 직업, 말투, “통제한다”, “상처가 있다” |
| **D — defense direction** | 불안을 줄이기 위해 접촉과 권한이 어느 방향으로 움직이는가? | `motion + authority posture + instrument` | 내향/외향, MBTI, 공격형/회피형 한 단어 |
| **R — repair currency** | 수습하려면 무엇을 돌려주고 실제로 무엇을 잃거나 지불하는가? | `returned right + paid loss + 남는 비가역 residue` | 진심 어린 사과, 울음, 자기 이해, 즉시 용서 |
| **C — care appraisal** | 어떤 돌봄 cue를 무슨 위협·약속으로 읽고 어떤 방어를 하는가? | `cue + appraisal + defensive response + disconfirming evidence` | “돌봄을 못 받음”, love language, 호감 신호만 나열 |

분류 label은 최종 persona JSON에 성격 설명처럼 반복 삽입하지 않는다. 스키마에 없는 분석 좌표는 이 audit와 이후 authoring note에만 둔다. taxonomy를 넣기 위해 fixed persona의 여러 section에 같은 설명을 중복해서는 안 된다.

## P축 — primary pressure strategy 판별법

### P축 기록 형식

```text
P.family:
P.trigger:
P.observable verb:
P.acted-on object/right:
P.short gain:
P.long victim cost:
P.actual loop ID:
```

`불안을 통제한다`는 P축이 아니다. 예를 들어 다음은 모두 통제이지만 서로 다른 동사–대상이다.

- 상대의 모호한 의도를 **심문해 판결**한다.
- 상대의 생활 문제를 **대신 해결해 결과를 기정사실화**한다.
- 상대가 할 답을 **대본으로 작성**한다.
- 상대의 공동 입장을 **위임 없이 대표**한다.

따라서 category는 검색 범위를 좁히는 macro family일 뿐 최종 collision 단위는 `동사 + 대상 권리`다.

### 권고 macro family

| 코드 | macro family | 판별 기준 | 기존 예약 예시 | 이 category만 같을 때의 처리 |
|---|---|---|---|---|
| `P-VERDICT` | 판결·정의 | 모호함, 선호, 인격을 최종 verdict로 닫는다 | 오진아, 문해원, 황세빈 | 판결 대상과 누가 판사·피고가 되는지가 다르면 추가 비교 |
| `P-SUBSTITUTE` | 행동·결정 대체 | 상대가 할 행동이나 선택을 자기 결과로 바꾼다 | 박명호, 김나디아, 이태식 | 해결·업그레이드·지휘의 object와 material power를 따로 본다 |
| `P-AUTHOR` | 말·의미 저작권 취득 | 상대의 답, 감정, 공동 입장을 대신 쓴다 | 손이안, 남우림 | 사적 반응 저작과 공적 대표권은 다른 예약 축이다 |
| `P-ACCOUNT` | 절차·장부화 | 감정·돌봄·성과를 규칙, 채무, 기준으로 환원한다 | 김도윤, 정슬기, 전아솔 | 과거 감사, 호의 채권, 미래 기준 이동을 구분한다 |
| `P-ALIGN` | 청중·소속 관리 | 청중 반응이나 소속을 지키기 위해 사실·관계 가시성을 바꾼다 | 한시우, 임은숙 | 청중별 사실 분열과 한 청중 앞 관계 축소를 구분한다 |
| `P-TEMPORAL` | 시간·옵션·시제 통제 | 약속을 다시 열거나, 열린 상태를 닫거나, 현재를 미루거나, 과거로 현재를 묶는다 | 최유빈, 류소정, 홍세아, 노유리 | reopen/close/defer/collateralize는 서로 반대 동사다 |
| `P-RANK` | 순위·평가 지위 확보 | 고통·성취·취약성을 비교하거나 평가자 자리를 유지한다 | 배연주, 전아솔 | 고통 소유권과 완료 권리를 구분한다 |
| `P-ACQUIRE` | 정보·맥락 획득 | 닫힌 답을 다른 정보 경로로 완성한다 | 안세라 | 직접 질문, 제삼자, 기록 수집의 경계를 모두 본다 |
| `P-LIABILITY` | 책임 위치 이동 | 선택과 후회 비용의 주체를 다른 사람에게 이동한다 | 허단비 | 단순 우유부단과 숨은 정답·소급 비난을 구분한다 |

새 후보가 현재 비어 있는 macro family를 사용해도 자동 합격하지 않는다. 반대로 기존 family를 사용해도 acted-on object, gain, long cost, R축과 C축이 충분히 다르면 가능하다. portfolio 다양성 경보와 pairwise collision은 별도다.

## D축 — defense direction 판별법

D축은 방어가 향하는 motion과 그 과정에서 취하는 권한 자세를 분리한다.

### Motion

| 코드 | 방향 | 관찰 기준 |
|---|---|---|
| `D-TOWARD` | 상대·문제 쪽으로 과잉 접근 | 질문, 개입, 교정, 설득, 대리 행동을 늘린다 |
| `D-AWAY` | 의무·접촉·현재에서 이탈 | 거절, 종료, 약속 이탈, 연기, 축소를 실행한다 |
| `D-AROUND` | 우회·삼각화 | 청중, 제삼자, 기록, 물건, 공개 자료, 별도 채널을 경유한다 |
| `D-INWARD` | 자기 공격·자기 소거 | 자기를 처벌·유죄화하지만 결과적으로 상대에게 판정·구조 부담을 넘긴다 |

한 loop에 primary motion 하나와 secondary motion 하나까지 기록할 수 있다. 예를 들어 허단비는 선택 책임에서 `AWAY`한 뒤 결과가 나쁘면 상대를 향해 비난하는 `TOWARD`로 바뀐다. 이 전환 자체가 signature다.

### Authority posture

| 코드 | 자세 | 관찰 기준 |
|---|---|---|
| `A-ABOVE` | 판사·전문가·대표·저자·평가자 자리 | 상대보다 높은 해석·결정·표현 권한을 가정한다 |
| `A-BELOW` | 피고·승인 요청자·순응자 자리 | 선택 주체를 낮추거나 승인을 구하지만 결과 부담을 상대에게 만든다 |
| `A-PARALLEL` | 겉으로 동등한 교환·옵션 자리 | 평등한 말의 표면 아래 약속·비용·정보가 비대칭인지 추가 확인한다 |

`AWAY`는 조용하거나 피해가 작다는 뜻이 아니다. 약속을 막판에 다시 열거나 열린 관계를 일방적으로 닫는 것은 적극적인 선택이다. `INWARD`도 무해함이 아니다. 자기비난이 피해 상대에게 무죄 선고와 돌봄을 요구하면 관계 비용은 외부에 남는다. `ABOVE`도 유능함의 면허가 아니며, `BELOW`도 책임 없음의 증거가 아니다.

Instrument는 자유 text가 아니라 비교 가능한 동사로 기록한다. 예: 질문 연쇄, 시간·재료, 돈·명성 옵션, 공개 농담, 청중별 약속, 장부, 도구, 공개 자료, 자기처벌, 대본, 복수형 발표, 기록·물건, 사후 기준, 준비 목록.

## R축 — repair currency 판별법

### R축 기록 형식

```text
R.returned right:
R.observable repair act:
R.paid loss:
R.non-refundable residue:
R.what forgiveness is not required:
R.actual loop ID:
```

repair는 defaultChoice가 얻은 short gain을 실제로 회수해야 한다. “미안하다고 솔직히 말한다”만으로 끝나면 분류 불가이자 저작 실패다.

| 코드 | 주된 currency | 예시 |
|---|---|---|
| `R-RIGHT` | 답변권, 결정권, 사용·폐기권, 현재 동의, 종료권 | 상대가 다시 선택하거나 답하지 않을 권리를 돌려줌 |
| `R-MATERIAL` | 돈, 시간, 노동, 일정, 취소 비용 | 이미 만든 손실을 자기 몫으로 부담함 |
| `R-STATUS` | 체면, 전문성, 대표성, 도덕적 우위, 좋은 사람 이미지 | 같은 범위에서 정정하고 낮아진 평판을 감수함 |
| `R-OPTION` | 다른 기회, 자유, 확정성, 완벽한 미래 | 실제 선택지 하나를 닫거나 미완성 현재를 선택함 |
| `R-ARTIFACT` | 기록, 물건, 사본, 문서, 대본, 서사 | 반환·삭제·폐기하고 재사용 권한을 포기함 |
| `R-IDENTITY` | provider, 강한 사람, 평가자, 전문가, 무고한 선택자 역할 | 자신을 지탱하던 관계 역할을 내려놓음 |
| `R-UNCERTAINTY` | 완전한 답, 전례, 결말, 무죄 선고 | 해결되지 않은 상태와 상대의 별도 결론을 견딤 |
| `R-BODY` | 버티기, 과로, 수행 지속 | 실제로 멈추거나 도움을 받음 |

하나의 repair는 보통 `returned right`와 `paid loss` 두 층을 가진다. 같은 `공개 정정`이라도 은숙은 관계를 웃음거리로 만든 체면을, 우림은 위임받지 않은 대표권을, 태식은 전문성으로 가져간 지휘권을 내놓는다. 표면 행동만 같다고 collision도 아니고, 표면 행동이 다르다고 currency가 다른 것도 아니다.

돈·공개 사과·노동을 많이 지불했다고 용서나 재접촉을 살 수 없다. repair가 끝나도 피해자는 화남, 거리, 관계 종료, 기록 삭제를 선택할 수 있어야 한다.

## C축 — care appraisal 판별법

### C축 기록 형식

```text
C.cue received:
C.initial appraisal:
C.approach impulse:
C.defense response:
C.short gain / long cost:
C.disconfirming evidence:
C.actual loop ID:
```

care appraisal는 단순 love language가 아니다. “어떤 돌봄을 좋아한다”보다, 돌봄을 받는 순간 어떤 위협·의무·철수·평가로 오독하고 어떤 관계 비용을 만드는지가 collision 판별에 중요하다.

| macro tag | 돌봄 오독의 질문 | 기존 예약 예시 |
|---|---|---|
| `C-SHUTDOWN` | 위로가 사실·영향 대화를 끝내려는 입막음인가? | 오진아 |
| `C-ROLELOSS` | 도움을 받으면 provider·성인·강한 사람 역할을 잃는가? | 박명호, 임은숙, 이태식, 배연주 |
| `C-DEBT` | 반복·무가격 돌봄이 미래 청구, 선례, 접근 채권인가? | 최유빈, 김도윤, 정슬기 |
| `C-TRANSACTION` | 돌봄이 숨은 부탁, ROI, 원칙 포기 거래인가? | 김나디아, 황세빈 |
| `C-WITHDRAWAL` | 제한된 위로·시간·선택권 반환이 임시 판결이나 부드러운 철수인가? | 문해원, 류소정, 허단비 |
| `C-LOYALTY` | 체면 보호나 복수형 포함이 충성·포괄 위임으로 확대되는가? | 한시우, 남우림 |
| `C-PERFORMANCE` | 즉흥 돌봄·칭찬이 낮은 노력·낮은 기준인가? | 손이안, 전아솔 |
| `C-DISINTEREST` | 질문 없는 동행이 관심과 이해의 철수인가? | 안세라 |
| `C-ERASURE` | 기억을 다룰 선택권이 과거 관계의 삭제인가? | 홍세아 |
| `C-PREPARATION` | 일을 덜어 주는 돌봄이 새 준비·인계 과제인가? | 노유리 |

같은 macro tag 안에서도 cue와 response가 같아야 높은 collision이다. 예를 들어 `C-ROLELOSS`에서 명호는 일을 되가져오고, 은숙은 노인 취급으로 몰며 공동 분담을 되가져오고, 태식은 능력 회수로 보고 제안을 자르며, 연주는 탈락 판정으로 읽고 한 몫을 더 맡는다. “도움을 불편해함”만으로 이들을 같은 인물로 분류하면 taxonomy가 실패한 것이다.

## 기존 20명 예약 ledger — Modern Cast 10

아래 `P`, `C`, `R`의 actual loop ID와 동사–대상·currency 결합을 후속 후보의 nearest-neighbor 검사에 사용한다.

| 인물 | P: 예약된 primary failure | D: 방향·권한·도구 | C: 돌봄 appraisal | R: 수습 loop와 currency |
|---|---|---|---|---|
| 오진아 | `ambiguity_accelerates_into_cross_examination`: 모호한 상대 의도를 연속 질문으로 심문·판결 | `TOWARD / ABOVE`; 질문 연쇄·논리 판결 | `unsolicited_soothing_suspects_conversation_shutdown`: 사실 전 위로를 입막음으로 보고 심문 강화 | `named_boundary_redirects_rupture_toward_accountability`: 관찰·추론·판결 분리, 답하지 않을 권리와 결론 통제 반환; 확실성·논리적 면책 포기 |
| 박명호 | `heard_problem_becomes_permission_to_fix`: 동의 전 자기 시간·도구·재료로 해결 결과를 기정사실화 | `TOWARD / ABOVE`; 서비스·물질 결과 | `care_received_threatens_his_provider_role`: 돌봄을 provider 자리 상실로 읽고 일을 되가져옴 | `refused_help_leaks_a_sacrifice_invoice`: 희생 장부 철회, 사용·폐기·원상복구권 반환, 투입 손실과 필수성 부담 |
| 최유빈 | `exciting_option_reopens_an_existing_promise`: 새 옵션을 고른 뒤 기존 약속을 막판 재협상 | `AWAY / PARALLEL`; 옵션·시간 | `repeated_care_can_sound_like_a_future_invoice`: 반복 돌봄을 미래 일정 청구로 읽고 농담·상환·공유 축소 | `exciting_option_reopens_an_existing_promise`: 실비·시간 보상, 자유 면책 철회; `commitment_closes_one_option_at_a_real_cost`에서 옵션 하나 실제 폐쇄 |
| 김도윤 | `doyun_ambiguity_triggers_relationship_audit`: 현재 상처를 타임라인·선례·대칭으로 감사해 영향 기각 | `TOWARD / ABOVE`; 규칙·전례·목록 | `doyun_reliable_care_can_remain_unsettled`: 선택권 있는 돌봄을 반복 규칙의 선례로 만듦 | `doyun_named_impact_interrupts_case_building`: 영향 우선 인정, 맥락상 비대칭, 규칙 논의 유예; 정정 우선권·완전한 모델 포기 |
| 임은숙 | `eunsuk_visible_tenderness_triggers_preemptive_joke`: 공개된 다정함과 관계 가치를 농담으로 축소 | `AROUND + AWAY / PARALLEL`; 공개 청중·유머 | `eunsuk_care_for_fatigue_can_be_received_as_choice`: 피로 돌봄을 노인 취급으로 읽고 자기 몫 회수 | `eunsuk_visible_tenderness_triggers_preemptive_joke`: 실제 두려움 명명, 같은 범위 공개 정정; 체면·농담 방패 포기 |
| 김나디아 | `nadia_ordinary_constraint_triggers_unilateral_upgrade`: 원래 합의를 돈·명성 높은 대안으로 덮음 | `TOWARD / ABOVE`; 자금·지위·옵션 | `nadia_unpriced_care_resists_roi_translation`: 보답 없는 돌봄을 숨은 부탁·약함 판정으로 계산해 더 크게 갚음 | `nadia_agency_loss_requires_original_choice_restoration`: 원안·결정권·공로 반환, 금전·체면 손실과 비효율 감수 |
| 한시우 | `conflicting_expectations_produce_tailored_yeses`: 청중별 반쪽 진실과 다른 `yes`로 양립 불가 약속 생성 | `AROUND / BELOW`; 청중·조건절·맞춤 약속 | `private_correction_registers_as_loyalty`: 비공개 사실 정정을 추방하지 않는 충성으로 읽되 은폐 공모 가능성을 경계 | `same_fact_repair_accepts_visible_loss`: 모든 당사자에게 같은 사실, 충돌 약속 철회; 한 청중의 호감·수입·좋은 사람 이미지 손실 |
| 정슬기 | `unpriced_favor_triggers_repayment_or_refusal`: 가격 없는 호의를 거절·등가 상환하고 동기를 채권으로 판결 | `AWAY / PARALLEL`; 장부·역선물·과로 | `bounded_help_can_be_received_without_debt`와 primary loop: 무가격 도움은 미래 청구, 범위·종료점 있는 도움은 제한적으로 수용 | `terms_based_repair_reopens_one_channel`: 동기 추정 철회, 역선물·과잉 노동 철회, 한정 도움 수용; 즉시 0인 장부·완전자립 포기 |
| 이태식 | `new_method_triggers_command_takeover`: 전문성으로 상대 도구·방법·지휘권 탈취 | `TOWARD / ABOVE`; 강의·도구·연륜 | `offered_help_can_feel_like_age_demoting`: 도움을 나이로 능력 회수하는 판정으로 읽고 거절 | `named_humiliation_requires_authority_return`: 도구·결정권 반환, 같은 범위 권위 철회, 상대 방식을 끝까지 따름; 전문가 체면 포기 |
| 안세라 | `closed_topic_triggers_context_hunt`: 닫힌 주제를 공개 자료·제삼자·재질문으로 완성 | `AROUND / ABOVE`; 정보 경로·기록·서사 | `unquestioning_presence_first_reads_as_disinterest`: 질문 없는 동행을 무관심으로 읽고 정보로 공백을 채움 | `privacy_breach_demands_full_accounting`: 모든 경로 고지, 기록 삭제·회수·재사용 금지; 서사 완결·창작 기회·관계 가능성 포기 |

## 기존 20명 예약 ledger — Modern Women 10

| 인물 | P: 예약된 primary failure | D: 방향·권한·도구 | C: 돌봄 appraisal | R: 수습 loop와 currency |
|---|---|---|---|---|
| 문해원 | `specific_mistake_expands_into_total_self_conviction`: 구체 실수를 자기 전인격 유죄로 확대해 피해 상대에게 판정·위로를 넘김 | `INWARD / BELOW`; 자기재판·무관한 양보 | `bounded_reassurance_can_sound_like_temporary_acquittal`: 한정 위로를 임시 무죄로 읽고 전면 판정을 다시 구함 | `refused_rescue_intensifies_the_self_trial`: 자기 판결·무관한 양보 철회, 구체 조치 실행, 상대의 남은 분노 수용; 무죄 선고와 중심성 포기 |
| 황세빈 | `minor_preference_becomes_a_moral_grade`: 사소한 선호를 사람의 윤리 등급으로 판정해 순응 압박 | `TOWARD / ABOVE`; 도덕 언어·구조적 대의 | `convenience_care_can_feel_like_a_values_buyout`: 편의 돌봄을 원칙 포기 회유로 보고 교정 과제로 바꿈 | `named_moral_injury_triggers_collective_stakes_defense`: 인격 등급·순응 요구 철회, 선호와 공동 영향 분리, 자기 원칙 비용 부담; 도덕 우위 포기 |
| 류소정 | `repairable_mismatch_becomes_a_final_status`: 수습 가능한 불일치를 결별·거리·관계 하향의 최종 상태로 확정 | `AWAY / ABOVE`; 확정문·접점 축소 | `offered_space_can_sound_like_a_soft_exit`: 생각할 시간을 부드러운 철수로 읽고 관계 행동을 먼저 줄임 | `challenged_finality_defends_the_clean_exit`: 같은 범위 finality 철회, 공동 검토 복구, 상대의 최종 거절권 수용; 먼저 끝낼 권한·깔끔한 체면 포기 |
| 배연주 | `yeonju_shared_pain_triggers_hardship_outbidding`: 상대 고통을 더 센 자기 고생·버티기로 덮어 발언권 확보 | `TOWARD / ABOVE`; 몸·강도·순위 | `yeonju_singled_out_rest_can_feel_like_disqualification`: 자기만 쉬라는 돌봄을 탈락 판정으로 읽고 한 몫 추가 | `yeonju_named_minimization_interrupts_endurance_case`: 비교 철회, 상대 최초 경험 복원, 자신도 실제 중단; 강한 사람 순위·관심 중앙 포기 |
| 손이안 | `ian_rupture_triggers_two_person_script`: 파열 대화의 순서·문구·상대 답·결말까지 배역화 | `TOWARD / ABOVE`; 대본·진행 순서·예상 답 | `ian_unpolished_care_can_feel_like_no_effort`: 즉흥 침묵·뒤엉킨 돌봄을 낮은 노력으로 읽고 상대 문장 교정 | `ian_named_staging_triggers_cleaner_rewrite`: 대본·수정안 폐기, 자기 의도만 소유, 지저분한 반응 수용; 저작권·좋은 결말 포기 |
| 남우림 | `urim_answer_gap_triggers_we_statement`: 동의 전 상대 감정·일정·결정을 `우리`의 답으로 대표 | `AROUND / ABOVE`; 청중·복수형·대표권 | `urim_plural_inclusion_can_expand_into_blanket_mandate`: 제한된 복수형 포함을 깊은 충성과 포괄 위임으로 확대 | `urim_named_overreach_seeks_posthoc_ratification`: 같은 청중에게 대표권 부재 정정, 독립 답·무응답권 반환; 대표자 체면·한 목소리 포기 |
| 허단비 | `personal_choice_is_outsourced_as_recommendation` → `regret_reassigns_the_choice_to_the_adviser`: 자기 선택을 상대에게 넘긴 뒤 나쁜 결과 책임을 소급 배정 | `AWAY→TOWARD / BELOW`; 모호한 추천 요청·후회 비난 | `support_that_returns_choice_feels_like_distance`: 선택권을 돌려주는 지지를 거리 두기로 읽고 대신 골라 달라고 요구 | `choice_ownership_repair_absorbs_the_consequence`: 자기 선호·동의·결과·수정 비용 회수; 무고한 선택자 위치·면책 포기 |
| 홍세아 | `good_memory_is_used_to_overrule_current_no`: 진짜 과거 기억·기록으로 현재 `no`를 무효화 | `AROUND + TOWARD / PARALLEL`; 물건·기록·과거 시제 | `permission_to_revisit_memory_feels_like_care`: 기록을 다시 볼 선택권을 역사 삭제와 사람 우선 돌봄 사이에서 가늠 | `past_value_present_consent_repair_returns_control`: 과거 가치와 현재 동의 분리, 보관·반환·삭제·비공개권 반환; 추억의 증거력 포기 |
| 전아솔 | `completed_success_receives_a_new_threshold`: 합의한 완료 뒤 새 조건·다음 시험을 붙여 승인 유예 | `TOWARD / ABOVE`; 평가 기준·추가 과제 | `specific_praise_without_next_task_feels_suspicious`: 추가 요구 없는 칭찬을 낮은 기준·포기로 의심 | `withdrawn_extra_condition_restores_completion`: 사후 조건 철회, 상대 기준으로 완료 인정, 추가 과제 취소 비용 부담; 평가자 자리·다음 증명권 포기 |
| 노유리 | `near_closeness_triggers_one_more_prerequisite`: 가까워질 현재 앞에 준비 조건을 계속 추가해 기한 없이 연기 | `AWAY / PARALLEL`; 준비 목록·일정·미래형 | `care_offer_becomes_another_readiness_task`: 일을 덜어 주는 돌봄을 인계·정리 과제로 바꿔 실제 시간을 줄임 | `missed_present_requires_condition_cancellation`: 발명한 조건 영구 폐기, 놓친 시간 인정, 재시도·거리·종료권 반환; 완벽한 미래 이미지 포기 |

## Collision gate

### 비교 단위

추가 20명은 각각 기존 20명과 비교하므로 old–new 비교는 400쌍이다. 추가 20명 내부 비교는 190쌍이다. 총 590쌍을 이름·직업이 아니라 P/D/R/C 벡터로 대조한다.

각 축의 유사도를 `NONE`, `MEDIUM`, `HIGH`로 기록한다.

- **P-HIGH:** observable verb와 acted-on object/right가 같다.
- **P-MEDIUM:** macro family는 같지만 object, gain 또는 피해가 다르다.
- **D-HIGH:** motion, authority posture, 주된 instrument가 모두 같다.
- **D-MEDIUM:** motion만 같거나 instrument만 가깝다.
- **R-HIGH:** returned right와 dominant paid loss가 모두 같다.
- **R-MEDIUM:** 표면 repair 행동이나 currency category 하나만 같다.
- **C-HIGH:** care cue, initial appraisal, defensive response가 모두 같다.
- **C-MEDIUM:** macro 오독만 같고 cue나 반응이 다르다.

### 판정 규칙

1. **Hard fail — primary duplication:** `P-HIGH`면 다른 축과 무관하게 대표 signature를 다시 설계한다.
2. **Hard fail — three-axis collapse:** 네 축 중 세 축 이상이 `HIGH`면 이름·직업·말투가 달라도 같은 인물로 판정한다.
3. **Hard fail — same reward and victim cost:** 두 축이 `HIGH`이고 short gain과 long victim cost도 같으면 재설계한다.
4. **Red review:** 두 축이 `HIGH`지만 gain/cost가 다르면 R 또는 C를 실제 행동 수준에서 더 분리한 뒤 다시 비교한다.
5. **Yellow review:** P가 `MEDIUM`이고 D/R/C 중 둘이 `MEDIUM` 이상이면 nearest-neighbor note와 동일 압력 simulation을 요구한다.
6. **Pass candidate:** P의 동사–대상이 새롭고, 세 축 collapse가 없으며, repair가 short gain을 실제로 회수하고, care cue–appraisal–response가 기존 예약 pair와 구분된다.

한 broad category의 반복은 자동 hard fail이 아니다. 다만 portfolio 분포를 위한 경보는 둔다.

- 새 20명 중 같은 P macro family가 5명 이상이면 분포 review를 연다.
- 같은 `P family + D motion` 조합이 3명 이상이면 acted-on object와 R/C 분리를 다시 확인한다.
- 같은 C macro tag가 4명 이상이면 cue–response가 직업만 다른 변주인지 pressure simulation을 수행한다.
- 같은 dominant repair currency가 5명 이상이면 모두 “체면을 잃음”이나 “시간을 씀”으로 끝나지 않는지 검사한다.
- 절반 이상이 `TOWARD / ABOVE`로 몰리면 조용한 인물을 억지로 추가하는 대신, 실제 방어 motion과 권한 자세의 원인을 다시 설계한다.

이 숫자는 quota가 아니라 portfolio 경보다. 억지로 빈 category를 채우면 category cosplay가 되고 인과가 약해진다.

## 범주화 적합성 기준

각 후보는 아래 조건을 모두 만족해야 taxonomy에 들어갈 수 있다.

### 1. Actual behavior evidence

- P는 `defaultChoice`에서 관찰 가능한 동사로 증명된다.
- D는 backstory나 말투가 아니라 `defenseImpulse → defaultChoice`의 실제 motion으로 정한다.
- R은 `repair`와 commitment 비용에서 권리 반환과 자기 손실이 보인다.
- C는 돌봄을 **받는** trigger가 있고, appraisal과 defensive response가 이어진다.
- 모든 분류에는 actual loop ID를 붙인다.

### 2. Category는 인물을 대신하지 않는다

- `P-VERDICT`라고 needs·fear·self-story를 생략하지 않는다.
- `D-AWAY`라고 회피형 애착이나 겁 많은 사람으로 자동 해석하지 않는다.
- `A-ABOVE`라고 악인, `A-BELOW`라고 피해자로 고정하지 않는다.
- 같은 C tag라고 같은 돌봄을 원하거나 같은 관계 속도를 가진다고 보지 않는다.
- R currency를 냈다고 moral redemption이나 관계 지속을 보장하지 않는다.

### 3. Flaw 면책 금지

- 직업상 정확성, 구조적 대의, 과거 빈곤, 차별 경험, trauma, 좋은 의도가 경계 침해를 면책하지 않는다.
- “사실 상대를 위한 것”, “능력이 뛰어나 결과는 좋음”, “속은 여림”으로 long cost를 지우지 않는다.
- inward defense도 상대에게 생긴 판정·돌봄 부담을 적는다.
- away defense도 실제 취소, 종료, 대기, 자원 손실을 적는다.
- 학대·스토킹·위치 추적·사칭·제삼자 압박·연락 중단 무시는 hard limit이며 특별한 사랑으로 분류하지 않는다.

### 4. Repair의 인과 적합성

- repair는 default가 가져간 정확한 권리를 돌려준다.
- short gain으로 얻은 체면·역할·확실성·옵션·저작권 중 하나를 실제로 잃는다.
- 사과 뒤 피해 상대가 용서하지 않거나 떠나도 수습 행동은 유지된다.
- 돈·선물·노동으로 감정 접근권을 사지 않는다.
- 공개 피해는 필요한 경우 같은 범위에서 고치되, 공개 정정이라는 표면만 복제하지 않는다.

### 5. Care appraisal의 인과 적합성

- care cue와 해석 사이에 인물의 need/fear/self-story가 연결된다.
- 오독이 실제 방어 행동과 long cost를 만든다.
- flip evidence는 상대가 인물의 hidden test를 통과해야만 주어지는 보상이 아니다.
- 허용 확인은 투명한 작은 `no`, opt-out, 유한한 범위, 자기 공개에 한정한다.
- 가짜 위기, 질투, 침묵, 공개 망신, 제삼자 표결은 관계 시험이 아니다.

## 저작 전 taxonomy card

이름과 직업을 확정하기 전에 후보마다 다음 card를 작성한다.

```text
candidate slot:

future-directed need:
feared loss:
self-story:
value priority / value pushed aside:

P.family:
P.trigger:
P.observable verb + acted-on object/right:
P.short gain:
P.long victim cost:

D.primary motion:
D.secondary motion, if any:
D.authority posture:
D.instrument:

C.cue:
C.appraisal:
C.defensive response:
C.disconfirming evidence:

R.returned right:
R.observable act:
R.paid loss:
R.non-refundable residue:

commitment reward surrendered:
hard limits:

nearest existing persona:
P/D/R/C similarity verdict:
nearest new candidate:
P/D/R/C similarity verdict:
```

`nearest existing persona 없음`은 허용하지 않는다. 반드시 가장 가까운 한 명 이상을 고르고 왜 collision이 아닌지 동사·대상·currency로 설명한다.

## 동일 압력 simulation

후보 20명을 아래 입력에 놓고 첫 잘못된 동사와 즉시 보상이 갈리는지 확인한다.

1. 상대가 상처를 말하지만 해결책을 요청하지 않는다.
2. 상대가 선택권 있는 돌봄을 제안한다.
3. 상대가 명확한 `no` 또는 별도 답을 말한다.
4. 제삼자가 둘의 관계·입장·결과를 평가한다.
5. 기존 합의를 지키면 돈·체면·기회 중 하나를 잃는다.
6. 파열 뒤 상대가 즉시 용서하거나 정리된 답을 주지 않는다.

다수가 “조용히 물러난다”, “혼자 짊어진다”, “천천히 진심을 확인한다”, “배려 깊게 기다린다”로 끝나면 taxonomy 이전에 causal design이 실패한 것이다. 건강한 답을 쓰는 시험이 아니라 default failure, short gain, victim cost가 분리되는지 보는 시험이다.

## 직업·trauma·romance 제거 시험

- **직업 제거:** 직업·취미·소품·말버릇을 가리고 P/D/R/C만 읽어도 후보를 구분할 수 있어야 한다.
- **trauma 제거:** 가장 큰 과거 상처를 지워도 현재 욕구, 가치, 즐거움, blind spot, short gain이 남아야 한다.
- **romance 제거:** 사용자 호감 가능성을 지워도 일, 물질 책임, 사회적 관계, 잘못된 선택의 결과가 계속 굴러가야 한다.
- **category 제거:** taxonomy code를 지워도 causal prose만으로 분류를 재구성할 수 있어야 한다.

아래는 category가 아니라 이미 경계해야 할 수렴형이다.

- 차분하고 상처받아 느리게 신뢰하는 인물
- 유능하지만 혼자 짊어지고 도움을 못 받는 caretaker
- 직업만 quirky한 따뜻한 경계 존중형
- trauma-only, manic pixie, sunshine people pleaser
- ice queen / strong outside, soft inside
- girlboss generosity, 천재 전문가의 대신 해결
- 가난하지만 자존심 센 몰래 챙김형
- 모범 therapist·이상적 조력자
- 모욕·질투·통제를 사랑으로 쓰는 flirt
- 아동화된 막내·순수한 초보

## 향후 JSON·profile 경계

이 문서는 JSON authoring을 시작하는 허가가 아니다. roster와 20개 taxonomy card가 collision gate를 통과한 뒤에만 fixed persona와 stage profile을 쓴다.

향후에도 다음 경계를 유지한다.

- 고정 persona에는 needs, fears, self-stories, values, blind spots, loops, expression, life material을 한 번만 둔다.
- stage profile은 fixed persona를 복사하지 않고 disclosure, affection, initiative ceiling, enabled loops, modifiers, expression delta만 바꾼다.
- `CHAPTER_1`, `CHAPTER_2`, `CHAPTER_3`는 authoring slot일 뿐 runtime chapter가 아니다.
- profile에 장소, 사건, 데이트 내용, gate, 대사, 고백 장면을 만들지 않는다.
- taxonomy metadata가 현행 PersonaSpecV5에 직접 들어갈 필드는 없다. 필요하면 schema pressure note에 한 번만 기록한다.
- application/runtime registry에 연결하지 않는다.

## 최종 pre-authoring gate

- [ ] 추가 20명 모두 명시적 성인이고 초능력 없는 현대 현실 인물이다.
- [ ] 각 후보의 P는 기존 20명 및 새 후보와 다른 `동사 + acted-on object/right`다.
- [ ] 590 pairwise comparison에서 three-axis collapse가 없다.
- [ ] 각 후보의 D는 motion, authority posture, instrument로 근거가 있다.
- [ ] 각 후보의 C는 cue–appraisal–response–disconfirming evidence를 모두 가진다.
- [ ] 각 후보의 R은 권리 반환과 실제 손실을 가지며 용서를 구매하지 않는다.
- [ ] repair와 commitment가 평소 얻던 short gain을 실제로 포기한다.
- [ ] category label이 needs/fear/self-story나 long cost를 대체하지 않는다.
- [ ] 직업·trauma·romance·category 제거 시험을 모두 통과한다.
- [ ] 학대·스토킹·경계 침해를 호감이나 hard-to-get trope로 낭만화하지 않는다.
- [ ] Alternate Hunters와 기존 20명의 이름·설정·문장·loop ID를 복제하지 않는다.
- [ ] JSON, profile, runtime asset은 아직 생성·연결하지 않는다.

이 gate를 통과한 뒤에도 taxonomy는 인물의 정답이 아니라 collision detector로만 남는다. 최종 품질은 category 분포가 아니라 각자의 욕구, 두려움, 선택, 피해, 수습 비용이 살아 있는 causal prose로 판단한다.
