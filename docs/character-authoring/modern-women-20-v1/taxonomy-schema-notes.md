# Modern Women 20 v1 — taxonomy schema notes

## 결론

범주화는 가능하지만 PersonaSpecV5 또는 relationship profile 안에 category 필드를 넣지 않는다. 범주는 캐릭터의 정본 정체성이 아니라 **저작 후보를 검색하고 중복을 감사하기 위한 파생 색인**이다. 고정 persona가 먼저 존재하고, taxonomy assignment는 그 persona의 `appraisal → defaultChoice → shortTermGain → repair`를 읽어 사후에 붙인다.

이 경계가 필요한 이유는 세 가지다.

1. PersonaSpecV5와 chapter profile은 exact-field 계약이므로 `category`, `archetype`, `tags`를 추가하면 구조가 깨진다.
2. 범주가 runtime prompt에 직접 들어가면 개별 loop보다 유형명이 앞서 인물을 평면화할 수 있다.
3. 저작 과정에서 분류 기준이 개선돼도 persona revision을 바꿀 이유가 없어야 한다.

따라서 `taxonomy-manifest.json`은 이 candidate 디렉터리만 소유하는 authoring-only sidecar로 둔다. application/runtime registry에는 연결하지 않는다.

## 제안 manifest 계약

루트 exact fields:

```text
schemaVersion
taxonomyId
revision
scope
categoryDefinitions
axisDefinitions
assignments
```

- `schemaVersion`: 정확히 `persona-causal-taxonomy-v1`
- `taxonomyId`, `revision`: non-blank string
- `scope`: exact `{candidateSetId, personaIds, crosswalkDocument}`
- `categoryDefinitions`: 최소 4개, 각 원소 exact `{id, label, classificationQuestion, mechanism, exclusions}`
- `axisDefinitions`: 최소 3개, 각 원소 exact `{id, label, values}`
- `assignments`: 신규 persona마다 정확히 1개

`scope` 의미:

- `candidateSetId`: 정확히 `modern-women-20-v1`
- `personaIds`: 이 디렉터리의 20개 PersonaSpecV5 `personaId`와 정확히 일치하는 중복 없는 배열
- `crosswalkDocument`: 기존 여성 10명까지 함께 비교하는 Markdown 문서의 상대 경로

category definition:

```json
{
  "id": "stable_snake_case_id",
  "label": "사람 유형이 아니라 압력 전략을 나타내는 짧은 이름",
  "classificationQuestion": "이 범주를 판별하는 한 문장의 질문",
  "mechanism": "trigger에서 short gain까지 반복되는 기능",
  "exclusions": [
    "이 범주와 혼동하기 쉬우나 다른 메커니즘"
  ]
}
```

axis definition:

```json
{
  "id": "defense_direction",
  "label": "방어 방향",
  "values": [
    {
      "id": "toward",
      "label": "상대 쪽으로 밀고 들어감",
      "definition": "관찰 가능한 판별 기준"
    }
  ]
}
```

assignment exact fields:

```text
personaId
primaryCategoryId
secondaryAxisValues
rationale
confidence
```

예시 구조:

```json
{
  "personaId": "example-persona",
  "primaryCategoryId": "example_pressure_strategy",
  "secondaryAxisValues": [
    {
      "axisId": "defense_direction",
      "valueId": "toward"
    },
    {
      "axisId": "authority_posture",
      "valueId": "above"
    },
    {
      "axisId": "repair_currency",
      "valueId": "decision_right"
    }
  ],
  "rationale": "대표 trigger, appraisal, default, short gain과 repair를 근거로 한 1–3문장 설명",
  "confidence": "HIGH"
}
```

- `secondaryAxisValues` 원소는 exact `{axisId, valueId}`다.
- 한 assignment 안에서 같은 `axisId`를 두 번 쓰지 않는다.
- 최소 3개의 서로 다른 secondary axis를 사용한다.
- `confidence`는 `HIGH` 또는 `MEDIUM`이다. 낮은 확신을 억지로 단일 분류하지 말고 `MEDIUM`과 rationale에 경계 사례를 기록한다.
- `primaryCategoryId`, `axisId`, `valueId`는 모두 manifest 정의로 해소돼야 한다.

## 권장 분류 벡터

primary category는 아래 질문 하나에 답해야 한다.

> 압력 아래 이 인물이 단기 안도를 얻기 위해 관계의 어떤 자원을 어떤 방식으로 다시 배치하는가?

보조 축은 최소 다음을 분리한다.

1. **defense direction:** 상대 쪽으로 밀어붙임, 관계에서 물러남, 제3의 절차·사람·과제로 우회함, 자신 안으로 붕괴함
2. **authority posture:** 상대 위에서 결정함, 동등 협상을 가장함, 상대 아래로 권한을 넘김
3. **rupture tempo:** 즉시 한 번에 파열, 누적 침식, 지연된 폭발, 접근·철회의 진동
4. **repair currency:** 결정권, 말할 권리, 시간, 돈, 체면, 옵션, 기록 통제권, 불확실성, 역할 정체성 중 무엇을 실제로 돌려주거나 잃는가
5. **care appraisal:** 받은 돌봄을 빚·강등·감시·연민·매수·철수·평가·소유권 중 무엇으로 오독하는가

`care appraisal`은 단어 tag만으로 끝내지 않고 `cue → misread meaning → defensive response → disconfirming evidence`를 taxonomy 문서에 함께 기록한다.

## collision gate

같은 primary category는 같은 캐릭터라는 뜻이 아니다. 다음 규칙을 함께 적용한다.

- `대표 실패 동사 + 침해 대상`이 같으면 hard fail이다.
- pressure strategy, defense direction, care appraisal, repair currency 중 3축 이상이 같은 방향이면 hard fail이다.
- 2축이 가까우면 `shortTermGain` 또는 repair의 실제 자기 비용을 재설계해야 한다.
- 직업, 외형, 소품, 말투를 제거해도 두 인물을 구분하지 못하면 category 안의 palette swap으로 기각한다.
- category label은 진단명, MBTI, 애착유형, 선악 등급, 연애 적합성 점수가 아니다.
- 한 범주의 flaw를 “그 유형이라 어쩔 수 없음”으로 면책하지 않는다.

## validator 권고

독립 validator는 manifest가 존재할 때 아래를 검사한다.

- exact root/nested fields와 duplicate JSON key
- `scope.personaIds`가 신규 persona 20개와 정확히 일치
- assignment 20개, persona당 정확히 1개
- category/axis/value ID의 정의·참조 무결성과 ID uniqueness
- assignment마다 서로 다른 secondary axis 최소 3개
- 정의되지 않은 persona, category, axis, value ref 0건
- primary category singleton 0개 및 지나친 단일 범주 집중 경고
- PersonaSpecV5/profile JSON 안의 금지 메타 필드 `category|archetype|taxonomy|tags` 0건

범주 간 균형은 품질 경고일 뿐 인물의 의미를 억지로 바꾸는 schema error가 아니다. 최종 판단 근거는 항상 fixed persona의 causal loop와 authoring note다.
