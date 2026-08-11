# Modern Women 100 — PersonaSpecV5 authoring portfolio

현대 현실 세계의 성인 여성 100명을 한 디렉터리에서 검토·교체할 수 있게 묶는 R5 candidate bundle이다. 애플리케이션 또는 runtime 코드는 수정하지 않는다.

## 범위

- 기존 `modern-women-10-v1`: 10명
- 기존 `modern-women-20-v1`: 20명
- 이 작업에서 새로 저작하는 인물: 70명
- 합계: 여성 persona 100개
- 각 인물당 relationship profile 3개
- 합계: profile 300개
- 연령: 모두 20–35세
- 세계: 초능력·판타지 없는 현대 현실

혼성 세트인 `modern-cast-10-v1`은 여성 전용 100명 수에 포함하지 않는다. 다만 인과 signature 중복 감사에는 사용한다.

## 최종 디렉터리 계약

```text
modern-women-100-v1/
├── personas/                       # exact PersonaSpecV5, 최종 100개
├── relationship-profiles/          # exact profile, 최종 300개
├── portfolio-manifest.json          # 출처·분류·표현축·저작 sidecar
├── theory-mappings.json             # CAPS→과정 렌즈→피해 범주→loop 근거
├── runtime-profile-overrides.json   # 기존 30 runtime export의 검수 보정 6건
├── assignment-sidecars/             # R5 밖 분류·표현·매력·안전 메타데이터
├── roster-and-category-matrix.md
├── new-70-design-brief.md
├── existing-30-reservation-ledger.md
├── toxic-attraction-research-note.md
├── manual-semantic-review.md
├── quality-upgrade-audit.md
├── authoring-notes/
├── import_existing_30.py
├── build_portfolio_manifest.py
├── build_theory_mappings.py
├── validate_portfolio.py
└── self-audit.md
```

`portfolio-manifest.json`의 표면 archetype, 외강/외유 × 내강/내유, toxicity mode, attraction engine, 이론 렌즈는 sidecar다. exact-field R5 JSON 안에 추가하지 않는다.

## R5 교체 가능성

최종 `personas/`의 100개 파일은 `LocalPersonaRegistry`로 직접 로드되어야 한다. 최종 `relationship-profiles/`의 300개 파일은 `LocalRelationshipProfileRegistry`로 로드되고 다음 실제 contract와 `validate_for(...)`를 통과해야 한다.

| 저작 순서 | runtime `chapterId` | `appliesToStage` |
|---|---|---|
| 1 | `FIRST_MEETING_CAFE` | `STRANGER` |
| 2 | `FIRST_DATE_MUSICAL` | `ACQUAINTANCE` |
| 3 | `SOME_DATE_YAJANG` | `FLIRTING` |

기존 30명의 source profile은 `CHAPTER_1/2/3` authoring slot을 사용한다. 최종 bundle에는 source 파일을 덮어쓰지 않고, 실제 contract ID와 새 logical profile ID/revision을 가진 runtime-valid export를 생성한다. 기존 persona 가운데 내용이 그대로인 2명은 source `r1` bytes를 유지하고, 품질 redline이 들어간 28명은 source를 보존한 채 명시적인 `r2` 후보로 승격했다.

전역 의미 감사에서 기존 profile은 단순 chapter ID 변환만으로는 대표 결함과 단계 차이가 충분히 드러나지 않는 경우가 있어, source는 바꾸지 않고 새 logical runtime profile을 품질 redline했다. [검수 보정 manifest](runtime-profile-overrides.json)는 최초 의미 보정의 출처를 남기며, `import_existing_30.py`는 source provenance와 최종 후보의 stable wire 필드를 함께 검증한다. 즉 source 재작성과 후보 승격을 구분하고, 이미 존재하는 다른 revision을 덮어쓰지 않는다.

이 bundle을 data asset 디렉터리에 복사하는 것과 앱이 해당 revision을 선택하는 것은 별개다. 실제 활성화에는 runtime selection pin과 통합 평가가 필요하다.

## 인물 설계 층위

1. CAPS식 조건부 인과 문법으로 `trigger → appraisal → choice → gain/cost → flip → repair`를 설명한다.
2. SDT·IPC 등은 가능한 심리 과정을 해석하는 비진단적 sidecar다.
3. 쉬운 6범주는 실제로 손상되는 권리·행동 영역을 분류한다.
4. 개별 BehaviorLoop의 정확한 ID와 필드 문구가 최종 근거다.
5. ConsentEthics와 hard limit는 심리 이론보다 우선하는 별도 안전선이다.

이 구조와 exact R5 저작 절차는 [인과 우선 캐릭터 제작 방법론](../persona-authoring-methodology-v1.md)에 정리되어 있다. 방법론의 비JSON 워크시트와 실제 교체 가능한 [R5 exact-wire templates](../r5-templates/README.md)는 명확히 분리한다.

### 사람이 바로 읽는 6개 피해 범주

| 쉬운 범주명 | 묶는 기준 |
|---|---|
| 동의와 선택 대신 정하기 | 선택지를 숨기거나, 임시 답·과거 동의·무응답을 현재 결정으로 바꾸는가 |
| 감정과 의미 대신 정하기 | 상대의 감정·동기·기억·경험 의미를 자기 해석으로 확정하는가 |
| 연락과 종료권 밀어붙이기 | 답장·접촉·휴식·복귀·대화 종료의 시점과 빈도를 대신 정하는가 |
| 사적 정보·호의·역할을 밖으로 넓히기 | 정보의 수신자·공개 범위나 호의·사회적 역할을 동의 없이 확장하는가 |
| 몸·공간·속도 밀어붙이기 | 몸, 자리, 소지품, 공기, 이동 리듬의 기본값을 대신 정하는가 |
| 사과·예의로 관계 결론 앞지르기 | 사과·배상·예의를 용서·재접촉·종결 합의로 바꾸는가 |

범주는 사람의 성격형이 아니라 대표 `defaultChoice`가 주로 손상하는 권리 영역이다. 같은 범주 안에서도 실제 동사, 즉시 이득, 상대 비용과 수습 비용은 달라야 한다.

## ‘톡식하지만 끌리는’ 층

새 70명에는 사회적 지배, 관계 선택지 유지, 무례·경멸, 냉담–온기 교대, 멘헤라-coded 표현 등 분명한 toxic surface를 가진 인물을 의도적으로 포함한다. 자세한 근거와 금지는 [연구 노트](toxic-attraction-research-note.md)를 따른다.

- toxicity와 attraction을 같은 것으로 쓰지 않는다.
- 피해 행동은 실제 long-term cost를 낳는다.
- repair는 상대 권리를 돌려주며 캐릭터가 실제 비용을 부담한다.
- 스토킹·강압·자해 위협·비동의 공개/접촉·권력 남용은 로맨스가 아니라 forbidden escalation이다.
- `일진`, `어장녀`, `싸가지 없음`, `츤데레`, `멘헤라`는 독자용 표면 tag일 뿐 진단이나 인과 원인이 아니다.

## 최종 검토 산출물

- [최종 자체 감사](self-audit.md)
- [100명 품질 개선 최종 감사](quality-upgrade-audit.md)
- [100인 roster 및 쉬운 범주 매트릭스](roster-and-category-matrix.md)
- [CAPS→과정 렌즈→6범주→BehaviorLoop 분류 workbook](../../../outputs/019fe2e4-8cbd-7a40-bef6-dcd179d03174/modern-women-100-r5-theory-classification.xlsx)

## 완료 조건

- [x] PersonaSpecV5 100개, profile 300개가 exact registry load를 통과한다.
- [x] 모든 profile이 해당 persona 및 실제 chapter contract와 `validate_for(...)`를 통과한다.
- [x] personaId·displayName·revision·모든 item ID가 정해진 범위에서 유일하다.
- [x] 모든 need/fear/expression/profile loop ref가 해소된다.
- [x] 각 인물의 primary flaw가 3단계 모두 실제로 표면화되며 stage가 flaw를 치료하지 않는다.
- [x] defaultChoice와 forbiddenShortcut이 직접 충돌하지 않는다.
- [x] 100명의 고유 `동사 + 대상 권리 + short gain + victim cost + repair currency`를 수동 감사한다.
- [x] 신규 70명을 [수동 의미 검수 장부](manual-semantic-review.md)의 인과·경계·매력 분리 기준으로 전수 검토한다.
- [x] 장소·사건·데이트·대사·gate·runtime wiring을 profile이 소유하지 않는다.
- [x] 기존 40명과 신규 70명 사이 이름·ID·장문 prose·인과 signature 중복을 감사한다.
- [x] 모든 인물이 성인 여성 20–35세이며 현대 현실성을 유지한다.
- [x] toxic-coded 인물의 매력과 피해가 분리되고 hard limit가 유지된다.
- [x] 100명 모두 한 줄 훅·독립 매력·고유 말맛·단계별 전략·가시적 수습 비용의 품질 gate를 통과한다.
