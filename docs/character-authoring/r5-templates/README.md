# R5 exact-wire authoring templates

## 결론

이 디렉터리의 JSON은 현재 R5 정본의 exact-field 구조와 일치한다.

- persona template은 `LocalPersonaRegistry`로 직접 로드된다.
- profile template 3개는 `LocalRelationshipProfileRegistry`로 직접 로드된다.
- 세 profile은 현재 runtime `ChapterContract`의 `chapterId`와 `entry_stage`에 맞아 `validate_for(...)`를 통과한다.
- 모든 profile loop ref는 template persona의 실제 loop ID로 해소된다.

다만 내용에 `[교체 필수]`와 `replace_` marker가 남아 있으므로 완성된 캐릭터 asset은 아니다. 이 파일들은 **정확한 wire shape를 복사하는 골격**이다.

## 호환성의 세 단계

| 단계 | 의미 | 이 디렉터리의 상태 |
|---|---|---|
| authoring worksheet | 인과를 설계하는 비JSON 카드 | 방법론 가이드 §19가 소유 |
| schema-loadable | exact fields·types·ID/ref가 정본 registry에 맞음 | persona와 profile 모두 충족 |
| runtime-contract-valid | profile의 persona·chapter·stage·loop refs가 실제 contract와 맞음 | 현재 세 profile 모두 충족 |

앱이 이 revision을 실제 선택하는 **runtime-wired** 상태는 별개다. data asset 배치, prompt bundle 또는 candidate manifest의 revision pin 갱신, 통합 평가가 추가로 필요하다.

## 파일

- [PersonaSpecV5 template](personas/authoring-template-r1.json)
- [FIRST_MEETING_CAFE / STRANGER profile](relationship-profiles/authoring-template-chapter-1-r1.json)
- [FIRST_DATE_MUSICAL / ACQUAINTANCE profile](relationship-profiles/authoring-template-chapter-2-r1.json)
- [SOME_DATE_YAJANG / FLIRTING profile](relationship-profiles/authoring-template-chapter-3-r1.json)

## 저작 슬롯과 runtime contract

`CHAPTER_1/2/3`는 저작 과정에서만 쓰는 slot 이름이다. exact runtime profile의 `chapterId`에는 실제 contract ID를 쓴다.

| authoring slot | runtime `chapterId` | `appliesToStage` |
|---|---|---|
| `CHAPTER_1` | `FIRST_MEETING_CAFE` | `STRANGER` |
| `CHAPTER_2` | `FIRST_DATE_MUSICAL` | `ACQUAINTANCE` |
| `CHAPTER_3` | `SOME_DATE_YAJANG` | `FLIRTING` |

저작 slot을 JSON 안에 `$comment`, `authoringSlot` 같은 추가 field로 넣으면 exact-field 검증에 실패한다. slot 정보는 파일 분류, design brief 또는 별도 sidecar가 소유한다.

## 교체 절차

### 1. persona 복사

1. `authoring-template-r1.json`을 `<persona-slug>-r1.json`으로 복사한다.
2. `personaId`를 `<persona-slug>`로 바꾼다.
3. `revision`을 파일 stem과 같은 `<persona-slug>-r1`로 바꾼다.
4. `displayName`, identity, canon, corePsyche, loops, expression, lifeMaterial을 전부 교체한다.
5. need·fear·expression pattern·loop ID를 의미 있는 고유 ID로 바꾼다.
6. 각 loop의 세 ref 배열을 새 ID에 맞게 동시에 바꾼다.
7. `qualityScenarioIds`를 실제 평가 hook 정책에 맞춘다.

### 2. profile 3개 복사

1. 각 파일을 `<persona-slug>-chapter-{1,2,3}-r1.json`으로 복사한다.
2. `profileId`, `revision`, `personaId`를 새 persona에 맞춘다.
3. `revision`과 파일 stem을 정확히 일치시킨다.
4. `enabledLoopRefs`와 `loopModifiers[].loopRef`를 새 persona의 실제 loop ID로 바꾼다.
5. 현재 runtime contract를 대상으로 한다면 세 `chapterId`와 stage pair는 그대로 유지한다.
6. 다른 contract를 대상으로 한다면 해당 `ChapterContract.chapter_id`와 `entry_stage`로 함께 바꾼다.

### 3. placeholder 제거

최종 candidate에는 다음 marker가 0개여야 한다.

```text
[교체 필수]
replace_
authoring-template
```

### 4. 새 revision 원칙

registry가 한 번 pin한 같은 revision의 raw bytes가 바뀌면 `ImmutableAssetChanged`가 발생한다. 이미 사용한 `-r1`을 덮어쓰지 말고 `-r2` 같은 새 revision과 새 파일을 만든다.

`sourceDigest`는 JSON field가 아니다. registry가 파일 bytes의 SHA-256으로 계산하므로 JSON에 추가하지 않는다.

## 정본 소유권

| 정본 | 소유하는 계약 |
|---|---|
| `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover/src/relationship_quest_chat/domain/prompting/registry.py` | Persona JSON exact keys, nested shape와 decoding |
| `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover/src/relationship_quest_chat/domain/prompting/modular_models.py` | PersonaSpecV5 의미, ID uniqueness와 loop refs |
| `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover/src/relationship_quest_chat/domain/prompting/relationship_profiles.py` | profile exact keys, enum, modifier와 `validate_for(...)` |
| `src/relationship_quest_chat/domain/chapter/contract.py` | 현재 runtime chapter ID와 entry stage |

이 README와 템플릿은 정본을 대체하지 않는다. 정본이 바뀌면 템플릿도 다시 load·contract 검증해야 한다.

## 승격 Definition of Done

- [ ] 모든 placeholder marker가 제거됐다.
- [ ] persona와 profile 파일명이 각각 내부 `revision`과 같다.
- [ ] persona root 11개와 profile root 14개가 exact하다.
- [ ] need·fear·expression·loop ID가 persona 전체에서 유일하다.
- [ ] 모든 need/fear/expression ref와 profile loop ref가 해소된다.
- [ ] `LocalPersonaRegistry`와 `LocalRelationshipProfileRegistry` load가 통과한다.
- [ ] 각 profile의 `validate_for(persona, actual_contract)`가 통과한다.
- [ ] 새 revision과 digest가 runtime selection manifest 또는 prompt bundle에 pin됐다.
- [ ] human semantic red-team과 출력 안전 평가를 통과했다.
