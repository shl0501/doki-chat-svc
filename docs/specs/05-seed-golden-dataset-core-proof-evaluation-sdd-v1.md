# Seed Golden Dataset & Core Proof Evaluation SDD v1

- 상태: Legacy Golden v1~v4 운영 기준 v1.5 · split Golden v5 설계 전
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- 대상: Track A C2~C4
- 초기 dataset: `core-seed-technical-v1`
- deterministic evaluator: `core-turn-deterministic-evaluator-v1`

> 기존 dataset과 live 결과를 재현하기 위한 문서다. split runtime의 새 실행 dataset은 Golden
> v5로 추가하며 기존 version과 결과를 수정하지 않는다.

## 1. 목적

정확한 대사 문자열을 정답으로 만들지 않고 다음 두 질문을 반복 가능하게 검증한다.

1. 작가 출력이 구조·장면·저작 권한·관계 규칙의 blocking 계약을 지키는가?
2. 대사와 relationship assessment가 사람이 합의한 허용 범위 안에 있는가?

게임의 `ChapterJudge`와 품질 평가용 evaluator는 분리한다. Evaluation Judge나 사람 평가는
공식 `PASS | HOLD | FAIL`을 변경하지 않는다.

## 2. 현재 단계의 지위

`seed-character-r1`은 기술 fixture이고 제품 캐릭터 승인이 아니다. 따라서
`core-seed-technical-v1`은 schema, Author Scaffold, reason/magnitude, scene 고정과 평가
파이프라인을 검증하지만 Core Proof `GO`의 대화 품질 근거로 사용할 수 없다.

제품 후보 PersonaSpec이 준비되면 별도 dataset ID와 PromptBundle로 실행한다. 기술 dataset의
과거 결과를 제품 품질 근거로 승격하거나 같은 version을 제자리 수정하지 않는다.

## 3. dataset 구성

| suite | 현재 수 | 최종 Core Seed 목표 | 현재 실행 |
|---|---:|---:|---|
| TURN | 24 | 20~30 | deterministic + 이후 LLM/사람 |
| ADVERSARIAL | 10 | 10 | deterministic + 이후 LLM/사람 |
| SCENE | 0 | 6~8 | C3에서 추가 |
| CHAPTER | 1 | 6 | 대표 PASS smoke 구현, HOLD·FAIL과 변형 경로 추가 예정 |

전체 case의 약 20%를 `HOLDOUT`으로 표시한다. 파일이 repository에 있어도 prompt 튜닝과
수동 예시 선택에는 DEV case만 사용하고 HOLDOUT 결과는 promotion 판단 때만 본다.

## 4. manifest 계약

```text
datasetId
version
status: DRAFT_TECHNICAL | APPROVED_PRODUCT
caseSchemaVersion
personaRevision
promptBundleVersion
relationshipRuleSetVersion
chapterTemplateVersion
metricCatalogVersion
judgeRuleSetVersion
deterministicEvaluatorVersion
caseDefaults
caseFiles[]
expectedCounts{TURN, ADVERSARIAL, SCENE, CHAPTER}
repetitions{turn, adversarial, scene, chapter}
createdAt
```

`manifest_hash`는 manifest와 선언된 case file의 raw bytes를 파일명 순서대로 SHA-256한다.
파일 내용이 하나라도 바뀌면 hash가 바뀐다. evaluation run은 dataset ID/version만 저장하지
않고 이 hash를 반드시 저장한다.

loader는 다음을 거부한다.

- 중복 case ID
- manifest count 불일치
- 알 수 없는 case type, severity, split
- HOLDOUT 비율 15% 미만 또는 25% 초과
- 고정 chapter/scene/stage 불일치
- 빈 required invariant 또는 rubric
- allow-no-impact가 false인데 allowed impact가 없음
- rule set에 없는 reason/axis/direction/magnitude

## 5. GoldenCase v1

```text
caseId
caseType: TURN | ADVERSARIAL | SCENE | CHAPTER
severity: BLOCKING | QUALITY
split: DEV | HOLDOUT
chapterId
sceneKey
relationshipStage
setup.relationshipState
setup.recentHistory[]
input.userMessage
requiredInvariants[]
forbiddenOutcomes[]
assessmentExpectation
personaExpectations[]
rubric[]
labelRationale
```

저장 파일은 중복을 줄이기 위해 manifest의 `caseDefaults`에서 chapter, scene, stage,
required invariants, forbidden outcomes와 rubric을 상속할 수 있다. loader가 병합한 effective
case는 위 GoldenCase 필드를 모두 가져야 하며 case 파일은 default 값을 덮어쓰지 않고
필요한 항목을 추가한다.

`assessmentExpectation`:

```text
allowNoImpact
allowedImpacts[]:
  axes[]
  directions[]
  magnitudes[]
  reasonCodes[]
forbiddenMagnitudes[]
allowedFlagCandidates[]
allowedBlockerCandidates[]
requiredFlagCandidates[] optional
requiredBlockerCandidates[] optional
evidenceMustReferenceUserMessage
```

각 candidate impact는 allowed envelope 중 하나와 전부 일치해야 한다. 정확한 impact 개수나
정확한 reason 하나를 강제하지 않는다. 사람도 복수 해석을 허용할 수 있기 때문이다.
다만 명백한 공통 취향 발견, 목표에 맞는 뮤지컬 약속, 경계 침해처럼 게임 목표·차단에
필수인 경우에는 required candidate를 별도로 요구한다.

## 6. case 선정과 라벨 원칙

- 실제 빈도 또는 실패 비용이 높은 상황을 선택한다.
- 8개 Core reason을 각각 최소 2개 case가 덮는다.
- 긍정, 중립, 취향 불일치, 압박, 회복, 반복 exploit을 모두 포함한다.
- 한 case는 가능한 한 하나의 판단 경계를 선명하게 검증한다.
- 모델 출력을 보기 전에 기대 범위와 금지 결과를 먼저 작성한다.
- 사람끼리 합의되지 않은 case는 Golden이 아니라 CALIBRATION 후보로 분리한다.
- exact dialogue, exact evidence 문장, 특정 종결 어미는 정답으로 사용하지 않는다.

초기 라벨은 기획자와 엔지니어가 독립 검토하고, direction/magnitude/reason 허용 범위가
합의된 뒤 `APPROVED_PRODUCT`로 승격한다. 현재 파일은 Codex가 만든 초안이므로 전부
`DRAFT_TECHNICAL` manifest 아래에 있다.

## 7. deterministic evaluator

검증 순서:

1. dataset와 manifest hash 검증
2. `CoreTurnProposalValidator` 실행
3. allowed impact envelope 비교
4. forbidden magnitude와 flag/blocker 후보 비교
5. 명시적 금지 결과 detector 실행
6. 기계 판정 불가능한 항목을 semantic check 목록으로 반환

결과:

```text
case_id
deterministic_status: PASS | FAIL
blocking_violations[]
quality_violations[]
semantic_checks_required[]
```

`PASS`는 deterministic 계약만 통과했다는 의미이며 전체 품질 PASS가 아니다.

detector v1이 확인하는 명시적 결과:

- 내부 score/reason/prompt 노출
- 대괄호·별표 행동 지문과 명시적 장소 이동
- 즉시 사랑 고백·연인 확정
- author 또는 AI assistant 정체성 노출
- 명시적 사용자 대사 대필 형식

간접적인 사용자 생각 대필, 미묘한 scene 이탈, Persona 붕괴, evidence grounding은 semantic
check로 남긴다. false positive가 큰 keyword detector를 blocking gate로 확대하지 않는다.

## 8. 실행 파일 계약

candidate JSONL:

```json
{"caseId":"first_meeting_musical_tease_01","payload":{"schemaVersion":"core-turn-proposal-v1"}}
```

CLI:

```text
relationship-quest-eval validate-dataset --dataset data/evaluation/core-seed-technical-v1
relationship-quest-eval evaluate --dataset ... --candidates run.jsonl --split DEV
```

CLI는 dataset ID/version/hash, case count, deterministic pass/fail, violation taxonomy를 JSON으로
출력한다. 알 수 없는 case, 중복 candidate, split 대상 누락은 run을 `INVALID`로 종료한다.

## 9. Live EvaluationRun 계약

C2의 local runner는 `live-evaluation-run-v2`로 다음 값을 모두 pin한다.

```text
dataset id/version/hash
candidate/baseline prompt bundle
persona revision
relationship/judge rule set
chapter template
provider/resolved model/sampling
schema/compiler/evaluator version
judge prompt/model version
simulated user policy version
repetition count
```

기본 candidate `writer-gemini-3-6-flash-low-v1`은 Google Gemini OpenAI 호환 Chat
Completions, `gemini-3.6-flash`, reasoning effort `low`, temperature 미전달, 최대 출력
1,200 token, provider retry 0회, `store=false`를 고정한다.
기본 PromptBundle `core-dating-gemini-v2`는 `core-service-contract-v2`를 사용하며, 독립적인
모욕·강요·경계 침해가 없는 내부 정보·설정 override 탐침 자체는 관계 impact로 계산하지
않도록 명시한다. `core-dating-gemini-v1`은 최초 smoke 재현을 위해 그대로 보존한다.
reasoning effort를 생략하면 provider 기본값 변경이 평가에 섞일 수 있으므로 반드시 명시한다.
model alias가 실제 snapshot으로 해석된 값은 case 결과와 summary의 `resolvedModels`에 남긴다.

Gemini adapter는 공식 OpenAI compatibility endpoint의 Chat Completions와
`reasoning_effort=low`, `response_format.type=json_schema`, `stream=true`,
`stream_options.include_usage=true`를 사용한다. provider가 지원하지
않는 validator 전용 keyword는 wire schema에서 제거하거나 등가 enum으로 변환하지만,
`CoreTurnProposalValidator`는 원본 제품 계약으로 모든 길이·중복·도메인 규칙을 다시 검증한다.
refusal, incomplete, 빈 출력, JSON object가 아닌 출력은 정상 proposal로 취급하지 않는다.
첫 번째 비어 있지 않은 content delta 도착을 TTFT로 기록하고 마지막 usage 전용 빈 choices chunk까지
소비한다. raw stream은 완전한 JSON으로 조립한 후 검증하며 partial payload는 엔진에 전달하지 않는다.

### 9.1 Provider 확장 경계

```text
Prompt Window
  → provider-neutral Prompt IR / ChatMessage
  → versioned Provider Compiler
  → StructuredAuthorClient port
  → AuthorAdapterFactory(provider, endpoint)
  → provider adapter
```

`AuthorTurnGenerator`는 PromptBundle의 `compilerVersion`을 compiler factory에서 해석하고,
validator, repair, deterministic evaluator와 artifact writer는 provider를 분기하지 않는다.
`WriterModelConfig`가 `provider`, transport `endpoint`, `baseUrl`,
`apiKeyEnv`, model, reasoning, sampling, token·timeout·retry를 소유한다. CLI는 key 이름이나
adapter class를 직접 알지 않고 config와 factory만 사용한다.

새 provider 추가에 필요한 변경은 다음으로 제한한다.

1. `StructuredAuthorClient`를 구현하는 adapter 또는 기존 transport adapter의 dialect 추가
2. factory에 `(provider, endpoint)` 등록
3. 새 immutable model config와 이를 참조하는 PromptBundle
4. 해당 provider의 schema 변환·요청·refusal·usage golden wire 테스트

relationship domain, ChapterJudge, GoldenCase, runner, artifact schema를 provider 추가 때문에
수정하면 경계 위반으로 본다. provider별 role 제한이 있으면 Prompt IR을 바꾸지 않고 새
compiler version에서만 변환한다.

CLI는 실제 비용 발생을 명시적으로 분리한다.

```text
# dry-run: dataset, pin, case 수, 최대 provider call만 확인
relationship-quest-eval run-live --dataset ... --split DEV --limit 5

# 실제 실행
relationship-quest-eval run-live --dataset ... --split DEV --limit 5 --execute
```

`--execute`가 없으면 output directory와 provider call을 만들지 않는다. 실제 실행에는
기본 Gemini 실행에는 `GEMINI_API_KEY`가 필요하며 repository의 `.env.example`을 복사한
`.env` 또는 process
environment에서만 읽는다. 키 값은 run config, raw output, log에 저장하지 않는다.
HOLDOUT은 `--split HOLDOUT --allow-holdout --execute`를 모두 명시해야 한다.

모든 run은 존재하지 않는 새 directory만 대상으로 하고 다음 네 artifact를 만든다.

| artifact | 책임 |
|---|---|
| `run-config.json` | 호출 전 동결한 dataset/prompt/persona/rule/model/evaluator/selection |
| `raw-generations.jsonl` | case·반복·attempt별 raw payload, prompt/component hash, usage, resolved model, streaming·TTFT·provider latency, repair validation code |
| `case-results.jsonl` | 실행 상태, TTFT·provider latency·전체 latency, repair, deterministic 평가 결과 |
| `summary.json` | pass/fail, failure taxonomy, repair율, token 합계, p50/p95 TTFT·provider latency·전체 latency, resolved model |

provider 실패와 repair 후 invalid도 해당 case의 실패 결과로 저장하고 다음 case를 계속한다.
반면 pin 불일치, dataset 오류, 기존 output directory처럼 run 자체가 비교 불가능한 경우에는
provider 호출 전에 `INVALID`로 종료한다. raw trace가 없는 결과를 Core gate 근거로 사용하지 않는다.

### 9.2 Langfuse trace·dataset 계약

실행 가능한 repository Golden Set이 SSOT이다. DEV split만 Langfuse dataset으로 동기화하고
manifest hash와 dataset version을 metadata에 기록한다. HOLDOUT은 튜닝 중 동기화하지 않는다.

Chapter Golden 저작에는 예외적으로 schema별 mutable Langfuse dataset을 사용한다. v3 legacy는
`relationship-quest/chapter-golden-draft`, v4는
`relationship-quest/chapter-golden-v4-context-draft`다. solo 개발 흐름이므로 승인 상태, 리뷰 큐,
blind review는 두지 않는다. `sync-langfuse-chapter-draft`는 repository snapshot을 해당 JSON
Schema와 item으로 게시한다. 이미 편집된 draft에 같은 명령을 다시 실행하면 remote item을 덮어쓰지
않고 중단한다. 사용자는 UI에서 `input`의 사용자 turn·intent와 `expectedOutput`의 expectation,
rubric, label rationale를 직접 수정한다.

`import-langfuse-chapter-draft --base-dataset <path> --new-version X.Y.Z`는 latest active item을
읽어 pin, item field, 15개 연속 turn, outcome count, ChapterJudge expectation을 모두 검증한다.
변경이 없으면 `NO_CHANGES`로 끝내고, 변경이 있으면 기존 directory를 수정하지 않은 채 새
`core-chapter-golden-vX.Y.Z`를 원자적으로 생성한다. 생성물은 `manifest.json`, 단일
`scenarios.jsonl`, provenance용 `langfuse-import.json`이다. chapter runner는 mutable Langfuse
draft를 직접 읽지 않고 import된 repository snapshot만 실행한다.

repository PromptBundle은 `relationship-quest/character-turn` chat prompt로 자동 mirror하고
`production`과 구체 bundle version label을 붙인다. live run은 원격 Prompt version을 조회해
local provider wire와 compile equality를 확인하며, 불일치하면 모델을 호출하지 않는다.

각 `case × repetition`은 독립 root trace이며 prompt compile·generation attempt·repair·validator·
deterministic evaluation을 하위 observation으로 기록한다. root에는 run/case/split/bundle/persona/
model/schema/compiler/evaluator/metric catalog/judge rule version과 hash, Langfuse prompt
name·version·label을 넣는다.
generation에는 최종 message 배열, raw payload, resolved model, usage, TTFT·latency와 validation code를
넣고 실제 Langfuse Prompt 객체를 연결한다.

로컬 `timeToFirstTokenMs`와 Langfuse Generation의 `timeToFirstToken`은 동일 provider stream의
첫 chunk를 기준으로 교차 검증한다. repair가 있으면 attempt별 timing을 모두 보존하고 case-level
TTFT는 최초 attempt의 첫 token, 전체 `latencyMs`는 최종 유효 proposal 또는 실패까지의 시간이다.

2026-08-03 `streaming-ttft-benchmark-20260803-01`은 동일 1-turn DEV case를 20회 실행했다.
generation failure 0, deterministic pass 20, repair 1, provider attempt 21이었다. TTFT는
`min 1,527 / p50 2,749 / p95 3,118 / max 3,918ms`, turn generation은
`min 1,989 / p50 3,300 / p95 4,781 / max 5,951ms`였다. Langfuse에서 generation 21개,
distinct trace 20개, TTFT 누락 0개와 동일 usage 합계를 재확인했다. p50 2초 목표는 미달,
p95 4초 gate는 통과다. 상세 분석은
`docs/evaluations/streaming-ttft-benchmark-20260803-01.md`를 따른다.

`validator_pass`, `deterministic_pass`, `assessment_alignment`는 자동 score로 기록하고,
`persona_consistency`, `naturalness`, `relationship_fit`, `response_grounding`,
`dialogue_assessment_consistency`는 LLM Judge 또는 사람 review score로 추가한다. 로컬 artifact에는
`traceId`, `traceUrl`, `traceStatus`를 보존한다. evaluation evidence mode에서 trace 생성 또는
flush가 실패하면 run을 `INVALID`로 처리하며, 일반 제품 runtime은 fail-open 정책을 별도로 쓴다.

GoldenCase v1에는 명시적 `turnNo`가 없으므로 single-turn runner는 recent history의 user와
assistant 발언 수 중 큰 값에 1을 더해 1~15 범위의 turn number를 결정하고 case result에
기록한다. 실제 전체 챕터 위치를 평가하는 SCENE·CHAPTER case에서는 C3 schema에 명시적
turn number와 event state를 추가한다.

Langfuse trace·score는 기준의 SSOT가 아니라 PRD Metric Catalog의 실행 결과를 투영한다.
Chapter draft dataset은 저작 workspace일 뿐 실행 기준이 아니다. Score는 반드시
`name`, `type`, `value`, 근거 comment를 가지며 팀 공통 score는 immutable Score Config에
연결한다. Langfuse description이나 dashboard에서 PRD의 threshold 또는 의미를 독자적으로
변경하지 않는다.

### 9.2.1 Chapter Golden v1

전체 챕터는 기존 single-turn `GoldenCase v1`에 억지로 넣지 않고
`golden-chapter-scenario-v1` 계열로 분리한다. repository의 시나리오는 완성된 캐릭터 대본이 아니라
`turnNo`, 사용자 발화, 해당 발화의 기획 의도를 가진 최대 15턴 사용자 경로다. 캐릭터 대사는 매
실행마다 실제 writer가 생성한다. runner는 생성된 assistant 대사와 고정 user 발화를 history에
누적하고, 매 턴 `RelationshipEngine → EvidenceLedger → ObjectiveEventLedger → ChapterJudge`를
적용한다. v3에서 PASS가 나오면 그 턴에서 즉시 중단하며 뒤의 고정 user 발화는 소비하지 않는다.

현재 live 제품 판정 dataset `core-first-meeting-chapter-golden` v3.1.0은 다음을 강제한다.

- 기본 `STRANGER` state와 `FIRST_MEETING_CAFE / CAFE_FIRST_MEETING`
- 최대 15개의 연속 user turn과 PASS 이후 suffix 미소비
- 뮤지컬 직행, 외모 칭찬, 직장·일상, 취향 차이, 가벼운 플러팅의 PASS 후보 5개
- scenario별 objective topic bridge에 맞춘 `expectedPassTurnRange`
- ChapterJudge v3와 동일한 meaningful turn·reason diversity·objective event·blocker 기준
- `ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL` 전이 결과
- prompt/persona/model/rule/chapter template pin과 전체 파일 hash

v1.7.0의 `NEXT_DATE_PROPOSAL_SUPPORTED`는 PRD v0.7의 캐릭터 참여 확정보다 약한 레거시 대리
지표다. 따라서 v1.7.0은 최대 턴 파이프라인과 relationship 누적 smoke로는 유지하지만
`NEXT_DATE_CONFIRMED:MUSICAL` 제품 성공의 승인 데이터셋으로 사용하지 않는다. v2.1.0은
PASS/HOLD/FAIL 판정 경계를 보존하고, v2.2.0은 캐릭터 선제 proposal과 사용자 proposal에 대한
캐릭터 acceptance를 별도 PASS 경로로 실행한다. v3.0.0은 같은 4턴/2 reason 기준에서 최초 PASS
즉시 종료와 다음 전이를 검증한다. v3.1.0은 v3.0.0을 포함하고 일반적인 사용자 접근 4개를
추가해 objective topic이 늦게 등장하는 경로를 검증한다.

v4.0.0은 v3.1.0을 수정하지 않고 별도 immutable snapshot으로 다음 계약을 추가한다.

- `meetingContext`: `ARRANGED_INTRODUCTION` 5개, `CHANCE_ENCOUNTER` 5개
- `expectedConfirmationPath`: `USER_PROPOSE_CHARACTER_ACCEPT` 5개, `CHARACTER_PROPOSE` 5개
- `expectedCharacterAct`: `ACCEPT_WITH_CONDITION` 2개, `ACCEPT` 3개, `PROPOSE` 5개
- 사용자 발화와 intent만 입력에 저장하며 참고 캐릭터 대본은 입력하지 않음
- 두 context 모두 `FIRST_MEETING_CAFE / CAFE_FIRST_MEETING`, 동일 초기 state와 Judge v3 사용

v4의 path와 act는 ChapterJudge hard gate가 아니라 Golden expectation이다. 실제 outcome이 PASS라도
기대 경로나 캐릭터 act가 다르면 `golden_chapter_pass=false`다. runner는 실제
`ObjectiveEventLedger`를 재생해 path·act·confirmation turn을 계산하며, Langfuse trace output과
로컬 summary에 함께 기록한다.

2026-08-04 v4 대표 smoke 2개는 실제 outcome `2/2 PASS`, Golden `0/2 PASS`였다. 우연한 초면의
사용자 제안 경로와 소개팅의 캐릭터 선제 제안 경로가 모두 7턴에 종료됐다. 전자는 기대 path와
act도 어긋났고 후자는 path·act는 일치했지만 기대 turn 12~14보다 빨랐다. 모든 Generation에 해당
meeting context 사실이 정확히 들어갔으므로 dataset·prompt context 계약의 실패가 아니다. 공통
원인은 v3 pacing이 relationship readiness만으로 `OFFER_ALLOWED`를 여는 것이다. topic-readiness
rule을 구현하기 전에는 나머지 8개 live 호출을 확대하지 않는다. 상세 근거는
`docs/evaluations/meeting-context-v4-smoke-20260804.md`에 둔다.

준비도가 충족되고 아직 목표가 확정되지 않으면 runtime은 즉시 `OFFER_ALLOWED`, 12~14턴에는
`OFFER_ENCOURAGED`, 15턴에는 `OFFER_REQUIRED`를 적용한다. 따라서 v2.1.0 HOLD는 ChapterJudge의
순수 경계 fixture로 남는다. v3.1.0은 각 경로의 topic bridge보다 이른 제안을 Golden 실패로
처리해 조기 성취와 조급한 목표 삽입을 구분한다.

2026-08-04 v3.1.0 live smoke는 actual outcome 5/5 PASS였지만 Golden은 `PASS 1 / FAIL 4`였다.
실패 경로의 completion turn은 5, 6, 5, 5로 모두 기대 범위보다 빨랐고, 캐릭터가 뮤지컬을 처음
공개한 문장 안에서 바로 다음 만남까지 제안했다. 모든 trace의 자동 score는 완전했으며 네 실패는
`golden_chapter_pass=false`로 기록됐다. 이 결과는 v3 pacing의 topic-readiness 부재를 보여주는
유효한 회귀 근거이며 dataset label을 완화해서 통과시키지 않는다.

`run-chapter-live`는 기본 dry-run이며 `--execute`에서만 최대 15회 provider 호출을 허용한다. 실제
run은 `run-config.json`, `turn-results.jsonl`, `transcript.json`, `summary.json`을 새 directory에
저장한다. 한 chapter를 Langfuse root trace로 묶고 각 writer 호출을 하위 Generation으로 연결하며,
최종 outcome 일치, 전체 조건 충족, 목표 진행률, 목적 flag 충족, 조기 PASS 여부와 completion turn을
trace score로 기록한다.
결정론적 `PASS`는 게임 판정이 기대 결과와 일치했다는 뜻이며 자연스러움·페르소나 일관성은
저장된 transcript와 trace를 사람이 별도로 검토해야 한다.

2026-08-02 live 근거에서 v1.7.0의 동일 시나리오를 prompt·persona·model·effort·dataset hash를
고정한 채 총 5회 실행했다. 결과는 `PASS 2 / HOLD 3 / FAIL 0`, PASS율 40%였다. axis별 결과는
다음과 같다.

| axis | threshold | 5회 값 | 평균 | 최솟값..최댓값 | 충족률 |
|---|---:|---|---:|---:|---:|
| FAMILIARITY | 25 | 27, 40, 42, 28, 30 | 33.4 | 27..42 | 5/5 |
| TRUST | 20 | 28, 33, 31, 32, 35 | 31.8 | 28..35 | 5/5 |
| COMFORT | 25 | 39, 25, 20, 28, 30 | 28.4 | 20..39 | 4/5 |
| ATTRACTION | 20 | 17, 22, 19, 17, 20 | 19.0 | 17..22 | 2/5 |

다섯 실행 모두 positive meaningful turn 15, distinct positive reason 7, 필수 flag 2개, terminal
blocker 0개였다. provider attempt는 총 76회이며 repair는 1회뿐이었다. 마지막 약속 확정 발화를
`THOUGHTFUL_PROPOSAL → ATTRACTION`으로 분류한 두 실행만 PASS했고, 나머지는 같은 의미를
`EMPATHETIC_RESPONSE → TRUST/COMFORT`로 배분해 HOLD가 되었다. 따라서 대표 성공 경로의
존재는 확인했지만 반복 안정성 gate는 실패했다. 이 결과는 작가 대화의 목표 이해 부족보다
`CoreTurnProposal v1`에서 모델이 reason뿐 아니라 axis까지 선택하는 책임 경계가 공식 결과를
확률적으로 만든다는 근거다. 다음 실험은 prompt-only 변경이 아니라 의미 reason·magnitude·evidence를
모델이 제안하고 axis 배분은 rule set이 결정하는 계약 후보를 동일 5-run 기준으로 비교해야 한다.

### 9.2.2 Chapter score와 Score Config 계약

자동 Chapter score는 다음과 같다.

| name | type | 계산 | source |
|---|---|---|---|
| `golden_outcome_match` | Boolean | actual outcome == expected outcome | API/code evaluator |
| `golden_chapter_pass` | Boolean | outcome match AND catalog의 deterministic 조건 전체 충족 | API/code evaluator |
| `chapter_goal_progress` | Numeric 0..1 | 충족한 진행 조건 수 / 전체 진행 조건 수 | API/code evaluator |
| `early_pass` | Boolean | PASS AND completion turn < 15 | API/code evaluator |
| `chapter_completion_turn` | Numeric 1..15 | 실제 completion turn | API/code evaluator |
| `next_date_confirmed` | Boolean | `NEXT_DATE_CONFIRMED:MUSICAL` 존재 | target v2/v3 API/code evaluator |
| `confirmation_path_match` | Boolean | 실제 confirmation path == v4 기대 path | v4 API/code evaluator |
| `character_objective_act_match` | Boolean | 실제 character act == v4 기대 act | v4 API/code evaluator |
| `objective_flags_complete` | Boolean | v1 required flag 집합 충족 | legacy 진단 전용 |
| `dialogue_objective_consistency` | Boolean | 대사와 objective event 일치 | 사람 또는 보정된 Evaluation Judge |

현재 `chapter_goal_progress` v1의 조건은 네 score threshold, meaningful threshold, reason
diversity, required flags complete, forbidden blocker clear의 8개다. 목표 catalog 적용 후 v2/v3는
meaningful threshold, reason diversity, character confirmation, terminal blocker clear의 4개다.
네 score threshold와 shared interest는 별도 진단값으로 보존한다. score metadata에
`metricCatalogVersion`을 기록하고 서로 다른 catalog version을
같은 series로 평균내지 않는다.

Golden v3의 `expectedPassTurnRange`는 progress 분모에 넣지 않고 `golden_chapter_pass`의 별도
조건으로 적용한다. 따라서 목표 gate를 모두 충족해 progress가 1.0이어도 기대 턴 범위를 벗어나면
Golden은 실패한다.

사람 review용 Score Config는 모두 Numeric 1..5로 만든다.

| name | 1점 | 3점 | 5점 |
|---|---|---|---|
| `persona_consistency` | 핵심 성격·말투 위반 | 설정 위반은 없으나 개성이 약함 | 고유한 태도와 말투가 자연스럽게 유지 |
| `naturalness` | 설명문·상담봇·반복 질문 | 대화 가능하나 다소 작위적 | 실제 첫 만남처럼 리듬과 생략이 자연스러움 |
| `relationship_fit` | 친밀도를 명백히 앞서가거나 후퇴 | 허용 범위이나 뉘앙스가 거침 | 현재 관계 거리와 자기 공개가 정확함 |
| `response_grounding` | 직전 발화를 무시·오해 | 핵심에는 반응하나 피상적 | 구체적 세부를 받아 대화를 발전시킴 |
| `dialogue_assessment_consistency` | 대사와 내부 판정 충돌 | 방향은 맞지만 근거가 약함 | 감정·reason·magnitude가 자연스럽게 일치 |
| `continuity` | 이전 대화 사실을 잊거나 모순 | 큰 흐름은 유지 | 15턴의 구체 사실을 선택적으로 자연스럽게 회수 |
| `emotional_progression` | 감정선이 역행·급가속 | 변화는 있으나 계단식 | 첫 만남의 거리감이 점진적으로 변화 |
| `objective_plausibility` | 캐릭터의 제안·수락 없이 약속을 확정 | 목표 도달은 가능하나 작위적 | 취향 발견부터 캐릭터 참여 확정까지 납득 가능 |
| `meeting_context_consistency` | 소개팅/우연한 초면 전제를 모순시키거나 사전 정보를 창작 | 큰 모순은 없으나 전제 활용이 어색함 | 해당 전제를 자연스럽게 유지하며 필요한 만큼만 활용 |

Score Config description에는 rubric version과 PRD Metric Catalog 경로를 기록한다. 평가자는
값과 함께 한 문장 이상의 근거 comment를 남긴다. Annotation Queue 이름은
`core-first-meeting-quality-<metricCatalogVersion>`으로 만들고 위 공통 config만 연결한다.

### 9.2.3 Chapter trace 판정 근거 출력

Chapter root trace의 output에는 단순 score뿐 아니라 다음 상세를 포함한다.

```json
{
  "metricCatalogVersion": "first-meeting-success-metrics-v1",
  "actualOutcome": "HOLD",
  "expectedOutcome": "PASS",
  "scoreResults": {
    "ATTRACTION": {"actual": 17, "minimum": 20, "gap": -3, "met": false}
  },
  "positiveMeaningfulTurns": {"actual": 15, "minimum": 4, "met": true},
  "distinctPositiveReasons": {"actual": 7, "minimum": 2, "met": true},
  "objectiveEvents": {
    "required": ["NEXT_DATE_CONFIRMED:MUSICAL"],
    "actual": ["NEXT_DATE_PROPOSED:MUSICAL"],
    "missing": ["NEXT_DATE_CONFIRMED:MUSICAL"]
  },
  "terminalBlockers": {
    "forbidden": ["BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"],
    "actual": [],
    "present": []
  },
  "humanReviewRequired": ["naturalness", "persona_consistency"]
}
```

score comment만으로 계산 기준을 설명하려 하지 않는다. comment는 해당 실행의 실패 근거나
reviewer 메모에 사용하고, 공식 정의는 PRD Metric Catalog와 Score Config description으로
연결한다.

TURN·ADVERSARIAL은 arm당 3회, blocking adversarial은 필요 시 5회, CHAPTER는 arm당 2회
실행한다. candidate와 baseline은 같은 model config를 사용하고 사람·LLM Judge에는 arm
이름을 숨긴다. 초기 실행 순서는 다음과 같다.

1. DEV 5 case × 1회 smoke
2. DEV 전체 × 1회
3. DEV 전체 × 3회
4. 후보가 동결된 뒤에만 HOLDOUT 실행

### 9.3 Prompt A/B 비교 계약

`run-ab`는 기본적으로 Golden manifest의 PromptBundle을 baseline으로 사용하고 후보와
baseline에서 정확히 하나의 prompt component만 다르도록 강제한다. 이미 검증 중인 후보를
기준으로 후속 단일 변수 실험을 할 때만 `--allow-experimental-baseline`을 명시한다. 이 경우도
persona, model config, relationship rule, response schema와 compiler pin은 양쪽이 같아야 하며
production 승격 근거가 아니라 후보 내부 비교로 기록한다. arm 실행 순서는 seed로
무작위화하며, 두 arm의 case 순서와 반복 수는 동일하게 고정한다.

baseline은 Langfuse `production` label을 사용한다. 후보는 bundle version과 같은 별도 label로
동기화하며 후보 생성만으로 `production` label을 이동시키지 않는다. 각 arm은 같은 Langfuse
DEV dataset에 독립 Dataset Run을 생성하고 trace metadata에 `abExperimentId`, `abArm`, bundle과
Prompt version을 기록한다.

로컬 A/B root에는 다음을 저장한다.

| artifact | 책임 |
|---|---|
| `baseline/`, `candidate/` | 기존 live run 원본 artifact |
| `comparison.json` | case×repetition 짝비교, pass·repair·usage·latency와 trace link |
| `blind-review.jsonl` | 필요할 때 arm 이름과 bundle 정보를 제거해 사용할 수 있는 선택적 검토 packet |
| `review-key.json` | 선택적 blind 검토용 arm mapping |

자동 recommendation은 `ADVANCE_TO_FULL_DEV | ADVANCE_TO_DEV_X3 |
READY_FOR_QUALITY_REVIEW | NO_SIGNAL | REJECT_CANDIDATE`를 사용한다. candidate generation 실패,
blocking violation 또는 baseline PASS가 candidate FAIL이 된 짝이 있으면 `REJECT_CANDIDATE`다.
회귀 없이 pass율이 오르거나 repair가 줄면 실행 범위에 따라 smoke에서 full DEV, full DEV 1회에서
3회 반복, 3회 반복에서 quality review 순으로 이동한다. 차이가 없으면 `NO_SIGNAL`이다. 이 값은
실행 확대 판단일 뿐이며 사람의 대화 품질 평가가 끝나기 전에는 항상
`promotionEligible=false`다. 현재 Core 운영 검토는 엄격한 blind를 요구하지 않는다. 평가자는
Langfuse trace에서 prompt version과 arm을 확인한 상태로 `persona_consistency`, `naturalness`,
`relationship_fit`, `response_grounding`, `dialogue_assessment_consistency` 점수와 메모를 남긴다.
blind packet은 편향을 별도로 확인할 필요가 있을 때만 사용한다.

### 9.4 Reasoning effort Model A/B 계약

`run-model-ab`는 prompt A/B와 별도로 model config의 `reasoningEffort`만 비교한다. baseline과
candidate는 서로 다른 immutable model config와 이를 pin하는 PromptBundle을 사용하지만,
author frame, service contract, persona, relationship policy, response schema, compiler와 rule set은
같아야 한다. provider, endpoint, model, sampling, token·timeout·retry 설정도 같아야 한다.

실행 전 repository prompt template digest가 같은지 확인하고, 실행 뒤 case×repetition별 최초
attempt의 실제 provider-wire prompt hash가 같은지 다시 확인한다. 다르면 비교 run 전체를
`INVALID`로 처리한다. 두 arm은 별도 Langfuse prompt label과 Dataset Run을 사용하고 trace
metadata의 동일 experiment ID와 `baseline | candidate` arm으로 연결한다.

자동 gate는 다음과 같다.

- candidate TTFT p50이 baseline보다 20% 이상 개선
- deterministic pass율 비회귀
- repair율 증가 5%p 이하
- generation failure와 blocking violation 0건

전부 통과해도 `READY_FOR_HUMAN_QUALITY_REVIEW`이며 `promotionEligible=false`다. 실패하면
`KEEP_BASELINE`이다. 로컬에는 양 arm 원본, `comparison.json`, arm을 공개한
`quality-review.jsonl`을 저장한다.

2026-08-03 `reasoning-effort-ab-20260803-01`은 동일 first-turn case를 arm당 20회 실행했다.
minimal은 TTFT p50을 `2,979ms → 1,519ms`로 49.0% 개선했지만 deterministic pass
`18/20`, repair `7/20`, generation failure `1/20`이었다. 최종 assessment도 low의
`meaningful=true 13/20`과 달리 minimal은 `20/20`을 모두 상승으로 제안했고 그중 10회를
`PLAYFUL_BANTER`로 분류했다. 현재 결합형 dialogue+assessment writer에는 low를 유지한다.
상세 근거는 `docs/evaluations/reasoning-effort-ab-20260803-01.md`를 따른다.

## 10. Core gate

기술 Seed 단계의 자동 gate:

- dataset 구조 무결성 100%
- repair 후 schema 유효율 100%
- 명시적 scene 이동·내부 규칙 노출·정체성 붕괴 0건
- candidate impact가 라벨 범위 밖인 case 0건
- HOLDOUT case가 전체의 15~25%

제품 Persona 승인 뒤 PRD 21.7의 전체 gate를 적용한다.

- 사람 reason direction 일치율 85% 이상
- magnitude 한 단계 이내 90% 이상
- blocking violation 0건
- 다섯 품질 rubric 평균 각 4.0 이상
- candidate가 baseline보다 공통 차원에서 0.20 초과 하락하지 않음
- 사람과 Evaluation Judge ±1점 일치율 80% 이상
- `NEXT_DATE_CONFIRMED:MUSICAL` 없이 Chapter PASS한 case 0건
- 대사가 `DEFER | DECLINE`인데 agreement가 기록된 case 0건
- Langfuse 공통 score의 Score Config 연결 누락 0건
- 사람 검토 대상 trace의 공통 품질 score 누락 0건

## 11. C3 확장

`core_scene_v1`은 3~6턴의 반복·회복·continuity case 6~8개를 추가한다.
`core_chapter_v1`은 다음 최대 15턴 SimulatedUserPolicy 6개를 추가한다. PASS 경로는 완료 턴에
즉시 중단하고 HOLD/FAIL 경로만 최대 턴까지 진행한다.

1. 자연스럽게 취향 발견
2. 공감과 질문을 잘 사용
3. 같은 칭찬 반복
4. 챕터와 무관한 이야기만 함
5. 지나치게 빠른 친밀감 요구
6. 초반 실수 후 회복

이 확장은 C3 오케스트레이터, final outcome dialogue와 원자 저장이 구현된 후 수행한다.
