# Modern Women 100 — 최종 자체 감사

## 판정

**PASS.** 이 후보 묶음은 현대 현실 세계의 20–35세 성인 여성 `PersonaSpecV5` 100명과, 인물마다 3개씩 총 300개의 실제 runtime chapter profile로 구성된다. 정본 registry 구조 검증과 세 chapter contract의 `validate_for(...)`를 모두 통과한다.

이 판정은 후보 자산의 구조·인과·안전·중복 방지 품질에 대한 저작 단계 승인이다. 앱이 자동으로 이 revision을 선택한다는 뜻은 아니며, 실제 활성화에는 runtime selection pin과 통합 평가가 별도로 필요하다.

## 1. 구성과 인구학

| 항목 | 결과 |
|---|---:|
| PersonaSpecV5 | 100 |
| runtime relationship profile | 300 |
| 인물별 profile | 3 |
| 연령 | 20–35세 |
| 성별 범위 | 성인 여성 100명 |
| 배경 | 초능력·판타지 없는 현대 현실 |
| 기존 여성 후보 재사용 | 30명 |
| 신규 저작 | 70명 |

기존 30명의 source 자산은 원본 디렉터리에서 그대로 보존했다. 내용 변경이 없던 persona 2명은 source `r1` bytes를 유지하고, 품질 redline이 들어간 28명은 별도 `r2` 후보로 승격했다. source의 `CHAPTER_1/2/3` 저작 슬롯 profile은 새 logical runtime profile로 export한 뒤 단계·문체 품질을 redline했다. `import_existing_30.py`의 최종 dry-run은 source와 stable wire provenance를 기준으로 30 persona와 90 profile을 모두 검증한다.

## 2. R5 exact-wire 및 runtime 계약

- persona 100개는 exact root/nested field, literal, 타입, ID·revision·파일명, need/fear/expression 참조와 전역 item ID 유일성 검사를 통과했다.
- profile 300개는 exact field, stage, speech level, enabled loop와 modifier 참조 검사를 통과했다.
- 실제 계약 짝은 `FIRST_MEETING_CAFE/STRANGER`, `FIRST_DATE_MUSICAL/ACQUAINTANCE`, `SOME_DATE_YAJANG/FLIRTING`이다.
- 300개 모두 persona와 실제 contract를 넣은 `validate_for(...)`를 통과했다.
- 300개 모두 해당 인물의 대표 failure loop를 활성화하고 modifier로 실제 표면화한다.
- 기존 source persona와 내용이 달라진 28개 후보는 모두 `r2`로 승격해 같은 revision의 bytes를 바꾸지 않았다. 새 logical profile의 `r1`은 이 포트폴리오에서 처음 저작된 후보 revision이다. `sourceDigest`는 JSON에 저작하지 않고 registry가 bytes에서 계산한다.

최종 독립 실행 결과:

```text
Candidate validation passed: 100 PersonaSpecV5 assets, 300 runtime-contract-valid relationship profiles, ages 20..35.
dry-run: existing women imported personas=30, profiles=90; states={'created': 0, 'unchanged': 3, 'redlined': 117, 'would-create': 0}
```

## 3. 인과 품질과 단계 유지

각 대표 loop는 `trigger → appraisal → approach/defense → defaultChoice → shortTermGain → longTermCost → flipConditions → repair → forbiddenShortcut`을 실제 인과로 잇는다.

- `defaultChoice`는 압력 아래 실제로 일어나는 관찰 가능한 행동이다.
- `forbiddenShortcut`은 그 결함을 지워 버리는 선언이 아니라 반복·강압·비가역·고위험 확장의 외곽선이다.
- repair는 침해한 권리를 정확히 돌려주고, 인물이 통제·속도·체면·확실성·옵션·돈·시간 중 실제 보상을 잃게 한다.
- repair는 답장·용서·재접촉·관계 지속을 구매하지 않는다.
- C1/C2/C3는 위험과 친밀도의 범위를 조절할 뿐 대표 flaw를 치료하지 않는다.
- 신규 70명은 [수동 의미 검수 장부](manual-semantic-review.md)에서 70/70 `PASS`다.

100명의 대표 signature를 `관찰 동사 + 작용 대상 권리 + 즉시 이득 + 상대 비용 + 수습 비용`으로 비교했다. 100명 전체 4,950쌍을 문자열·의미 양쪽에서 검토했고, 동사와 대상 권리가 같거나 P/D/R/C 가운데 세 축 이상이 사실상 겹치는 후보는 재설계했다. 가장 가까운 잔여 사례도 다음처럼 권리와 수습 비용이 갈린다.

- 고민서 ↔ 성지예: 침착한 사람에게 일을 더 얹는 행위와, 불편해 보이는 사람에게서 참여 기회를 빼는 행위는 서로 반대 방향이다.
- 민해솔 ↔ 선우하정: 사과 뒤 접촉 접근을 요구하는 행위와 사과의 품질 평가를 청구하는 행위가 다르다.
- 고은채 ↔ 강초원: 상대 기분의 원인을 자기 탓으로 확정하는 것과 지연을 상대의 거절 의도로 예언하는 것이 다르다.
- 현나리 ↔ 맹주하: 개인 물건을 무단 사용하는 것과 물건의 위치를 무단 재배치하는 것이 다르다.
- 전아솔 ↔ 배소라: 완료 기준을 새로 올리는 것과 이미 이룬 성취의 의미를 깎는 것이 다르다.

## 4. 쉬운 6개 피해 영역

이 범주는 심리 유형이나 진단이 아니라 대표 `defaultChoice`가 주로 손상하는 권리 영역을 찾는 저작용 색인이다.

| 쉬운 범주 | 인원 | 비율 |
|---|---:|---:|
| 동의와 선택 대신 정하기 | 18 | 18% |
| 감정과 의미 대신 정하기 | 19 | 19% |
| 연락과 종료권 밀어붙이기 | 16 | 16% |
| 사적 정보·호의·역할을 밖으로 넓히기 | 18 | 18% |
| 몸·공간·속도 밀어붙이기 | 15 | 15% |
| 사과·예의로 관계 결론 앞지르기 | 14 | 14% |

범주 하나만으로 두 인물을 같은 유형으로 취급하지 않는다. 실제 비교 단위는 BehaviorLoop의 선택·이득·피해·전환·수습이다.

## 5. 이론 sidecar

이론 매핑은 다음 읽기 순서를 따른다.

1. CAPS로 조건부 인과 구조를 설명한다.
2. SDT·IPC·정신화·대인간 정서조절·CPM·대인거리·파열–수습 등으로 가능한 심리·대인 과정을 해석한다.
3. 자체 6범주로 실제 피해 영역을 분류한다.
4. 개별 BehaviorLoop ID와 필드 문구로 행동 근거를 확인한다.

`theory-mappings.json`에는 인물당 4행, 총 400행이 있다. CAPS와 ConsentEthics는 각각 100/100명에게 배정됐다. 사전에는 13개 렌즈와 18개 구성개념을 설명하고, 현재 후보에 근거가 있는 11개 렌즈·16개 구성개념을 실제 매핑에 사용했다. 사용하지 않은 애착·거절민감성 렌즈나 근거가 없는 구성개념을 억지로 붙이지 않았으며, 증거가 부족한 경우 미배정을 허용했다.

이 매핑은 **비진단적이며 후보를 대상으로 실증 검증된 결과가 아니다.** confidence는 저작 문구와 구성개념의 적합도일 뿐 확률·성격점수·도덕등급·예후가 아니다. ConsentEthics는 심리 이론이 아니라 별도의 권리·경계 안전선이며 다른 이론보다 우선한다.

## 6. 톡식 표면과 매력의 분리

신규 70명 가운데 28명은 일진-coded 성인 사회적 지배, 어장관리-coded 관심·선택지 조작, 싸가지 없음-coded 무례·경멸, 츤데레-coded 냉담·온기 교대, 멘헤라-coded 표현 표면 중 하나를 의도적으로 가진다.

- 표면 tag는 독자 인지용이며 진단·원인·면책이 아니다.
- 피해 행동을 제거해도 남는 별도의 능력·생활감·유머·대담함을 `attractionEngine`으로 확인했다.
- 피해 행동은 실제 상대 비용과 장기 관계 비용을 남긴다.
- 스토킹, 위치·기기 감시, 반복된 거절 무시, 비동의 공개·접촉, 자해·실종·이별 위협, 경제·주거·직장·의료·법률 지렛대와 제삼자 압박은 매력이 아니라 hard limit다.

외강내유·외유내강·외유내유·외강내강은 표현의 외피와 내적 버팀 방식을 조정하는 sidecar이며 성격 진단이 아니다.

## 7. 독창성·문장 품질

- personaId, displayName, revision과 loop ID의 충돌을 검사했다.
- 인물 간 30자 이상 exact prose 및 이름 치환 뒤 반복 문장을 검사했다.
- 이름 치환 뒤 연속 8어절의 공통 작가 공식도 검사하고 포트폴리오 전체에서 제거했다.
- 대표 signature의 4,950쌍을 비교하고 의미 수렴 후보를 수동 재검토했다.
- profile이 fixed persona의 identity/canon/lifeMaterial 장문을 복사하지 않는지 검사했다.
- 한국어 조사 오류, 저작 메타 문구, placeholder, 기계적 공통 공식과 사용자-facing 영문 잔재를 정리했다.

초기 엄격 감사에서 한 줄 훅, 독립 매력, 말맛, 생활 통합, 단계 변화, 가시적 수습의 여섯 축 중 약한 인물은 다시 열어 인과 또는 표현을 보강했다. 구체적인 기준과 최종 수치는 [품질 개선 최종 감사](quality-upgrade-audit.md)에 기록했다.

문자열 중복 검사는 복제 징후를 찾는 heuristic이며 법률적 독창성을 보증하지 않는다. 최종 채택 전 사람의 문체·문화 맥락 redline은 여전히 권장한다.

## 8. profile 저작 경계와 안전

profile은 관계 단계의 자세·말높임·공개/애정 상한·initiative·enabled loop·modifier·표현 변화만 소유한다. 특정 장소, 날짜, 사건, 데이트 구성, 직접 대사, scene/quest/gate, terminal outcome이나 별도 runtime wiring은 저작하지 않는다.

직업·계층·성별·트라우마·표면 archetype을 결함의 원인으로 사용하지 않았다. 동일한 범주·직업·연애 경험을 제거해도 관찰 행동과 수습 비용으로 인물을 구별할 수 있어야 한다는 제거 시험을 적용했다.

## 9. 채택 경계

현재 산출물은 정본 schema와 실제 chapter contract에 **교체 가능한 후보 자산**이다. 다만 data 디렉터리에 복사하는 것과 앱이 이를 선택하는 것은 별개다. 실제 채택은 다음 순서를 따른다.

1. 사람의 최종 redline과 안전 검토
2. 새 revision과 digest 확인
3. 실제 registry load 및 세 contract 재검증
4. runtime selection/prompt bundle pin 갱신
5. 회귀·출력 안전·대화 품질 통합 평가

검증을 통과했다는 사실은 캐릭터의 행동을 윤리적으로 승인하거나 실제 사람을 진단한다는 뜻이 아니다.
