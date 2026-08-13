# 콘텐츠 런타임 정의 DB v2 전환 계획

- 작성일: 2026-08-13
- 상태: Implemented
- 범위: POC 서빙 경로의 캐릭터·챕터·프롬프트·모델 binding
- 선행 설계: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`

## 0. 구현 결과

2026-08-13 구현과 로컬 PostgreSQL 발행을 완료했다. 현재 pointer는
`han-seoyun-quest-v2`/`wang-dagyeong-quest-v2`를 가리키고, DB 정의는 39건이며
`relationship-quest-content verify` 결과는 drift 0이다.

왕다경 첫 만남은 `first-meeting-cafe-wang-musical-v1`을 pin한다. 뮤지컬은 terminal
activity로 유지하지만 `PREFERENCE_DISCLOSED:MUSICAL` gate는 없다. 공용 첫 만남 dialogue
contract도 특정 취향을 주입하지 않고 “페르소나에 정의된 자기 취향과 경험”만 사용한다.

## 1. 결론

전환 전 PostgreSQL에 빠진 **기존 5종 레코드**는 없었다. 2026-08-13 로컬 DB를
`relationship-quest-content verify`로 검사한 결과 drift는 0이고, 저장 건수는 다음과 같다.

| kind | DB definitions |
|---|---:|
| `persona` | 7 |
| `relationship_profile` | 6 |
| `quest` | 2 |
| `chapter_asset` | 3 |
| `model_config` | 13 |

문제는 누락 publish가 아니라 **publish 대상 kind 자체가 부족한 것**이다. 실제 제품 동작을
결정하는 아래 정의가 아직 Python/TypeScript 코드에 있다.

1. 챕터 표시 메타와 계약: 제목, 목표, 시작 상태, stage 전이, turn limit, gate, beat,
   terminal action, completion event.
2. split prompt binding과 정적 문안: dialogue service contract, assessor topic 규칙, beat 문안,
   final response context, prompt version, compiler knob.
3. 활동 정의와 terminal router 어휘: `MUSICAL`, 표시명, 초대 표현, 인물 지칭 방식.
4. 역할별 model config 선택: model config 본문은 DB에 있지만 어떤 revision을 쓸지는 코드 상수다.
5. 첫 만남 전제 문안과 프론트 입력 예시 같은 제품 문구.

따라서 목표는 기존 `content_definitions` 저장 방식을 유지하면서 `activity`,
`chapter_definition`, `split_prompt_bundle` 세 kind를 추가하고, `quest-v2`가 모든 실행
revision을 명시적으로 pin하도록 만드는 것이다.

## 2. 현재 상태에서 확인된 결함

### 2.1 왕다경의 취향이 아니라 한서윤용 챕터 인스턴스가 주입된다

- 왕다경 persona의 관심사는 위생 기준, 휴대전화 렌즈·조명, 여자 풋살이다.
- 공용 first-meeting dialogue service contract는 코드에서 뮤지컬을 자기 취향이라고 말할 수
  있다고 지시한다.
- first-meeting gate는 `PREFERENCE_DISCLOSED:MUSICAL`을 요구한다.
- assessor도 뮤지컬 취향 공개만 topic event로 인정한다.
- quest는 왕다경을 같은 `FIRST_DATE_MUSICAL` 흐름에 연결한다.

PRD는 `coreActivity`가 파라미터이고 뮤지컬은 한서윤 플로우의 인스턴스라고 정의하지만,
현 구현은 그 인스턴스 값을 공용 코드에 남겼다.

### 2.2 DB run pin이 실제 실행 정의를 닫지 못한다

현재 왕다경 run의 `content_revisions`에는 다음 세 값만 들어간다.

- `quest`
- `relationship_profile`
- `chapter_asset`

반면 아래 값은 pin되지 않는다.

- chapter contract revision
- activity revision
- split prompt bundle revision과 본문 hash
- terminal router policy revision
- 역할별 model config를 선택한 binding revision

`prompt_versions`에는 `first-meeting-dialogue-writer-r5-v2` 같은 이름만 있다. 컴파일러가 현재
코드의 본문을 다시 사용하므로, 코드를 배포해 본문을 바꾸면 기존 run도 같은 version 이름 아래
다른 prompt를 사용한다. 이것은 immutable revision과 재수화 보장을 깨뜨린다.

### 2.3 캐릭터 고유값이 router에도 남아 있다

`MutualInterestConfirmRouter`의 상대 지칭 regex에는 `서윤`이 직접 들어 있다. 왕다경에게
"다경 씨가 좋아서 더 보고 싶어요"라고 말한 경우 generic 표현과 우연히 겹치지 않으면 terminal
action을 놓칠 수 있다. router 알고리즘은 코드에 남겨도 되지만 캐릭터 이름과 활동 어휘는
resolved content에서 받아야 한다.

### 2.4 카탈로그도 절반만 DB다

캐릭터 이름·tagline·챕터 순서는 quest에서 오지만, 챕터 title·goal·turnLimit·entryStage·
kernelReady는 `module_registry.py`에서 온다. 따라서 챕터 문구와 목표를 고치려면 여전히 코드
배포가 필요하다.

## 3. DB로 옮길 것과 코드에 남길 것

### 3.1 DB로 옮길 제품 콘텐츠

| 대상 | 새 소유자 | 현재 위치 예시 |
|---|---|---|
| 활동 ID, 표시명, aliases, invitation lexicon | `activity` | `objective/models.py`, `proposal_router.py` |
| 챕터 title, goal, input hint, scene key | `chapter_definition` | `module_registry.py`, `ChatPage.tsx` |
| initial state, stage, turn limit, beat | `chapter_definition` | `module_registry.py`, `contract.py` |
| terminal action, gate, prerequisite, completion events | `chapter_definition` | `contract.py` |
| meeting context별 scene fact | `chapter_definition` | `prompting/policy.py` |
| terminal router strategy와 declarative lexicon | `chapter_definition` | 세 router 모듈 |
| dialogue/assessment/final의 정적 prompt 문안 | `split_prompt_bundle` | `prompting/split.py` |
| beat writer 문안, final response context | `split_prompt_bundle` | `split.py`, `poc_api/service.py` |
| role별 prompt/schema/model config binding | `split_prompt_bundle` | `split.py`, `generation.py`, `service.py` |
| 캐릭터별 chapter definition 선택 | `quest-v2` | 현재 quest의 `chapterId` binding |

### 3.2 코드에 남길 엔진 불변식

- `Stage`, `ObjectiveAct`, `TopicEventKind`, `TerminalActionType`처럼 실행기가 지원하는 닫힌 타입
- blocker → proposal → phase → prerequisite → readiness 순서의 settlement 알고리즘
- 관계 delta 계산, ledger 투영, idempotency, assessment barrier, outbox/retry
- prompt message 조립과 placeholder 치환기
- JSON response schema와 출력 validator
- router 전략 구현과 정규화 알고리즘
- DB/파일 source adapter와 publish 트랜잭션
- 외부 안전 하네스와 보안상 반드시 강제해야 하는 규칙

DB에는 임의 Python, 임의 regex, 임의 Jinja를 넣지 않는다. router는 코드가 지원하는 strategy와
검증된 문자열 목록만 받으며, prompt placeholder도 allowlist를 사용한다.

### 3.3 이번 전환에서 DB에 넣지 않을 것

- `data/evaluation/**`, Golden scenario, evaluator: 제품 서빙 콘텐츠가 아니라 재현 가능한 평가 자산이다.
- 과거 결합형 `data/prompts/*.json` 18개: 현 POC split writer가 사용하지 않는 legacy/evaluation
  bundle이다. 이를 그대로 publish하지 않고 새 `split_prompt_bundle`을 저작한다.
- 프론트 mock/test fixture: API 계약 테스트 자산으로 유지한다.
- `DEFAULT_USER_PROFILE_DISPLAY_NAME`: 콘텐츠 정의가 아니라 사용자 runtime/profile 데이터다.
  실제 사용자 프로필 테이블 또는 인증 claim으로 교체한다.

## 4. 목표 콘텐츠 모델

### 4.1 `activity-definition-v1`

```json
{
  "schemaVersion": "activity-definition-v1",
  "activityRevision": "musical-v1",
  "activityId": "MUSICAL",
  "displayName": "뮤지컬",
  "aliases": ["뮤지컬"],
  "participationTerms": ["같이", "함께", "저랑", "저와", "우리 둘"],
  "invitationEndings": ["보러 가실래요", "보러 갈까요", "같이 볼래요"]
}
```

임의 regex 대신 문자열/token 목록을 저장한다. router engine이 정규화와 sentence-end 검사를
수행한다. `ObjectiveActivity`/`TopicActivity`는 MUSICAL 단일 enum에서 validated activity ID
value object로 일반화한다.

### 4.2 `chapter-definition-v1`

```json
{
  "schemaVersion": "chapter-definition-v1",
  "chapterRevision": "first-meeting-cafe-wang-musical-v1",
  "chapterId": "FIRST_MEETING_CAFE",
  "display": {
    "title": "카페 첫 만남",
    "goalSummary": "대화를 나눈 뒤 다음 데이트를 제안한다",
    "inputHint": "메시지를 입력하세요",
    "kernelReady": true
  },
  "scene": {
    "sceneKey": "CAFE_FIRST_MEETING",
    "chapterAssetRevision": "first-meeting-cafe-context-v2",
    "meetingContexts": {
      "ARRANGED_INTRODUCTION": "...",
      "CHANCE_ENCOUNTER": "..."
    }
  },
  "runtime": {
    "entryStage": "STRANGER",
    "targetStage": "ACQUAINTANCE",
    "turnLimit": 15,
    "initialState": {
      "familiarity": 10,
      "trust": 10,
      "comfort": 10,
      "attraction": 5
    },
    "beats": [],
    "terminalAction": {
      "type": "USER_PROPOSE_ACTIVITY",
      "routerStrategy": "ACTIVITY_INVITATION",
      "activityRevision": "musical-v1"
    },
    "gate": {
      "prerequisiteKind": null,
      "prerequisiteActivityRevision": null,
      "minPositiveMeaningful": 4,
      "minDistinctReasons": 2
    }
  },
  "splitPromptBundleRevision": "first-meeting-generic-r5-v3"
}
```

한서윤은 별도 revision `first-meeting-cafe-han-musical-v1`을 pin할 수 있다. 그 revision은
`prerequisiteKind=PREFERENCE_DISCLOSED`와 `prerequisiteActivityRevision=musical-v1`을 갖는다.
왕다경 revision은 뮤지컬 제안을 terminal activity로 받을 수 있어도, 뮤지컬을 원래 취미라고
말해야 하는 gate는 갖지 않는다.

`nextChapterId`는 chapter definition에 두지 않고 quest 배열의 다음 항목에서 파생한다. 그래야
같은 chapter definition을 다른 캐릭터 시퀀스에 재사용할 수 있다.

### 4.3 `split-prompt-bundle-v1`

```json
{
  "schemaVersion": "split-prompt-bundle-v1",
  "splitPromptBundleRevision": "first-meeting-generic-r5-v3",
  "dialogue": {
    "promptVersion": "first-meeting-dialogue-writer-r5-v3",
    "modelConfigRevision": "dialogue-gemini-3-6-flash-minimal-v1",
    "serviceRules": [
      "첫 만남에서 캐릭터가 먼저 다음 만남을 제안하지 않는다.",
      "페르소나에 정의된 자기 취향과 경험은 대화 흐름에 맞으면 자연스럽게 공개할 수 있다."
    ]
  },
  "assessment": {
    "promptVersion": "first-meeting-turn-assessor-r5-v2",
    "modelConfigRevision": "assessor-gemini-3-6-flash-low-v1",
    "topicPolicy": "FROM_CHAPTER_PREREQUISITE"
  },
  "finalDialogue": {
    "promptVersion": "first-meeting-final-dialogue-writer-r5-v3",
    "modelConfigRevision": "final-dialogue-gemini-3-6-flash-minimal-v1",
    "responseContexts": {
      "ACCEPT_WITH_CONDITION": "...",
      "DEFER": "...",
      "DECLINE": "..."
    }
  },
  "compilerOptions": {
    "writerRegister": "v2",
    "assessorVocabulary": "v2"
  }
}
```

prompt bundle은 정적 저작 문안과 역할 binding을 소유한다. persona/profile/history/scene/현재 턴을
메시지로 조립하는 renderer와 response schema는 코드에 남긴다.

### 4.4 `character-quest-v2`

```json
{
  "schemaVersion": "character-quest-v2",
  "questRevision": "wang-dagyeong-quest-v2",
  "characterId": "wang-dagyeong",
  "display": {"name": "왕다경", "tagline": "겁 없고 직설적인 객실 방역원", "order": 2},
  "personaRevision": "wang-dagyeong-r1",
  "chapters": [
    {
      "chapterId": "FIRST_MEETING_CAFE",
      "chapterRevision": "first-meeting-cafe-wang-musical-v1",
      "profileRevision": "wang-dagyeong-first-meeting-cafe-r1"
    }
  ]
}
```

quest가 exact chapter revision을 pin하고, chapter definition이 asset/activity/prompt bundle을
exact revision으로 pin한다. 실행 시 pointer를 연쇄 조회하지 않는다.

## 5. run pin과 재수화 계약

새 run의 `content_revisions`는 최소한 아래 closure를 저장한다.

```json
{
  "quest": "wang-dagyeong-quest-v2",
  "persona": "wang-dagyeong-r1",
  "relationship_profile": "wang-dagyeong-first-meeting-cafe-r1",
  "chapter_definition": "first-meeting-cafe-wang-musical-v1",
  "chapter_asset": "first-meeting-cafe-context-v2",
  "activity": "musical-v1",
  "split_prompt_bundle": "first-meeting-generic-r5-v3",
  "dialogue_model_config": "dialogue-gemini-3-6-flash-minimal-v1",
  "assessment_model_config": "assessor-gemini-3-6-flash-low-v1",
  "final_model_config": "final-dialogue-gemini-3-6-flash-minimal-v1"
}
```

`prompt_versions`에는 version뿐 아니라 실제 compiled prompt hash를 역할별·호출별로 기록한다.
재수화는 run pin만 읽으며 current pointer와 현재 코드 상수로 prompt/chapter를 다시 선택하지
않는다. 기존 v1 run은 현행 legacy resolver로 재수화하고 새 v2 run만 closed pin 규약을 쓴다.

## 6. 구현 순서

### Phase 0 — 현 결함의 회귀 테스트

1. 왕다경 first-meeting dialogue prompt에 persona 관심사는 존재하고, "뮤지컬을 좋아한다는 자기
   취향" 문장은 없다는 테스트를 고정한다.
2. 왕다경 gate가 뮤지컬 취향 공개를 요구하지 않는 목표 테스트를 추가한다.
3. 왕다경 이름을 사용한 ch2 terminal 발화가 route된다는 테스트를 추가한다.
4. 기존 한서윤 Golden과 legacy r4 prompt hash는 변경하지 않는다.

### Phase 1 — 새 kind와 순수 parser

1. `CONTENT_KINDS`와 file directory map에 `activity`, `chapter_definition`,
   `split_prompt_bundle`을 추가한다.
2. 세 schema의 exact-field parser와 domain spec을 구현한다.
3. `ContentDefinitionSource` resolver를 추가한다.
4. 기존 `content_definitions` 테이블은 `(kind, revision)` TEXT 저장소라 DDL 변경 없이 새 kind를
   수용할 수 있다. SQL comment와 테스트의 허용 kind만 갱신한다.

### Phase 2 — 저작 자산과 publish 검증

1. `data/activities/musical-v1.json`을 저작한다.
2. 세 챕터의 prompt bundle과 chapter definition을 저작한다.
3. 한서윤/왕다경 quest v2를 저작하되 pointer는 아직 전환하지 않는다.
4. publish validation이 다음을 원자적으로 검사하게 한다.
   - 모든 revision 참조 존재
   - chapter/profile persona·stage 일치
   - quest stage chain 연속
   - terminal activity와 router strategy 호환
   - gate prerequisite와 assessor topic policy 호환
   - response context가 가능한 `passAct/DEFER/DECLINE`을 모두 가짐
   - prompt placeholder allowlist와 model config 존재

### Phase 3 — generic chapter/runtime resolver

1. `ChapterModule.contract_factory` 세 개를 DB `ChapterDefinitionSpec`에서 만드는 generic builder로
   교체한다.
2. catalog API의 title/goal/turnLimit/entryStage/kernelReady를 chapter definition에서 읽는다.
3. 선행 챕터는 하드코딩 map이 아니라 quest 배열에서 파생한다.
4. settlement judge 알고리즘은 그대로 두고 parsed gate table만 주입한다.

### Phase 4 — prompt와 router DB 주입

1. `SplitPromptCompiler`가 `SplitPromptBundleSpec`을 필수 입력으로 받게 한다.
2. `_SERVICE_CONTRACTS`, chapter별 assessor body, `SHOW_BEGINS_TURN_BLOCKS`,
   `_FINAL_RESPONSE_FOCUS`, POC response-context dict를 새 bundle로 치환한다.
3. router registry는 strategy 구현만 소유하고, activity aliases·캐릭터 display name·signal phrase는
   resolved content로 받는다.
4. 역할 client는 prompt bundle의 model config revision으로 생성한다. POC 상수 세 개와
   `writer_register`/`assessor_vocabulary` 고정값을 제거한다.

### Phase 5 — run pin·worker·재수화

1. run 생성 시 전체 dependency closure를 `content_revisions`에 기록한다.
2. pipeline cache key에 chapter definition, prompt bundle, activity, 세 model config revision을
   포함한다.
3. API와 worker가 동일 resolver를 사용한다.
4. pointer 이동 후에도 기존 active run의 compiled prompt와 settlement digest가 동일한지 검증한다.

### Phase 6 — 안전한 승격

현 publish는 정의 추가와 pointer 갱신을 한 번에 수행하므로 rolling deploy에서 v2 quest pointer를
구버전 프로세스가 읽을 위험이 있다. 다음 두 단계 명령을 추가한다.

1. `publish --definitions-only`: immutable definition만 적재한다.
2. `promote --kind quest --key <characterId> --revision <quest-v2>`: 모든 reader 배포 후 pointer를
   원자적으로 전환한다.

롤아웃 순서는 parser/dual-reader 배포 → 새 definition 적재 → DB parity smoke → quest pointer
전환 → 신규 왕다경 run smoke → 구 run 재수화 확인이다. 롤백은 quest pointer만 v1으로 되돌리며,
새 revision 행은 append-only로 남긴다.

### Phase 7 — legacy 제거

1. v1 active run이 없거나 별도 archive reader로 격리된 뒤 serving 코드의 legacy fallback을 제거한다.
2. `module_registry.py`의 표시/계약 상수와 current split prompt chapter dict를 삭제한다.
3. `data/prompts`와 evaluation 경로는 과거 재현용으로 유지한다.

## 7. 검증 게이트

### Unit/contract

- 새 3 kind의 file/PG registry parity
- immutable revision 변경 거부와 missing reference 원자 rollback
- quest v1/v2 dual parse 및 stage-chain 검증
- generic contract builder가 기존 3개 계약의 engine 결과를 재현
- placeholder/lexicon allowlist와 잘못된 strategy 조합 거부

### Product regression

- 왕다경이 취미 질문에 persona의 관심사로 답하고 뮤지컬 취미를 발명하지 않음
- 왕다경 first-meeting PASS가 뮤지컬 취향 공개를 요구하지 않음
- 한서윤 flow는 기존 musical preference prerequisite를 유지
- 왕다경/한서윤 display name으로 ch2 confirmation router가 동작
- catalog와 Chat input hint가 DB 콘텐츠만 반영

### Persistence

- 새 run은 전체 revision closure를 저장
- quest/prompt/chapter pointer 변경 전후 기존 run snapshot·prompt hash·settlement digest 불변
- API와 assessment worker의 resolver 결과 동일
- DB 모드에서 serving path의 `data/` 파일 open 0회

### Static ownership guard

활성 POC serving 모듈을 대상으로 다음 literal을 허용 목록 밖에서 금지하는 테스트를 둔다.

- 캐릭터 이름 (`서윤`, `다경`)
- 활동 표시명 (`뮤지컬`)
- 챕터 UI 문구와 goal 문장
- chapter별 prompt body 문장

enum/fixture/evaluation/legacy adapter는 명시적 allowlist로 분리한다.

## 8. 완료 조건

1. 새 왕다경 run의 동작을 바꾸는 데 Python/TypeScript 코드 변경이 필요하지 않다.
2. 왕다경 persona, chapter definition, prompt bundle, activity, model config가 모두 DB revision으로
   닫혀 있고 run에 pin된다.
3. 같은 prompt version이 서로 다른 본문을 가리킬 수 없다.
4. 한서윤과 왕다경이 같은 stable `chapterId`를 사용해도 서로 다른 chapter revision/gate를 선택할
   수 있다.
5. `relationship-quest-content verify`가 새 kind까지 포함해 drift 0을 보고한다.
6. DB pointer를 바꾼 뒤에도 기존 run은 원래 prompt와 계약으로 재수화된다.
7. current serving path에는 캐릭터별 이름·취향·목표 문안 하드코딩이 남지 않는다.

## 9. 예상 작업 단위

| 작업 | 크기 | 선행 |
|---|---:|---|
| P0 왕다경 회귀 테스트와 임시 generic dialogue guard | S | 없음 |
| 새 3 kind schema/parser/source | M | P0 |
| publish validation와 definitions-only/promote | M | parser |
| chapter definition 자산 + generic contract builder | L | parser |
| split prompt bundle 자산 + compiler 주입 | L | parser |
| activity/router 일반화 | L | activity parser |
| quest-v2 + full run pin/rehydration | L | 위 세 resolver |
| catalog/frontend metadata 제거 | M | chapter resolver |
| DB integration/worker/Golden 회귀 | L | 전체 |

권장 PR 순서는 `schema/parser → authored definitions → generic chapter → prompt/router → run pin →
promotion/frontend`다. 각 PR은 기존 v1 reader를 유지하고, 마지막 pointer promotion 전까지 제품
동작을 바꾸지 않는다.
