# R5 exact-wire authoring templates

## 결론

이 디렉터리의 JSON은 현재 R5 정본의 exact-field 구조와 일치한다.

- persona·profile·chapter asset·chapter definition·quest의 11개 런타임 파일은 메인 3챕터 초안의 최소 구성이다. 활성 캐릭터 팩으로 완성하려면 split prompt bundle과 1개 이상의 FREE_CHAT 자산을 반드시 더해야 한다. FREE_CHAT이 없는 미완성 초안은 활성화할 수 없다.
- 저작 전에는 비런타임 [생성 계약 카드](generation-contract-card-template.md)를 함께 작성해 말투·길이·주도권 불변값을 고정한다.
- 완성본은 production `load_data_tree`와 `validate_tree`로 exact-field·교차 참조를 검증한다.
- 세 profile은 runtime `ChapterContract`의 `chapterId`와 `entry_stage`에 맞아 `validate_for(...)`를 통과해야 한다.
- 모든 profile loop ref는 같은 팩 persona의 실제 loop ID로 해소되어야 한다.

다만 내용에 `[교체 필수]`와 `replace_` marker가 남아 있으므로 완성된 캐릭터 asset은 아니다. 이 파일들은 **정확한 wire shape를 복사하는 골격**이다.

## 호환성의 세 단계

| 단계 | 의미 | 이 디렉터리의 상태 |
|---|---|---|
| authoring worksheet | 인과를 설계하는 비JSON 카드 | 방법론 가이드 §19가 소유 |
| schema-loadable | exact fields·types·ID/ref가 runtime parser에 맞음 | marker를 치환한 11개 파일로 검증 |
| runtime-contract-valid | quest에서 시작한 3개 진행 챕터와 trailing FREE_CHAT closure가 전부 해소됨 | `pack-validate`로 검증 |

앱이 이 revision을 실제 선택하는 **runtime-wired** 상태는 별개다. 검증·승인 뒤 production
pointer manifest에 quest entry를 추가하고 publish·verify해야 한다.

## 박세라 r5 저작 체크리스트

- `corePsyche.selfStories[0]`은 캐릭터가 무엇을 주고 싶은지, 거절을 무엇으로 해석하는지,
  반복하는 방어, 전환 뒤 동시에 생기는 감정을 하나의 핵심 긴장으로 설명한다.
- 모든 loop는 명시적 trigger와 trigger가 아닌 발화를 구분하고, appraisal·approach·defense 및
  `flipConditions`의 감정 변화를 관찰 가능한 선택에 연결한다.
- `expression.voice[0]`은 개인어만 persona가 소유하고 반말·존댓말·호칭은 profile이 소유한다고 선언한다.
- 각 profile의 `entryPosture[0]`은 현재 장면 사실에서 나온 상태값으로 시작한다.
- `disclosureCeiling`은 무엇을 언제 어떤 순서로 공개하는지와 공개 직후 요구하지 않을 행동을 함께 적는다.
- 메인 dialogue bundle은 1~4문장, 120~250자 목표, 400자 절대 상한, 주 반응 하나와 구체적 사실·경험·선택 하나를 요구한다.
- assessor의 `[REASON_CODE_SPLIT]`은 공통 정의보다 우선하며 장면별 긍정/부정 경계를 쌍으로 적는다.
- 정적 검증 뒤 실제 provider에서 메인 여정 전체를 캐릭터별 두 번 연속 통과시킨다. FREE_CHAT은 모든 배경에서 기본 대화와 no-proposal 대화를 확인한다.

## trailing FREE_CHAT

현행 `character-quest-v4`의 활성 캐릭터는 앞의 세 `CHAPTER` 뒤에 1개 이상의
`FREE_CHAT`을 가져야 한다. 추가 FREE_CHAT은 5번부터 중간 누락 없이 연속할 수 있다.
FREE_CHAT 하나에는 definition 1개, DATING profile 1개, dialogue-only bundle 1개와 배경 수만큼의
place-only asset이 필요하다. `entryStage`와 `targetStage`는 `DATING`, `turnLimit`과 gate·assessment·
final dialogue는 `null`이다. api-svc는 각 FREE_CHAT을 진행 챕터와 같은 1급
`character_chapter` 원장 행으로 저장하고 UUID·순서·stage·turn limit을 검증한다.

캐릭터 한 명을 실제로 서비스에 투입하는 전체 절차는
[에이전트 주도 캐릭터 온보딩 런북](../../runbooks/agent-character-onboarding.md)이 소유한다. 이 README는
파일 구조와 저작 규칙을 다루고, 런북은 서비스 경계와 발행·활성화 순서를 다룬다.

## Evidence-only 챕터

공유 활동 자산을 참조하지 않는 챕터를 evidence-only 챕터라고 부른다. 장면 산문에는 클럽이나 도서관 같은
구체적인 활동이 등장해도 되지만, 그 활동은 런타임 계약의 대상이 아니다. 따라서 다음 네 값을 모두 `null`로
유지한다.

```text
scene.activityRevision                    = null
runtime.terminalAction.activityRevision   = null
runtime.gate.prerequisiteActivityRevision = null
runtime.gate.prerequisiteKind             = null
```

이때 라우터 pin을 활동 템플릿에서 복사하면 안 된다. 활동 템플릿의 `activity-invitation-router-v2`는 활동
revision이 존재하는 정의에만 유효한 pin이다. `activityRevision`이 `null`이면 런타임은 활동이 없는 라우터를
고르므로, `USER_PROPOSE_ACTIVITY` 터미널을 가진 evidence-only 챕터는 다음 pin을 써야 한다.

```text
runtime.terminalAction.routerVersion = "first-meeting-final-proposal-router-v1"
```

pin이 어긋나면 스키마 검증은 통과하지만 런타임 첫 메시지부터 버전 불일치로 실패한다.

정산 정책은 evidence-only 여부와 무관하게 동일하다. 통과 판정은 터미널 blocker가 없고, 긍정적이고 유의미한
이벤트가 4건 이상이며, 그 reason code가 서로 다른 종류로 2가지 이상일 때에만 성립한다. 사용자가 특정 활동을
제안하는지 여부는 통과 조건이 아니므로, 신규 저작에서도 `minPositiveMeaningful`은 4, `minDistinctReasons`는
2, `requiredReasonCode`는 `null`을 유지한다.

## 파일

- [캐릭터 생성 계약 카드](generation-contract-card-template.md) — 에이전트 제작용 비런타임 sidecar
- [PersonaSpecV5 template](personas/authoring-template-r1.json)
- [FIRST_MEETING_CAFE / STRANGER profile](relationship-profiles/authoring-template-chapter-1-r1.json)
- [FIRST_DATE_MUSICAL / ACQUAINTANCE profile](relationship-profiles/authoring-template-chapter-2-r1.json)
- [SOME_DATE_YAJANG / FLIRTING profile](relationship-profiles/authoring-template-chapter-3-r1.json)
- [Chapter 1 asset](chapters/authoring-template-chapter-1-r1.json)
- [Chapter 2 asset](chapters/authoring-template-chapter-2-r1.json)
- [Chapter 3 asset](chapters/authoring-template-chapter-3-r1.json)
- [Chapter 1 definition](chapter-definitions/authoring-template-chapter-1-r1.json)
- [Chapter 2 definition](chapter-definitions/authoring-template-chapter-2-r1.json)
- [Chapter 3 definition](chapter-definitions/authoring-template-chapter-3-r1.json)
- [Quest](quests/authoring-template-r1.json)

## 파일별 소유권

| 파일 종류 | 이 팩이 소유하는 필드 | 다른 정본을 참조하는 필드 |
|---|---|---|
| persona | `personaId`, `revision`, 이름·identity·canon·psyche·loop·expression·life material | 없음 |
| relationship profile | `profileId`, `revision`, `personaId`, `chapterId`, 단계별 posture·청자 대우법(`addresseeStance`)·상한·loop 선택·modifier·expression delta | persona의 loop ID |
| chapter asset | `chapterAssetId`, `chapterId`, `sceneFacts`, `relationshipCanon`, `activityCandidates` | 없음 |
| chapter definition | `chapterRevision`, `chapterId`, display, scene/asset pin, runtime stage·state·beat·terminal·gate·completion | 공유 activity와 `splitPromptBundleRevision` |
| quest | `questRevision`, `characterId`, display, `personaRevision`, 순서가 있는 세 chapter/profile binding | 같은 팩의 persona·profile·definition revision |

split prompt bundle, prompt frame, model config는 캐릭터 팩이 복사하거나 소유하지 않는 **공유
참조**다. 현행 세 definition이 고른 bundle은 `first-meeting-generic-r5-v13`,
`first-date-musical-r5-v12`, `some-date-yajang-r5-v12`이며 모두 `split-frame-r5-v12`와 다음
role model pin을 해소한다.

```text
dialogue-gemini-3-6-flash-native-minimal-v1
assessor-gemini-3-6-flash-low-v1
final-dialogue-gemini-3-6-flash-minimal-v1
```

이 디렉터리에 `split_prompt_bundles`, `prompt_frames`, `models`를 복사하지 않는다.

다만 라이브 테스트에서 캐릭터 고유의 말투·길이·주도권 계약이 공용 bundle만으로 안정적으로 지켜지지
않으면, 이미 사용한 bundle을 수정하지 않고 해당 챕터의 **후속 bundle revision**을 `data/`에 만든다.
후속 bundle은 활성 bundle의 exact shape와 장면 계약을 보존하고, 생성 계약 카드에서 확정한 규칙만
dialogue contract에 추가한다. 캐릭터별 수정 때문에 공용 prompt frame까지 새로 만들지 않으며, 공용 frame
자체가 바뀌지 않았다면 현행 frame revision을 그대로 pin한다.

## 생성 계약 카드와 런타임 자산의 경계

생성 계약 카드는 Codex나 Claude Code 같은 제작 에이전트가 먼저 채우는 authoring worksheet다. 원형
캐릭터 이름, PDF 정본, 변환 근거처럼 런타임에 필요 없는 제작 메타데이터는 카드에만 둔다. 실제 persona,
profile, bundle에는 결과 규칙만 자연어로 옮긴다.

예를 들어 `왕다경 성격을 유지한다`는 런타임 문장이 아니다. 다음처럼 분해해서 옮긴다.

- 관계 단계가 올라가도 끝까지 반말한다.
- 날카롭고 주도적으로 말하지만 상대가 경계를 밝히면 조건을 철회한다.
- 가까워짐은 질문 증가, 경청, 기다림, 선택적 배려와 실제 비용 부담으로 표현한다.

원형 이름이나 이전 직업·설정이 런타임 자산에 남으면 정체성 누출로 판정한다.

## 라이브 실행에서 확정된 생성 가드레일

2026-08-28 PDF 정본 5인 라이브 테스트에서 길이와 말높임이 스키마·정적 검증만으로 안정화되지 않는다는
사실을 확인했다. 신규 캐릭터의 dialogue contract와 persona/profile 표현 규칙에는 다음 기본값을 적용한다.

### 한 턴 길이

- 기본은 1~3문장이다.
- 공백과 줄바꿈을 포함해 180~300자를 권장하되, 자연스럽게 더 짧게 끝나면 하한을 채우지 않는다.
- 공백과 줄바꿈을 포함한 500자는 절대 상한이다.
- 한 턴에는 핵심 반응 하나와 구체적인 사실·경험·선택 하나만 담고 멈춘다.
- 같은 실수, 불안, 사과, 안심 질문을 표현만 바꿔 반복하거나 이전 턴을 다시 요약하지 않는다.
- 자기비난·과잉 사과 같은 결함은 한 개의 짧은 절로 드러낸다. 결함을 여러 문장으로 재진술하지 않는다.
- “말이 많다”는 한 응답이 길다는 뜻이 아니다. 질문, 반응, 화제 전환의 빈도로 표현한다.

서지안의 수정 전 라이브 출력은 불안과 자기비난을 풀어 쓰며 500자를 반복해서 넘었다. 위 정지 규칙을
적용한 후에는 세 챕터에서 길이 오류가 재발하지 않았으므로 이 규칙을 신규 저작 기본값으로 둔다.

### 말높임

- `speechLevel`은 문장 끝뿐 아니라 감탄, 인용, 혼잣말, 자기진술과 호칭까지 적용한다.
- 관계 단계 상승만으로 말높임을 바꾸지 않는다. `FLEXIBLE`은 실제 전환 조건이 있을 때만 사용한다.
- 기본 배치는 1챕터 `POLITE_KOREAN`, 2챕터 `FLEXIBLE`, 3챕터 `CASUAL_KOREAN`이다. `FLEXIBLE`은 존댓말로 시작해 한 번만 편한 말투로 넘어가고 되돌리지 않는다. 3챕터는 이미 말이 편해진 상태로 시작한다.
- 말높임이 성격 원형의 불변값이면 세 profile과 모든 후속 bundle에서 같은 값으로 고정한다.
- 청자 대우법의 값(`speechLevel`)과 조건(`addresseeStance`)은 profile이 소유한다. 공유 프레임은
  `speechLevelBlocks`로 값별 문단을 소유하고, 렌더 시 현재 값의 블록에 profile의
  `addresseeStance`를 주입한다. bundle contract에 같은 대우법을 반복하지 않는다.
- 사용자의 호칭을 교정할 때 문제가 된 존칭을 그대로 인용하지 않는다. 반말 캐릭터라면
  `박세라 씨 말고 세라`보다 `세라라고 불러`처럼 쓴다.

박세라는 왕다경의 성격적 요소를 가져오면서도 초기 profile에서 존댓말과 `FLEXIBLE`로 바뀌어 원형의 핵심
말투가 사라졌다. 세 profile을 `CASUAL_KOREAN`으로 고정한 뒤에는 전 챕터에서 반말을 유지했다. 따라서
이름·직업·콘셉트를 바꾸는 revision에서도 승인된 성격 원형의 말투를 자동으로 재해석하지 않는다.

### 일반 대사의 주도권

- 캐릭터는 현재 장면 안의 작은 선택지를 제시할 수 있지만 다음 데이트를 먼저 제안·확정하지 않는다.
- 상호 호감 확인과 고백의 수락·거절은 사용자 발화와 별도 terminal/final 경로가 소유한다.
- 관계가 가까워졌다는 사실은 말높임 변경이나 미래 약속 선점이 아니라 질문 증가, 경청, 조건 철회,
  기다림, 자기 공개, 선택적 배려와 실제 비용 부담으로 표현한다.

## 저작 슬롯과 runtime contract

모든 캐릭터 팩의 챕터는 **같은 세 단계**다. 장소·활동만 캐릭터 것이다.

| 슬롯 | 제품 이름 | `appliesToStage` | 터미널 |
|---|---|---|---|
| 1 | 친해지기 | `STRANGER` | 다음 만남 신청 (`USER_PROPOSE_ACTIVITY`) |
| 2 | 썸타기 | `ACQUAINTANCE` | 상호 호감 확인 (`USER_CONFIRM_MUTUAL_INTEREST`) |
| 3 | 고백하기 | `FLIRTING` | 사용자 고백 (`USER_CONFESS`) |

이 세 쌍은 예시가 아니라 P0의 **고정 값**이다. `pack-validate`는 배열 위치별로
`entryStage`와 `terminalAction.type`을 함께 비교하므로, 각 값이 유효한 enum이어도 다른
슬롯의 완전한 `terminalAction` 블록을 옮겨 붙이면 실패한다. 장면·활동을 바꾸더라도 다음
ordered pair는 바꾸지 않는다.

```text
CHAPTER_1 = STRANGER     + USER_PROPOSE_ACTIVITY
CHAPTER_2 = ACQUAINTANCE + USER_CONFIRM_MUTUAL_INTEREST
CHAPTER_3 = FLIRTING     + USER_CONFESS
```

`CHAPTER_1/2/3`는 저작 과정에서만 쓰는 slot 이름이다. exact runtime profile의
`chapterId`에는 **그 캐릭터의** chapter ID를 쓴다. 전 카탈로그에서 유일해야 한다.

이 디렉터리 JSON은 load·`validate_for` 실증용으로 한서윤 본명 ID를 예시 pin한다.
신캐를 쓸 때는 이 세 ID를 복사하지 말고 그 캐릭터의 전용 ID로 바꾼다.

| authoring slot | 제품 이름 | 이 템플릿의 예시 `chapterId` | `appliesToStage` |
|---|---|---|---|
| `CHAPTER_1` | 친해지기 | `FIRST_MEETING_CAFE` | `STRANGER` |
| `CHAPTER_2` | 썸타기 | `FIRST_DATE_MUSICAL` | `ACQUAINTANCE` |
| `CHAPTER_3` | 고백하기 | `SOME_DATE_YAJANG` | `FLIRTING` |

저작 slot을 JSON 안에 `$comment`, `authoringSlot` 같은 추가 field로 넣으면
exact-field 검증에 실패한다. slot 정보는 파일 분류, design brief 또는 별도
sidecar가 소유한다.

## Behavior loop

런타임에 loop **타입 enum은 없다.** `BehaviorLoop`는 id + 인과 필드 묶음이다.
전역 카탈로그에서 고르는 값이 아니다.

조립은 두 층이다.

1. 페르소나에 그 인물 루프를 **여러 개 저작**한다 (`relationshipBehavior.loops`).
   개수는 스키마가 강제하지 않는다(최소 1). 문장·id는 인물 고유다.
2. 챕터 프로필이 **그 페르소나 안의 id를 골라** 켠다 (`enabledLoopRefs`) +
   그 장 강도만 적는다 (`loopModifiers`).

### writer가 보는 것 (페르소나·챕터 프로필 필수)

페르소나 파일에 루프가 있다고 모델이 아는 것이 아니다. 요청마다 프롬프트가
잘라 붙인다.

```text
[FIXED_PERSONA_R5]           직업·canon·need/fear·자기서사·말투·일상
                             relationshipBehavior.loops 는 여기 없음

[CURRENT_CHAPTER_...PROFILE] 이 장 공개·호감·주도 상한, entryPosture

[ENABLED_BEHAVIOR_LOOPS]     enabledLoopRefs 순서의 루프 본문만
                             + 있으면 그 id의 loopModifiers
```

안 켠 루프는 이번 장 프롬프트에 **문자열이 없다.** “있는데 쓰지 마”가 아니라
아예 안 준다. 친해지기에서 헌신 루프를 빼면 writer는 그 루프를 모른다.

남는 구멍: 안 켠 루프와 **같은 행동**이 canon·자기서사·표현 패턴에 있으면
루프 없이도 흉내 낼 수 있다. 그 장에서 꺼 둔 결함은 고정 페르소나 문장에도
구체 default로 쓰지 않는다.

챕터 프로필을 쓸 때 `enabledLoopRefs`는 스키마 장식이 아니다. **이번 장
대사 프롬프트에 넣을 루프 목록**이다.

저작할 때 빠지지 말라는 **기능 목록**(방법론 §12, 워크시트 §19.2)은 다섯이다.
스키마 필드가 아니라 coverage 검사다.

| 기능 | 이 템플릿의 예시 loop id (바꿔야 함) |
|---|---|
| 호감·접근 | `replace_loop_attraction` |
| 돌봄 오독 | `replace_loop_care_receipt` |
| 대표 결함 | `replace_loop_primary_failure` |
| 파열 수습 | `replace_loop_rupture_repair` |
| 헌신 비용 | `replace_loop_commitment` |

한 기능에 루프를 두 개 써도 되고, 인물에 없으면 그 기능을 다른 루프가
실제 문장으로 덮으면 된다. 템플릿이 다섯 개를 넣은 것은 시작 골격이다.

슬롯별 프로필 템플릿이 예시로 켜 두는 것:

| 슬롯 | 켜는 예시 루프 | modifier |
|---|---|---|
| 친해지기 | attraction, care, primary failure, rupture | failure, rupture (낮은 위험 1회) |
| 썸타기 | 위 넷 + commitment | care, failure, rupture |
| 고백하기 | 다섯 전부 | failure, rupture, commitment |

`[교체 필수]`는 빈 칸이 아니다. trigger·defaultChoice·repair를 그 인물 동사로
채운다. 방법론 §13·§19.2가 검사 문장이다.

챕터 **정의**(장면·게이트·터미널)에는 루프가 없다.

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
5. `chapterId`를 그 캐릭터 전용 ID로 바꾼다. 한서윤 예시 ID(`FIRST_MEETING_CAFE` 등)를
   신캐에 재사용하지 않는다. `appliesToStage`는 슬롯 그대로
   (`STRANGER` / `ACQUAINTANCE` / `FLIRTING`)다.
6. 세 장은 항상 친해지기 → 썸타기 → 고백하기 순서다. 장면만 캐릭터 것이다.

### 3. chapter asset 3개 복사

1. `chapterAssetId`와 `chapterId`를 캐릭터 전용 값으로 바꾼다.
2. `sceneFacts`, `relationshipCanon`, `activityCandidates`를 그 장면의 고정 사실로 바꾼다.
3. root 또는 candidate에 authoring 설명용 field를 추가하지 않는다.

### 4. chapter definition 3개 복사

1. `chapterRevision`, `chapterId`, display와 `sceneKey`를 캐릭터 전용 값으로 바꾼다.
2. `scene.chapterAssetRevision`을 같은 슬롯의 새 asset revision에 맞춘다.
3. 슬롯별 `entryStage` / `terminalAction.type`은 각각
   `STRANGER` / `USER_PROPOSE_ACTIVITY`,
   `ACQUAINTANCE` / `USER_CONFIRM_MUTUAL_INTEREST`,
   `FLIRTING` / `USER_CONFESS`로 고정한다. 다른 슬롯의 schema-valid terminal 블록도
   허용되지 않는다.
4. `splitPromptBundleRevision`은 우선 현행 공유 bundle pin을 유지한다. 라이브 테스트에서 캐릭터 고유 생성
   계약이 필요하다고 확인된 경우에만 활성 bundle을 바탕으로 후속 revision을 만들고 definition에 pin한다.
   공용 frame/model이 바뀌지 않았다면 그 revision은 그대로 유지한다.

### 5. quest 복사

1. `questRevision`, `characterId`, display, `personaRevision`을 새 팩에 맞춘다.
2. `chapters`를 친해지기 → 썸타기 → 고백하기 순서로 두고 각 전용 `chapterId`, definition revision, profile revision을 pin한다.

### 6. placeholder 제거

최종 candidate에는 다음 marker가 0개여야 한다.

```text
[교체 필수]
replace_
authoring-template
```

### 7. 새 revision 원칙

registry가 한 번 pin한 같은 revision의 raw bytes가 바뀌면 `ImmutableAssetChanged`가 발생한다. 이미 사용한 `-r1`을 덮어쓰지 말고 `-r2` 같은 새 revision과 새 파일을 만든다.

`sourceDigest`는 JSON field가 아니다. registry가 파일 bytes의 SHA-256으로 계산하므로 JSON에 추가하지 않는다.

## 검증과 승격 순서

저작 순서는 다음 하나다.

```text
persona -> profiles -> assets -> definitions -> quest -> pointer
```

첫 deterministic gate는 DB에 쓰지 않는 `pack-validate`다.

이 gate는 candidate의 chapter ID를 현재 ACTIVE quest들과 storage-neutral source API로
비교한다. 같은 캐릭터의 기존 active quest revision은 교체 후보 비교에서 제외하지만, 다른
캐릭터가 쓰는 chapter ID와 하나라도 겹치면 실패한다. 별도 pack manifest나 저장소 전용
목록을 만들지 않는다.

```text
uv run relationship-quest-content pack-validate --data-dir data --quest <quest-revision>
```

승인 전에는 publish하지 않는다. 승인 뒤 순서는 `publish -> verify`다.

```text
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

PDF 정본에서 파생된 다섯 캐릭터를 함께 검증할 때는 다음 순서를 그대로 쓴다. 다섯 건이 모두 통과한 뒤에만
`publish`를 실행한다.

```bash
uv run relationship-quest-content pack-validate --data-dir data --quest lee-seoyeon-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest lee-haeun-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest han-somin-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest park-sera-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest seo-jian-quest-v1
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

Admin control plane의 draft·review·promotion 절차는 마지막 두 명령을 대체할 수 있다. 다만 아티팩트 반입
경로가 동작하고, 콘텐츠 데이터베이스 권한이 `content` 스키마까지 부여되어 있으며, release head 선행 조건이
충족된 환경에서만 대체를 허용한다. 그렇지 않은 환경에서는 위의 CLI 두 명령을 그대로 사용한다.

발행 리허설은 일회용 또는 로컬 PostgreSQL 인스턴스에서만 수행하고, 운영 데이터베이스와 운영 API에는 쓰지
않는다.

새 quest pointer는 별도 manifest를 만들지 않고 production
`data/pointers/content-pointers-v1.json`의 기존 `pointers` 배열에 다음 **entry 하나**를
추가한다.

```json
{
  "kind": "quest",
  "key": "replace_character_id",
  "state": "ACTIVE",
  "revision": "replace_character_quest_r1"
}
```

## 정본 소유권

| 정본 | 소유하는 계약 |
|---|---|
| `src/relationship_quest_chat/domain/prompting/registry.py` | Persona JSON exact keys, nested shape와 decoding |
| `src/relationship_quest_chat/domain/prompting/modular_models.py` | PersonaSpecV5 의미, ID uniqueness와 loop refs |
| `src/relationship_quest_chat/domain/prompting/relationship_profiles.py` | profile exact keys, enum, modifier와 `validate_for(...)` |
| `src/relationship_quest_chat/content_cli/loader.py` | 모든 content kind의 exact root/nested fields와 cross-reference validation |
| `src/relationship_quest_chat/domain/chapter/definitions.py` | chapter definition decoding과 runtime contract 변환 |

이 README와 템플릿은 정본을 대체하지 않는다. 정본이 바뀌면 템플릿도 다시 load·contract 검증해야 한다.

## 승격 Definition of Done

- [ ] 모든 placeholder marker가 제거됐다.
- [ ] persona·profile·definition·quest 파일명이 각각 내부 revision과 같다.
- [ ] 11개 파일의 root와 nested field set이 structural source와 exact하다.
- [ ] need·fear·expression·loop ID가 persona 전체에서 유일하다.
- [ ] 모든 need/fear/expression ref와 profile loop ref가 해소된다.
- [ ] `load_data_tree`, `validate_tree`, `pack-validate`가 통과한다.
- [ ] 각 profile의 `validate_for(persona, actual_contract)`가 closure 안에서 통과한다.
- [ ] 새 quest entry가 기존 pointer manifest에 추가됐다.
- [ ] 승인 뒤 `publish`, `verify`가 순서대로 통과했다.
- [ ] evidence-only 챕터라면 활동·선행조건 네 값이 `null`이고 라우터 pin이 활동 없는 버전이다.
- [ ] backoffice에서 전체 CHAPTER·FREE_CHAT UID 원장 행을 비활성으로 먼저 발급하고,
      chat-svc 발행·검증 뒤 backoffice sync와 activation gate를 통과했다.
- [ ] human semantic red-team과 출력 안전 평가를 통과했다.
- [ ] 생성 계약 카드에서 정본·성격 불변값·세 장 말높임·응답 예산·initiative 상한을 확정했다.
- [ ] 런타임 자산에 성격 원형의 이름이나 이전 직업·설정이 남지 않았다.
- [ ] 실제 생성 대사가 1~3문장, 500자 이하이며 인용·감탄·혼잣말까지 말높임을 지켰다.
- [ ] 캐릭터가 일반 대사에서 다음 데이트나 terminal 관계 결론을 먼저 확정하지 않았다.
- [ ] 캐릭터별 Langfuse session에서 세 챕터 carryover와 실제 transcript를 검토했다.
