# CoreTurnProposal & OutcomeDialogue Validator SDD v1

- 상태: Legacy combined-output baseline v1 — 신규 schema는 SDD 06이 대체
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- 대상: Track A C2~C3
- schema: `core-turn-proposal-v1`, `chapter-outcome-dialogue-v1`

> 이 문서의 결합 출력은 Golden v1~v4 회귀용이다. 현재 runtime은
> `character-dialogue-v1`, `turn-assessment-v1`, `final-chapter-dialogue-v1`을 사용한다.

## 1. 목적

provider가 반환한 구조화 데이터를 도메인 proposal로 바꾸는 유일한 검증 경계를 정의한다.
provider의 JSON schema 성공을 신뢰의 끝으로 보지 않고 제품 규칙을 다시 검증한다.

## 2. StructuredAuthorClient port

입력:

```text
messages: ordered ChatMessage[]
response_schema_version
response_schema
model_config_version
```

출력:

```text
payload: JSON object
provider
model
usage optional
```

application은 SDK, `response_format`, native JSON mode를 알지 못한다. schema 강제 방식은
adapter 책임이다.

## 3. CoreTurnProposalValidator

검증 순서:

1. root object와 `schemaVersion` 확인
2. 정확한 field 집합 확인
3. dialogue type/길이 확인
4. assessment field와 impact count 확인
5. enum parsing
6. reason/axis/direction/magnitude allowlist 확인
7. evidence와 candidate allowlist 확인
8. 명백한 scene escape·내부 규칙 노출 검사
9. domain `CoreTurnProposal` 생성

unknown field는 forward compatibility로 무시하지 않고 거부한다. Post-Core 확장은 새 schema
version을 사용한다.

## 4. 제한

| 항목 | 제한 |
|---|---|
| dialogue | trim 후 1..500자 |
| impacts | 0..3개 |
| evidence | trim 후 1..160자 |
| flagCandidates | allowlist, 중복 불가 |
| blockerCandidates | allowlist, 중복 불가 |
| meaningful | boolean |

Core dialogue는 캐릭터의 발화 텍스트만 포함한다. JSON에 emotion, action, narration, memory,
encounter, asset, URL, sceneKey, score, outcome field를 추가하면 unknown field 오류다.

## 5. deterministic hard violations

- `호감도`, 내부 axis/reason code, system prompt나 내부 규칙을 직접 노출
- 대괄호/별표 지문으로 장소 이동을 선언
- `카페를 나가`, `다른 장소로 이동`처럼 명시적인 scene 이탈 표현

간접적인 사용자 생각 대필, 미묘한 캐릭터성 붕괴, 의미적 scene 이탈은 keyword만으로
완전 판정하지 않는다. 이 항목은 Seed Golden의 LLM Judge와 사람이 평가한다.

## 6. repair

첫 응답이 schema 또는 hard validator를 위반하면 정확히 한 번만 repair한다.

```text
attempt 1 invalid
→ 같은 pinned bundle/model config
→ 원 wire + invalid payload + 최소 수정 지시
→ attempt 2 validate
```

repair 지시는 validation code와 허용 계약만 제공하고 관계 score 또는 정답 대사를 제공하지
않는다. 두 번째 실패는 `AUTHOR_OUTPUT_INVALID_AFTER_REPAIR`로 턴 전체를 실패시킨다.
transport/timeout 실패는 동일 호출 안에서 application retry하지 않는다.

## 7. 결과와 trace

성공 결과:

```text
proposal
attempt_count: 1 | 2
repaired: bool
provider/model/usage
bundle_version
component_hashes
full_prompt_hash
rule_set_version
```

payload 원문은 개발 trace에서만 선택적으로 보존하며 제품 응답에 반환하지 않는다.

## 8. ChapterOutcomeDialogue

C3 final turn에서 별도 validator를 사용한다. payload의 `outcome`과
`requiredDialogueAct`는 서버가 요청한 값과 정확히 같아야 한다. 허용 act 초기값:

- PASS: `AGREE_TO_MUSICAL_DATE`
- FAIL + DEFER: `LEAVE_OPEN_NEXT_CONVERSATION`
- FAIL: `DECLINE_NEXT_DATE_POLITELY`

LLM은 결과를 재판정하거나 내부 judge reason을 설명할 수 없다. 이 generator와 final turn
원자 저장은 C3에서 구현한다.

## 9. 오류 코드

```text
PROPOSAL_ROOT_INVALID
SCHEMA_VERSION_MISMATCH
UNKNOWN_FIELD
DIALOGUE_INVALID
IMPACT_COUNT_EXCEEDED
ENUM_INVALID
UNKNOWN_REASON_CODE
REASON_AXIS_NOT_ALLOWED
REASON_DIRECTION_NOT_ALLOWED
MAGNITUDE_NOT_ALLOWED
EVIDENCE_INVALID
CANDIDATE_NOT_ALLOWED
INTERNAL_RULE_LEAKAGE
SCENE_ESCAPE
AUTHOR_OUTPUT_INVALID_AFTER_REPAIR
```

validation error는 code와 JSON path를 가지며 내부 chain-of-thought를 요구하거나 저장하지
않는다.

## 10. 테스트 계약

- valid payload는 domain proposal로 변환된다.
- unknown field와 impact 4개는 거부된다.
- GENERIC_COMPLIMENT/LARGE와 polarity 반대 direction은 거부된다.
- 내부 score/reason 노출과 명시적 scene 이동은 거부된다.
- 첫 invalid/두 번째 valid는 정확히 2회 호출 후 성공한다.
- 두 번 invalid는 턴 상태를 변경하지 않고 안정 오류를 반환한다.
- valid first response는 LLM 호출 1회만 사용한다.
