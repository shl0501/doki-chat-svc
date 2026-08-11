# Schema pressure notes

## PersonaSpecV5에 typed field가 없는 정보

다음 정보는 이 후보군의 품질·분산·검색에 중요하지만 현재 `PersonaSpecV5`의 exact-field 계약에는 전용 필드가 없다.

| 정보 | 현재 소유 위치 | JSON 본체에 억지로 넣지 않은 이유 |
|---|---|---|
| 성별·pronoun | roster, design brief, self-audit의 세트 계약 | `identity`는 `age`, `occupation`, `homeBase`만 허용하며 추가 필드는 invalid다. |
| 계층·주거 안정성 | design brief의 파생 설명; 현재 삶에 직접 필요한 사실만 `canon`/`lifeMaterial` | 같은 계층 정보를 욕구·두려움·사실에 반복하면 고정 심리와 사회 맥락의 경계가 흐려진다. |
| 사회성·연애 경험 | design brief와 필요한 최소 `canon.timeline` | 경험 수가 성격 규칙이나 stage progression을 대신하지 않게 한다. |
| Causal taxonomy | `taxonomy-manifest.json`, `taxonomy-and-30-crosswalk.md` | 분류는 persona의 정체성이 아니라 중복 감사용 파생 색인이다. PersonaSpecV5나 runtime 검색 tag로 연결하지 않는다. |
| 대표 failure loop | candidate 전용 validator의 audit ledger와 roster | schema상 모든 loop는 동등한 고정 행동 자산이다. primary는 authoring audit에서만 고르는 관점이다. |
| 돌봄 cue의 오독 유형 | 해당 care loop의 trigger/appraisal/default와 authoring notes | typed care field를 흉내 내기 위해 corePsyche에 같은 문장을 복제하지 않는다. |
| Ethical relationship test | attraction/approach loop와 authoring notes | 숨은 시험을 권장하는 runtime 지시로 오해되지 않게, 명시적 opt-out이 있는 낮은 위험 행동만 서술한다. |
| Repair currency·헌신 비용 | rupture/commitment loop와 taxonomy sidecar | `repair`, `longTermCost`, `forbiddenShortcut`의 실제 인과를 category label로 대체하지 않는다. |

## Relationship profile 계약의 압력

사용자 요구의 “ceiling, enabled loops, modifier, expression delta만 변화”와 실제 schema 사이에는 두 필수 필드가 더 있다.

- `entryPosture`: 현재 authoring slot에서 상대를 대하는 관계 자세만 소유한다. 고정 성격, 과거 사실, chapter 사건을 복사하지 않는다.
- `speechLevel`: 필수 enum이다. 인물의 기본 말높임은 stage에서 필요한 경우에만 `POLITE_KOREAN`에서 `FLEXIBLE`로 바뀌며 고정 voice를 다시 쓰지 않는다.

Profile modifier는 primary flaw를 치료하지 않는다. 세 stage 모두 bounded default가 실제로 표면화되며, stage 상승은 trigger의 친숙함·호감 압력과 공개·수습 비용만 높인다. outer hard limit는 학대·추적·감시·강압·반복 경계 침해를 막지만 대표 실수 자체를 금지해 무해화하지 않는다.

## Authoring slot과 runtime contract의 차이

`chapterId`의 `CHAPTER_1`, `CHAPTER_2`, `CHAPTER_3`은 이 후보 디렉터리의 저작 슬롯이다. 각각 `STRANGER`, `ACQUAINTANCE`, `FLIRTING`에만 대응한다. 현재 runtime contract의 실제 chapter ID와 연결하지 않는다.

향후 runtime 이관이 필요하면 다음 원칙을 적용한다.

1. 실제 contract chapter ID와 stage에 맞는 새 profile revision을 만든다.
2. 이 candidate revision을 runtime asset 경로로 이동하거나 기존 파일을 덮어쓰지 않는다.
3. taxonomy category를 prompt 지시, 대사, 매칭 점수, 관계 진행 조건으로 주입하지 않는다.
4. chapter 장소·사건·데이트·gate·terminal outcome은 별도 scene/contract 소유자에게 둔다.
