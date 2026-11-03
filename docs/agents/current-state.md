# chat-svc 현재 상태 — 에이전트 인수인계

- 기준일: 2026-10-07
- 저장소: chat-svc(`relationship-quest-chat`)
- 검증: 소스·`data/`·`migrations/` 실측 대조. 수치와 이름은 코드·발행본이 정본이다.

이 문서는 지금 코드가 실제로 어떻게 도는지를 담는다. 어떤 결정이 정본이고 무엇이 뒤집혔는지는
결정 인덱스 `docs/superpowers/specs/README.md`가 소유한다. SDD 06~08, Golden v1~v5, 8월 작업일지,
4축 모델 같은 역사 서술은 이 문서에 넣지 않는다 — 필요하면 인덱스에서 출발한다. 진입점은
`CLAUDE.md`와 `AGENTS.md`다.

## 1. 제품 모델

활성 캐릭터 5인 × (게이트 챕터 3 + 영상통화 FREE_CHAT 1) = 언어마다 서빙 번들 20개다. 한국어·영어·일본어·힌디어
네 언어를 합쳐 언어별 챕터 버전은 80개다.
`data/pointers/content-pointers-v2.json`의 ACTIVE quest key는 UUID이며, 슬러그 key와 한서윤·왕다경·문해원은
RETIRED다. 캐릭터·챕터 identity의 정본은 api-svc UID 원장이고 chat-svc는 UID를 발급하지 않는다.

| 캐릭터 | characterUid | quest revision (ko / en / ja / hi) | persona revision (ko) |
|---|---|---|---|
| 이서연 | `c6fca6ba-406f-4ec2-a3dd-9677f7215dfe` | `lee-seoyeon-quest-v44` / `-en-v10` / `-ja-v2` / `-hi-v1` | `lee-seoyeon-r13` |
| 이하은 | `481c1c0e-d1c8-46c1-bd9c-823660c1e39a` | `lee-haeun-quest-v44` / `-en-v3` / `-ja-v2` / `-hi-v1` | `lee-haeun-r9` |
| 한소민 | `b505a441-2f48-4616-9c87-d6a16589d7b5` | `han-somin-quest-v44` / `-en-v3` / `-ja-v2` / `-hi-v1` | `han-somin-r9` |
| 박세라 | `79a8a81a-aa02-4a97-b4de-36e37bd923ae` | `park-sera-quest-v49` / `-en-v3` / `-ja-v2` / `-hi-v1` | `park-sera-r12` |
| 서지안 | `d52fae6c-e439-4b47-beb7-8c00485be58f` | `seo-jian-quest-v45` / `-en-v3` / `-ja-v2` / `-hi-v1` | `seo-jian-r12` |

퀘스트 하나가 chapterUid 4개를 `chapterRevision`·`profileRevision`과 함께 pin한다(예: 이서연
`lee-seoyeon-first-meeting-cafe-v31`, `…-first-date-exhibition-v31`, `…-some-date-yajang-v31`,
`…-video-call-v17`). 슬롯은 친해지기 → 썸타기 → 고백하기 + 영상통화이고, 장소·활동·장면은 캐릭터
콘텐츠가 저작한다. persona는 `character-persona-v5`(`PersonaSpecV5`)와 `character-persona-v6`
(`PersonaSpecV6`)을 서빙 컴파일한다. 활성 ko·en·ja·hi 다섯 명은 모두 v6이다. 위 표는 Git fixture의
활성 revision이며 운영 DB 발행 여부는 Backoffice release 원장에서 확인한다. 이번 hi 팩은 disposable
검증 DB에만 발행했다.

- 게이트 챕터의 사용자 턴 예산은 코드 상수 `CHAPTER_TURN_LIMIT = 10`(`domain/chapter/limits.py`)이다.
  콘텐츠의 `runtime.turnLimit`은 호환을 위해 파싱될 뿐 서빙 권위가 아니다.
- 10번째 일반 턴이 commit되면 run은 `ACTIVE → RESOLVING`으로 넘어가 입력이 닫히고 cutoff(마지막 일반
  턴)가 고정된다. 자동 정산은 없다. 종결은 api-svc가 부르는 `POST /v1/runs/{id}/finalize` 하나다.
- `/finalize`는 cutoff까지의 pending assessment를 barrier로 모두 반영한 뒤 정산한다. timeout은
  `503 FINAL_BARRIER_TIMEOUT`이지 추정 PASS가 아니다.
- 정산 결과는 `PASS`/`FAIL`뿐이다(`HOLD` 없음, `domain/chapter/models.py`). FAIL은 전부
  `RETRY_CHAPTER`로 아무것도 전진시키지 않는다. PASS는 `ADVANCE_TO_NEXT_CHAPTER`와 `targetStage`를
  기록하고, 다음 챕터 진행은 api-svc가 소유한다(api-svc ADR-0017). PASS completion은 정의의
  `completionEvents`(`CHAPTER_SETTLED:<CHAPTER_ID>`)를 기록한다.
- 사용자 제안 terminal action은 없다. character act(`requiredCharacterAct`)는 정산 응답에 실리지만
  대사·음성은 만들지 않는다. final writer는 제품 경로에 없고 레거시 명시 제안·평가 경로에만 있다.
- 활성 정의의 `phaseGate`·`prerequisiteKind`·`requiredReasonCode`는 전부 `null`이다. 정산기의 6단계
  게이트 중 그 분기들과 `FAIL_NO_USER_PROPOSAL`은 제품 경로에서 발화하지 않는다 — `/finalize`가
  `proposal_present=True`로 정산하므로 실질 판정은 terminal blocker와 공략도 readiness 둘이다.

**오프닝.** 첫 마디(turn 0)는 챕터 콘텐츠다 — 정의의 `opening{text}`를 run 생성 시 pin한다
(`application/journey.py`). 저작 오프닝이 없으면 `POST /v1/runs/{id}/opening:stream`이 frame
`writer.openingTurnBlock`으로 생성하고, 실패하면 결정론적 fallback(`"안녕하세요, 반가워요."`,
`application/run_support.py`)을 쓴다. 옛 리비전의 `openingAssetId`(`audioRef`)는 파서가 읽고
버린다. 음성은 콘텐츠가 참조하지 않는다 — 소리를 내야 하는 요청(`READY_SPEAK`)은 일반 턴처럼 voice
dispatch로 나가고, 같은 회선의 재요청(`READY_REPLAY`)은 보내지 않는다.

**carryover(계보).** PASS run의 일반 턴 user/character 쌍은 `ChapterDialogueArchive`로 투영되고,
다음 챕터 run이 `carryover_from_run_id`로 이어받으면 dialogue·assessor·final 세 프롬프트에
`PAST_CHAPTER_START/END` 블록으로 요약·길이 제한 없이 들어간다(설계 정본
`docs/superpowers/specs/2026-08-09-poc-live-play-r5-carryover-design.md`). 세션 커맨드
`POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session`은 `carryoverFromRunId` 없이도
그 소유자의 선행 PASS run 들을 자동 predecessor로 `carryover_from_run_id`에 **저장까지** 한다 —
저장이 빠지면 생성 시점에는 archive가 차 있어도 워커·재기동의 `lineage_archives_for`가 빈 튜플을 봐서
`no-carryover-evaluation-v1`로 조용히 강등된다.

**영상통화 FREE_CHAT.** 활성 5인 모두 4번째 챕터로 갖는다. 게이트·턴 예산·assessment는 값의 부재로
표현하며(`gate: null`, `turnLimit: null`, 번들 `assessment: null`), 런타임에 `mode` 분기를 두지
않는다. 배경은 CLUB/HOTEL_CAFE/HOTEL_LOUNGE 3종 중 하나를 pin한다. 통화는 그 캐릭터의 가장 최근 run
계보에 이어 붙어 늘 새 run으로 열리고(재개 없음), `/end`로 직접 끊거나 다음 접속이 못 받은 통화를
자동으로 닫는다. 통화 전사도 carryover와 같은 정책으로 요약 없이 누적되며 compaction은 아직 없다.
"재개 없음"은 chat-svc 세션 생성 규칙이다 — 제품상 통화 이어하기는 api-svc가 소유한다
(api-svc `docs/superpowers/specs/2026-09-22-resumable-call-design.md`): api-svc가 열린 통화
동안 intent에 묶인 run을 재사용해 새 세션을 열지 않으므로, 게이트 챕터든 FREE_CHAT이든 이탈 뒤
재진입은 같은 run으로 이어진다. chat-svc는 이 결정으로 바뀐 코드가 없다.

**안전.** 플랫폼 안전 정책은 `application/safety.py`의 `SafetyPolicy`(`ALLOW`/`BLOCK`/`OBSERVE`,
`SAFE_BOUNDARY_RESPONSE`)가 일반 턴·오프닝·finalize 출력에 걸고 `safety.decision` 운영 이벤트를 낸다.

## 2. 파이프라인과 콘텐츠 저장

런타임 앞에 Aggregate 컴파일·발행 단계가 하나 있다. api-svc가 캐릭터·챕터 UID 원장이고, backoffice가
immutable authoring revision을 Character·Chapter·Generation Profile version과 release membership으로
승격한다. **`RQC_DATABASE_URL`이 설정된 production API·worker는 파일을 읽지 않는다.**
`FileContentSource`·local registry·resolver는 importer/fixture/test 경계 전용이다.

```text
api-svc ledger UID
  → content release membership의 Character/Chapter/Generation Profile version
  → runtime.run_content_snapshots 한 행
  → 이후 턴·worker 재수화·챕터 진행은 세 version ID만
```

snapshot이 권위이므로 새 release를 publish해도 이미 ACTIVE/RESOLVING인 run은 다른 persona·프로필·자산으로
바뀌지 않는다. 반영 범위는 카탈로그 응답과 이후 새 run이다. 예외는 언어 전환 하나다(2026-10-21):
`POST /v1/runs/{id}/locale`이 ACTIVE run의 snapshot을 **같은 release** 안 같은 UID의 다른 언어 사본으로
다시 pin한다(아래 콘텐츠 언어). 콘텐츠 저장 정본은
`docs/superpowers/specs/2026-09-01-aggregate-content-storage-cutover-design.md`, 구 경로 퇴역은
`docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md`다.

일반 턴:

```text
POST /v1/runs/{id}/messages:stream            (inline 실행)
  → dialogue writer(평문 네이티브 스트리밍)
  → draft_delta SSE → guard → dialogue commit
  → voice dispatch(commit 직후) → sentence/audio/output_ready SSE
  → assessment job enqueue
       → assessor
       → assessment_results 저장 + inference DONE + projection requested (한 transaction)
       → durable contiguous projector
            → canonical turn_assessments append
            → RelationshipEngine → EvidenceLedger → TopicEventLedger
```

assessment는 도착 순서로 aggregate를 갱신하지 않는다. 6턴이 5턴보다 먼저 도착하면 immutable
`assessment_results`에 저장하고 `assessment_projection_jobs.requested_version`만 전진시킨다. 별도
projector가 `assessedThroughTurn + 1`부터 연속된 결과만 한 번씩 반영한다. gap·callback 실패는
durable retry 시각을 남기므로 raw result 커밋 뒤 워커가 재시작돼도 assessor를 다시 호출하지 않는다.
gap은 `assessment_projection_jobs.gap_streak`·`gap_since`로 늘 기록된다(migration 0030). 앞 턴이 FAILED면
gap은 스스로 풀리지 않고 `/finalize`는 매번 `503 FINAL_BARRIER_TIMEOUT`이다 — 운영 run_b237(10-29)이 6턴
Gemini 400 한 번으로 이렇게 멈췄다. 세 플래그(기본 꺼짐)가 대응한다: 공급자 400 1회 재시도, gap 재시도
1→60초 백오프와 30분 정체 경고, `GET /v1/runs/{id}`의 `assessment.blocked`(api-svc가 보고 정산 없이 닫는다).

종결:

```text
10번째 일반 턴 commit → ACTIVE → RESOLVING (입력 닫힘, settlement_cutoff_turn 고정)
api-svc POST /v1/runs/{id}/finalize
  → wait until assessedThroughTurn == cutoff
  → ChapterSettlementJudge (PASS | FAIL + character act)
  → COMPLETED (대사·음성 없음, chapter.finalized 이벤트)
```

HTTP 표면은 `adapters/http/app.py` 하나다. 주요 경로: `/live` `/health` `/ready`,
`/v1/characters`, `/v1/characters/{characterUid}`, `/v1/runs`, `/v1/runs/{id}`,
`/v1/me/characters/{characterUid}/journey`, `…/chapters/{chapterUid}/session`,
`/v1/runs/{id}/messages`(+ `:stream`), `/v1/runs/{id}/events`, `/v1/runs/{id}/opening:stream`,
`/v1/runs/{id}/generation`, `/v1/generation-results:batchGet`, `/v1/runs/{id}/lifecycle`(+ `-status`),
`/internal/operations`, `/internal/v2/runs/{run_id}/control`, `/internal/lifecycle-completions:{claim,release,ack}`,
`/internal/run-events:{claim,release,ack,ackBatch,resolve}`, `/internal/generations:{recover,fence}`,
`/v1/runs/{id}/abandon`, `…/finalize`,
`…/end`. 계약 정본은 `docs/deployment/chat-svc-internal-api.md`이고, 서버는 브라우저 OAuth를 받지
않는다(Platform API가 신원을 마감한 뒤 부른다).

생성 시도 fence: `POST /internal/generations:fence`는 메시지의 시도 N이 접수되지 않은 채 끝났음을
`accepted`→`failed`(retryable `GENERATION_NOT_ADMITTED`)로 확정한다. 이미 접수된 시도와 닫힌 run은 바꾸지
않고, 늦게 온 같은 시도의 접수는 재생만 하며 다음 시도는 정상 접수된다. 같은 메시지 판정은
`GenerationJob.same_message` 하나로, `generation_jobs.user_text_fingerprint`가 있으면 지문으로 없으면
원문으로 비교한다. fence가 만든 job은 `user_text=""`이고 다음 접수가 원문을 채운다. 단건 조회·fence
응답은 `userMessageFingerprint`를 싣고 batchGet 본문은 싣지 않는다. 저작(pin)된 오프닝의 retryable
실패는 다음 요청이 저작 문구를 다음 시도로 다시 커밋한다.

### 콘텐츠 언어

세션·run 생성의 `locale`은 `ko`(기본)·`en`·`ja`·`hi`·`es`·`yue`(홍콩 광둥어)를 받으며 run에 고정된다. 설정의 소유자는
api-svc이고, 이 저장소는 전달된 언어로 release membership을 선택한다. 활성 5명 전원이 20챕터씩
`en`·`ja` 팩을 가진다. 두 팩은 활성 ko v6 persona와 v3 관계 설정, 현재 장면·번들·배경 자산을
기준으로 새 revision 101개씩 재저작했다. 영어는 `split-frame-r5-en-v10`, 일본어는
`split-frame-r5-ja-v2`를 쓴다. 대우법은 영어 courteous/casual, 일본어 敬語/タメ口(「さん」)로
옮겼다. 저작 작업 폴더는 `outputs/locale-v6-20260929/`(미추적)다. 미제공 언어는
`409 LOCALE_NOT_AVAILABLE`로 거절하고, 카탈로그 `availableLocales`가 선택 가능한 언어를 알려준다.
힌디어는 새 revision 101개로 전체 팩을 연결하고 `split-frame-r5-hi-v1`을 쓴다. `POLITE`는 `आप`,
`CASUAL`은 `तुम`으로 옮기며 `FLEXIBLE`은 profile의 전환 조건을 따른다. 프롬프트의 assessor와
runtime 정산 계약, UID는 원문을 보존한다. 앱의 `hi-IN`은 api-svc의 `content_locale=hi`로 연결된다.
api-svc migration `125_content_locale_hi`와 힌디어 콘텐츠 promotion을 먼저 적용해야 한다.
힌디어 Voice 발행과 캐릭터별 매핑이 없으면 통화는 `409 VOICE_LANGUAGE_UNAVAILABLE`로 거절된다.
설정 변경은 기존 run을 닫거나 교체하지 않는다. 대신 사용자가 그 run으로 돌아오면 api-svc가
`POST /v1/runs/{id}/locale`로 같은 run의 언어·Voice를 바꾼다(2026-10-21, api-svc ADR-0023 개정). 같은 release의
그 언어 사본으로 snapshot 세 version ID와 `chapter_runs.locale`·`voice_id`만 갈아 끼우고 턴·평가·공략도·
지난 대화·오프닝은 그대로 둔다. 다음 턴의 dialogue·assessment·TTS가 새 사본과 Voice로 돈다(파이프라인 캐시
키가 version ID이고 TTS는 발화 때 run의 `voice_id`를 읽는다). 판정 계약(서사 문자열 `starting_relationship_canon`과
`scene_key` 밖의 필드)이나 평가기 pin이 다른 사본은 `409 LOCALE_SWITCH_INCOMPATIBLE`로 거절한다. 생성 중이거나
평가가 끝나지 않은 run은 `409 RUN_LOCALE_SWITCH_BUSY`다 — 평가 입력 fingerprint가 content version ID를 해시하므로
평가가 남은 턴이 있을 때 pin을 바꾸면 그 턴의 fingerprint가 달라진다. 판정 frame과 assessor 계약은 한글이라
한 run 안에 두 언어가 섞인 기록도 같은 기준으로 평가·정산한다.

힌디어 문장 종결 기호 `।`·`॥`는 TTS·스트리밍 분할과 오프닝 문장 수 검사에 반영한다. 생성 실패의
첫 마디와 차단 대사도 run의 언어로 반환한다. 추천 답장은 기존 정책대로 `ko`만 제공한다.

manifest v2는 `(kind, key, locale)`을 식별자로 쓰고 v1은 ko로 읽는 호환 경로를 유지한다.
두 manifest가 동시에 있으면 실패한다. locale별 persona 선택을 위해 migration 0026이 캐릭터
membership과 run snapshot의 FK에 locale을 포함한다. 캐시는 선택된 version ID를 사용한다.
판정 frame과 assessor 계약은 한글을 유지한다. 영어 자산 추가 자체는 ko 프롬프트를 바꾸지 않는다.
backoffice 저작 프로젝트(`admin.authoring_projects`)는 캐릭터 × 언어마다 하나다(migration
`0028_authoring_project_locale`). 고유성은 `(platform_character_id, locale)`·`(character_uid, locale)`이고,
리비전·문서·초안·리뷰·승격은 프로젝트에 매달린다. backoffice 발행기는 퀘스트 문서가 적은 언어의
발행 목록만 갈아 끼우고, release manifest를 이 저장소 `CompiledRelease.manifest_material`과 같은
재료로 계산한다(챕터 목록 재료에 언어가 들어간다).
별도 speech level 재발급으로 새 자산은 `POLITE`·`CASUAL`을 쓰며 과거 pinned revision은
`POLITE_KOREAN`·`CASUAL_KOREAN` 표기와 출력 바이트를 보존한다. ko assessor 입력도 그대로다.
언어별 persona는 `<slug>-en-r<N>`·`<slug>-ja-r2`·`<slug>-hi-r1`이다(서연 영어는 `lee-seoyeon-en-r7`).

## 3. 공략도와 정산

공략도(affinity)는 evidence 원장의 이유 코드에서 매번 재계산하는 0~100 정수다
(`domain/relationship/affinity.py`의 `AffinityLedger.from_evidence`, 점수표 `affinity-rules-v1`).
**api-svc가 점수의 원장을 소유하고 chat-svc가 판정·증감 산출을 소유한다.** 경계를 넘는 값은 절대
점수(누적값)이며 증감(±n)을 주고받지 않는다 — 키 기록과 적용 사이의 크래시 창에서 이중 계상이
생기기 때문이다. 구조·산식·코드 목록 전체는 `docs/affinity.md`가 정리했다.

- 카테고리 5종: `INTEREST`/`CARE`/`CHARM`/`SINCERITY`/`CERTAINTY`. 게이트 챕터 15개의 정의
  `runtime.gate.affinity`가 목표와 basis point 가중치를 싣는다. 목표는 ch1·ch2 50, ch3 55이고,
  가중치는 챕터·캐릭터마다 다르다(예: 이서연 ch1 12000/12000/10000/8000/6000).
- 발행 어휘는 `assessorVocabulary v5` = `relationship-rules-v3` 22코드(긍정 15 + 부정 7)다. 어휘
  라벨과 규칙표 숫자는 어긋나며(`v2`=8코드 rules-v1, `v3`=13코드 rules-v2, `v4`·`v5`=22코드
  rules-v3) `bundles.RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY`가 둘을 묶는 유일한 곳이다. `v5`는
  응답 스키마만 `turn-assessment-v3`으로 다르고 코드 집합은 `v4`와 같다.
- run이 pin한 번들의 규칙표로 validator와 엔진을 고르므로(`RelationshipRuleSet.for_version`) 승격
  이전 run은 옛 어휘·스키마 그대로 돈다.
- 정산은 cutoff 직전 state와 ledger만 읽는다(4중 검증). 판정 순서: ① terminal blocker →
  `FAIL`/`DECLINE`(`FAIL_TERMINAL_BLOCKER`) ② (레거시) 제안 없음 ③ (레거시) phase gate
  ④ (레거시) prerequisite ⑤ 공략도 목표 미달 → `FAIL`/`DEFER`(`FAIL_RELATIONSHIP_READINESS_UNMET`)
  ⑥ 통과 → `PASS`/`passAct`(ch1 `ACCEPT_WITH_CONDITION`, ch2·ch3 `ACCEPT`).
- 정산 스냅샷 `FinalSettlementMetrics`는 `affinity_score`·`affinity_target`·`affinity_category_totals`·
  `affinity_rules_version`과 진단용 `positive_meaningful_turns`·`distinct_positive_reasons`를 남긴다.
  활성 게이트 계약의 규칙·지표 이름은 `affinity-settlement-rules-v1`/`affinity-metrics-v6` 하나로
  모였다.
- 관계 4축(친밀도·신뢰·편안함·끌림)은 없다. migration `0024_drop_relationship_axes`가 컬럼을 지웠고
  **되돌릴 수 없다**(downgrade는 컬럼 모양만 되살린다). `RelationshipState`는 stage·flags·blockers·
  recent_turn_reasons·version만 갖는다. 축을 읽는 코드를 새로 쓰지 않는다.

## 4. 모델 계약

| 역할 | schema | 환경 변수 | 기본 route(기본 → 예비) | 비고 |
|---|---|---|---|---|
| 일반 dialogue | `character-dialogue-text-v1` | `RQC_DIALOGUE_MODEL_CONFIGS` | `dialogue-gemini-3-8-flash-native-low-v1` → `dialogue-gemini-3-6-flash-native-minimal-v1` | 평문 네이티브 스트리밍. inline 경로에 repair 없음 — 검증 실패면 `generation.failed` |
| async assessment | `turn-assessment-v3`(어휘 v5) | `RQC_ASSESSOR_MODEL_CONFIGS`(assessment worker) | `assessor-gemini-3-8-flash-low-v1` → `assessor-gemini-3-6-flash-minimal-v1` | evidence는 현재 발화/대사의 정확한 부분문자열 |
| final dialogue | `final-chapter-dialogue-v1` | `RQC_FINAL_DIALOGUE_MODEL_CONFIGS` | `final-dialogue-gemini-3-8-flash-low-v1` → `final-dialogue-gemini-3-6-flash-minimal-v1` | 제품 `/finalize` 경로에서는 호출되지 않는다(레거시 호환) |
| user_final 대필 | — | `RQC_USER_FINAL_MODEL_CONFIGS` | `dialogue-gemini-3-8-flash-low-v1` → `dialogue-gemini-3-6-flash-minimal-v1` | 레거시 경로 |
| 추천 답변 | — | 없음(번들 pin) | `reply-suggester-gemini-3-5-flash-lite-native-minimal-v1` | 예비 없음 |

- **모델 선택은 배포 설정이다(2026-09-29).** 역할마다 환경 변수에 `data/models`의 revision을 쉼표로
  나열하면 첫 값이 기본, 나머지가 예비다(최대 3개). 비워 두면 `adapters/llm/model_routes.py`의
  기본값을 쓰고, 값은 프로세스 재시작 때 반영된다. 목록에 없는 revision·빈 항목·중복은 조립 시점에
  거절한다. 예비로는 일시적 provider 실패(5xx·429·timeout·연결)일 때만 넘어가고, 스트리밍은 첫
  delta 전까지만 넘어간다. 4xx·인증·provider 예산 거절·응답 검증 실패는 넘어가지 않는다. 넘어갈 때
  `provider.fallback` 운영 이벤트(`fromModelConfig`·`toModelConfig`·`failureKind`)가 남는다.
- 번들의 `modelConfigRevision`과 발행된 generation profile은 저작 기준값으로 남아 둘의 정합성
  검사에만 쓰인다. 모델을 바꾸려고 번들을 재발급하지 않는다. 계기는 2026-09-29 dev에서
  `gemini-3.6-flash`가 provider 과부하(503 `UNAVAILABLE`)로 모든 호출을 거절한 사고다.

- 프롬프트 wire의 정체성은 `split_prompt_bundle(v2)`와 `prompt_frame` 두 kind가 합쳐 이룬다. 번들이
  `frameRevision`으로 참조를 고정하고, 활성 한국어 20챕터는 `split-frame-r5-v40`, 영어 20챕터는
  `split-frame-r5-en-v10`, 일본어 20챕터는 `split-frame-r5-ja-v2`, 힌디어 20챕터는
  `split-frame-r5-hi-v1`을 쓴다. 번들은 챕터 로컬
  계약만, frame은 공유 산문(작가 프레임·구어체 규범·loop rules·boundary·output contract·repair)을
  갖는다.
- **대화 쪽은 반응 고리(behavior loop)를 쓰지 않는다(2026-09-24).** 활성 frame(v40·en-v10·ja-v2·hi-v1)은
  `writer.loopApplicationRules`가 null이고, 이때 대화·오프닝·최종 대사 wire에서 `[ENABLED_REACTION_LOOPS]`
  블록과 `[REACTION_LOGIC]` 규칙을 함께 뺀다(`split_writer.writer_visible_context`). 챕터 안에서
  캐릭터 태도를 고정하던 장치를 걷어내기 위해서다. 세라 1챕터 경계 고리의 기본 행동이 "대화를 끊는다"였고
  전환 조건이 좁아, 챕터 내내 상대를 쫓아냈다. persona `relationshipBehavior.loops`와 profile의
  `enabledLoopRefs`·`loopModifiers`는 스키마 검증 대상으로 남지만 서빙 대화에는 들어가지 않는다.
  v6 persona에는 loop 칸이 없고, 짝짓는 관계 설정은 두 목록을 비워 둔다. 언어 사이 구조 동일성
  게이트(`content_cli/publish.py` `_STRUCTURAL_FIELDS`)는 `enabledLoopRefs`를 비교하지 않는다.
  assessor는 `contextMode=scene`이라 원래 고리를 보지 않는다. 관계 프로파일 본문(말높임·entry
  posture·initiative·expression delta)은 그대로 들어간다. 근거:
  `outputs/loop-removal-20260924/`.
- **ko persona는 v6(여덟 섹션)이다(2026-09-28, 작업 트리, 미발행).** `character-persona-v6`은 identity와
  `facts`·`lifeAndTastes`·`disposition`·`wantsAndFears`·`readingAndTension`·`choices`·`voice`·`boundaries`만
  가진다. 항목 id와 loop가 없다. 칸 순서와 저작 항목 대응은 `modular_models.PERSONA_V6_SECTIONS`, 렌더는
  `modular_frames.render_fixed_persona_v6`이다. 섹션 라벨과 안내 문장은 frame의
  `context.characterContext.personaSectionsV6`가 주며, 이 키가 없는 frame(v39 이하)에 v6 persona를 짝지으면
  컴파일이 실패한다. frame v40은 v39에 이 키를 더하고, 현재 턴 `[CURRENT_CHARACTER_VOICE]` 앞에
  "반말과 존댓말과 호칭은 관계 설정을 따른다"를 싣는다. v5에서는 이 문장이 persona 말투 첫 줄이었다.
  `voice`는 v5 `expression.voice`처럼 현재 턴 블록과 추천 답변 요청에 한 번 더 실린다(`persona_voice`).
  옛 frame 경로를 재현하는 테스트는 `tests/support/legacy_personas.last_v5_persona`로 마지막으로 pin됐던 v5와
  짝짓는다. 대사 요청은 v39 대비 11~20% 줄었고, 5명 × 2챕터 블라인드에서 현행에 7 : 2였다. Backoffice
  `canonical_content.py`의 v6 persona·v3 관계 설정·frame v40 검증은 작업 트리에 구현했으나 미커밋·미배포다.
  ko 활성 20챕터의 직접 검증과 Backoffice 비-PG 테스트(560 passed)는 통과했고 PG 게이트는 아직 실행하지 않았다.
  근거: `outputs/persona-v6-20260928/report.md`,
  가설 보드 K59·K60.
  활성 revision은 `readingAndTension`·`choices`를 언어학·심리학 개념어로 쓴 개념어판이다(사용자 결정, 가설 보드
  K62·K63). 개념어는 대사로 새지 않았고 품질 효과는 불분명하다.
- **고정 공개·애정 한도 대신 "지금 마음"을 쓴다(2026-09-25).** 관계 설정 스키마
  `chapter-relationship-profile-v3`은 `disclosureCeiling`·`affectionExpressionCeiling`을 빼고
  `sceneWant`(원하는 것)·`presenceReason`(이 자리에 있는 이유)·`speakingWay`(말하는 방식)·
  `moodRange`(`down`/`start`/`middle`/`top` 문장)·`trustedStory`(믿게 되면 꺼낼 이야기, 1챕터 null)를
  싣는다. frame `split-frame-r5-v39`의 `writer.moodTurnBlock`이 매 턴 사용자 마지막 말 바로 앞에
  SYSTEM 블록 하나로 `[지금 마음]`(단계 문장 + 믿게 되면 꺼낼 이야기)과 `[길이]`(대개 1~2문장, 3문장을
  넘기지 않음)만 넣는다. 이유는 앞쪽 관계 설정 렌더의 `why_here=` 줄로 한 번 들어간다(빼면 모델이 먼저
  다가온 이유를 지어낸다). `sceneWant`·`speakingWay`는 스키마에 남지만 v39 wire에는 쓰지 않는다. v38처럼
  원하는 것·이유·말하는 방식 문단과 떠올리기 지시까지 매 턴 블록에 실으면 대사가 무거워져 사용자
  블라인드에서 원래 서빙에 0:3으로 졌고, v39 모양은 3:0으로 이겼다(인계 문서 7-4~7-6). 길이 기준은 앞쪽
  계약에도 있지만 생성 직전에 둘 때만 효과가 있어 블록 끝에 다시 둔다. 계약·출력 형식의 옛 "꼭 필요하면
  4문장까지"는 v38 체인에서 3문장 상한으로 맞췄다.
  관계 설정 렌더와 번들 대화 계약에서 한도 줄을 뺐다. 단계는 추가 LLM 호출 없이 공략도로 정한다
  (`domain/relationship/mood.py`): 평가가 끝난 턴까지의 점수가 목표의 30% 미만이면 `start`, 70% 미만이면
  `middle`, 그 이상이면 챕터 상한 `top`, 가장 최근 평가 턴이 벌점으로 순감소면 `down`. 모델은 숫자를 보지
  않는다. 실행 상태 경로는 `relationship_events` TURN envelope의 이유 코드만 읽는다
  (`read_turn_reason_codes`). 영상통화 5개는 공략도가 없어 `start` 한 문장으로 고정한다. 도입 당시
  활성 quest는 세라 v46, 나머지 v42였고(현재 값은 §1 표), en·ja·hi 팩도 v3 관계 설정을 쓴다. v3와 옛
  frame, v2와 v36 frame을 섞으면 컴파일이 실패한다. 설계·문안: `docs/superpowers/plans/2026-09-25-mood-ladder-handoff.md`,
  `docs/superpowers/plans/2026-09-25-mood-ladder-copy-draft.md`. Backoffice 작업 트리의
  `canonical_content.py`는 locale·v6 persona·v3 관계 설정을 검증한다. Backoffice의
  `prepare_locale_authoring.py`가 실제 플랫폼 원장과 v2 pointer로 한 언어의 전체 bundle을 준비하고,
  기존 immutable revision·Draft·review·promotion 경로로 발행한다. 발행은 다른 언어 membership을
  보존한다. 기존 v1 Git bootstrap의 `--apply`에 전체 다국어 tree를 넣지 않는다. 운영 절차는
  Backoffice의 `docs/runbooks/hindi-content-promotion.md`를 따른다.
- **턴 카메라 관찰은 이번 턴 프롬프트에만 들어간다(2026-10-09).** `messages:stream` body의 선택 필드
  `observation`(온디바이스 관찰 계약 v1)을 `domain/prompting/observation.py`가 다시 검증해, 통과한
  항목만 SYSTEM 블록 하나로 지금 마음 블록 다음·사용자 마지막 말 바로 앞에 넣는다. 어휘·문구는
  `domain/prompting/resources/observation_contract_v1.json`(계약 사본 + chat-svc 안내 문장)이 정본이고,
  블록 언어는 run locale이다(실행 상태 경로는 `RunExecutionState.locale`). 관찰은 메모리에서만 산다 —
  generation job·idempotency·대화 기록·평가·정산·durable event·로그에 넣지 않고, Langfuse에서는
  `adapters/llm/langfuse_masking.py`의 mask 훅이 블록을 가린다. 관찰이 없으면 wire는 그대로다. 수락
  영수증 복구(`_recover_admission_receipt`)로 이어진 생성은 관찰 없이 돈다. 계약 원문:
  `ondevice-observation-handoff/docs/ondevice-observation/observation-contract-v1.{json,md}`.
- **캐릭터 설정의 정본은 웹이다(2026-09-24).** 웹이 받는 api-svc 캐릭터 프로필과 스테이지 소개 패널에
  맞춰 다섯 명 persona(세라 r8, 하은 r6, 서연 r10·en-r5, 소민 r6, 지안 r7)와 챕터 장면을 새 revision으로
  발급했다. 활성 quest는 세라 v40, 하은 v37, 서연 v36·en-v8, 소민 v37, 지안 v37이다. 바뀐 첫 대사
  4개는 음성 재합성 전까지 매 통화 합성된다. 하은 챕터 표시 문구(goalSummary)와 quest 표시 tagline은
  아직 옛 문구다.
- 캐릭터 대화 품질 가설(행동 루프 재도입 형식, 챕터 관계 설정 한도, 논문 기반 가설, persona 재료, 평가)은
  `docs/superpowers/plans/character-chat-hypothesis-board.md`에서 상태와 실험 기록을 함께 관리한다.
- 공유 reason code 설명의 SSOT는 frame의 `assessment.reasonSemantics`이고, near-output 코드 목록은
  `[REASON_CODE_LIST]` + `assessment.reasonCodeListIntro`다. 번들 `assessment.contract`에는 장면
  로컬 규칙만 남는다.
- 모델 pin 변경은 새 애플리케이션 릴리스와 Generation Profile 재발행 뒤의 새 run부터 적용된다.
  provider 교체는 model config·adapter·factory 등록만 추가하고 application/domain을 분기하지 않는다.
- LLM 호출은 Langfuse 트레이싱을 옵션으로 붙인다(`adapters/llm/role_clients.py`). 평가·judge·사람
  리뷰 워크플로는 이 저장소가 아니라 Backoffice `eval-svc`가 소유한다.
- 채널 TTS는 commit 이후 확정 segments만 발송한다(`application/voice_dispatch.py`).
  `RQC_TTS_DISPATCH_MODE`의 `sentence`(기본)/`utterance`는 문장별 N개로 쪼개느냐 1개로
  보내느냐만 다르고, 첫 오디오는 어느 모드든 commit 뒤에 나간다. run은 api-svc
  `character.voice_id`(ADR-0018)를 pin한다.
- 일반 턴 프롬프트는 run이 pin한 ref로만 콘텐츠를 읽는다(`dialogue._execution_prompt.pinned` →
  `pinned_run_content`). 캐릭터·챕터 UID로 다시 고르는 `run_content`/`current_content`는 `locale`
  기본값이 없다 — 언어 축을 넣을 때 빠뜨린 호출처가 조용히 ko를 받아 en run이 매 턴
  `ContentReleaseInvalid`로 끝났던 일(2026-10-22)의 재발 방지다. 서비스 전제 실패(콘텐츠 pin·run
  상태·저장소 불변식, `classify_application_failure`)는 inline 스트림에서 `failed(retryable=false)`
  terminal로 닫힌다 — 접수만 남기고 끊으면 Platform API가 재시도·폴백을 반복한 뒤에야 502를 낸다.
- 채널 TTS 요청의 `emotion_context`(voice-svc 감정 분류 맥락, 2026-10-20 #27)는
  `voice_dispatch.emotion_context_for_content` 한 곳에서만 만든다 — `character`는 run이 pin한
  generation profile의 frame으로 그린 persona 블록(writer가 보는 글과 같다), `user`는 그 턴의 사용자
  말이다. 일반 턴(스트리밍·확정 뒤 일괄)·오프닝·aside·final 대사 네 경로가 전부 이 함수를 거친다.
  `render_fixed_persona` 류는 `templates`에 기본값이 없다 — 기본 frame(v5 섹션만)으로 v6 persona를
  그리면 실패하므로 frame은 호출자가 고른다. 저작 도구·테스트만 `DEFAULT_CHARACTER_CONTEXT_FRAME`을
  명시한다.

모델 카탈로그 경로는 `RQC_MODEL_CONFIG_DIR`로 지정한다. 컨테이너는 `/app/data/models`를
사용하고, 미지정한 로컬 개발 환경은 저장소의 `data/models`를 읽는다. 설치된 패키지의
`site-packages` 경로를 저장소 루트로 해석하면 배포 환경에서 `ModelRouteError`가 발생한다.

## 5. 운영

프로세스 엔트리포인트(`pyproject.toml`):

- `relationship-quest-chat-api`(별칭 `relationship-quest-poc-api`) — FastAPI 앱
- `relationship-quest-assessment-worker` — assessment·projection 워커

DB는 baseline `0001_initial_schema` 위에 head `0030_projection_gap_backoff`다. 릴리스 순서는 migrate
→ serve: `uv run alembic upgrade head`로 스키마를 올리고 Aggregate release를 확인한 뒤 API·worker를
시작한다. 실제 reset·최초 promotion은 환경 확인과 별도 승인이 필요하다.

운영에 의미 있는 스위치(기본값은 `src/relationship_quest_chat/config.py`):

```text
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8 / _MAX_WAITERS=16 / _WAIT_TIMEOUT_SECONDS=0.25
RQC_INLINE_DB_MAX_CONCURRENCY=8
RQC_LIFECYCLE_COMMANDS_ENABLED=false        # 켜야 lifecycle 명령 수용
RQC_RUN_EVENTS_ENABLED=false, RQC_CHIP_RUN_EVENTS_PUBLISH=false   # api-svc CHAT_RUN_EVENTS_ENABLED 와 같은 값
RQC_SESSION_HEADS_ENABLED=true, RQC_EXECUTION_STATE_ENABLED=true
RQC_PROCESS_OWNED_GENERATION_ENABLED=true
RQC_ASSESSMENT_INVALID_REQUEST_RETRY_ENABLED=false   # 평가 공급자 400을 60초 뒤 1회 재시도
RQC_ASSESSMENT_PROJECTION_GAP_BACKOFF_ENABLED=false  # gap 재시도 백오프·projected 로그 축소·정체 경고
RQC_RUN_ASSESSMENT_BLOCKED_ENABLED=false             # GET /v1/runs/{id}의 assessment.blocked
RQC_ENV=prod|dev|local                      # 필수, 기본값 없음; prod·dev 는 같은 배포 규칙
RQC_TEXT_ONLY_BETA=false                    # 독립 스위치, 어느 환경에서도 강제되지 않음
RQC_TTS_DISPATCH_MODE=sentence              # | utterance
RQC_WORKER_LEASE_SECONDS > RQC_PROVIDER_TIMEOUT_SECONDS
```

게이트와 CI:

- `scripts/gate_serving.sh` — ruff + 결정론 canary + `-m 'not pg and not capacity_probe'` 전체.
  `scripts/gate_all.sh`가 감싼다.
- `scripts/gate_postgres.sh` — disposable `rqc_test_*` DB에서 migrate·publish·verify 후 `pg`
  테스트를 zero-skip으로 실행. `RQC_PG_TEST_ADMIN_URL`(CREATEDB 권한) 필요.
  `RQC_PG_GATE_SCOPE=release`면 migrate·publish·verify만 한다.
- `.github/workflows/backend.yml` — test / postgres / publish(ARM64) 독립 job. 배포 image 발행은
  두 게이트 통과가 조건이다. PR의 postgres job은 `scripts/pg_gate_scope.sh`가 DB에 닿는 파일
  변경이 없다고 보면 release 범위로 돈다(콘텐츠·문서·프롬프트만 바뀐 PR). main push는 언제나
  전체를 돈다. 저장소 요금제상 PR 검사는 병합을 막지 못하므로, 병합 전에 두 job 결과를 확인한다.
- 테스트는 활성 콘텐츠의 revision 이름이나 개수를 적지 않는다. 활성 값은
  `tests/support/active_content.py`로 포인터에서 읽는다.
- 테스트 배치·작성 규칙은 `tests/README.md`가 정본이다.

## 6. 함정

1. **versioned asset 제자리 수정 금지.** 발행된 revision의 내용을 고치면 publish가 전체 중단된다.
   내용 변경은 새 revision이다. 체인 재발급은
   `uv run python -m scripts.db_ops.content_release bump`로만 한다 — quest·selection manifest·
   chapter_definition을 손으로 만들지 않는다(가이드: `docs/content/prompt-authoring-guide.md`).
2. **wire를 바꾸는 변경은 `uv run python scripts/freeze_served_wire.py` 재생성 diff를 포함한다.**
   `tests/domain/prompting/test_served_wire_snapshot.py`가 서빙 컴파일 해시를
   `tests/fixtures/prompt_hashes/served-wire.json`과 비교한다. fixture diff 없이 통과했다면 wire가
   안 바뀐 것이다.
3. **평가 코드는 이 저장소에 없다.** `relationship_quest_chat.evaluation`도 shim도 없고 `uv sync`·
   gate·Docker가 평가 distribution을 설치하지 않는다. `packages/relationship-quest-eval`은 git
   미추적 잔재로, 일부 단위 테스트·아키텍처 가드만 이름을 참조한다. 옛 Golden·judge·dataset은
   Backoffice `eval-svc`가 source commit과 hash를 고정해 보존한다.
4. **어휘 라벨과 규칙표 번호가 어긋난다.** 규칙표를 고르는 유일한 입력은 run이 pin한 번들
   문자열이다. 프로세스 전역 기본값을 바꾸는 방식으로 어휘를 올리지 않는다. 번들이 서빙
   SSOT이므로 `assessment.contract`·frame을 고쳐도 wire는 안 바뀐다 — 대사·계약을 바꾸려면
   `data/split_prompt_bundles/`·`data/prompt_frames/`의 새 revision을 저작한다.
5. **PostgreSQL 테스트는 disposable `rqc_test_*` DB에서만.** `scripts/postgres_gate.py`가 고유 DB를
   만들고 URL 일치를 검증한 뒤 drop한다. dev/stage·실발행 DB를 fixture에 연결하지 않는다.
6. **draft는 잠정이다.** `draft_delta`는 provider 평문 relay이고 DB·TTS·영상에 쓰지 않는다.
   `audio` 이벤트는 "수락"이지 "재생됨"이 아니고 chat-svc는 유실 발화를 재전송하지 않는다.
7. 선제 제안 guard는 명백한 문장을 막는 lexical 방어선이지 semantic judge가 아니다. ch1은 lexical,
   ch2+는 미래 신호 조건부(`future_signal_required`)다.
8. deterministic PASS는 대사의 자연스러움을 증명하지 않는다. 사람 trace review가 필요하고 그
   워크플로는 Backoffice 소유다.
9. **FREE_CHAT은 값의 부재로 표현한다.** 판별자는 항상 `gate is None`·`turn_limit is None`·번들
   `assessment is None`이다. 같은 chapterId를 공유하는 자산이 둘 이상이면 `load_chapter_assets`가
   ambiguity로 실패하므로 배경을 늘릴 때는 정의의 `scene.backgrounds` 매핑만 늘린다. 통화 전사는
   길이 상한·compaction이 없다(사용자 결정 대기 — provider 비용과 지연이 통화 길이에 비례한다).
10. carryover 계보는 저장까지 해야 산다. 조상을 지정하지 않은 생성 갈래가 마지막 선행 PASS run을
    `carryover_from_run_id`에 저장하지 않으면 재기동 후 `no-carryover-evaluation-v1`로 조용히
    강등된다.
11. 영상통화 `chapterUid`는 api-svc 원장이 소유하는 canonical UID다. 발행 전
    `scripts/verify_platform_uid_alignment.py`로 활성 퀘스트의 `(number, chapterUid)`를 platform
    seed와 대조한다.
12. `.env` 키를 로그·artifact·대화에 출력하지 않는다. destructive Git 명령(`reset --hard`, force
    push, `clean -f`) 금지, commit/push는 명시 요청 시에만.
13. **일반 dialogue에 외국 낱말이 가끔 섞인다.** 현재 dialogue config(`gemini-3.6-flash`, 추론
    minimal)에서 약 0.5% 턴의 한국어 낱말 하나가 영어나 한자로 바뀐다("한 시간 이상集中하는 게",
    "Concentration이"). 샘플링 현상이라 프롬프트 금지 지시로는 줄지 않고, 추론 low에서 크게 줄었다.
    validator에 문자 종류 검사가 없어 draft·TTS까지 그대로 나간다. 미조치 — 근거와 대응 후보:
    `docs/reports/2026-09-23-dialogue-foreign-word-leak.md`.

## 7. 문서 지도

1. `CLAUDE.md` / `AGENTS.md` — 진입점
2. `docs/agents/current-state.md` — 이 문서(현행 동작)
3. `docs/superpowers/specs/README.md` — 결정 인덱스. 정본·번복 사슬
4. `docs/product/relationship-quest-character-chat-prd.md` — 제품 SSOT(Draft v0.21)
5. `docs/affinity.md` — 공략도 시스템 정리
6. `docs/deployment/chat-svc-internal-api.md` / `chat-svc-outbound-internal-api.md` /
   `chat-svc-admin-content-api.md` — API 계약
7. `docs/content/prompt-authoring-guide.md`, `docs/runbooks/agent-character-onboarding.md` —
   콘텐츠 저작·발행
8. `docs/tech-debt.md` — 알려진 부채 대장
9. `tests/README.md` — 테스트 배치·게이트 규칙
10. `docs/superpowers/plans/` — 진행 계획(예: 2026-09-18 Phase C, server-side-ledger-chip)

역사 자료: SDD 06~08은 2026-08-27 이전 모델(15턴, PASS/HOLD/FAIL, terminal action, final writer)의
전제이므로 현행 동작을 정의하지 않는다. Golden v1~v5, 8월 작업일지, 4축 시절 기록, 옛 평가 자산도
같다 — 결정 인덱스와 `docs/evaluations/README.md`(Backoffice 이동 색인)에서 출발한다.
