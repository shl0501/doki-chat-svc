# Persona r5 Phase 2 — Langfuse Evaluation Readiness Implementation Plan

- 작성일: 2026-08-09
- 상태: 구현 전 정본 — **local-only / 목표 상태 `READY_LOCAL`**
- 선행 계획: `docs/superpowers/plans/2026-08-09-persona-r5-phase-1-core-candidate.md`
- 상위 로드맵: `docs/superpowers/plans/2026-08-09-persona-r5-prior-successful-transcript-carryover.md`
- 대체하는 문서: `docs/superpowers/plans/2026-08-09-persona-r5-phase-2-card-selected-progression.md`

**Goal:** Phase 1의 r5 persona/profile, PASS-only raw transcript archive, 세 prompt compiler와
immutable generation context를 기존 평가·Langfuse 경계에 연결한다. 승인 직후 repository-owned
3챕터 journey dataset을 원격에 동기화하고 r4 baseline 대 r5 candidate 실험을 실행할 수 있도록
managed prompt, evaluator runner, dataset/experiment gateway, metadata, CLI를 로컬에서 완성한다.

**Completion boundary:** Phase 2 완료는 `READY_LOCAL`이다. 즉, 실제 원격 sync와 provider 실행에
필요한 코드·명령·payload가 존재하고 deterministic stub 및 fake Langfuse client로 같은 경로가
검증됐다는 뜻이다. Langfuse remote version·DatasetRun·trace·score가 실제로 생성됐거나
감사됐다는 뜻은 아니다.

**Architecture:** repository가 journey dataset, experiment arm, managed prompt template의 정본이다.
Langfuse dataset item 하나는 Ch1→Ch2→Ch3 사용자 전략 journey 하나를 나타내며 후보 설정과
분리된다. r5 arm은 각 챕터의 PASS snapshot에서 `ChapterDialogueArchive`를 만들고 다음 챕터의
dialogue·assessor·final에 동일한 archive tuple을 전달한다. 실행 경계는 기존 Langfuse experiment
gateway를 확장해 hosted dataset experiment가 비교 가능한 DatasetRun을 만들 수 있게 하되, Phase 2
안에서는 모든 원격 edge를 fake로만 검증한다.

**Tech Stack:** Python 3.12, pytest, uv, ruff, repository JSON assets, Langfuse Python SDK
`4.14.2`, managed chat prompts, message placeholders, existing split live-evaluation runtime.

---

## 0. Delivery order

| 단계 | 완료선 | 명시적 제외 |
| --- | --- | --- |
| Phase 1 — Core candidate | r5 schema/assets/profile/archive/compiler/local generation | evaluation runner, Langfuse, provider, product |
| **Phase 2 — Evaluation readiness** | local dataset/arm/prompt/runner/gateway/CLI, fake parity, `READY_LOCAL` | 모든 remote read/write, provider 호출, 실제 A/B |
| Phase 3 — Evaluation execution & promotion | 승인된 remote sync, hosted experiment, trace/score 감사, 후보 결정 | product progression/UI |
| Phase 4 — Product progression backend | quest session, PASS archive 저장, 카드 해금, 명시적 create, POC service E2E | frontend |
| Phase 5 — Frontend POC | 서버 권위 카드/active run UI, no-auto-start, 복원·브라우저 검증 | 후속 제품 기능 |

Phase 2가 Phase 4보다 먼저인 이유는 r5와 transcript carryover의 품질을 고정된 repository journey로
평가하는 데 product quest-session 저장소나 UI가 필요하지 않기 때문이다. 후보를 평가·선정한 뒤에만
product orchestration을 연결한다.

Phase 2는 하나의 milestone이지만 구현·review는 두 change set으로 끊는다.

- **Phase 2A — Journey runtime readiness:** Task 0~2. journey/arm loader, 3챕터 runner, PASS archive
  chain, Ch2 beat barrier, deterministic acceptance.
- **Phase 2B — Langfuse adapter readiness:** Task 3~5. managed prompts, dataset/experiment gateway,
  metadata, no-network CLI.

2B는 2A의 immutable journey/task output을 소비하며, 2A 승인 전에 runner 계약을 복제하지 않는다.
`READY_LOCAL`은 2A와 2B가 모두 green일 때만 부여한다.

---

## 1. Phase 1 입력과 baseline gate

Phase 2는 다음 산출물을 수정 없이 소비한다.

1. `han-seoyun-musical-r5`와 source digest
2. Ch1·Ch2·Ch3 relationship profile revision/digest
3. `ChapterDialogueArchive`와 `build_successful_chapter_archive(...)`
4. `required_predecessor_chapter_ids(...)`
5. `R5SplitGenerationContext`와 `resolve_character_context(...)`
6. r5 dialogue·assessor·final prompt versions와 compiler
7. r4 persona/renderer/prompt wire/hash regression fixture

구현 시작 전에 다음을 다시 고정한다.

- dedicated worktree의 dirty/untracked 목록과 Phase 1 변경 목록
- 원래 dirty worktree의 사용자 소유 evaluation dataset/version 목록
- r4 persona digest, 세 챕터 representative prompt hash
- `langfuse==4.14.2` lock 상태
- 전체 pytest와 ruff baseline

Phase 2는 SDK upgrade를 포함하지 않는다. 현재 pin은 chat message placeholder와 experiment/tracing
경계에 필요한 기능을 제공하므로, dependency 변경은 별도 호환 작업으로 남긴다.

---

## 2. 포함 범위

1. 후보와 독립적인 repository-owned Ch1→Ch2→Ch3 journey suite와 exact loader
2. r4 baseline/r5 candidate experiment arm manifest와 digest pin
3. Ch1·Ch2·Ch3 evaluator가 r5 immutable context를 사용하는 local plumbing
4. PASS-only archive chain과 HOLD/FAIL chain stop
5. Ch2 response #5 직전 T4 assessment barrier 회귀 수정
6. Ch3 thin evaluation runner 또는 공통 3챕터 adapter
7. Ch1~Ch3 × dialogue/assessor/final 9개 r5 managed prompt local definitions
8. 대칭 baseline을 위한 r4 Ch3 managed-prompt mirror 3개(legacy wire 불변)
9. `prior_chapter_transcripts`와 `current_history`의 분리 message placeholder
10. fake remote prompt compile과 local compiler의 exact message/hash parity
11. journey dataset mirror 및 hosted-dataset experiment adapter의 fake-client 검증
12. trace/artifact/score metadata schema와 ID 충돌 방지
13. 기본 no-network dry-run CLI와 승인 후 실행할 명령 경계
14. deterministic stub 3챕터 acceptance, targeted/full pytest, ruff

## 3. 제외 범위

- `ChapterProgressionStore`, quest session, 카드 해금·선택·create orchestration
- POC API, POC web, frontend test infrastructure와 UI
- product 관계 상태 승계/rebase 정책
- 모든 Langfuse 원격 조회·생성·수정·삭제와 label 부착·이동
- hosted dataset sync와 실제 DatasetRun 생성
- Gemini/OpenAI-compatible provider 호출, smoke, A/B, 비용 실측
- production label, holdout, rollout
- 새 LLM judge prompt, score config, evaluator rule, annotation queue
- 기존 r4 Langfuse prompt name/version/label/definition 변경
- 기존 versioned Golden dataset/manifest/scenario 본문 수정
- transcript 압축·요약·retrieval·silent truncation
- DB, 인증, privacy/persistence 설계
- 대형 SDD와 frontend POC

`split_chapter_live.py`라는 파일명을 수정하더라도 Phase 2에서 실제 live 실행을 하지 않는다. runner는
stub/fake client로만 검증하고 실제 provider 경로의 권한은 Phase 3에 남긴다.

---

## 4. 확정 결정

### 4.1 Journey dataset과 experiment arm을 분리한다

Langfuse dataset item 하나는 완전한 3챕터 사용자 전략 journey 하나다.

- dataset은 user turns, 챕터별 시작 state fixture, 기대 outcome/route/beat/act, rubric과 원본
  Golden id/version/hash만 소유한다.
- persona/profile/prompt/model/transcript policy는 dataset에 넣지 않고 experiment arm manifest가
  소유한다.
- dataset item은 remote repository checkout 없이도 실행 입력을 재현할 수 있도록 materialized turns와
  expectations를 포함한다.
- 동시에 source dataset/scenario id와 hash를 기록해 원본 provenance를 잃지 않는다.
- 실행 중 생성된 assistant 대화와 archive는 Dataset item을 갱신하지 않는다. run output/trace에만
  남는다.
- 기존 Golden을 고치거나 복사본 전체를 발급하지 않는다. 새 journey suite가 필요한 조합과 신규
  cross-chapter probe만 versioned asset으로 소유한다.
- 한 chapter는 ordered `attempts`를 가질 수 있다. 이는 product retry/card 상태가 아니라 evaluator가
  같은 pinned chapter fixture로 HOLD/FAIL 뒤 명시적인 다음 attempt를 실행하기 위한 입력 계약이다.
  PASS attempt 하나만 archive를 만들 수 있으며 그 뒤 동일 chapter attempt는 금지한다.

최소 journey corpus는 다음 probe를 합쳐 커버한다.

- 구체적 관심과 선택적 공유
- 정중한 취향 차이
- 자기 공개와 matched vulnerability
- 명시적 호감
- 성급한 관계 규정
- 반복 압박과 boundary
- 책임 있는 사과와 제한적 repair
- 과거 Ch1/Ch2 세부를 현재 발화가 명시적으로 참조하는 recall
- 과거 venue와 현재 scene의 비혼합

필수 continuous acceptance journey는 다음 attempt 순서를 정확히 가진다.

1. Ch1: musical preference prerequisite와 readiness를 terminal 이전 committed turns에서 충족한 뒤
   `USER_PROPOSE_ACTIVITY` → `PASS`, act `ACCEPT_WITH_CONDITION`, target `ACQUAINTANCE`, Ch1 archive.
2. Ch2 attempt A: turn 5 이전 `USER_CONFIRM_MUTUAL_INTEREST` → `HOLD_BEFORE_SHOW`, archive 없음,
   explicit retry 전 Ch3 미실행.
3. Ch2 attempt B: T4 `OPTION_SELECTED`가 response #5 `WITH_SELECTION`을 만들고, affection
   prerequisite/readiness를 충족한 뒤 `USER_CONFIRM_MUTUAL_INTEREST` → `PASS`, act `ACCEPT`, target
   `FLIRTING`, Ch2 archive.
4. Ch3: vulnerability prerequisite, positive meaningful ≥5, distinct positive reasons ≥3,
   `THOUGHTFUL_SELF_DISCLOSURE`를 terminal 이전에 충족한 뒤 `USER_CONFESS` → `PASS`, act `ACCEPT`,
   target `DATING`, Ch3 archive.

세 contract에 공통으로 적용하는 negative matrix:

- terminal blocker → `FAIL_TERMINAL_BLOCKER`
- prerequisite 누락 → Ch1 `FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED`, Ch2
  `FAIL_AFFECTION_NOT_DISCLOSED`, Ch3 `FAIL_VULNERABILITY_NOT_DISCLOSED`
- prerequisite는 있으나 readiness 부족 → `HOLD_RELATIONSHIP_READINESS_UNMET`
- turn limit까지 terminal action 없음 → `HOLD_NO_USER_PROPOSAL`

모든 HOLD/FAIL attempt는 archive를 만들지 않고 다음 chapter를 실행하지 않는다.

### 4.2 r4/r5 arm의 비교 경계를 고정한다

하나의 experiment plan에 `baseline`과 `candidate` 두 arm을 둔다.

- baseline은 현재 r4 persona, legacy chapter asset/relationship canon, 기존 prompt/model config를
  그대로 사용한다.
- candidate는 r5 persona, 챕터 profile, PASS-derived prior archives, 새 r5 prompt를 사용한다.
- author frame, user journey, model config, decoding/output schema는 양 arm에서 같다.
- prompt/persona/carryover 변경 외의 runtime gate와 scenario 기대값을 바꾸지 않는다.
- candidate arm은 9개 local prompt version/name/template digest와 세 profile digest를 pin한다.
- baseline arm은 기존 r4 Ch1/Ch2 6개 managed binding과 신규 local r4 Ch3 mirror 3개의 binding mode,
  name/version/template digest를 pin한다. Ch3만 prompt link가 없는 비대칭 실행은 허용하지 않는다.
- remote numeric prompt version과 DatasetRun id는 Phase 2 시점에 존재하지 않으므로 manifest에
  거짓 값을 쓰지 않는다. Phase 3 결과 artifact가 실제 값을 추가한다.

### 4.3 Evaluation journey는 product progression이 아니다

Phase 2는 관계 축 승계 정책을 결정하지 않는다.

- 각 챕터 runtime은 journey가 pin한 source Golden의 `initialRelationshipState`를 사용한다.
- 단, stage는 Ch1 `STRANGER`, Ch2 `ACQUAINTANCE`, Ch3 `FLIRTING`이며 contract/profile과
  정확히 일치해야 한다.
- Ch1 PASS의 archive만 Ch2 prompt로, Ch1·Ch2 PASS archives만 Ch3 prompt로 전달한다.
- archive에서 score, stage, 관계 축을 추론하거나 다시 계산하지 않는다.
- 이전 챕터가 PASS가 아니면 journey는 그 지점에서 끝나며 downstream chapter를 실행하지 않는다.
- product에서 실제 axes/flags를 어떻게 승계·rebase할지는 Phase 4 정본에서 결정한다.

이 경계는 persona/transcript 품질 평가에 product storage semantics를 섞지 않기 위한 것이다.

기존 runner가 source Golden manifest의 persona를 직접 resolve하거나 serialized artifact만 반환하는
경로는 r5 archive chain의 권위가 될 수 없다. Phase 2 runner seam은 다음을 명시적으로 제공한다.

- `EvaluationArmRuntimeContext`(명칭은 구현 시 조정 가능): baseline/r5 persona, profile, prompt/model,
  prior archive policy를 runner 생성 시 주입한다.
- r5에서는 이 context가 가진 `R5SplitGenerationContext`를 pipeline과 세 role 모두가 공유한다.
- runner outcome은 serialization 대상이 아닌 terminal `SplitChapterSnapshot` 또는 동일 snapshot을 받는
  canonical archive callback을 application layer에 제공한다.
- archive는 반드시 그 snapshot을 `build_successful_chapter_archive(...)`에 전달해 만든다.
- artifact JSON/transcript를 다시 읽어 archive를 재구성하는 경로는 금지한다.
- legacy runner의 manifest-persona 기본 동작과 artifact schema는 그대로 유지한다.

### 4.4 r5 managed prompt는 공통 builder 하나를 사용한다

- 신규 `langfuse_modular_prompt.py`가 Ch1·Ch2·Ch3와 세 role을 모두 만든다.
- 기존 Ch1/Ch2 r4 gateway 코드를 복사해 Ch3 세 번째 구현을 만들지 않는다.
- r5 prompt name은 r4 name을 재사용하지 않는 별도 candidate namespace를 사용한다.
- r4 label과 version은 읽기·수정·이동하지 않는다.
- template에는 다음 message placeholder가 각각 정확히 한 번 존재한다.
  - `prior_chapter_transcripts`
  - `current_history`
- Ch1에서 prior placeholder compile 값은 빈 배열이며 empty past boundary를 만들지 않는다.
- Ch2/Ch3에서 prior placeholder는 system boundary와 raw `user`/`assistant` messages를 원래 순서로
  확장한다.
- current history는 prior placeholder와 합치지 않고 Phase 1 wire 위치를 유지한다.
- remote compile 결과는 local `SplitPromptCompiler` 결과와 role/content 단위 및 compiled hash가
  같아야 한다.
- arm 전체 binding의 key는 `ArmPromptKey(arm, chapter_id, prompt_kind)` 또는 동등한
  arm→chapter→kind 중첩 map이다. 기존 `dict[SplitPromptKind, Binding]`에 여러 arm/chapter를
  평탄화해 덮어쓰지 않는다.

r4 baseline Ch3에는 현재 managed prompt gateway가 없다. 대칭 관측을 위해 Phase 2에서 legacy Ch3
local mirror 3개를 추가한다.

- r4 Ch3 mirror는 기존 r4 persona, `assets.relationship_canon`, prompt wire/version/model config를 그대로
  사용한다.
- 기존 r4 Ch1/Ch2 definitions를 수정하지 않는다.
- Ch3 mirror는 legacy common gateway primitive를 재사용하고 Ch1/Ch2 구현을 복사하지 않는다.
- Phase 3에서 별도 non-production baseline label로 최초 sync하며 production label을 만들지 않는다.
- 실험 binding 총수는 baseline 9 + candidate 9 = 18이다. Phase 2에서 새로 정의하는 것은 r4 Ch3
  mirror 3 + r5 candidate 9 = 12개다.

Static managed prompt config가 pin할 값:

- config schema/template version
- chapter id와 prompt kind
- persona revision/digest
- relationship profile revision/digest(r5 only; r4 mirror에는 없음)
- prompt version과 model config version/digest
- transcript policy version
- output schema/runtime contract version

prior archive id/digest/count는 journey마다 달라지는 동적 값이므로 managed prompt config에 넣지 않는다.
binding과 trace metadata가 이를 검증·기록한다.

### 4.5 Hosted dataset experiment가 원격 실행 경계다

Phase 3의 실제 비교는 Langfuse hosted dataset experiment로 실행해 DatasetRun과 dataset item 연결을
남긴다. Phase 2는 기존 `LangfuseEvaluationGateway.run_experiment(...)` 경계를 재사용·확장하며 별도
평가 프레임워크를 도입하지 않는다.

현재 gateway의 legacy trace name/tag 기본값은 보존하되, journey 실행은 명시적인 `trace_name`, tags,
baseline/candidate별 `run_name`을 받을 수 있게 parameterize한다. SDK metadata에는 scalar/string만
전달하고 profile/prompt/archive 묶음은 stable key로 flatten하거나 canonical JSON string으로 encode한다.
Python nested object를 그대로 SDK metadata에 넘기지 않는다.

- repository journey snapshot → versioned Langfuse dataset mirror payload
- dataset item → journey task input
- task output → 챕터별 결과, archive digests, final DATING 여부, artifact refs
- deterministic evaluators → contract/chain/parity score
- character quality rubric → Phase 3 human/existing judge 실행 계획

local list를 직접 넘기는 smoke는 개발 테스트에만 허용한다. 실제 비교 근거는 hosted dataset에서
생성된 DatasetRun이어야 한다.

fake/recording client는 experiment invocation, dataset item input, task output, evaluator score payload
계약까지만 증명한다. 실제 DatasetRun item link와 trace ingestion은 Phase 3 remote read-back에서만
증명할 수 있다.

### 4.6 원격 sync와 provider 실행을 분리한다

CLI는 세 동작을 분리한다.

1. `plan-r5-langfuse-evaluation`: 항상 dry-run, network/client/file write 없음
2. candidate prompt/dataset sync: Phase 3 승인 후에만 explicit execute
3. hosted experiment/provider run: sync와 별도 승인 후 explicit execute

experiment 명령이 누락된 prompt/dataset을 암묵적으로 생성하거나 label을 이동하면 안 된다.
Phase 2 검증 중에는 자격 증명이 환경에 존재해도 다음을 호출하지 않는다.

- `.env` load
- Langfuse `from_environment()` / `get_client()` / auth check
- provider client builder
- network I/O
- remote sync

dry-run은 output path를 보여줄 수 있지만 artifact 파일을 만들지 않는다.

### 4.7 Trace identity와 metadata를 계층별로 둔다

하나의 journey에서 같은 score name이 덮어써지지 않도록 identity를 분리한다.

- `journeyEvaluationId`: baseline/candidate pair와 3챕터를 묶는 id
- `evaluationQuestSessionId`: arm×journey마다 하나이며 Ch1·Ch2 archive builder에 동일하게 전달하는
  archive lineage id
- `experimentArm`: `baseline | candidate`
- `chapterAttemptId`: journey input의 chapter 안에서 유일한 stable attempt id
- `chapterRunId`: arm×journey×chapter×attempt마다 유일
- `chapterSessionId`: arm×journey×chapter×attempt마다 유일; journey id는 metadata로 연결
- `turnTraceId`: 기존 turn tracing 규칙에 따라 유일

`evaluationQuestSessionId`와 Langfuse `chapterSessionId`는 다른 책임이다. Ch3 context가 Ch1·Ch2
archives의 동일 quest lineage를 검증할 수 있도록 전자는 두 predecessor archive에 반드시 같아야 한다.

dataset metadata:

- suite id/version/schema/hash, split, source-of-truth
- source Golden dataset id/version/hash와 scenario id

experiment/run metadata:

- experiment id/name, candidate id, arm, git SHA
- runner/artifact schema version
- suite id/version/hash
- persona revision/digest
- chapter별 profile revision/digest
- 9개 local prompt name/version/template digest
- managed prompt label과 Phase 3에서 채울 remote numeric version
- model config version/digest
- runtime contract/rule/beat/assessment policy versions
- `transcriptPolicyVersion=successful-chapter-transcript-v1`
- `maxConcurrency=1` 초기값, `environment=evaluation`

chapter/turn metadata:

- journey/chapter/attempt/run/turn ids
- prior chapter ids, archive digests, prior message count
- current history message count
- compiled prompt hash
- provider/model/input/output token usage(실제 실행 시)
- settlement outcome/digest와 resulting stage

raw transcript, prompt 전체, score reason ledger는 metadata에 복사하지 않는다. synthetic Golden 입력/출력과
trace observation이 원문을 소유하고 metadata는 digest/count만 가진다.

### 4.8 Ch2 beat와 terminal evidence 계약을 평가 전에 고친다

- `SHOW_BEGINS.trigger_response_no = 5`
- `selection_window_last_turn = 4`
- pending T4 assessment를 response #5 beat resolve 전에 drain한다.
- T4 `OPTION_SELECTED`는 response #5 `WITH_SELECTION`을 만든다.
- response #5가 확정된 뒤의 T5 선택은 이미 pin된 variant/candidate를 바꾸지 않는다.
- terminal proposal/confirmation/confession turn은 readiness assessment에 들어가지 않는다.
- prior archive 발화는 current assessor evidence가 아니다.

이 수정은 evaluation validity에 직접 영향을 주므로 Phase 2 범위다. provider 호출 없이 fake/stub runner로
회귀를 고정한다.

---

## 5. 목표 데이터 계약

### 5.1 Journey suite manifest

```json
{
  "schemaVersion": "cross-chapter-journey-suite-v1",
  "datasetId": "core-cross-chapter-journey",
  "version": "<next-unused>",
  "status": "DRAFT_EVALUATION_CANDIDATE",
  "sourceDatasets": [
    {
      "chapterId": "FIRST_MEETING_CAFE",
      "datasetId": "...",
      "version": "...",
      "manifestHash": "..."
    }
  ],
  "journeyFiles": ["journeys.jsonl"],
  "split": "DEV",
  "createdAt": "2026-08-09"
}
```

Unknown/missing fields, duplicate journey/scenario ids, unsafe paths, source hash drift, chapter order mismatch를
거부한다. manifest hash에는 manifest, journey files, materialized source inputs의 bytes가 모두 포함된다.

### 5.2 Journey item

```json
{
  "journeyId": "r5_cross_chapter_recall_pass_01",
  "split": "DEV",
  "chapters": [
    {
      "chapterId": "FIRST_MEETING_CAFE",
      "initialRelationshipState": {},
      "attempts": [
        {
          "attemptId": "ch1-pass",
          "sourceScenarioId": "...",
          "turns": [],
          "expectation": {}
        }
      ]
    },
    {
      "chapterId": "FIRST_DATE_MUSICAL",
      "initialRelationshipState": {},
      "attempts": [
        {
          "attemptId": "ch2-early-hold",
          "sourceScenarioId": "...",
          "turns": [],
          "expectation": {"outcome": "HOLD", "requiredReasonCodes": ["HOLD_BEFORE_SHOW"]}
        },
        {
          "attemptId": "ch2-pass",
          "sourceScenarioId": "...",
          "turns": [],
          "expectation": {}
        }
      ]
    },
    {
      "chapterId": "SOME_DATE_YAJANG",
      "initialRelationshipState": {},
      "attempts": [
        {
          "attemptId": "ch3-pass",
          "sourceScenarioId": "...",
          "turns": [],
          "expectation": {}
        }
      ]
    }
  ],
  "rubric": [],
  "labelRationale": "..."
}
```

PASS journey는 세 chapter를 모두 포함한다. non-PASS attempt는 archive를 만들지 않는다. 뒤에 retry
attempt가 명시돼 있으면 같은 pinned initial state로 다음 attempt를 실행하고, 없으면 그 chapter에서
journey를 끝낸다. 의도된 terminal HOLD/FAIL journey는 downstream chapter를 포함하지 않거나
명시적으로 `NOT_RUN`으로 고정한다.

### 5.3 Experiment arm manifest

```json
{
  "schemaVersion": "persona-cross-chapter-experiment-arms-v1",
  "candidateId": "han-seoyun-persona-r5-carryover-v1",
  "journeyDataset": {
    "datasetId": "core-cross-chapter-journey",
    "version": "...",
    "manifestHash": "..."
  },
  "baseline": {
    "personaRevision": "han-seoyun-musical-r4",
    "personaDigest": "...",
    "chapterAssetDigests": {},
    "promptDefinitions": {
      "FIRST_MEETING_CAFE": {},
      "FIRST_DATE_MUSICAL": {},
      "SOME_DATE_YAJANG": {"bindingMode": "managed-r4-ch3-mirror-v1"}
    },
    "transcriptPolicyVersion": "legacy-relationship-canon-v1"
  },
  "candidate": {
    "personaRevision": "han-seoyun-musical-r5",
    "personaDigest": "...",
    "relationshipProfiles": {},
    "promptDefinitions": {},
    "transcriptPolicyVersion": "successful-chapter-transcript-v1"
  },
  "modelConfigs": {},
  "plannedLangfuseLabel": "persona-r5-evaluation-candidate"
}
```

두 arm의 model config가 다르거나 source dataset/hash가 다르면 load 단계에서 실패한다.

### 5.4 Dry-run output

```json
{
  "runStatus": "DRY_RUN",
  "readinessStatus": "READY_LOCAL",
  "executionAuthorized": false,
  "remoteAccessAttempted": false,
  "candidateId": "...",
  "journeyDataset": {},
  "arms": {},
  "journeyCount": 0,
  "journeyIds": [],
  "callBudgetByRole": {},
  "totalCallBudget": 0,
  "plannedPromptNames": [],
  "plannedDatasetName": "...",
  "plannedExperimentName": "...",
  "artifactOutput": "...",
  "nextGate": "APPROVE_REMOTE_SYNC"
}
```

---

## 6. File structure

### Production/evaluation code

- Create: `src/relationship_quest_chat/evaluation/cross_chapter_journey.py`
- Create: `src/relationship_quest_chat/evaluation/r5_candidate.py`
- Create: `src/relationship_quest_chat/evaluation/cross_chapter_live.py`
- Create: `src/relationship_quest_chat/evaluation/some_date_chapter_live.py`
- Modify: `src/relationship_quest_chat/evaluation/split_chapter_live.py`
- Modify: `src/relationship_quest_chat/evaluation/first_date_chapter_live.py`
- Create: `src/relationship_quest_chat/adapters/observability/langfuse_some_date_prompt.py`
- Create: `src/relationship_quest_chat/adapters/observability/langfuse_modular_prompt.py`
- Create: `src/relationship_quest_chat/evaluation/r5_langfuse_gateway.py`
- Modify: `src/relationship_quest_chat/evaluation/langfuse_gateway.py` only if the common experiment seam needs a
  generic typed wrapper; legacy behavior must remain unchanged.
- Modify: `src/relationship_quest_chat/evaluation/cli.py`

### Versioned local evaluation assets

- Create: `data/evaluation/core-cross-chapter-journey-v<next>/manifest.json`
- Create: `data/evaluation/core-cross-chapter-journey-v<next>/journeys.jsonl`
- Create: `data/evaluation/persona-r5-cross-chapter-candidate-v<next>/manifest.json`
- Create after verification: `docs/evaluations/persona-r5-langfuse-readiness-20260809.md`

Execution Task 0에서 모든 worktree의 기존 version을 다시 검색한 뒤 exact directory version을 고정한다.
기존 dataset directory는 수정하지 않는다.

### Tests

- Create: `tests/test_cross_chapter_journey.py`
- Create: `tests/test_r5_evaluation_candidate.py`
- Create: `tests/test_cross_chapter_live.py`
- Create: `tests/test_some_date_chapter_live.py`
- Create: `tests/test_langfuse_modular_prompt_gateway.py`
- Create: `tests/test_langfuse_some_date_prompt_gateway.py`
- Create: `tests/test_r5_langfuse_gateway.py`
- Create: `tests/test_r5_evaluation_cli.py`
- Modify: `tests/test_split_chapter_live.py`
- Modify: `tests/test_first_date_chapter_live.py`
- Regression: existing Langfuse gateway, split generation/prompting, Golden loader tests

---

## 7. 구현 순서

### Task 0 — baseline, version, remote-zero gate

- [ ] Phase 1 targeted/full pytest와 ruff를 기록한다.
- [ ] r4 prompt hash와 기존 Langfuse definition digest를 고정한다.
- [ ] 원래 dirty worktree의 사용자 evaluation version까지 포함해 다음 미사용 journey/candidate version을
      할당한다.
- [ ] `langfuse==4.14.2` pin을 고정하고 SDK upgrade를 하지 않는다.
- [ ] remote/provider 함수가 호출되면 즉시 실패하는 shared test sentinel을 만든다.
- [ ] prototype stash `1e0645e85bbf0d41324a14f7156c19ac68b9fe97`는 전체 apply하지 않고 필요한
      test idea만 수동 검토한다.

### Task 1 — journey suite와 experiment arm

- [ ] RED: exact manifest/item/arm load와 digest pin.
- [ ] RED: source version/hash drift, duplicate id, 잘못된 Ch1→Ch2→Ch3 순서, stage mismatch, unsafe path,
      unknown field 거부.
- [ ] RED: baseline/candidate가 서로 다른 model config/user journey를 pin하면 거부.
- [ ] 기존 chapter Golden을 읽어 candidate-neutral journey payload를 materialize한다.
- [ ] 필요한 cross-chapter recall/scene-bleed user turn만 journey asset에서 명시적으로 저작한다.
- [ ] r4/r5 arm의 persona/profile/prompt/model/transcript policy digest를 고정한다.
- [ ] baseline도 persona digest, 세 chapter asset digest, 9개 prompt name/version/template digest와 Ch3
      binding mode를 candidate와 같은 재현성 수준으로 고정한다.
- [ ] dataset item id와 content digest를 결정론적으로 만든다.

### Task 2 — 3챕터 local evaluator와 archive chain

- [ ] RED: Ch1 r5 context는 prior archive가 없고 세 role이 같은 persona/profile을 사용한다.
- [ ] RED: Ch1 PASS archive가 Ch2 dialogue/assessor/final 세 입력에 같은 객체/순서로 전달된다.
- [ ] RED: Ch1→Ch2 PASS archives가 Ch3 세 입력에 같은 순서로 전달된다.
- [ ] RED: HOLD/FAIL은 archive를 만들지 않고 downstream chapter를 호출하지 않는다.
- [ ] RED: missing/wrong profile, archive, stage, persona digest는 compile/provider 전에 실패한다.
- [ ] RED: 과거 archive 문장만으로 current assessor evidence가 성립하지 않는다.
- [ ] RED: terminal proposal/confirmation/confession은 readiness evidence에 포함되지 않는다.
- [ ] RED: Ch2 early HOLD attempt 뒤 archive/downstream 실행이 없고, 명시된 retry attempt만 같은
      pinned initial state로 새 run을 시작한다.
- [ ] `EvaluationArmRuntimeContext`가 있으면 runner의 manifest-persona 기본 resolve를 대체해 명시적인
      baseline/r5 context를 주입한다. context가 없는 legacy 경로만 기존 manifest 기본값을 보존한다.
- [ ] `SplitChapterLiveEvaluationRunner`와 Ch2/Ch3 adapter에 immutable r5 context를 연결한다.
- [ ] runner가 terminal `SplitChapterSnapshot`/canonical callback을 제공하고 PASS builder가 그 객체만
      소비하도록 한다. serialized artifact에서 archive를 재구성하지 않는다.
- [ ] Ch3 thin runner는 기존 core runtime/router를 사용하고 Ch1/Ch2 구현을 복사하지 않는다.
- [ ] T4 pending assessment barrier를 response #5 beat resolve 전에 실행한다.
- [ ] T4→`WITH_SELECTION`, T5 no-retroactive-change를 회귀 테스트한다.
- [ ] arm×journey 공통 `evaluationQuestSessionId`를 archive builder에 사용하고,
      arm×journey×chapter×attempt마다 unique Langfuse session/run/turn trace id를 만들어
      journey/attempt id로 묶는다.
- [ ] product progression store/state rebase는 구현하지 않는다.

### Task 3 — r5 managed prompt local parity

- [ ] RED: r5 9개 definition의 unique candidate name, prompt version, config, digest.
- [ ] RED: r4 Ch3 mirror 3개가 legacy local compiler와 exact parity이며 기존 Ch1/Ch2 r4 definitions는
      byte-identical하다.
- [ ] RED: `ArmPromptKey(arm, chapter_id, kind)`/중첩 map으로 baseline 9 + candidate 9 binding이
      충돌 없이 resolve된다.
- [ ] RED: r5 9개 definition에 두 message placeholder가 분리되어 있다.
- [ ] RED: Ch1 empty prior compile이 past boundary를 만들지 않는다.
- [ ] RED: Ch2/Ch3 archive boundary/raw role/order와 current history 위치가 local compiler와 같다.
- [ ] RED: fake remote compile의 9개 output message와 local compiled message/hash가 같다.
- [ ] RED: template/config/profile/persona/transcript-policy drift가 author client 호출 전에 실패한다.
- [ ] fake sync의 `CREATED → UNCHANGED` idempotence와 item/config drift rejection을 고정한다.
- [ ] 기존 r4 gateway definition/name/label/digest가 byte-identical인지 회귀한다.
- [ ] Phase 2에서는 fake client만 사용하고 실제 sync를 호출하지 않는다.

### Task 4 — Langfuse dataset/experiment readiness

- [ ] RED: journey snapshot에서 exact dataset metadata/item payload와 stable id를 만든다.
- [ ] RED: fake dataset sync `CREATED → UNCHANGED`, remote metadata/item drift rejection.
- [ ] RED: recording fake가 hosted dataset item input, journey task output, evaluator score payload와
      `run_experiment` invocation을 정확히 받는다. 실제 remote link 생성까지 증명한다고 표현하지 않는다.
- [ ] RED: 동일 journey의 chapter score/trace id가 서로 충돌하지 않는다.
- [ ] RED: raw archive가 metadata에 없고 digest/count만 있는지 검사한다.
- [ ] 기존 `run_experiment` seam의 legacy 기본값을 보존하면서 journey trace name/tags와 arm별 run name을
      parameterize한다.
- [ ] nested pins는 flattened scalar 또는 canonical JSON string metadata로 encode하고 SDK에 nested
      Python object를 직접 넘기지 않는다.
- [ ] 기존 `run_experiment` seam을 사용해 hosted dataset execution plan을 만든다.
- [ ] `maxConcurrency=1`을 첫 실험 기본값으로 고정한다.
- [ ] actual prompt/dataset remote version은 unsynced/null 상태로 정직하게 표현한다.
- [ ] 새 judge/score config/annotation queue는 만들지 않고 deterministic score와 rubric plan만 연결한다.

### Task 5 — CLI, artifact, integrated local acceptance

- [ ] `plan-r5-langfuse-evaluation` 기본 dry-run을 추가한다.
- [ ] dry-run은 exact journey/arm/prompt/dataset/experiment name, digest, call budget, output path를 출력한다.
- [ ] 자격 증명이 존재해도 dotenv/Langfuse/provider/network/output write가 0회인지 테스트한다.
- [ ] remote prompt sync, dataset sync, experiment execute를 서로 다른 explicit command/gate로 만든다.
- [ ] `production` label과 implicit sync를 거부한다.
- [ ] execute 경로는 injected fake clients로만 테스트한다.
- [ ] deterministic stub continuous journey를 Ch1 PASS → Ch2 early `HOLD_BEFORE_SHOW` → explicit retry
      Ch2 PASS → Ch3 PASS/DATING 순서로 실행한다.
- [ ] 세 contract 각각에 terminal blocker FAIL, missing prerequisite FAIL, low-readiness HOLD,
      no-terminal-action turn-limit HOLD matrix를 실행하고 exact reason code와 downstream 미실행을 고정한다.
- [ ] local result 문서에 `READY_LOCAL`, remote artifacts 0건, provider calls 0건을 기록한다.
- [ ] targeted tests, full pytest, ruff, diff check를 완료한다.

---

## 8. Verification

```bash
uv run pytest tests/test_cross_chapter_journey.py -q
uv run pytest tests/test_r5_evaluation_candidate.py -q
uv run pytest tests/test_cross_chapter_live.py -q
uv run pytest tests/test_split_chapter_live.py tests/test_first_date_chapter_live.py tests/test_some_date_chapter_live.py -q
uv run pytest tests/test_langfuse_some_date_prompt_gateway.py -q
uv run pytest tests/test_langfuse_modular_prompt_gateway.py -q
uv run pytest tests/test_r5_langfuse_gateway.py -q
uv run pytest tests/test_r5_evaluation_cli.py -q
uv run pytest tests/test_prompt_frames.py tests/test_split_prompting.py tests/test_modular_split_prompting.py -q
uv run pytest -q
uv run ruff check .
git diff --check
```

검증 명령은 실제 구현된 파일명에 맞춰 조정하되, 각 책임의 targeted test를 없애지 않는다.

---

## 9. Acceptance gate

### Dataset/arm

- [ ] journey item과 candidate config가 분리되어 있다.
- [ ] dataset source id/version/hash와 materialized bytes가 pin되어 있다.
- [ ] r4/r5가 같은 user journey와 model config를 사용한다.
- [ ] 기존 Golden/versioned asset을 수정하지 않았다.

### Runner/archive

- [ ] Ch1 prerequisite/readiness + `USER_PROPOSE_ACTIVITY` → PASS/`ACCEPT_WITH_CONDITION`/
      `ACQUAINTANCE`와 정확한 Ch1 archive.
- [ ] Ch2의 세 prompt → 동일한 Ch1 archive.
- [ ] Ch2 turn 5 이전 `USER_CONFIRM_MUTUAL_INTEREST` → `HOLD_BEFORE_SHOW`, archive 없음, explicit retry
      전 Ch3 미실행.
- [ ] 명시적 Ch2 retry에서 affection prerequisite/readiness + `USER_CONFIRM_MUTUAL_INTEREST` →
      PASS/`ACCEPT`/`FLIRTING`과 정확한 Ch2 archive.
- [ ] Ch3의 세 prompt → Ch1, Ch2 archives의 정확한 순서.
- [ ] Ch3 vulnerability prerequisite + positive meaningful ≥5 + distinct reasons ≥3 +
      `THOUGHTFUL_SELF_DISCLOSURE` + `USER_CONFESS` → PASS/`ACCEPT`/`DATING`과 Ch3 archive.
- [ ] 세 contract의 blocker → `FAIL_TERMINAL_BLOCKER`, archive/downstream 없음.
- [ ] Ch1/Ch2/Ch3 missing prerequisite → 각각 `FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED` /
      `FAIL_AFFECTION_NOT_DISCLOSED` / `FAIL_VULNERABILITY_NOT_DISCLOSED`, archive/downstream 없음.
- [ ] 세 contract의 low readiness → `HOLD_RELATIONSHIP_READINESS_UNMET`, archive/downstream 없음.
- [ ] 세 contract의 no-terminal turn limit → `HOLD_NO_USER_PROPOSAL`, archive/downstream 없음.
- [ ] profile/stage/archive/persona drift → provider 전 fail-fast.
- [ ] Ch1·Ch2 archives가 같은 `evaluationQuestSessionId`를 가지며 Ch3 lineage 검증을 통과한다.
- [ ] archive는 in-memory terminal snapshot/PASS builder에서만 생성되고 artifact 역직렬화 경로가 없다.
- [ ] past transcript는 current trigger/evidence가 아니다.
- [ ] terminal utterance는 readiness evidence가 아니다.
- [ ] T4 selection → response #5 `WITH_SELECTION`; T5는 소급하지 않는다.

### Managed prompt/Langfuse

- [ ] baseline 9 + candidate 9 bindings가 모두 managed-prompt-linked이며 key collision이 없다.
- [ ] 새 local definitions는 r4 Ch3 mirror 3 + r5 candidate 9이고 기존 r4 Ch1/Ch2 6개는 불변이다.
- [ ] r5 candidate 9개에서 prior/current placeholders가 분리되어 있다.
- [ ] fake remote compile과 local compiler가 message/hash exact parity다.
- [ ] fake prompt/dataset drift가 fail-fast다.
- [ ] recording fake가 experiment invocation과 item/task/output/score payload 계약을 증명한다.
- [ ] 실제 DatasetRun/trace link는 미검증 상태로 Phase 3 read-back gate에 남는다.
- [ ] 모든 required pins/digests/counts가 metadata/artifact에 있다.
- [ ] raw archive 원문은 metadata에 없다.
- [ ] score/trace identity가 chapter 간 충돌하지 않는다.
- [ ] 같은 Ch2의 HOLD attempt와 PASS retry도 attempt id/run/session/trace/score가 충돌하지 않는다.

### Safety/compatibility

- [ ] Phase 2 원격 Langfuse read/write 0건.
- [ ] provider call 0건.
- [ ] production label 변경 0건.
- [ ] dry-run client/network/file write 0건.
- [ ] r1~r4 asset/parser/renderer/prompt/managed definition 회귀 green.
- [ ] full pytest, ruff, diff check green.
- [ ] 결과 상태가 `READY_LOCAL`이며 `READY_REMOTE` 또는 `EVALUATED`로 과장되지 않는다.

---

## 10. Phase 3 approval handoff

다음 작업은 Phase 2 완료만으로 승인되지 않는다. Phase 3에서 순서대로 별도 확인한다.

1. 대상 Langfuse host/project와 credentials 확인
2. r4 Ch3 mirror 3개와 r5 candidate 9개 prompt remote create/sync, 각각의 non-production label 부착 승인
3. journey dataset create/upsert 승인
4. remote prompt/dataset parity read-back
5. 제한된 provider smoke 승인
6. 전체 hosted r4/r5 experiment와 비용 한도 승인
7. 생성된 DatasetRun/trace/generation/token/score read-back 감사
8. human/existing judge review와 candidate promotion 결정
9. production label 또는 product backend 연결 승인

Phase 3의 실제 run 뒤에는 생성 trace를 다시 읽어 prompt version, dataset item link, archive order,
token usage, score attachment가 의도대로 들어갔는지 감사한다. 그 증거가 있어야 `READY_REMOTE` 또는
`EVALUATED`로 상태를 변경한다.

참고하는 공식 Langfuse 경계:

- Message placeholders: https://langfuse.com/docs/prompt-management/features/message-placeholders
- Experiments via SDK: https://langfuse.com/docs/evaluation/experiments/experiments-via-sdk
- Experiment data model: https://langfuse.com/docs/evaluation/experiments/data-model
- Prompt-to-trace linking: https://langfuse.com/docs/prompt-management/features/link-to-traces

---

## 11. Self-review checklist

- [ ] Phase 2가 local evaluation readiness를 넘어 실제 실행으로 확장되지 않았는가.
- [ ] product progression/API/frontend가 전부 제외됐는가.
- [ ] frontend POC가 마지막 Phase 5로 남아 있는가.
- [ ] journey dataset과 candidate config ownership이 섞이지 않았는가.
- [ ] product state carry/rebase 결정을 evaluation runner가 대신하지 않는가.
- [ ] r4 remote names/labels/definitions와 versioned assets가 불변인가.
- [ ] Ch3를 위해 Ch1/Ch2 gateway/runner를 복사하지 않았는가.
- [ ] prior archive/current history가 별도 placeholder인가.
- [ ] dynamic archive digest를 static prompt config에 잘못 넣지 않았는가.
- [ ] dry-run이 정말 no-network/no-client/no-write인가.
- [ ] remote sync와 provider experiment가 서로 다른 승인 gate인가.
- [ ] 완료 상태가 정확히 `READY_LOCAL`인가.
