# Modern Women 10 v1 — schema pressure notes

## 목적

PersonaSpecV5와 `chapter-relationship-profile-v1`의 exact-field 경계를 지키면서, 여성 20–35세 신규 캐스트를 저작할 때 자연스럽게 담기지 않는 정보를 기록한다. 스키마 밖 의미를 비슷한 필드 여러 곳에 복제하거나 임의 JSON 필드를 추가하지 않았다.

## 1. 성별·계층·관계 이력의 전용 필드 부재

현재 `identity`는 `age`, `occupation`, `homeBase`만 소유한다. 성별, 대명사, 계층·주거 안정성, 사회성, 관계 경험, 이주·문화 배경에는 전용 필드가 없다.

이번 세트가 전원 여성이라는 비교 조건은 [design brief](design-brief.md)와 roster가 소유한다. JSON에는 현재 행동과 선택 비용을 이해하는 데 필요한 사실만 `canon` 또는 `lifeMaterial`에 한 번 기록한다. 여성이라는 사실을 공통 wound나 동일한 방어의 원인으로 넣지 않는다.

향후 필요하다면 다음을 registry 밖 authoring manifest 또는 새 정본 필드로 분리할 수 있다.

- `socialIdentity`: 인물이 스스로 소유하는 정체성
- `materialPosition`: 소득·주거·부채·부양처럼 선택을 제한하는 조건
- `relationshipHistory`: 현재 loop를 설명하는 최소 관계 이력
- `authoringCohort`: 이번처럼 분포·비교 감사를 위한 후보 집합

## 2. 20–35세 범위는 정본보다 강한 후보 계약

PersonaSpecV5는 양의 정수 나이만 요구하며 성인 하한이나 이번 세트의 상한을 강제하지 않는다. 이 디렉터리의 validator는 별도 authoring constraint로 모든 `identity.age`가 20 이상 35 이하인지 검사한다.

이 범위는 runtime schema 의미가 아니다. 후보가 채택될 때도 나이를 변경한다면 같은 revision을 덮어쓰지 않고 새 revision을 만들어야 한다.

## 3. 관계 기능과 실패 유형의 typed metadata 부재

호감, 돌봄 수신, 관계 확인, primary failure, rupture/repair, commitment는 독립 필드가 아니다. 이번에는 각 인물의 `BehaviorLoop`에 다음처럼 배치한다.

| 의미 | 기존 필드 |
|---|---|
| 현재 호감·돌봄 조건 | `trigger` |
| 돌봄의 의미와 오독 | `appraisal` |
| 가까워지고 싶은 힘 / 지키려는 방어 | `approachImpulse`, `defenseImpulse` |
| 실제 선택 | `defaultChoice` |
| 반복 보상 / 관계 비용 | `shortTermGain`, `longTermCost` |
| 해석을 뒤집는 증거 | `flipConditions` |
| 권한·돈·시간·체면을 실제로 돌려주는 행동 | `repair` |
| 침해의 미화·확대 금지 | `forbiddenShortcut`, `nonNegotiables` |

`authoring-notes.md`는 actual loop ID를 찾기 위한 해설이며 JSON과 병렬인 두 번째 정본이 아니다.

향후에는 loop 하나가 여러 기능을 가질 수 있으므로 단일 enum보다 `loopPurposes` set과 `harmRisk`, `repairPrerequisites` 같은 typed metadata가 적합하다.

## 4. 관계 시험과 harmful default의 구분

V5에는 관계를 확인하는 행동과 해로운 시험을 구별하는 구조가 없다. 이번 세트에서 허용되는 확인은 실제 선호 공개, 낮은 위험의 선택, opt-out 있는 요청, 사전에 합의한 기준, 유한한 검토 시점으로 제한한다.

다음은 시험이 아니라 이미 repair가 필요한 failure 또는 hard limit다.

- 자기비난·이별 선언으로 위로와 확답을 강제하기
- 공개 낙인과 제3자 표결
- 상대 답을 대신 발표하거나 대본화하기
- 숨은 정답·움직이는 기준선
- 과거 메시지·선물로 현재 동의를 압박하기
- 차단·해제 반복, 위치·기기·계정 감시, 연락 중단 무시
- 돈·직업·주거·의료 접근권을 관계 대가로 사용하기

natural-language 금지는 runtime 차단 장치가 아니므로 채택 전 machine-readable harm taxonomy와 response 평가가 필요하다.

## 5. profile 필수 필드와 delta-only 경계

사용자 요구의 핵심 progression은 disclosure/affection/initiative ceiling, enabled loops, modifier, expression delta만 변화시키는 것이다. 실제 profile schema는 `entryPosture`와 `speechLevel`도 필수다.

- `entryPosture`에는 현재 stage의 일반 관계 자세만 둔다.
- `speechLevel`에는 현재 말높임만 둔다.
- fixed persona의 직업·과거·욕구·두려움·말투를 복사하지 않는다.
- 장소, 사건, 데이트 내용, 대사, gate, terminal outcome을 profile에 넣지 않는다.
- stage가 올라가도 flaw, nonNegotiables, hard limit는 치료되거나 완화되지 않는다.

필수 필드를 생략하거나 `authoringSlot`, `$comment`, `runtimeLinked` 같은 추가 필드를 넣는 것도 exact schema를 깨므로 사용하지 않는다.

## 6. authoring slot과 runtime contract의 분리

후보 mapping은 다음뿐이다.

```text
CHAPTER_1 -> STRANGER
CHAPTER_2 -> ACQUAINTANCE
CHAPTER_3 -> FLIRTING
```

이 값은 실제 runtime `ChapterContract` ID가 아니다. 독립 validator는 이 authoring mapping과 persona/ref 무결성을 검사하지만 기존 runtime contract로 `validate_for()`를 호출하지 않는다.

채택 시에는 실제 contract에 맞춘 새 profile revision을 만들고 registry·prompt bundle에 명시적으로 pin해야 한다.

## 7. `qualityScenarioIds`는 future evaluation hook

`qualityScenarioIds`의 외부 존재 여부는 PersonaSpecV5 loader가 검사하지 않는다. 이번 ID는 각 causal chain을 겨냥한 후보용 평가 hook이며, 장소·사건·대사 본문을 작성하지 않는다.

runtime 채택 전 실제 scenario repository와 연결하거나 별도 authoring hook namespace를 정해야 한다. 현재는 runtime dangling reference라고 주장하지 않는다.

## 8. 20인 교차 중복은 스키마 밖 품질 계약

정본 loader는 서로 다른 persona가 같은 심리·실패·수습을 재사용하는지 알지 못한다. 이번 세트는 신규 10명 내부뿐 아니라 기존 `modern-cast-10-v1`과 함께 다음을 별도 감사한다.

- primary failure의 동사와 대상
- care appraisal와 압력 반응
- short-term gain과 long-term cost
- repair에서 잃는 권한·체면·자원
- commitment에서 포기하는 기존 보상
- 인물 간 장문 prose overlap

직업·취미·말투를 지운 뒤에도 구분되지 않으면 schema-valid하더라도 authoring 후보로는 실패다.

## 9. candidate와 runtime asset의 생명주기

후보는 비교·redline·탈락을 거친다. runtime registry의 immutable revision과 같은 생명주기로 취급하면 미채택 표현이 정본처럼 굳을 수 있다.

```text
authoring candidate
  -> 20인 중복·윤리 review
  -> selected persona redline
  -> actual chapter contract mapping
  -> new runtime revision
  -> registry / prompt bundle pinning
```

그래서 모든 파일은 `docs/character-authoring/modern-women-10-v1/`에만 두며 application/runtime 디렉터리에 연결하지 않는다.
