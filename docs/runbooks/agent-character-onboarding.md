# 에이전트 주도 캐릭터 온보딩 런북

신규 캐릭터의 저작/검수/발행 정본은 backoffice chat-authoring control plane이다. chat runtime
저장소는 canonical compiler, schema migration, read/session/message runtime을 유지하지만 신규
콘텐츠를 직접 발행하지 않는다. 운영 DB가 이미 존재하며 캐릭터마다 migration을 만들지 않는다.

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
| split prompt bundle | 응답 예산, 장면별 금지/중단, reason-code |
| shared frame | 공통 실행 순서와 wire 형식 |

Persona 첫 문단은 핵심 긴장을 설명하고 각 loop는 단순 trigger가 아니라 경계와 감정 전환을
명시한다. profile은 장면 상태와 공개 순서 및 직후 후속 행동을 소유한다. bundle은 1–4문장,
120–250자 목표, 400자 절대 상한과 장면별 `REASON_CODE_SPLIT`을 소유한다.

## 라이브 생성 승격 게이트

- 캐릭터별 session 하나와 chapter별 trace를 남긴다.
- 메인 여정 전체를 carryover로 두 번 연속 통과한다.
- 실제 대사를 읽어 길이, 말높임, 인용/감탄/혼잣말/호칭, 설정 누출을 확인한다.
- 일반 대사에서 캐릭터가 다음 데이트, 상호 호감, 고백 결론을 먼저 확정하지 않는다.
- FREE_CHAT 모든 background에서 기본 대화와 캐릭터 선제 제안 가능성을 각각 확인한다.
- 실패는 생성 계약 위반/정산 증거 부족/선행 챕터 실패로 분리하고 표본 수와 한계를 기록한다.

## 역사와 현재 계약

git `data/`와 과거 CLI publisher 실행 기록은 이미 발행된 다섯 캐릭터의 dated historical
evidence다. 그 당시 결과와 migration 번호를 현재 결과처럼 고쳐 쓰지 않는다. 신규/후속 저작은
오직 backoffice workspace/revision/Draft/review/promotion을 사용한다. repository-only
`python -m scripts.db_ops.content_release publish|verify`는 disposable fixture/canary 검증용이며
production publisher가 아니다.

최종 schema owner head는 platform api-svc `057_drop_stage_opening_columns`, chat-svc
`0007_authoring_workspace`다. backoffice는 chat schema consumer/writer이지 migration owner가 아니다.
live schema와 구 authoring migration의 미배포 전제는 rollout 직전에 확인한다. disposable PostgreSQL 테스트는 `rqc_test_*`
database와 `RQC_ALLOW_DESTRUCTIVE_TEST_DB=1`을 모두 요구한다. 운영 DB나 공유 DB에는 실행하지
않는다.

## 완료 체크리스트

- [ ] platform 비활성 행과 모든 UID가 먼저 발급됐다.
- [ ] Quest v4 closure와 workspace/revision diff가 검증됐다.
- [ ] 실제 progression 여정 두 번 또는 FREE_CHAT-only 예외와 모든 실제 FREE_CHAT background transcript를 검토했다.
- [ ] 실제 revision author의 Draft, 독립 reviewer, promotion과 platform sync가 성공했다.
- [ ] publication과 activation을 별개로 실행했다.
- [ ] 공개 profile/catalog/session이 정상이고 content에 숫자 platform ID가 없다.
