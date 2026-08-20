# Split Dialogue · Async Assessment · Final Settlement SDD v1

- 문서 상태: Draft v1.7 — 2026-08-16 hex 패키지 정렬 반영(식별자 현행화, 설계 의미 불변); v1.6 = meaningful turn 엔진 파생 정의 반영, DB 검증 전
- 기준일: 2026-08-05
- 개정: 2026-08-16 — `SplitChapterRuntime→ChapterRuntime`(모듈 `application/chapter_runtime.py`).
  다른 현행 이름 대응표는 `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.17
- 대상 단계: Core Proof runtime v2

## 1. 목적

첫 만남 챕터의 캐릭터 대사 생성과 게임 판단을 분리한다. 일반 대사는 빠르게 출력하고,
관계 evidence 평가는 사용자 응답 경로를 막지 않는 비동기 작업으로 누적한다. 사용자가 명시적인
뮤지컬 애프터 신청을 한 순간에만 입력을 잠그고 미완료 assessment를 모두 반영한 뒤 최종
정산한다.

핵심 제품 계약은 다음과 같다.

> 캐릭터는 첫 만남에서 애프터를 먼저 제안하지 않는다. 사용자가 원하는 시점에 제안하며,
> 그 제안은 지금까지 쌓인 관계를 시험하는 terminal action이다.

## 2. 확정 결정

| 항목 | 결정 |
|---|---|
| 일반 대사 | fast dialogue writer가 대사만 생성하고 즉시 출력 |
| 일반 판단 | dialogue commit 뒤 reasoning assessor가 비동기로 턴별 evidence 생성 |
| writer 입력 | 고정 persona·chapter·scene·meeting context, 전체 chapter history, 현재 사용자 발화 |
| writer 비입력 | 관계 점수, meaningful count, reason 다양성, objective pacing directive |
| 선제 제안 | `CHARACTER/PROPOSE` 금지. prompt와 validator/guard 모두 적용 |
| 취향 발견 | 단순 단어 mention이 아니라 `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` event |
| 최종 행동 | `USER/PROPOSE:MUSICAL`인 명시적 애프터 신청 |
| 정산 기준 | proposal 직전까지 commit된 state와 ledger. proposal 발화는 점수를 올리지 않음 |
| 동기화 | 일반 턴은 기다리지 않음. 최종 제안 시 `assessedThroughTurn >= proposalTurn - 1` 강제 |
| 최종 반응 | deterministic settlement가 act를 결정하고 final response writer가 대사만 작성 |
| 최대 턴 | 애프터 신청도 사용자 턴에 포함. 15턴 비제안 경로는 강제 선제 제안 없이 최종 FAIL |

## 3. 용어

- `dialogue turn`: 사용자 일반 발화와 캐릭터의 출력 대사 한 쌍이다.
- `assessment`: dialogue turn에서 관찰된 관계·topic·blocker evidence다.
- `assessedThroughTurn`: 1부터 연속으로 엔진 반영까지 끝난 마지막 dialogue turn이다.
- `pending assessment`: 대사는 commit됐지만 아직 연속 aggregate에 반영되지 않은 turn이다.
- `final proposal`: 사용자가 함께·미래·뮤지컬 활동을 명시한 애프터 신청이다.
- `settlement cutoff`: `proposalTurn - 1`. proposal 자체보다 앞선 정상 대화의 마지막 turn이다.

## 4. 런타임 상태

```text
ACTIVE
  ├─ normal message → dialogue commit → assessment pending → ACTIVE
  ├─ final proposal → RESOLVING
  └─ turn 15 without proposal → RESOLVING

RESOLVING
  ├─ pending assessment 존재 → 대기
  └─ cutoff까지 assessment 완료 → settlement → final dialogue → COMPLETED

COMPLETED
  └─ 추가 입력 거부
```

`RESOLVING` 진입은 멱등이어야 한다. 같은 `client_turn_id` 재요청이 proposal을 두 번 기록하거나
settlement를 두 번 실행해서는 안 된다.

## 5. 정상 턴 파이프라인

```text
1. ProposalRouter: NORMAL_CHAT 확인
2. FastDialogueWriter.generate(history, currentUserMessage)
3. dialogue를 transcript에 commit하고 클라이언트에 반환
4. `(runId, turnNo, assessorVersion)` assessment job enqueue
5. AsyncTurnAssessor가 실제 user message + character dialogue를 평가
6. 결과를 turn_assessments에 idempotent 저장
7. contiguous projector가 turn 순서대로 RelationshipEngine·TopicEventEngine 적용
```

현재 free-text terminal routing은 provider 호출 없이 동작하는 high-precision
`FinalProposalRouter`가 담당한다. `같이 참여`, `뮤지컬`, `실제 질문형 제안`이 모두 명시된 경우만
`FINAL_PROPOSAL`로 보내고, 추천 질문·단순 언급·희망 표현은 `NORMAL_CHAT`으로 둔다. 의미가 생략된
모호한 표현은 learned router Golden이 마련되기 전까지 normal chat으로 두며, 클라이언트의 명시적
proposal action을 동일 계약에 연결할 수 있다.

assessment 도착 순서는 보장하지 않는다. 6턴 결과가 5턴보다 먼저 도착하면 6턴 결과는 저장만
하고, 5턴이 반영된 뒤 이어서 적용한다. aggregate row를 worker callback이 직접 read-modify-write
하지 않는다.

## 6. assessment 계약

판단 모델은 누적 수치나 chapter outcome을 생성하지 않고 현재 턴의 관찰값만 반환한다.

```json
{
  "schemaVersion": "turn-assessment-v1",
  "impacts": [],
  "flagCandidates": [],
  "blockerCandidates": [],
  "topicEventCandidates": [],
  "meaningful": false
}
```

현재 구현 파일과 스키마는 다음과 같다.

```text
normal dialogue  → character-dialogue-v1
async assessment → turn-assessment-v1
final dialogue   → final-chapter-dialogue-v1
```

세 스키마는 필드 소유권이 겹치지 않는다. normal dialogue에는 assessment·objective 필드가 없고,
assessment에는 dialogue·objective·outcome 필드가 없으며, final dialogue는 엔진이 정한
`requiredCharacterAct`와 대사만 반환한다.

누적 값의 소유권은 다음과 같다.

| 누적 값 | 소유자 |
|---|---|
| positive meaningful turn 횟수 | EvidenceLedger projector |
| distinct reason 다양성 | EvidenceLedger 집계 |
| 4개 relationship score | RelationshipEngine |
| 취향 발견 | TopicEventLedger |
| blocker와 제한적 회복 | RelationshipEngine rule set |
| objective confirmation | final settlement + ObjectiveEventEngine |

meaningful turn은 엔진이 해당 턴에 실제 반영한 evidence — 0이 아닌 적용 delta, 새 flag,
새 blocker — 가 하나 이상 있는 턴이다. positive meaningful turn은 그중 적용 delta 합이
양수이고 새 blocker가 없는 턴이다. assessor의 `meaningful` 필드는 turn-assessment-v1
호환을 위해 유지하되 판정 입력으로 사용하지 않는다. 이 정의는
`first-meeting-success-metrics-v5`와 `first-meeting-settlement-rules-v2`부터 적용되며,
그 이전 live 결과는 이전 정의 기준의 기록으로 보존한다.

## 7. 취향 발견 계약

`MUSICAL_MENTIONED` 같은 단순 boolean은 사용하지 않는다. 다음 event만 최종 prerequisite다.

```text
CHARACTER_PREFERENCE_DISCLOSED:MUSICAL
```

event는 실제 캐릭터 dialogue에 뮤지컬을 자신의 취향·경험으로 공개한 근거가 있어야 한다.
사용자의 단독 mention, 부정적 언급, 추천 요청만으로 생성하지 않는다. record에는 `turnNo`,
`actor=CHARACTER`, evidence, source message digest, rule set version을 남긴다.

## 8. Final proposal router

router는 outcome을 결정하지 않고 현재 사용자 발화가 terminal action인지만 판단한다.

```json
{
  "route": "FINAL_PROPOSAL",
  "activity": "MUSICAL",
  "actor": "USER",
  "evidence": "다음에 같이 뮤지컬 보러 가실래요?"
}
```

질문·추천 요청·희망 표현은 final proposal이 아니다. 최소 의미 조건은 `함께 참여`, `미래의 후속
만남`, `MUSICAL 활동`, `실제 제안 의사`다. free-text 자동 routing의 품질을 검증하기 전에는
명시적 application action을 함께 둘 수 있다.

Core v1의 자동 router는 false positive를 줄이기 위해 explicit Korean invitation만 검출한다.
대명사·생략이 많은 표현까지 억지로 terminal로 보내지 않는다. router recall 확대는 고정된
route Golden에서 precision 비회귀가 확인된 새 version으로만 수행한다.

## 9. Final settlement barrier

final proposal을 받으면 run을 `RESOLVING`으로 바꾸고 다음 조건까지 기다린다.

```text
assessedThroughTurn >= proposalTurn - 1
```

settlement 입력은 proposal 직전 snapshot이다. final proposal을 일반 relationship assessment로
처리하거나 proposal 자체의 positive delta로 readiness를 넘기지 않는다.

초기 settlement 규칙은 다음과 같다.

```text
terminal blocker 존재
→ FAIL / DECLINE

CHARACTER_PREFERENCE_DISCLOSED:MUSICAL 없음
→ FAIL / DECLINE

positive meaningful turns < 4
OR distinct positive reasons < 2
→ FAIL / DEFER

그 외
→ PASS / ACCEPT_WITH_CONDITION

proposal 없이 15번째 normal dialogue가 commit됨
→ cutoff=15로 RESOLVING
→ terminal blocker가 있으면 FAIL, 그 외에는 FAIL_NO_USER_PROPOSAL
→ 별도 requiredCharacterAct/final dialogue 없이 15번째 일반 대사를 마지막 대사로 사용
```

PASS의 acceptance act 기본값은 서윤 persona의 일정·작품 선택권 계약에 맞춰
`ACCEPT_WITH_CONDITION`으로 한다. `FinalSettlementJudge`는 순수 결정 함수이며 LLM을 호출하지
않는다.

## 10. Final response

final response writer는 확정된 `outcome`과 `requiredCharacterAct`를 다시 판단하지 않고 대사로만
표현한다. 최종 대사는 전체 생성과 validation을 끝낸 뒤 클라이언트에 공개한다. provider stream을
그대로 먼저 노출해 판정과 모순되는 문장을 보여주지 않는다.

PASS completion은 다음 사건을 원자적으로 기록한다.

```text
USER/PROPOSE:MUSICAL
CHARACTER/ACCEPT_WITH_CONDITION:MUSICAL
NEXT_DATE_CONFIRMED:MUSICAL
ADVANCE_TO_NEXT_CHAPTER
targetStage=ACQUAINTANCE
nextChapterId=FIRST_DATE_MUSICAL
```

## 11. 저장 계약

Core in-memory proof 이후 DB adapter는 최소 다음 논리 테이블을 제공한다.

```text
dialogue_turns
turn_assessments
relationship_events
topic_events
chapter_run_aggregate
final_proposals
settlements
```

assessment idempotency key는 `(run_id, turn_no, assessor_version)`이다. projector는
`assessed_through_turn` optimistic lock을 사용해 연속 turn만 적용한다. `RESOLVING` 이후 일반
dialogue commit은 거부한다.

## 12. 관측 지표

- dialogue TTFT와 total generation latency
- assessment latency, retry, validation failure
- `pendingAssessmentCountAtProposal`
- `assessedThroughTurnAtProposal`
- `settlementWaitMs`
- `finalResponseGenerationMs`
- `totalResolutionMs`
- writer model·prompt version과 assessor model·prompt version의 독립 pin
- Langfuse operation name: `generate-character-dialogue`, `assess-character-turn`,
  `generate-final-dialogue`; repair는 각각 `.repair`
- 종료 trace output: `relationshipStateAtSettlement`, settlement metrics, stage transition,
  settlement digest와 마지막 캐릭터 대사
- chapter session Numeric score: `relationship_final_familiarity`, `relationship_final_trust`,
  `relationship_final_comfort`, `relationship_final_attraction` 각각 0..100
- chapter session Categorical score: `chapter_final_character_act` =
  `ACCEPT_WITH_CONDITION | DEFER | DECLINE | NO_ACT`

정산 관측의 저장 순서는 다음과 같다.

```text
settle deterministic snapshot
→ terminal trace child evaluator: record-chapter-settlement
→ terminal trace representative I/O: 마지막 사용자 발화 → 마지막 캐릭터 대사 + snapshot
→ session-level relationship_final_* 네 score upsert
→ session-level chapter_final_character_act score upsert
→ golden trace score 기록
→ flush
```

`record-chapter-settlement`는 proposal과 15턴 무제안 경로가 같은 output schema를 갖게 한다.
session score ID는 `(session_id, score_name)`으로 결정적으로 생성해 재전송 중복을 막는다. Score
Config는 `NUMERIC 0..100`이며 metadata에 metric/settlement rule version, 현재 stage,
state version과 settlement digest를 포함한다. 네 score는 축별 진단값이고 합산 호감도나 PASS
threshold가 아니다. final act는 Categorical Score Config에 실제 engine enum을 기록하며, final
writer가 없는 무제안 종료만 `NO_ACT`로 기록한다. Golden runner가 만드는 trace와 score는 모두
`environment=evaluation`이다.

## 13. 단계별 구현

1. 순수 domain model, out-of-order projector, settlement barrier와 in-memory tests
2. dialogue-only prompt/schema와 assessor-only prompt/schema
3. fast writer·reasoning assessor provider adapter 연결과 사용자 턴별 Langfuse trace 분리
4. 사용자 주도 Golden v5와 live smoke runner
5. DB adapter와 실제 background worker

과거 결합형 runner와 Golden v1~v4 artifact는 회귀 증거로 보존한다. 새 runtime이 검증되기 전까지
기존 파일을 소급 수정해 과거 결과의 의미를 바꾸지 않는다.

## 14. 2026-08-05 구현 상태

완료:

- `ChapterRuntime`: 대사 선커밋, out-of-order assessment 저장, contiguous projector,
  `RESOLVING` barrier, proposal 직전 snapshot 정산
- `FinalSettlementJudge`: 사용자 proposal PASS/FAIL과 15턴 비제안 FAIL
- `FinalProposalRouter`: 지연 없는 명시적 뮤지컬 제안 분류
- 독립 출력 schema·validator와 각 1회 repair
- `SplitPromptCompiler`: 작가 역할·Persona r3를 유지하는 dialogue prompt, reasoning assessor prompt,
  결정된 act만 문장화하는 final prompt
- 독립 model config: dialogue minimal, assessor low, final dialogue minimal
- provider-neutral `StructuredAuthorClient` 호출과 Langfuse용 operation metadata
- `core-split-chapter-golden-v5.0.0`: PASS 6, FAIL 4(보류 2·거절 2)와 두 meeting context 균형
- split managed chat prompt 3종, candidate-only label과 provider 호출 전 remote/local wire 검증
- repository-backed Golden v5 Langfuse DEV mirror
- 한 턴 지연 assessment와 final barrier를 실행하는 `run-split-chapter-live` 및 역할별 call budget
- 사용자 턴별 root trace, shared session, 원 turn trace에 명시적으로 연결되는 async assessment
- candidate managed prompt 3종과 Golden v5 DEV dataset의 Langfuse 동기화·왕복 검증
- 대표 PASS·보류 실패 live API smoke, managed prompt link·score·TTFT·trace hierarchy 감사
- 시간 범위가 명시된 `DEFER`를 영구 `DECLINE`으로 오인하지 않는 final act 회귀 검증
- 조기 proposal과 15턴 무제안 양쪽의 최종 관계 snapshot 회귀 테스트
- Langfuse 종료 trace snapshot·정산 evaluator·세션 단위 최종 관계 4축 Score Config live 감사
- async assessor와 settlement가 추가된 뒤에도 trace 대표 I/O가 사용자 발화·캐릭터 대사를 유지
- meaningful turn 엔진 파생 전환, settlement metric catalog v5·rules v2 bump, Golden v5.1.0 re-pin

미완료:

- 실제 background queue/worker와 PostgreSQL repository
- 실제 transcript 사람 대화 품질 평가
- 대표 FAIL·15턴 무제안 반복 live와 assessor 경계 사례 안정성 측정
- 클라이언트까지의 incremental dialogue token relay. 현재 provider stream에서 TTFT를 측정하지만
  구조화 JSON 전체를 조립·검증한 뒤 원자적으로 반환한다.

대표 PASS run `split-v5-pass-smoke-20260805-01`은 Golden `PASS`였고 dialogue TTFT p50
1,648ms, assessment TTFT p50 1,396ms, final TTFT 1,837ms였다. 조기 보류 run
`split-v5-hold-smoke-20260805-03`(당시 세 값 계약의 run id를 그대로 둔 기록)은 actual
`FAIL / DEFER`에 해당하는 결과와 outcome score는 맞았지만 첫 일반
질문을 assessor가 중립으로 처리하여 `golden_chapter_pass=0`이었다. 이 경계는 expectation을
낮추지 않고 반복 평가한다.

각 3회 반복에서는 대표 PASS가 2/3 완주했고 1회는 assessor의 invalid reason-axis mapping이
repair 뒤에도 반복되어 중단됐다. 조기 보류 실패는 actual outcome 3/3, Golden 전체 조건 1/3이었다.
세부 호출 유효율과 TTFT는 `docs/evaluations/split-v5-repeat-stability-20260805.md`가 정본이다.
