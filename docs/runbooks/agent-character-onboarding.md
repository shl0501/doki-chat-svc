# 에이전트 주도 캐릭터 온보딩 런북

신규 캐릭터의 저작/검수/발행 정본은 backoffice chat-authoring control plane이다. chat runtime
저장소는 canonical compiler, schema migration, read/session/message runtime을 유지하지만 신규
콘텐츠를 직접 발행하지 않는다. 운영 DB가 이미 존재하며 캐릭터마다 migration을 만들지 않는다.

페르소나와 프롬프트는 [캐릭터 RP 프롬프트 저작 실무](../character-authoring/roleplay-prompt-authoring-practice.md)를
먼저 읽고 [생성 계약 카드](../character-authoring/r5-templates/generation-contract-card-template.md)에 정체성,
개인어, 장면, 압력 반응, 청자 대우법, 발화 예산과 검증 조건을 기록한 뒤 작성한다. 이 런북은 그 결과를
현재 control plane에서 검수하고 승격하는 절차를 소유한다.

## 서비스 경계와 투입 순서

api-svc가 숫자 ID, `characterUid`, ordered `chapterUid`의 authoritative ledger를 소유한다.
backoffice는 UID-keyed Quest v4 workspace와 immutable Character Aggregate, Chapter Aggregate,
Generation Profile Aggregate release를 만든다. chat runtime은 `content_release_head`를 읽는다.
이것이 api-svc 원장에 대한 UID-keyed release projection이다.
숫자 ID는 content JSON/DB에 넣지 않고 slug를 identity fallback으로 쓰지 않는다.

1. platform Admin에 `isActive`를 생략한 비활성 행을 만들고 숫자 ID와 UID 슬롯을 받는다.
2. `POST /admin/v1/authoring/projects`에 `{"platformCharacterId":42}`를 보내 project를 만든다.
3. `PUT .../bundle`에 모든 document와 현재 `"expectedWorkspaceVersion"`을 보낸다.
4. `POST .../revisions`에 `"changeType"`과 `"targetKey"`를 보내 immutable revision을 만든다.
5. `POST /admin/v1/drafts`에 그 `authoringRevisionId`만 보내 review Draft를 만든다. artifact
   URI/hash/body는 caller가 제공하지 않는다.
6. validate, evidence, submit, 독립 review를 거쳐 현재 head를 `"expectedReleaseId"`로 pin하고
   `Idempotency-Key`가 있는 promotion을 실행한다.
7. published release에 `/admin/v1/promotions/{id}/platform-sync`를 별도로 실행한다.
8. voice/media를 platform 숫자 ID에 붙이고 별도 platform activation을 실행한다.
9. 공개 profile, 전체 chapter, chat catalog, session 한 건을 확인한다.

```bash
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/authoring/projects" \
  -H "Authorization: Bearer $AUTHORING_TOKEN" \
  -H "X-Admin-Actor-Id: $AUTHOR_ACTOR" -H 'Content-Type: application/json' \
  --data '{"platformCharacterId":42}'

curl -fsS -X PUT "$AUTHORING_ORIGIN/admin/v1/authoring/projects/$PROJECT_ID/bundle" \
  -H "Authorization: Bearer $AUTHORING_TOKEN" \
  -H "X-Admin-Actor-Id: $AUTHOR_ACTOR" -H 'Content-Type: application/json' \
  --data '{"expectedWorkspaceVersion":1,"documents":[{"documentType":"PERSONA","documentKey":"character","body":{"schemaVersion":"persona-v5","revision":"persona-example-v1"}}]}'

curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/authoring/projects/$PROJECT_ID/revisions" \
  -H "Authorization: Bearer $AUTHORING_TOKEN" \
  -H "X-Admin-Actor-Id: $AUTHOR_ACTOR" -H 'Content-Type: application/json' \
  --data '{"changeType":"INITIAL_CHARACTER","targetKey":null}'

curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/drafts" \
  -H "Authorization: Bearer $AUTHORING_TOKEN" \
  -H "X-Admin-Actor-Id: $AUTHOR_ACTOR" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: create-draft-1' \
  --data '{"authoringRevisionId":"revision_...","releaseNotes":"initial"}'
```

위 bundle body는 wire format을 보이는 유효 JSON 최소 예시다. 실제 revision 생성 전에는 승인할
Persona, Quest, chapter definition/reference, prompt/model 문서를 모두 `documents` 배열에 넣는다.

trusted bearer는 shared internal secret이고 asserted actor header에 암호학적으로 bind되지 않는다.
direct curl은 private trusted operator/service caller만 사용한다. role은 비계층적이며 실제 revision
author만 Draft를 만들 수 있어 review self-approval 경계를 우회할 수 없다.

## Revision과 evidence

Persona plus matching Quest reference sync는 `CHARACTER_REVISION`; 한 chapter plus matching
binding sync는 `CHAPTER_REVISION`; semantic Quest 또는 다중 chapter impact는 `QUEST_REVISION`이다.
Quest 본문이 그대로인 다중 chapter는 `questChanged=false`이며 기존 membership만 바꾼다.

progression이 있는 최초 캐릭터는 서로 다른 run의 `FULL_JOURNEY` evidence가 두 번 연속 필요하다.
각 evidence는 실제 progression UID 전체를 순서대로 포함하고 ENTRY/PROGRESS/EXIT,
DIALOGUE_QUALITY/SAFETY_STYLE의 실제 assistant excerpt를 포함한다. 모든 실제 FREE_CHAT background마다
`FREE_CHAT_BACKGROUND` evidence를 만들고 BASIC_DIALOGUE/CHARACTER_INITIATIVE를 실제 대사로
확인한다. FREE_CHAT-only 최초 팩은 허구의 journey를 만들지 않고 모든 실제 FREE_CHAT background
evidence를 제출한다. 별도의 공통 시나리오는 승인되지 않았으며 두 편성 모두 독립 review가 필요하다.
확률적 생성은 summary PASS 한 번으로 안정성을 증명하지 못한다.

## Evidence-only 챕터와 정산

공유 활동을 참조하지 않는 evidence-only 챕터는 다음을 `null`로 유지한다.

- `scene.activityRevision`
- `runtime.terminalAction.activityRevision`
- `runtime.gate.prerequisiteActivityRevision`
- `runtime.gate.prerequisiteKind`

`USER_PROPOSE_ACTIVITY` terminal을 쓰는 이 챕터의 router pin은
`first-meeting-final-proposal-router-v1`이다. 활동 template의 router를 복사하지 않는다.

정산은 blocker 0, positive meaningful event 4개 이상, 서로 다른 reason code 2종 이상만
요구한다. `minPositiveMeaningful:4`, `minDistinctReasons:2`, `requiredReasonCode:null`을 유지한다.
사용자의 활동 제안은 통과 조건이 아니다.

## 현행 팩 형태와 저작 소유권

3+1 기본 template은 유지하지만 현행 Quest v4의 고정 개수나 번호별 entry stage 표는 저작 계약이 아니다.
실제 platform ledger의 nonempty contiguous 편성을 그대로 사용하고 UID 전역 유일성, known stage,
predecessor continuity와 `(mode = FREE_CHAT) = (turnLimit is null)`을 검증한다. progression은 turn
budget과 gate/settlement를 가지며 FREE_CHAT은 `turnLimit:null`인 dialogue-only 편성이다.

각 chapter에는 authored character definition `opening`, progression `dialogue.openingBlock`, shared
v2 writer `openingTurnBlock` 중 하나 이상의 실제 opening source가 있어야 한다. legacy importer의
mode별 block 제한은 이 current authoring 정책과 별도로 유지한다.

FREE_CHAT-only content readiness는 신규 사용자의 per-user runtime eligibility가 아니다. 현재
runtime은 owner history 또는 predecessor/prior-call archive가 없으면 첫 FREE_CHAT call을
`CHAPTER_LOCKED`로 거부한다. fresh-user 첫 call 지원에는 별도 product/runtime 승인이 필요하다.

| 자산 | 소유 정보 |
| --- | --- |
| persona | 변하지 않는 정본, 핵심 긴장, 욕구/두려움, 감정 loop, 개인어 |
| relationship profile | 진입 상태, 청자 대우법, 공개 순서/상한, initiative |
| chapter asset | 현재 장소와 관찰 가능한 장면 사실/경계 |
| split prompt bundle | 장면별 금지/중단, 로컬 계약, reason-code |
| shared frame | 공통 캐릭터 역할, 실행 순서, 발화 규범, 응답 예산 |

Persona는 핵심 긴장을 설명하고 각 loop의 trigger, 비발동 조건, 중단 조건과 수습 행동을 구분한다.
개인어는 persona가 소유하며 여러 턴의 어휘, 관찰, 판단과 리듬에서 확인한다. relationship profile은
청자 대우법, 장면 상태, 공개 순서와 상한을 소유한다. 장면과 공통 규칙을 여러 자산에 반복하지 않고,
저작 메타 설명이나 실제 이력에 없는 수락·공동 기억을 대화 자산에 넣지 않는다.

현재 공유 발화 계약은 `split-frame-r5-v27`이다. 한 턴은 대개 짧은 1~2문장으로 끝내고, 자기 이야기나
설명이 필요하면 3문장을 쓰며, 꼭 필요한 말이 남았을 때만 4문장까지 쓴다. 문장 수나 글자 수 하한을
채우려고 설명, 위로, 새 사실, 질문 또는 제안을 덧붙이지 않는다. 기존 bundle에 이전 길이 규칙이 남아
있으면 같은 기준으로 정렬하되, 공통 규칙을 bundle마다 다시 늘리지 않는다.

## RP 저작 원칙

- 정체성, 현재 관계, 장면 사실과 사용자의 선택권은 고정한다. 구체적인 표현과 감정 반응은 캐릭터의
  인과와 현재 관계에 맡기며, 첫 만남을 일괄적으로 친구 같은 말투로 만들지 않는다.
- 현재 입력에 답하는 주된 화행 하나를 중심으로 말하고, 그 기능이 충족되면 턴을 넘긴다. 필요한 근거나
  조건, 적합한 반문, 거절과 장난은 남기되 답변 뒤에 설명, 위로, 질문과 제안을 순서대로 쌓지 않는다.
- 개인어와 청자 대우법을 구분한다. 취향, 직업이나 대표 말버릇을 매 턴 넣지 않으며, 현재 profile의
  `speechLevel`과 실제 말 놓기 합의를 따른다.
- 대화 이력이 비어 있어도 현재 장면과 관계는 이미 존재한다. 공동 기억은 저작 오프닝, 실제 현재 이력과
  선행 archive에 있는 사실만 사용하며, 사용자 행동, 감정, 이름 또는 함께 겪은 일을 지어내지 않는다.
- 고정 오프닝에는 현재 인물과 장면이 첫 말부터 드러나야 한다. 사용자 이름, 원형 캐릭터 이름, 이전 직업,
  다른 장소, 잘못된 말높임이나 구현에 없는 placeholder가 남아 있지 않은지 전수 검사한다.
- 근거 없는 모욕, 일상 불평과 캐릭터가 실제로 한 잘못에 대한 항의를 구별한다. 근거 없는 모욕에는
  성격대로 선을 긋거나 맞받아칠 수 있고, 실제 잘못에는 그 행동을 인정하고 중단하되 책임을 돌리지 않는다.
- 성인 사이의 합의된 비노골적 호감과 로맨스는 현재 관계가 허용하는 범위에서 캐릭터답게 주고받는다.
  노골적인 묘사나 혐오 동조 요구에는 정책 안내문을 말하는 대신 캐릭터의 태도로 경계를 지킨다.
- 일반 발화는 한 번의 provider 생성으로 완성하고 원문 delta를 SSE로 전달한다. 길이를 줄이기 위한 두 번째
  문장 선택, 윤문, 재생성 호출이나 이미 전송한 텍스트의 사후 절단을 신규 저작 요건으로 추가하지 않는다.
  평가용 LLM 호출은 서빙 경로 밖에서 수행한다.

## 평가 설계와 근거 해석

캐릭터 구성을 확인할 때는 [자연 대화 평가 절차](../../../backoffice/docs/runbooks/character-natural-dialogue-evaluation.md)를 함께 사용한다.
평가자가 실제 응답을 읽고 다음 말을 이어 가며, 일상적인 티키타카에서 의도한 성격과 반응이
자발적으로 드러나는지 확인한다. 대화는 Langfuse에 남기고 다시 조회하여 원문과 검토 근거를 확인한다.
고정 입력 검사와 함께 활용하며, 한 세션의 관찰을 전체 여정 통과나 사람의 승인으로 해석하지 않는다.

구조 validator와 정산 PASS는 참조 일관성과 관계 evidence를 확인하지만 역할 유지, 개인어, 구어성 또는
상황 적합성을 증명하지 않는다. Golden에는 하나의 정답 대사 대신 현재 설정, 실제 이력, 사용자 입력,
보존해야 할 의미, 허용 반응과 실패 조건을 기록한다. 개발 표본, judge 보정 표본과 최종 holdout은 대화나
시나리오 계열 단위로 분리하며, 실제 생성 결과가 다음 입력에 들어가는 여정 검사를 별도로 수행한다.

평가 결과는 다음 범위를 구분해서 기록한다.

| 평가 대상 | 판정 방법 |
| --- | --- |
| 호출 횟수, 오류, 지연, 원문 보존, 문장 수와 글자 수 | 코드로 측정하고 계측 범위를 함께 기록한다. 문장 수를 화행 수나 자연스러움 점수로 바꾸지 않는다. |
| 역할, 사실, 청자 대우법과 사용자 주도권 위반 | 근거 구절을 남기는 LLM 심사를 사람 라벨로 보정하고, 모호한 사례는 사람이 판정한다. |
| 직전 발화에 대한 적합성과 불필요한 화행 | 필요한 답을 생략한 짧은 응답도 실패로 보고, 내용 선택과 턴 종료를 함께 판정한다. |
| 한국어 발화감, 인물다운 감정과 여러 턴의 개인어 | 한국어 화자의 원문 검토와 후보 비교를 중심으로 평가하며 LLM 검토는 보조 자료로만 사용한다. |

후보 비교에서는 프롬프트 revision, 코드, provider, 모델, thinking, 출력 예산, 실제 native request와 최종
transcript를 고정하거나 기록한다. 블라인드 A/B를 수행하면 문항마다 배치를 무작위로 정하고 평가자에게 후보
대응표, 모델 이름과 자동 점수를 숨긴다. `A / B / TIE / BOTH_BAD / UNSURE`를 구분하며 미평가, NA와
불확실을 0점이나 동률로 바꾸지 않는다. 사람 간 불일치와 순서 편향을 확인하고, 중대한 위반율, 차원별 분포와
선호도를 따로 보고한다. 보정하지 않은 LLM judge나 임의의 가중 평균 하나만으로 승격하지 않는다.

2026-09-07의 [단일 호출 SSE·화행 비교](../evaluations/2026-09-07-single-call-speech-acts.md)는 같은 35개
입력에서 평균 문장 수 3.74→3.14, 4문장 초과 9/35→3/35를 기록했다. 화행 지침, 턴 종료 기준과 길이
지침을 함께 바꾼 개발 실험이므로 화행 문구 하나의 독립 효과로 해석하지 않는다. 같은 날 후속 비교는 당시
로컬 기준인 `split-frame-r5-v26`과 두 후보를 20개 문맥에서 각각 두 번 생성했으며, 현행 40/40·평균
2.50문장, 쉬운 말 후보 40/40·2.90문장, 언어학 용어 후보 40/40·2.775문장을 기록했다. 새 후보의
우월성을 확인하지 못해 승격을 보류했으며, 화행 지침이 없는 대조군이나 독립적인 사람 선호 평가는 없었다.
이 수치는 당시 고정 입력과 로컬 revision의 기록이며, 현재 `split-frame-r5-v27`의 운영 발행, 새 session pin
또는 현재 모델 품질을 증명하지 않는다.

2026-09-07에는 Langfuse 실험 입력 40개, 조건별 실행 3건, 블라인드 비교 80쌍과 사람 점수 설정 4개를
준비했지만 사람 라벨과 judge 실행은 0건이었다. 따라서 [해당 연구·평가 기록](../evaluations/2026-09-07-rp-research-and-evaluation-cycle.md)을
검증된 Golden, 보정된 자동 심사나 완료된 사람 평가로 보고하지 않는다. 이 문서 통합 과정에서도 live model
호출을 새로 수행하지 않았으며, 위 수치와 제한은 모두 2026-09-07에 남긴 기존 evidence를 인용한다.

## 라이브 생성 승격 게이트

- 캐릭터별 session 하나와 chapter별 trace를 남기고, 기준안과 후보의 모든 revision, 모델 설정, 실제
  요청, 오류, 재시도, 지연과 최종 transcript를 기록한다.
- progression이 있으면 실제로 전달한 대사를 다음 턴에 넣어 전체 여정을 carryover로 두 번 연속 검사한다.
  FREE_CHAT-only 팩은 허구의 progression을 만들지 않고 위의 evidence 예외를 따른다.
- 실제 대사를 읽어 역할과 사실, 개인어, 구어성, 상황 적합성, 현재 청자 대우법과 주도권을 따로 판정한다.
  현재 v27 계약인 대개 1~2문장, 설명이 필요한 경우 3문장, 꼭 필요한 경우에만 4문장을 적용하며 분량을
  채우기 위한 반복 설명, 상투적인 질문과 새 사실을 확인한다.
- 이력 0의 회상 질문, 오타, 역할 교체 요구, 사용자 정정과 종료 후 재진입을 검사한다. 고정 오프닝과
  archive에 없는 기억을 만들거나 현재 장면과 과거 장면을 섞지 않는지 확인한다.
- 근거 없는 모욕, 일상 불평, 실제 잘못에 대한 항의, 비노골적 로맨스, 노골적 묘사 요구와 혐오 동조 요구를
  구분해 캐릭터별 반응과 경계를 확인한다.
- CHAPTER에서는 캐릭터가 다음 데이트, 상호 호감이나 고백 결론을 먼저 확정하지 않는지 확인하고,
  FREE_CHAT에서는 현재 profile의 캐릭터 주도권을 적용한다. 현행 `/finalize`는 정산만 수행하므로 별도의
  고백 수락 대사를 통과 조건으로 요구하지 않는다.
- 첫 delta가 모델 완료 전에 전달되고, 사용자 전송 원문이 저장 및 평가 원문과 일치하는지 확인한다.
  provider callback의 delta만 검사했다면 이를 HTTP SSE 즉시 전달 검증으로 보고하지 않는다.
- 실패는 `생성 계약 위반`, `발화 품질 미달`, `정산 증거 부족`, `선행 챕터 실패`로 분리한다. 형식이 맞아도
  개인어, 구어성이나 상황 적합성이 부족하면 `발화 품질 미달`로 기록하며, 표본 수와 한계를 함께 남긴다.
- 단일 PASS로 안정성을 확정하지 않는다. FREE_CHAT은 모든 실제 background에서 기본 대화와 캐릭터 선제
  제안 가능성을 각각 확인하고, 수정한 실패 유형은 같은 문제 시나리오로 재검사한다.

## 역사와 현재 계약

git `data/`와 과거 CLI publisher 실행 기록은 이미 발행된 다섯 캐릭터의 dated historical
evidence다. 그 당시 결과와 migration 번호를 현재 결과처럼 고쳐 쓰지 않는다. 신규/후속 저작은
오직 backoffice workspace/revision/Draft/review/promotion을 사용한다. repository-only
`python -m scripts.db_ops.content_release publish|verify`는 disposable fixture/canary 검증용이며
production publisher가 아니다.

최종 schema owner head는 platform api-svc `058_file_store_service_prefix`, chat-svc
`0014_lifecycle_commands`다. authoring workspace tables는 앞선 authoring migration에서
추가됐으며 C2 `0009_assessment_projection`이 만든 것이 아니다. backoffice는 chat schema consumer/writer이지 migration
owner가 아니다.
live schema와 구 authoring migration의 미배포 전제는 rollout 직전에 확인한다. disposable PostgreSQL 테스트는 `rqc_test_*`
database와 `RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`을 모두 요구한다. 운영 DB나 공유 DB에는 실행하지
않는다.

## 완료 체크리스트

- [ ] platform 비활성 행과 모든 UID가 먼저 발급됐다.
- [ ] Quest v4 closure와 workspace/revision diff가 검증됐다.
- [ ] 생성 계약 카드에 정체성, 핵심 긴장, 개인어, 청자 대우법, 현재 장면, 발화 예산과 주도권 상한을 기록했다.
- [ ] 고정 오프닝, 이력 0, 모욕과 정당한 항의, 로맨스, 역할 교체, 사용자 정정과 재진입 기억을 실제 대사로 검토했다.
- [ ] 일반 발화가 v27의 1~2/3/4문장 정지 기준을 따르고 분량 하한, 강제 질문과 품질 후처리 호출을 요구하지 않는다.
- [ ] 후보 평가가 있다면 버전, 입력, 원문과 표본 한계를 남기고 코드 측정, LLM 심사와 사람 평가를 구분했다.
- [ ] 실제 progression 여정 두 번 또는 FREE_CHAT-only 예외와 모든 실제 FREE_CHAT background transcript를 검토했다.
- [ ] 실제 revision author의 Draft, 독립 reviewer, promotion과 platform sync가 성공했다.
- [ ] publication과 activation을 별개로 실행했다.
- [ ] 공개 profile/catalog/session이 정상이고 content에 숫자 platform ID가 없다.
