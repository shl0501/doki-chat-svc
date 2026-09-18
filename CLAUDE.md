# Relationship Quest Chat — Claude 인수인계

- 기준일: 2026-09-07
- 저장소: chat-svc(`relationship-quest-chat`)
- 현재 단계: 활성 캐릭터 5인 × (게이트 챕터 3 + FREE_CHAT 1) = 20챕터 서빙, 운영 배포 준비
- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.21
- 구현 SDD: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md` Draft v1.7,
  `docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md` Draft v1.1,
  `docs/specs/08-some-date-yajang-runtime-sdd-v1.md` Draft v1.1
  (세 SDD의 2026-08-16 개정은 hex 패키지 정렬 식별자 현행화뿐, 설계 의미 불변)
- **SDD 06~08은 2026-08-27 이전 모델이다**(15턴·`PASS/HOLD/FAIL`·사용자 제안 terminal action·
  final writer). 정산·턴 예산·오프닝·콘텐츠 저장은 결정 인덱스
  `docs/superpowers/specs/README.md`의 `current` 문서가 우선한다. 옛 모델은 §1-19에 접어 두었다.

이 문서는 이전 대화 없이 저장소를 연 다음 작업자가 현재 제품 결정과 구현 상태를 바로 이어갈
수 있도록 쓴 handoff다. SDD 01·03·04와 Golden v1~v4는 결합형 runtime의 역사적 회귀 자료이며,
현재 제품 동작을 정의하지 않는다.

**평가 소유권 (2026-09-08):** 평가 패키지·데이터셋·judge 정의·운영 문서·역사 실험 자산은
Backoffice `eval-svc/`로 이동했다. chat-svc의 환경·CI·image는 `relationship-quest-eval`을
설치하지 않는다. 이 문서 아래의 옛 `packages/relationship-quest-eval`, `data/evaluation`,
`docs/evaluations` 경로는 당시 결정을 설명하는 역사 기록이다. 이동 색인은
`docs/evaluations/README.md`, 현행 명령과 provenance는 Backoffice `eval-svc/MIGRATION.md`가
정한다.

## 1. 현재 제품 결정

1. 활성 캐릭터는 5인(이서연·이하은·한소민·박세라·서지안)이고, 캐릭터마다 게이트 챕터 3개
   (친해지기 → 썸타기 → 고백하기 슬롯) 뒤에 FREE_CHAT 1개가 붙는다
   (`data/pointers/content-pointers-v1.json`; 한서윤·왕다경·문해원은 `RETIRED`). 게이트 챕터의
   사용자 턴 예산은 코드 소유 `CHAPTER_TURN_LIMIT = 10`이며(`domain/chapter/limits.py`),
   콘텐츠의 `turnLimit`은 파싱만 되고 서빙 권위가 아니다(정본
   `docs/superpowers/specs/2026-08-27-settlement-only-finalize-design.md`,
   `docs/superpowers/specs/2026-08-27-pdf-canonical-five-character-pack-design.md`).
   3+1은 현재 팩 구성과 기본 생성 템플릿이지 저작 검증의 고정 개수가 아니다. backoffice는
   api-svc의 실제 UID 원장 편성을 검증하며 캐릭터·챕터 단위 부분 발행을 지원한다.
2. 첫 만남 챕터는 `meetingContexts`로 소개팅과 우연한 초면을 모두 저작한다. 장소·목표·장면은
   캐릭터·챕터 콘텐츠가 정한다(카페·전시회·야장·클럽 등).
3. 일반 턴은 dialogue writer가 활성 캐릭터의 대사만 **평문**(`character-dialogue-text-v1`)으로
   스트리밍 생성한다(`docs/superpowers/specs/2026-08-26-writer-plain-text-design.md`).
4. 일반 대사를 transcript에 먼저 commit한 뒤 별도 assessor가 그 턴의 관계·topic·blocker
   evidence를 비동기로 생성한다.
5. 일반 writer는 관계 점수, meaningful count, reason 다양성을 받지 않는다. 고정
   persona·chapter·scene·meeting context, 저작 오프닝 pin, 선행 챕터·통화 전사(계보), 전체
   chapter history, 현재 사용자 발화만 받는다.
6. 캐릭터는 다음 단계 활동(애프터·데이트·고백)을 먼저 제안하지 않는다. ch1은 lexical guard,
   ch2+는 미래 신호 조건부 guard(`future_signal_required`)다.
7. **topic prerequisite·required reason code·특정 활동·특정 제안 문장은 통과 조건이 아니다.**
   활성 챕터 정의는 전부 `prerequisiteKind: null`, `requiredReasonCode: null`, `phaseGate: null`이다
   (`data/chapter_definitions/`, 정본
   `docs/superpowers/specs/2026-08-27-pdf-canonical-five-character-pack-design.md` §7).
8. 사용자 제안 terminal action은 없다. 10번째 일반 턴 commit이 run을 `RESOLVING`으로 넘기고
   입력을 닫는다(`application/chapter_runtime.py`). 종결은 **api-svc가 호출하는
   `POST /v1/runs/{id}/finalize`** 하나이고 chat-svc는 스스로 정산하지 않는다
   (`application/chapter_close.py`, `docs/deployment/chat-svc-internal-api.md`).
9. `/finalize`는 cutoff(마지막 일반 턴)까지 pending assessment를 barrier로 모두 반영한 뒤
   정산한다. timeout이면 `503 FINAL_BARRIER_TIMEOUT`이지 추정 PASS가 아니다.
10. deterministic settlement가 **`PASS` / `FAIL`** 만 확정한다 — `HOLD`는 없다
    (`domain/chapter/models.py`, `docs/superpowers/specs/2026-08-21-binary-chapter-outcome-design.md`).
    character act(`ACCEPT`/`ACCEPT_WITH_CONDITION`/`DEFER`/`DECLINE`)는 `requiredCharacterAct`로
    응답에 실리지만 **대사는 생성·발송하지 않는다**. final writer는 제품 경로에 없고 레거시
    명시 제안 경로에만 남아 있다.
11. 자동 정산은 없다. 10턴이 끝난 run은 `/finalize`가 올 때까지 `RESOLVING`으로 대기한다. 정산
    결과 코드는 챕터 콘텐츠가 저작한다 — blocker `FAIL_TERMINAL_BLOCKER`(act `DECLINE`),
    readiness 미달 `FAIL_RELATIONSHIP_READINESS_UNMET`(act `DEFER`), 제안 없음
    `FAIL_NO_USER_PROPOSAL`. 실패는 전부 `RETRY_CHAPTER`다.
12. PASS가 확정되면 `ADVANCE_TO_NEXT_CHAPTER`와 콘텐츠의 `targetStage`를 기록하고 자유 대화를
    이어가지 않는다. 다음 챕터와 진행 정본은 api-svc다(api-svc ADR-0017).
13. 영상, UI, 다중 챕터, encounter는 아직 구현하지 않는다. "기억"은 둘로 나뉜다 — PRD §7.4의
    명시적 memory 객체(FR-9, `CHARACTER_DETAIL_ACKNOWLEDGED` 등)는 미구현이지만, **선행 챕터
    전사 carryover는 구현·서빙 중**이다(`successful-chapter-transcript-v1`, 설계 정본
    `docs/superpowers/specs/2026-08-09-poc-live-play-r5-carryover-design.md`). PASS run의
    일반 턴 user/character 발화 쌍(settlement-only finalize는 최종 쌍을 만들지 않는다)을
    `ChapterDialogueArchive`로 투영하고,
    다음 챕터 run이 `carryover_from_run_id` 계보로 이어받으면 dialogue·assessor·final 세
    프롬프트 모두에 `PAST_CHAPTER_START/END` 블록으로 원문이 통째로 들어간다(요약·길이 제한
    없음). 세션 커맨드(`POST /v1/me/characters/{c}/chapters/{ch}/session`)는
    `carryoverFromRunId` 없이도 이 소유자의 선행 PASS run 들을 자동 predecessor로
    저장하므로 워커·재기동에서도 유지된다. 레거시 `POST /v1/runs` 도 같다 — 두 경로가
    같은 `create` 를 지나고, 조상을 지정하지 않은 갈래가 마지막 선행 PASS run 을
    `carryover_from_run_id` 에 **저장까지** 한다. 저장이 빠지면 생성 시점에는 archive 가
    차 있는데 워커·재기동의 `lineage_archives_for` 는 빈 튜플을 보게 되어
    `no-carryover-evaluation-v1` 로 조용히 강등된다(2026-08-17 실증). 그 어긋남을
    2026-09-06 에 없앴다. 영속 스키마는 baseline `0001_initial_schema` + head
    `0014_lifecycle_commands`이고, `RQC_DATABASE_URL`이 있는 production API·worker는 항상
    DB를 쓴다(§8 P3, §9-16).
14. 플랫폼 안전 정책은 chat-svc 안에 있다 — `application/safety.py`의 `SafetyPolicy`
    (`ALLOW`/`BLOCK`/`OBSERVE`, `SAFE_BOUNDARY_RESPONSE`)가 일반 턴·오프닝·finalize 출력에 걸리고
    `safety.decision` 운영 이벤트를 낸다
    (`docs/superpowers/specs/2026-08-24-limited-beta-readiness-track-a-design.md`). 외부 safety
    harness는 팀과 별도 논의한다.
15. 챕터 계약은 `ChapterContract`/`GateTable`(14필드) 인터프리터로 일반화됐고 제품 인스턴스는
    `ChapterDefinition.to_contract()`가 채운다. `beats`는 파서가 무시하고 활성 콘텐츠에 beat가
    없다(`domain/chapter/definitions.py`). ch2 뮤지컬 beat·Phase D 검증 기록은 §1-19와 §8
    Phase D. ch2+ 일반 턴의 선제 제안 guard는 미래 신호 조건부다(P0b).
16. 이서연 ch3 `LEE_SEOYEON_SOME_DATE_YAJANG`(야장 술자리 고백, `FLIRTING → DATING`, beat 없음)이
    야장 테마의 현행 인스턴스다(설계 정본
    `docs/superpowers/specs/2026-08-07-chapter-3-yajang-golden-redesign-design.md`; 구 저녁 산책
    테마 `SOME_DATE_EVENING_WALK`는 역사 자료). persona는 `character-persona-v5`(`PersonaSpecV5`,
    예 `lee-seoyeon-r9`)만 서빙 컴파일하고, r4 ByStage·r3 flat 스키마는 eval `legacy/`에서만
    로드된다. `some_date_contract()` 파이썬 빌더의 5/3/`THOUGHTFUL_SELF_DISCLOSURE`는 서빙
    SSOT가 아니다 — 활성 정의는 4/2/`null`이다.
17. 활성 5인 전부 4번째 챕터로 **영상통화** FREE_CHAT(`*-video-call`, 예 박세라
    `PARK_SERA_VIDEO_CALL`)을 갖는다 — 게이트·정산·assessment가 전부 값 부재이고 파서가
    `turn_limit=None`으로 세팅하며 런타임에 mode 분기를 넣지 않는다. 통화는 그 캐릭터의
    **가장 최근 run**의 계보에 이어 붙어 열리고 늘 새 run이며(재개 없음), `/end`로 사용자가
    직접 끊거나 다음 접속이 못 받은 통화를 자동으로 닫는다. 배경은 CLUB/HOTEL_CAFE/
    HOTEL_LOUNGE 3종 중 하나를 pin한다.
18. **오프닝.** 첫 마디(turn 0)는 **챕터 콘텐츠**다 — 챕터 정의의 `opening{text}`를
    run 생성 시 pin한다(`application/journey.py`). 저작 오프닝이 없으면
    `POST /v1/runs/{id}/opening:stream`이 frame `writer.openingTurnBlock`으로 생성하고, 실패 시
    결정론적 fallback `"안녕하세요, 반가워요."`(`application/run_support.py`)다. `RQC_*` 오프닝
    플래그는 없다. **소리는 콘텐츠가 참조하지 않는다**(2026-09-17): 준비된 첫 마디를 이 회선에 읽어
    줘야 하는 요청(`READY_SPEAK` — 저작 오프닝의 첫 커밋, 또는 준비된 첫 마디를 새 `ttsClientId`
    가 다시 연 다음 통화)은 다른 턴처럼 voice-svc 발화 발행(`dispatch_voice`)으로 나가고, voice-svc 가
    run 의 `voice_id` 와 문장으로 발행된 오프닝 자산을 찾아 합성 대신 흘린다 — 그래서 문장을 바꾸면
    그 자리의 오프닝을 다시 합성·발행해야 한다. 같은 회선의 재요청(`READY_REPLAY`)은 보내지 않는다. 옛 리비전의
    `openingAssetId`(그 전 `audioRef`)는 pin된 스냅샷을 위해 파서가 읽되 값은 버리고, 새 저작
    (`bump --opening`)은 `{"text"}`만 받는다. 일반 턴의 `audioRef`(`tts:<key>` 수락 표시)는 별개다.
19. **역사.** 2026-08-27 이전 모델 — 한서윤 단일 챕터 `FIRST_MEETING_CAFE`, 15턴,
    `PASS/HOLD/FAIL`, `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` prerequisite, 사용자 뮤지컬 제안
    terminal action, final writer, ch2 `FIRST_DATE_MUSICAL` beat `SHOW_BEGINS`, persona r4 — 은
    SDD 06~08과 Golden v5.x·ch2 v0.2.0의 전제다. 회귀 자료로 보존하며 현행 동작을 정의하지
    않는다. 번복 사슬은 `docs/superpowers/specs/README.md`.

## 2. 현재 파이프라인

런타임 앞에 Aggregate 컴파일·발행 단계가 하나 있다. api-svc가 캐릭터·챕터 UID 원장이고,
backoffice는 immutable authoring revision을 Character, Chapter, Generation Profile version과
release membership으로 승격한다. **`RQC_DATABASE_URL`이 설정된 production API·worker는 파일을 읽지 않는다.**
`FileContentSource`, local registry와 resolver는 importer/fixture/golden/unit-test 경계 전용이다.

제품 서빙 정본(2026-08-15 구 경로 퇴역 후):

```text
api-svc ledger UID
  → content release membership의 Character/Chapter/Generation Profile version
  → runtime.run_content_snapshots 한 행
  → 이후 턴·worker 재수화·챕터 진행은 세 version ID만
```

서빙 프롬프트 wire의 정체성은 `split_prompt_bundle(v2)`와 `prompt_frame` 두 kind가 합쳐
이룬다(2026-08-19 프롬프트·코드 분리) — bundle은 챕터별 계약(dialogue/assessment/final
contract, final 응답 문맥, beat 지시)만 갖고, frame은 6챕터가 공유하는 고정 산문(작가
프레임·구어체 규범·loop rules·boundary·priority·output contract·repair·최종 행동
대필/ghostwriter)을 갖는다. bundle의 `frameRevision` 필드가 참조를 고정한다. `prompt_frame`은
`data/prompt_frames/`의 legacy source로 import할 수 있으며, 현재 변경은 backoffice workspace에서
revision/review/promotion으로 반영한다(ACTIVE quest selection entry가 필요 없는 kind — persona와 같은 방식).

**새 챕터는 파이썬에 등록하지 않는다.** `data/chapter_definitions/` + quest-v2 binding +
`data/split_prompt_bundles/`(+ 필요 시 `data/chapters/` 자산 본문)를 importer source로 준비하고
backoffice revision/review/promotion으로 반영한다. `module_registry` /
`first_meeting_contract()` 는 서빙 SSOT가 아니다(평가·역사 경로에만 남을 수 있음).

```text
POST /v1/runs
  → 릴리스는 조상에서 물려받고, 조상이 없으면 current head
  → UID membership에서 세 Aggregate version ID 확정
  → run_content_snapshots에 같은 release membership으로 저장
  → 이후 rehydration은 snapshot version PK만 읽는다

GET /v1/characters
  → release_characters를 display_order → character_uid로 cursor pagination
  → summary만 반환하고 chapter/persona payload는 읽지 않는다
```

snapshot이 권위이므로 새 release를 publish해도 **이미 ACTIVE/RESOLVING인 run은
도중에 다른 persona·프로필·자산으로 바뀌지 않는다.** 반영 범위는 카탈로그 응답과 이후
새로 만들어지는 run이다.

```text
user message (POST /v1/runs/{id}/messages:stream, inline 실행)
  → dialogue writer(minimal, native streaming, 평문)
  → draft_delta SSE → guard(repair 없음) → dialogue commit
  → voice dispatch(commit 직후) → sentence/audio/output_ready SSE
  → assessment job enqueue
       → assessor(low)
       → assessment_results 저장 + inference DONE + projection requested (한 transaction)
       → inference 슬롯과 독립된 durable contiguous projector
            → canonical turn_assessments append
            → RelationshipEngine
            → EvidenceLedger
            → TopicEventLedger

10번째 일반 턴 commit
  → ACTIVE → RESOLVING (입력 닫힘, settlement_cutoff_turn 고정)

api-svc POST /v1/runs/{id}/finalize
  → wait until assessedThroughTurn == cutoff
  → ChapterSettlementJudge (PASS | FAIL + character act)
  → COMPLETED (대사·음성 없음, chapter.finalized 이벤트)
```

assessment는 도착 순서대로 aggregate를 갱신하지 않는다. 6턴이 5턴보다 먼저 도착하면 immutable
`assessment_results`에 저장하고 inference job을 DONE으로 만들며
`assessment_projection_jobs.requested_version`만 전진시킨다. 별도 projector가
`assessedThroughTurn + 1`부터 연속된 결과만 canonical `turn_assessments`와 aggregate에 한 번씩
반영한다. gap과 callback 실패는 durable retry 시각을 남기므로 raw result 커밋 뒤 worker가
재시작돼도 assessor를 다시 호출하지 않는다.

활성 콘텐츠에 beat는 없고 파서가 `beats`를 무시한다(`domain/chapter/definitions.py`).
`router_registry`의 terminal action 라우터(`FinalProposalRouter` 등)는 레거시 명시 제안 경로와
eval 전용이며 제품 turn 경로는 거치지 않는다. 계약 골격의 상세는
`docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md` §3·§9(2026-08-27
이전 모델 기준, beat·라우터 서술은 역사).

콘텐츠 저장 설계 정본은
`docs/superpowers/specs/2026-09-01-aggregate-content-storage-cutover-design.md`다(08-12·08-13·
08-19의 범용 정의 테이블 모델은 대체됨 — `docs/superpowers/specs/README.md`).
구 파이썬 폴백(module_registry·contract builder·chapter_asset pointer) 퇴역 정본은
`docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md`다.

## 3. 정산 규칙

정산 경로(api-svc `/finalize`, cutoff = 마지막 일반 턴; 정본
`docs/superpowers/specs/2026-08-21-binary-chapter-outcome-design.md`,
`docs/superpowers/specs/2026-08-27-settlement-only-finalize-design.md`):

```text
terminal blocker 존재
→ FAIL / DECLINE            (FAIL_TERMINAL_BLOCKER)

공략도 < 챕터 목표          (gate.affinity가 있는 계약 — 점수가 흡수하는 것은
                             minPositiveMeaningful·minDistinctReasons 둘뿐이다.
                             requiredReasonCode는 흡수되지 않고, 공략도와 함께
                             저작하는 것 자체를 정의 파서가 거절한다)
positive meaningful turns < 4 OR distinct positive reasons < 2   (없는 계약; 저작했다면
                             requiredReasonCode가 긍정 코드에 있어야 한다는 조건도 AND)
→ FAIL / DEFER              (FAIL_RELATIONSHIP_READINESS_UNMET)

그 외
→ PASS / passAct            (PASS_RELATIONSHIP_READINESS_MET, PASS_EVIDENCE_DIVERSITY_MET)
```

`HOLD`는 없다. 실패는 전부 `RETRY_CHAPTER`이고 아무것도 전진시키지 않는다. readiness 판정은
2026-09-15부터 **공략도 점수**다(SDD 09, PRD v0.21 §9.1.2·§9.1.3). 활성 15챕터는 정의의
`runtime.gate.affinity`에 목표(ch1·ch2 50, ch3 55)와 다섯 카테고리 가중치(ch1
1.2/1.2/1.0/0.8/0.6 × 캐릭터 계수 1.0)를 싣는다. 이 슬롯이 없는 계약 — 아카이브 정의와 골든
v5 — 은 예전 4/2를 그대로 타고 decision digest도 바이트 동일하다(`_digest`가 기본값인 공략도
필드를 재료에서 뺀다). prerequisite·required reason·phase gate는 활성 챕터에서 전부 `null`이다
— 게이트 값의 정본은 챕터 정의 JSON이지 `contract.py`의 파이썬 빌더가 아니다(판정기는
`domain/chapter/settlement.py`의 `ChapterSettlementJudge`, `FinalSettlementJudge`는 호환 래퍼).
`passAct`는 챕터가 정한다(ch1 `ACCEPT_WITH_CONDITION`, ch2·ch3 `ACCEPT`).

**관계 4축(친밀도·신뢰·편안함·끌림)은 2026-09-16부터 굳었다.** `RelationshipState`의 네
정수는 아직 있지만 초기값(10·10·10·5)에서 움직이지 않는다 — 평가기가 더 이상 축을 제안하지
않기 때문이다. 축을 뺀 이유는 어떤 판정도 축을 읽지 않기 때문이다. 관계 단계는 깬 챕터
번호에서 나오고(api-svc `apply_settlement`), 앱은 축을 읽지 않으며, `settlement.py`에는 축
이름이 하나도 없다. 실측으로도 네 축 합은 8턴 뒤 41~47로 수렴해 대화의 좋고 나쁨을 구분하지
못한 반면 공략도는 45~80으로 벌어졌다. 축이 하던 유일한 실제 일은 이유 코드를 원장까지
실어 나르는 것이었고(`engine.py`의 `turn_reasons`), 그 길은 이제 평가기가 내는 `reasons`가
직접 맡는다. 필드 제거·스키마 마이그레이션·DTO 정리는 후속 태스크다 — 지금 축을 읽는
코드를 새로 쓰면 항상 같은 값을 읽게 된다.

공략도는 evidence 원장의 이유 코드에서 매번 재계산하는 0~100 정수다
(`domain/relationship/affinity.py`의 `AffinityLedger.from_evidence`, 점수표
`affinity-rules-v1`). 새 테이블은 없고, 정산 시점 값만 `FinalSettlementMetrics`의
`affinity_score`·`affinity_target`·`affinity_category_totals`·`affinity_rules_version`에
스냅샷으로 남는다.
`positive_meaningful_turns`·`distinct_positive_reasons`는 계속 채우되 판정에는 쓰지 않는다.

meaningful turn은 엔진이 실제 반영한 evidence가 있는 턴이며 assessor의 meaningful 필드는
판정에 쓰지 않는다. 그 "반영한 evidence"의 뜻은 wire 세대마다 다르다 — 축 없는 세대
(`turn-assessment-v3`)는 이유 코드·flag·blocker 중 하나라도 있으면 meaningful이고, 긍정 극성
코드가 있고 blocker가 없으면 positive다. 옛 세대는 0이 아닌 적용 delta, 새 flag, 새 blocker를
보고 delta 합의 부호로 positive를 정한다. 두 정의가 갈리는 자리는 축 감쇠가 delta를 0으로
만든 턴이다(§아래 "관계 4축은 굳었다"). 규칙·지표 버전은 챕터별이었으나
2026-09-16 발행으로 활성 15챕터가 PRD §9.1.2의 v6 이름 하나로 모였다 —
`affinity-settlement-rules-v1`/`affinity-metrics-v6`. 세 챕터가 전부 같은 공략도 점수표로
판정되므로 규칙 집합 이름이 챕터를 가리지 않는다. 게이트를 저작하지 않은 계약(아카이브
정의·자유 통화)은 옛 이름을 바이트 동일하게 유지하고, `settlement.py`의 두 모듈 상수도 그
아카이브 ch1 계약을 비추므로 v2·v5 그대로다. 골든 v6.0.0 재고정만 남았다(요청
`docs/evaluations/golden-v6-repin-request.md`, 소유는 Backoffice eval-svc). 평가 게이트가
검증하는 Golden은 `core-split-chapter-golden-v5.3.1`·`v5.7.0`과
`character-chat-causal-challenge-v1.0.0`(`scripts/gate_evaluation.sh`)이고, v5.0.0~v5.3.0은 역사
자료로 보존한다.

정산은 cutoff 직전 state와 ledger만 읽는다(cutoff 4중 검증). PASS completion은 활성 정의의
`completionEvents` — `CHAPTER_SETTLED:<CHAPTER_ID>` 하나 — 를 기록한다.

## 4. 독립 모델 계약

### 4.1 Normal dialogue

- schema: `character-dialogue-text-v1` — 평문 스트림. `validate_plain_text_dialogue_format`이
  JSON 봉투·화자 라벨·지문을 거절한다(`domain/chapter_output_contracts.py`)
- prompt: 번들 `dialogue.promptVersion`(챕터별) + 공유 frame(2026-09-07 기준 `split-frame-r5-v27`,
  `writerRegister: v3` — `docs/superpowers/specs/2026-09-05-natural-character-dialogue-design.md`)
- model config: `dialogue-gemini-3-6-flash-native-minimal-v1`(native `generate-content` — inline
  평문 스트리밍이 async provider streaming을 요구한다, `domain/prompting/models.py`)
- 출력: 캐릭터 대사 평문 하나. **inline 일반 턴에 repair는 없다** — 1회 시도, 검증 실패면
  `generation.failed`
- `played by you` 작가 프레임과 `PersonaSpecV5`(`character-persona-v5`, 예 `lee-seoyeon-r9`)를
  사용한다.
- 선제 애프터 문장은 persona와 prompt에서 금지하고 deterministic guard에서도 막는다.

### 4.2 Async assessment

- schema: `turn-assessment-v2`(22코드 어휘를 발행한 활성 15챕터). 어휘 라벨 → 스키마는
  `bundles.RESPONSE_SCHEMA_VERSION_BY_ASSESSOR_VOCABULARY`가 묶고, 어휘 `v2`·`v3`를 pin한
  이전 run과 아카이브 계약은 `turn-assessment-v1` 그대로다
- prompt: 챕터별 `*-turn-assessor-r5-vN`(near-output `[REASON_AXIS_MATRIX]`; 예
  `lee-seoyeon-first-meeting-cafe-turn-assessor-r5-v9`. 2026-08-06 승격된 v2의 장면 운영
  질문·단일 톤 감탄 반복 무변화 규칙을 계승)
- model config: `assessor-gemini-3-6-flash-minimal-v1`(2026-09-15 low → minimal. 같은 30쌍에서
  판정 분포가 low와 26/30 일치하고 p50 42% 단축. 근거
  `outputs/assessor-context-mode-compare-20260914/model-compare-flash-vs-lite.md`)
- 출력: impacts, flagCandidates, blockerCandidates, topicEventCandidates, meaningful
- dialogue, 누적 수치, objective event, chapter outcome을 소유하지 않는다.
- reason evidence(옛 세대의 impact evidence)는 현재 사용자 발화의 정확한 부분문자열이어야 한다.
- topic evidence는 현재 캐릭터 대사의 정확한 부분문자열이어야 한다.
- 서빙 어휘(2026-09-16 축 없는 wire 발행): 발행 번들 20개(활성 5캐릭터 × 4챕터; FREE_CHAT 번들은
  `assessment: null`이라 assessor를 조립하지 않는다) 중 게이트 15챕터가
  `compilerOptions.assessorVocabulary: v5` + `relationshipRuleSetVersion: relationship-rules-v3`
  (22코드 = 긍정 15 + 부정 7, `RelationshipRuleSet.v3()`) + `*-turn-assessor-r[56]-vN`을 pin한다.
  어휘 라벨과 규칙표 이름은 숫자가 어긋난다 — `v2`=8코드 rules-v1, `v3`=13코드 rules-v2,
  `v4`·`v5`=22코드 rules-v3이고 `bundles.RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY`가 둘을 묶는
  유일한 곳이다. `v5`는 어휘가 아니라 wire가 바뀐 세대라서 `v4`와 코드를 그대로 공유하고
  응답 스키마만 `turn-assessment-v3`으로 다르다. v3의 13코드는 바이트 동일하게 유지하고 9종만
  더했다(SDD 09 §4). 긍정 코드는
  `domain/relationship/affinity.py`의 `CATEGORY_OF`가 공략도 카테고리에 매핑하며, 빠진 코드가
  있으면 import 시점에 실패한다. 2026-08-22 14코드 재설계는 SDD 09가 대체했다.
  run이 pin한 번들의 규칙표로 validator와 엔진을
  고르므로(`RelationshipRuleSet.for_version`, `ChapterModelPipeline.relationship_rules`,
  `submit_assessment(relationship_rules=)`), 승격 이전 run은 8코드(rules-v1) 그대로다.
- 공유 reason code 설명의 SSOT는 `prompt_frame.assessment.reasonSemantics`다
  (2026-08-19 도입, 현행 frame은 활성 번들의 `frameRevision` — 활성 20챕터가
  `split-frame-r5-v31`). v31이 신규 9종 정의와 경계 짝 4쌍(`OWN_WORLD`↔`SELF_ABSORBED`,
  `CONFIDENT_STANCE`↔`DISMISSIVE`, `CLEAR_INTEREST`↔`RUSHED_INTIMACY`,
  `REMEMBERED_DETAIL`↔`EMPATHETIC_RESPONSE`)을 나란히 적는다. near-output은 코드와 극성만
  적는 `[REASON_CODE_LIST]`이며 그 문구는 `assessment.reasonCodeListIntro`가 소유한다 —
  축·최대 크기를 적던 `[REASON_AXIS_MATRIX]`는 축 없는 어휘에서 렌더되지 않는다(프레임의
  `reasonAxisMatrixIntro`는 옛 어휘용으로 남아 있을 뿐 활성 wire에 실리지 않는다).
  번들 `assessment.contract`에는 장면 로컬 규칙 — 챕터별 `RUSHED_INTIMACY` 경계
  포함 — 만 남는다.

### 4.3 Final dialogue

- **제품 finalize 경로에서는 호출되지 않는다**(settlement-only,
  `docs/superpowers/specs/2026-08-27-settlement-only-finalize-design.md`). 아래 계약과 model
  pin은 레거시 명시 제안 경로와 Generation Profile 호환용으로 남아 있다.
- schema: `final-chapter-dialogue-v1`
- prompt: `first-meeting-final-dialogue-writer-v1`
- model config: `final-dialogue-gemini-3-6-flash-minimal-v1`
- 출력: `schemaVersion`, 엔진이 pin한 `requiredCharacterAct`, `dialogue`
- provider JSON Schema도 required act를 `const`로 pin하고 domain validator가 다시 확인한다.

모든 model은 현재 `gemini-3.6-flash`다. dialogue/final은 minimal, assessor는 low다. user_final
(최종 사용자 발화 대필)은 `dialogue-gemini-3-6-flash-minimal-v1`(openai 호환) pin이다. 새 provider는
model config, adapter와 factory 등록만 추가하고 application/domain을 분기하지 않는다.

## 5. 구현된 핵심 파일

- `src/relationship_quest_chat/application/chapter_runtime.py`
  - 대사 선커밋, out-of-order assessment, ordered projector, barrier, completion.
    `ChapterRuntime`만 소유하고 스냅샷 타입은 domain에서 re-export한다.
- `src/relationship_quest_chat/domain/chapter/snapshot.py`
  - `ChapterSnapshot`·`DialogueTurn`·`AssessmentSubmission`·`FinalProposal`·
    `BeatResolution` 값 객체와 빈 스냅샷 조립 `initial_snapshot()`(hex 정렬 Phase A,
    2026-08-16). 포트·storage adapter는 application이 아니라 이 모듈을 본다
- `src/relationship_quest_chat/application/chapter_generation.py`
  - 세 model 호출, 독립 validator, trace metadata. repair는 structured 역할(assessor·final·
    user_final)만 최대 1회 — inline 평문 writer(`stream_dialogue`)는 repair 없음
- `src/relationship_quest_chat/domain/chapter/proposal_router.py`
  - explicit Korean musical invitation의 high-precision local router
- `src/relationship_quest_chat/domain/chapter/settlement.py`
  - cutoff 기준 결정론 정산(`ChapterSettlementJudge`, PASS/FAIL + act). 비제안 자동 결과는
    없다 — 10턴 뒤 run은 api-svc `/finalize`를 기다린다
- `src/relationship_quest_chat/domain/chapter_output_contracts.py`
  - 세 JSON Schema와 dialogue/assessment/final validator
- `src/relationship_quest_chat/domain/prompting/split.py`
  - r5 전용 컴파일러(`SplitPromptCompiler`, `PersonaSpecV5`+`ChapterRelationshipProfileSpec`만
    받는다 — flat `PersonaSpec`을 넘기면 `ValueError`). `frame` 인자로 받은 `PromptFrame`을
    렌더하며 한국어 프롬프트 산문을 갖지 않는다(2026-08-19). r3/r4 flat persona 컴파일과
    legacy 프롬프트 텍스트·상수는
    `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/split_compiler.py`
    (`LegacySplitPromptCompiler`)로 이관됐다(2026-08-19 legacy-prompting-extraction 완료,
    1932→1180줄 — 정본 `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`).
    서빙 r5 wire의 정본은 발행된 `split_prompt_bundle`(v2)과 `prompt_frame`이다
- `src/relationship_quest_chat/domain/prompting/hashing.py`
  - `hash_messages`(+`_digest`) — 결합형 PromptIR 파이프라인(`compiler.py`, eval `legacy/`로
    이관)에서 분리된 서빙 필수 해시 헬퍼. `split.py`·`chapter_generation.py`가 여기서 import한다
- `src/relationship_quest_chat/ports/prompt_compiler.py`
  - `SplitPromptCompilerPort` — `ChapterModelPipeline`이 요구하는 컴파일러 shape을 정의하는
    구조적 Protocol(상속 없음). 서빙 `SplitPromptCompiler`와 eval `LegacySplitPromptCompiler`
    둘 다 구조적으로 만족한다. `application/pipeline.py`가 구체 r5 컴파일러를 조립하고,
    다른 application/adapters/workers는 이 포트로만 컴파일러를 받는다
- `src/relationship_quest_chat/domain/prompting/frame.py`,
  `data/prompt_frames/split-frame-r5-v1.json`, `data/prompt_frames/split-frame-r5-v2.json`
  - `PromptFrame`(frozen dataclass) 모델과 `parse_prompt_frame`. 파일 IO 없음(hex 규칙,
    파서만). 6챕터가 공유하는 고정 산문(작가 프레임·loop rules·output contract·repair·
    ghostwriter·assessor 공유 reason 설명)의 서빙 정본이며, `{name}` 플레이스홀더는 필드별
    허용 집합을 파서가 강제한다. 현행 컴파일 입력은 활성 번들의 `frameRevision`(2026-09-07
    기준 `split-frame-r5-v27`)이며 모든 revision은 byte-불변으로 남는다.
    v1 번들(구 run·eval)의 암묵 frame은 `bundles.py`의
    `LEGACY_IMPLICIT_FRAME_REVISION = "split-frame-r5-v1"`(같은 revision id)
- `src/relationship_quest_chat/domain/topic/`
  - character preference disclosure event와 ordered ledger
- `data/personas/han-seoyun-musical-r3.json` (RETIRED — 역사 자료)
  - 기존 상세 persona를 유지하면서 first-meeting proactive offer만 명시적으로 금지
- `data/models/dialogue-gemini-3-6-flash-native-minimal-v1.json` (dialogue pin)
- `data/models/dialogue-gemini-3-6-flash-minimal-v1.json` (user_final 대필 pin)
- `data/models/assessor-gemini-3-6-flash-minimal-v1.json`
- `data/models/final-dialogue-gemini-3-6-flash-minimal-v1.json`
- `src/relationship_quest_chat/domain/chapter/contract.py`
  - `ChapterContract`/`GateTable`/`PhaseGate`/`BeatDefinition`/`TerminalActionType` 커널
    타입. 제품 인스턴스는 `ChapterDefinition.to_contract()`가 채운다.
    `first_meeting_contract()`/`first_date_contract()`/`some_date_contract()` 파이썬
    빌더는 평가·역사 경로용으로만 남으며 **서빙 SSOT가 아니다**
- `src/relationship_quest_chat/domain/chapter/definitions.py`,
  `data/chapter_definitions/`, `data/split_prompt_bundles/`
  (현행 20개 = 활성 5캐릭터 × 4챕터, 전부 `split-prompt-bundle-v2` + 같은 `frameRevision`,
  이름은 `<character>-<chapter>-rN` — authored quest binding이 참조. `han-seoyun-*`·`wang-*`
  번들은 RETIRED quest 소속. runtime 정본은 publisher가 만든 Chapter version과 release
  membership이다)
  - 챕터 게이트·장면·표시 메타·bundle binding의 서빙 정본.
    **새 챕터는 파이썬 registry에 등록하지 않는다** — definition revision + quest-v2
    `chapterRevision` + split prompt bundle(+ 필요 시 chapter asset 본문)을 저작하고
    `publish`한다
- `src/relationship_quest_chat/domain/chapter/router_registry.py`,
  `src/relationship_quest_chat/domain/chapter/mutual_interest_router.py`
  - 터미널 액션 타입별 라우터 레지스트리, 챕터 2 `first-date-confirm-router-v1`
- `src/relationship_quest_chat/domain/chapter/template_assets.py`,
  `data/chapters/first-meeting-cafe-v2.json`, `data/chapters/first-date-musical-v1.json`
  - 챕터별 장면 사실·시작 관계·작품 후보의 Git authoring 입력. publisher/compiler가
    authored definition의 asset 참조를 해석해 본문을 immutable Chapter Aggregate version에
    materialize하고 release membership/head에 포함한다. production API와 worker는 파일이나
    asset revision을 다시 따라가지 않고 run의 `run_content_snapshots`가 고정한 Chapter version
    payload를 `ContentRepository` typed bundle로 받는다. domain 모듈은 순수
    파서(`parse_chapter_assets`)와 dataclass만 갖고, 파일 로더 `load_chapter_assets`는
    `adapters/content/chapter_files.py`에 있다(authoring/eval/test 전용)
- `src/relationship_quest_chat/domain/content/aggregates.py`의 `ChapterContent.background_assets`/
  `assets_for(background)`
  - 배경마다 다른 장면 자산(박세라 통화의 CLUB/HOTEL_CAFE/HOTEL_LOUNGE)을 `chapterId` 하나
    아래 갖는 챕터를 위한 매핑. `assets_for(None)`은 정의가 pin한 기본 자산, 값이 있으면
    그 배경 전용 자산을 반환하고 미등록 배경은 `ValueError`. authoring `load_chapter_assets`는
    같은 `chapterId`를 공유하는 배경별 자산 파일들 사이에서 ambiguity를 raise한다 — 어떤
    자산이 어느 배경인지는 챕터 정의의 `scene.backgrounds` 매핑이 유일한 정본이다
- `data/personas/han-seoyun-musical-r4.json` (RETIRED — 역사 자료), 활성은
  `data/personas/<character>-rN.json`(`character-persona-v5`)
  - authoring 입력. publisher가 immutable Character Aggregate version에 materialize하고
    runtime은 그 typed version만 받는다
- `packages/relationship-quest-eval/src/relationship_quest_eval/first_date_golden_loader.py`
  - 챕터 2 Golden manifest pin(`chapterId`/`sceneKey`/activity candidates), manifest hash,
    `FAIL_TERMINAL_BLOCKER` ⇔ requiredTerminalBlockers 상호 함의 검증
- `packages/relationship-quest-eval/src/relationship_quest_eval/first_date_chapter_live.py`
  - 챕터 2 live runner — ch1 runner의 챕터 hook 일반화 위에 beat 해석·라우터 레지스트리·
    ch2 envelope 평가를 얹음. CLI `run-first-date-live`(기본 dry-run)
- `packages/relationship-quest-eval/src/relationship_quest_eval/observability/langfuse_first_date_prompt.py`
  - first-date managed prompt 3종 mirror(beat 가변 블록은 `{{dialogue_turn_block}}` 변수).
    Langfuse prompt/dataset mirror 5종은 전부 `relationship_quest_eval/observability/`에 있다 —
    서빙 driven adapter가 아니라 평가 CLI 도구(hex 정렬 Phase E, 2026-08-16).
    서빙 `adapters/llm`의 `langfuse_tracing` 플래그는 provider 옵션이라 그대로다
- `data/evaluation/core-first-date-golden-v0.2.0/`
  - 챕터 2 Golden 현행(r4 pin, hold_08·hold_10 envelope 보강). v0.1.0은 불변 보존
- `src/relationship_quest_chat/ports/chapter_run_repository.py`
  - `ChapterRunRepository` 포트와 DTO·에러. **쓰기 분할** 규약(전이 메서드는 state_version CAS
    아래 status·current_turn_no만, `record_assessment`는 aggregate CAS 아래 커서만)이 여기 있다
- `src/relationship_quest_chat/application/chapter_end.py`
  - `/end` 커맨드(`ChapterEnd`) — 게이트 없는 run(통화)을 정산 없이 닫는다. 판별자는
    `mode`가 아니라 게이트 표의 부재값이다
- `src/relationship_quest_chat/application/run_support.py`의 `close_without_settlement`
  - 정산 없이 run을 닫고 계보 archive까지 확정하는 유일한 지점. `ChapterEnd.end`와 journey의
    "다음 접속이 못 받은 통화를 자동으로 닫는다" 두 호출자가 공유한다(중복 구현 방지)
- `src/relationship_quest_chat/application/assessment_input.py`의 `lineage_archive_of`/
  `lineage_archives_for`
  - `lineage_archive_of`는 한 run이 계보에 기여하는 archive를 부재값으로 분기한다 — 게이트가
    있으면 PASS 정산 전사(`pass_archive_of`), 게이트가 없는 통화는 실제로 오간 일반 턴
    전사(빈 통화는 기여 없음). `lineage_archives_for`는 `carryover_from_run_id`를 걸어
    조상마다 이를 적용해 계보 사슬 전체(과거 3챕터 PASS + 지난 통화들)를 만든다 — 생성
    워커와 재기동 rehydration이 이 한 walk를 공유한다
- `src/relationship_quest_chat/adapters/storage/chapter_serde.py`
  - `ChapterSnapshot` ↔ DB 행 lossless 직렬화. 장부 digest까지 byte-동일해야 통과
- `src/relationship_quest_chat/adapters/storage/in_memory.py`
  - `InMemoryChapterRunRepository` — 직렬형 행으로 저장하는 기본 adapter, 도커 없는 기본
    스위트가 serde를 관통한다(결합형 `InMemoryCoreRunRepository`는
    `relationship_quest_eval/legacy/in_memory.py`)
- `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/` (hex 정렬 Phase D, 2026-08-16)
  - 결합형 Core 런타임 보존 구역 — `author_turn.py`·`replay.py`·`managed_prompt.py`·
    `repository.py`·`in_memory.py`(`InMemoryCoreRunRepository`). evaluation
    러너·CLI·Langfuse mirror가 import하고(서빙 패키지는 import하지 않는다 — 경계
    테스트가 고정). 루트 `relationship_quest_chat`은 더 이상 `replay_core_chapter`를
    export하지 않는다.
    2026-08-19 legacy-prompting-extraction 사이클에서 서빙 `domain/prompting/`의 결합형
    PromptIR·r3/r4 렌더 층 전체가 여기로 이관됐다 — `prompt_models.py`(`PromptBundle`/
    `PromptBuildInput`/`PromptIR`/`CompiledPrompt`), `frames.py`(`render_persona`/
    `render_service_contract`/`render_author_frame` 등 프롬프트 산문 렌더러),
    `prompt_builder.py`(`PromptBuilder`), `prompt_compiler.py`
    (`OpenAICompatiblePromptCompiler`/`PromptCompiler`/`build_prompt_compiler`),
    `behavior_policy.py`(`BehaviorPolicyCompiler`), `local_prompt_registry.py`
    (`LocalPromptRegistry`), `split_compiler.py`(`LegacySplitPromptCompiler` — r3/r4 flat
    persona 컴파일 + `PersonaSpecV5`는 서빙 `SplitPromptCompiler`로 위임)
- `src/relationship_quest_chat/adapters/content/local_registries.py`
  - `LocalPersonaRegistry`·`LocalRelationshipProfileRegistry`·`LocalModelConfigRegistry` —
    Git `data/`를 직접 여는 authoring/compiler/eval/test 전용 로더(Phase D에서 domain 밖으로).
    `ContentDefinitionSource`와 local registry는 이 경계에서만 쓰고 production API와 worker는
    `ContentRepository`를 통해 Character/Chapter/Generation Profile typed bundle만 서빙한다.
    domain은 `PersonaParser`/`parse_*` 파서만 갖고 파일을 열지 않는다.
    `LocalPromptRegistry`(결합형 prompt bundle 로더)는 2026-08-19 legacy-prompting-extraction에서 eval
    `legacy/local_prompt_registry.py`로 이동했다
- `src/relationship_quest_chat/ports/managed_prompt.py`
  - 현행 세 역할 verifier 포트. 결합형
    `ManagedPromptVerifier`는 `relationship_quest_eval/legacy/managed_prompt.py`
- `src/relationship_quest_chat/adapters/storage/postgres/schema.py`,
  `src/relationship_quest_chat/adapters/storage/postgres/repository.py`,
  `migrations/versions/0001_initial_schema.py`, `compose.yaml`
  - runtime 스키마의 SQLAlchemy Core 정본(단일 DDL 소스)과 PostgreSQL adapter, Alembic baseline,
    테스트용 `postgres:16-alpine`(호스트 포트 54329)
- `src/relationship_quest_chat/assessment_worker/loop.py`,
  `src/relationship_quest_chat/assessment_worker/__main__.py`
  - assessment outbox 폴링 워커(claim/lease/backoff/FAILED)와
    `relationship-quest-assessment-worker` 엔트리포인트(`--once`, SIGTERM graceful).
- `src/relationship_quest_chat/adapters/http/service.py`
  - `RunStore`가 포트를 소비한다 — 재기동 생존, X-User-Id 소유(존재 은닉 404),
    clientMessageId 멱등, enqueue 모드의 final·beat assessment barrier
- `src/relationship_quest_chat/adapters/outbound/tts.py`,
  `src/relationship_quest_chat/application/voice_dispatch.py`
  - tts-svc **음성 채널 발송**(2026-08-17, wire 확정 2026-08-18): tts-svc의 실체는
    `~/projects/voice-svc`(8787)이고 `streaming-gateway`는 chat-svc와
    직접 인터페이스가 없다. 앱이 `POST /messages`/`/finalize`에 실은 `ttsClientId`를 경로에
    넣어 `POST /api/v1/tts/delivery/clients/{client_id}/utterances`
    (`Authorization: Bearer` = voice-service `API_TOKEN`, 바디 `text`·`voice_id`·`trace`·
    `idempotency_key`, 202 수락)로 문장을 순서대로 보낸다. 성우는 run에 pin된 `voice_id`로
    정해진다 — 캐릭터↔Voice 연결의 정본은 api-svc `character.voice_id`(캐릭터당 하나)이고
    api-svc가 세션을 열 때 `voiceId`로 싣는다. chat-svc와 voice-service는 연결 정보를 갖지
    않고 사용자별 오버라이드도 없다. `trace`의 `character_uid`·`user_id`는 관측용이다.
    `voice_id`가 없는 run은 호출하지 않고 자막 폴백이다. `VoiceChannel`은 워커가 job 시작 시
    `load_run` 1회로 채운다. `audioRef`는
    `tts:<idempotencyKey>` 수락 표시(URL 아님)거나 `null`(자막 폴백 — 400/404 미접속
    GW/409 큐 초과/장애 전부). GW·outbox·`cue_played`는 chat-svc 범위 밖. **발송 모드는
    `RQC_TTS_DISPATCH_MODE`**(2026-08-18, 팀 A/B 요청): `sentence`(기본, 문장별 요청 N개) /
    `utterance`(전체 대사 **요청 1회**, `seq=0`, audio 이벤트 N개 동일 ref). **두 모드 모두
    commit 직후 확정 segments만 발송한다**(inline `dispatch_voice`, 2026-08-28 inline SSE 이후)
    — 차이는 시점이 아니라 요청 분할 수다. 값은 api 역할에 준다(generation 워커 역할은
    없다). 정본은 `docs/deployment/chat-svc-outbound-internal-api.md`다
- `src/relationship_quest_chat/domain/chapter/module_registry.py`
  - **제품 서빙이 읽지 않는다**(2026-08-15 퇴역). 한서윤 3 ID 파이썬 맵은 평가·역사
    import용으로 디스크에만 남는다. 새 챕터를 여기에 추가하지 않는다
- `src/relationship_quest_chat/ports/content_registry.py`,
  `src/relationship_quest_chat/adapters/content/file_source.py`
  - Git 저작 트리를 resolver/compiler/golden/unit-test에서 읽는 authoring-only 포트와 파일
    adapter. API와 worker는 이 포트를 import하지 않고 `ContentRepository`의 typed
    Character/Chapter/Generation Profile bundle만 읽는다
- `src/relationship_quest_chat/domain/quest/models.py`, `data/quests/`
  - compiler가 읽는 quest-v4 저작 입력(`han-seoyun-quest-v4`,
    `wang-dagyeong-quest-v5` 등). 캐릭터 챕터 시퀀스 + 챕터별
    `chapterRevision`/`profileRevision` + personaRevision + display를 제공한다. publisher가
    이를 불변 Aggregate version과 release membership으로 materialize하며 runtime은 quest
    파일이나 Git selection manifest를 읽지 않는다. quest-v1 JSON은 역사 자료다
- `scripts/db_ops/content_release.py`
  - repository-only fixture publish/verify/bump. production mutation surface가 아니며 운영
    writer credential로 실행하지 않는다
- backoffice `chat-svc` Admin API
  - 독립 deployment의 current content control plane. immutable workspace revision을
    Draft→validate→submit→review→expected-head promotion으로만 발행한다. bootstrap, RBAC,
    두 사람 production 승인, `PENDING` 재시도, forward-only rollback 정본은
    `docs/deployment/chat-svc-admin-content-api.md`다
- `scripts/db_ops/content_release.py` (`uv run python -m scripts.db_ops.content_release bump`)
  - authoring-only split_prompt_bundle → chapter_definition → quest → Git selection manifest
    재발급 체인 자동화(2026-08-19).
    `--bundle CHAPTER_ID=REVISION`(저작자가 이미 만든 번들 revision을 챕터에 연결)과
    `--frame REVISION`(그 frame을 아직 참조하지 않는 manifest-selected 번들마다 새 v2 revision을
    자동 생성) 두 leaf. 기본 dry-run, `--write`로 기록. 다음 revision 이름은 마지막
    `-([a-z]*)(\d+)$` 숫자 +1이며 이미 존재하면 중단(동시 작업 조기 감지), `--name`으로
    override. 같은 quest는 여러 챕터가 바뀌어도 1회만 재발급한다. quest·selection manifest·
    chapter_definition을 손으로 만들지 않는 것이 이 CLI의 존재 이유다
- `src/relationship_quest_chat/adapters/storage/postgres/content_schema.py`,
  `migrations/versions/0001_initial_schema.py`
  - UID projection, 세 불변 Aggregate version, release membership/head와
    `runtime.run_content_snapshots`를 만드는 단일 baseline
- `migrations/versions/0002_free_chat.py`
  - 당시 통화(FREE_CHAT) 지원 head 마이그레이션. 현재 head는 `0014_lifecycle_commands`다.
    `content.chapter_versions.turn_limit`을
    nullable로 풀고 `runtime.chapter_runs.background`(배경 pin) 컬럼을 추가하며, playthrough
    FK를 `fk_chapter_runs_playthrough`(playthrough_id만 참조하는 평범한 FK)로 바꿔 게이트
    없는 통화 run이 옛 release로 완주한 playthrough 위에서 현재 release로 열리는 것을
    허용한다(release 일치는 게이트 챕터에서만 애플리케이션 규칙으로 남는다, §9-16 순서:
    migrate → serve; 콘텐츠 변경은 backoffice promotion)
- `migrations/versions/0005_release_playthrough_writes.py`
  - 회차 은퇴의 **expand** 단계. 위 FK 와 회차 축 인덱스를 지우고 컬럼을 nullable 로
    푼다. 한 번에 지우면 마이그레이션 직후~태스크 교체 전 창에서 옛 태스크의 INSERT 가
    깨지기 때문이다. 회차는 제품 상태라 api-svc 가 갖고(ADR-0017) 엔진에는 run 과
    `carryover_from_run_id` 사슬만 남는다
- `migrations/versions/0006_drop_quest_playthroughs.py`
  - **contract** 단계. expand 가 배포되어 도는 태스크가 컬럼을 안 쓰는 것이 확인된 뒤
    `chapter_runs.playthrough_id` 와 `quest_playthroughs` 를 실제로 지운다. downgrade 는
    모양만 되살리며 지워진 회차 행은 복원하지 않는다
- `migrations/versions/0008_run_voice_id.py`
  - 음성 pin 컬럼 `chapter_runs.voice_set` → `voice_id` 를 **한 번에** rename 한다(값·nullable
    불변, downgrade 무손실). prod 이전이라 expand/contract 로 나누지 않았고, migrate → serve
    창 동안 옛 태스크의 run INSERT·SELECT 가 깨지는 것을 받아들였다. 세션 body 의 이름은
    `voiceId` 하나다 — 전환기에 잠시 읽던 옛 `voiceSet` 은 플랫폼 api 배포 뒤 지웠고, 그
    이름으로 보내면 무시되어 음성 없는 run 이 된다
- `migrations/versions/0009_assessment_projection.py`
  - 기존 authoring workspace schema 뒤에 `runtime.assessment_results`와
    `runtime.assessment_projection_jobs`를 추가한다. raw assessment 결과와 inference DONE,
    projection 요청을 함께 확정하고, 독립 projector가 turn 순서대로 canonical
    `turn_assessments`와 aggregate cursor를 전진시키는 C2 migration이다
- `migrations/versions/0010_generation_terminal_index.py`
  - 기존 행을 바꾸지 않고 terminal generation event 조회용 partial index를 추가한다.
    index key는 `(job_id, event_id DESC)`다.
    `output_ready`와 `failed`만 포함하며 payload cast나 기존 행 변경은 없다
- `migrations/versions/0012_assessment_recovery.py`
  - `assessment_recovery_audit`와 retry epoch, 원본 입력 fingerprint, 실패 분류를 추가한다.
    기존 raw 결과와 projection 순서를 보존한다.
- `migrations/versions/0013_session_aliases.py`
  - finite run을 재개한 새 session key와 반환 run의 연결을 `runtime.session_run_aliases`에
    저장한다. 같은 key는 run 종료 뒤에도 원래 run을 반환한다. 과거에 저장하지 않은 resume
    key를 추측해 backfill하지 않으며, 복구 시 alias를 보존하는 image와 recovery point를 쓴다.
- `migrations/versions/0014_lifecycle_commands.py`
  - `0013_session_aliases` 다음에 `runtime.lifecycle_commands`를 추가한다. API가 명시한
    FINALIZE/CLOSE 명령, immutable cutoff, lease, completion result와 ACK 상태를 영속화하며,
    ACK되지 않은 명령이 있으면 downgrade를 거부한다.
- `src/relationship_quest_chat/adapters/http/service.py`의 `list_characters()`,
  `src/relationship_quest_chat/adapters/http/app.py`의 `GET /v1/characters`,
  `apps/poc-web/src/api/catalog.ts`
  - 카탈로그 API와 그 프론트 소비자. `apps/poc-web/src/config/catalog.ts`의 하드코딩
    카탈로그는 삭제됐고, 캐릭터·챕터 목록·문구·`kernelReady`는 전부 서버에서 온다
- `tests/` (2026-09-10 정리) — src 헥사고날을 미러하는 `architecture/ domain/ application/
  adapters/{http,storage,llm,content,outbound,draft_stream} content_cli/ workers/ operations/`
  와, 세 레이어 이상을 조립하는 `integration/{assessment,inline_generation,free_chat,journey,
  worker,run_execution}`. 헬퍼는 `tests/support/` 만(`paths`·`postgres`·`content`·`run_scenarios`·
  `scripted_pipeline`·`http_app.install_app` …), fixture 는 `tests/conftest.py`. 디렉터리별 허용
  import 는 `tests/architecture/test_test_layers.py` 의 `ALLOWED` 가 정본이며 새 디렉터리는 거기
  등재해야 수집된다. `pg` 마커·`gate_serving.sh`/`gate_postgres.sh` 레인 분리는 그대로.
  규칙과 갱신 절차는 `tests/README.md`.
- `tests/support/served_wire.py`, `scripts/freeze_served_wire.py`,
  `tests/fixtures/prompt_hashes/served-wire.json`, `tests/domain/prompting/test_served_wire_snapshot.py`
  - 서빙 wire byte-동일 안전망(2026-08-19). authoring manifest가 선택한 6챕터를 고정 입력으로 컴파일한
    `{dialogue, assessment, final, repair, userFinalMessage}` 5개 `prompt_hash`를 fixture에
    고정한다. `freeze_served_wire.py`가 fixture를 재생성하고, 테스트는 현재 컴파일과 fixture를
    비교해 불일치 시 재생성 명령을 안내한다. **wire를 바꾸는 모든 PR은 이 스크립트 재실행
    diff를 포함해야 한다** — frame/번들 문구 변경이든 컴파일러 리팩터든 예외 없음
- `tests/domain/prompting/test_served_bundle_invariants.py`
  - 발행 번들 불변식을 **authoring manifest-selected 챕터 순회**로 검증한다(2026-08-19, 옛
    `tests/test_published_assessor_vocabulary.py`의 byte-일치 검사를 대체 — 그 검사가
    강제하던 "번들 `assessment.contract`와 파이썬 렌더가 byte-동일"은 이제 반대 방향이
    아니라 번들 자체가 SSOT이므로 삭제됐다). 어휘 `v3`·규칙표 `relationship-rules-v2`·
    promptVersion 접미 `-turn-assessor-r5-v\d+`·13개 reason code 전체 포함을 하드코딩된
    번들 목록이 아니라 실제 Git authoring selection을 읽어 검사한다. reason code 포함 검사는 번들
    본문이 아니라 **컴파일된 assessor USER 턴**(`[REASON_AXIS_MATRIX]`가 실리는 near-output
    메시지)에서 한다 — 공유 설명이 frame으로 옮겨간 뒤 계약 본문에는 코드 목록이 없다

## 6. 현재 검증 상태

```bash
scripts/gate_serving.sh      # 배포 게이트 = uv run ruff check . + uv run pytest -q (서빙 tests/만)
# 995 passed, 163 skipped

scripts/gate_evaluation.sh   # 평가 레인 = uv run pytest -q packages/relationship-quest-eval/tests + validate-* 2개
# 903 passed
```

두 레인 합계는 1898(서빙 995 + 평가 903)다. legacy-prompting-extraction 사이클(2026-08-19,
정본 `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`) 직전
baseline은 서빙 1060 passed/163 skipped + 평가 819 passed(합계 1879)였다. `domain/prompting`의
결합형 PromptIR 파이프라인(`frames.py`·`builder.py`·`compiler.py`의 legacy 절반)과 `split.py`의
r3/r4 flat persona 컴파일 분기·legacy 텍스트·상수를 eval
`packages/relationship-quest-eval/src/relationship_quest_eval/legacy/`로 이관하면서 그 테스트도
같이 옮겨(서빙 −66, 평가 +83 net), 서빙이 994 passed/163 skipped(+3 신규 경계·계약 테스트
포함)로, 평가가 902 passed(+1 신규 회귀 사본 포함)로 마감했다. 전체 whole-branch 리뷰 후
최종 수정 파동(작업일지 §8)이 콘텐츠 로더 beat 교차검증을 v1 번들까지 넓히면서 서빙에
회귀 테스트 1개, Port 파생 적합성 테스트를 eval에도 추가하면서 평가에 회귀 테스트 1개를
더해 995/903(합계 1898)로 마감했다(baseline 대비 합계 +19 순증 — 이관 자체는 1:1 이동이
아니라 서빙 쪽 hex 경계 테스트와 r5 전용화 회귀 테스트가 새로 늘었기 때문).
프롬프트·코드 분리 사이클(2026-08-19) 직전 baseline은 서빙 1008 passed/161 skipped였고,
`prompt_frame` 파서·`bump` CLI·served-wire 스냅샷·번들 불변식·migration 0012 테스트가
서빙에 +42 passed/+2 skipped를 더했다(1050/163). 같은 사이클의 최종 리뷰 수정 파동이
`bump --frame` promptVersion 갱신·`_request` frame
metadata·`validate_tree` 음성 테스트·`reasonAxisMatrixIntro` 개행 검증에 회귀 테스트 10개를
더 얹어 서빙이 1060 passed/163 skipped로 마감했다(평가 레인은 두 파동 모두 불변). `uv run
pytest -q`만 치면 서빙 레인만 돈다.

`feature/park-sera-free-video-call` 브랜치(박세라 4번째 챕터 `PARK_SERA_VIDEO_CALL`,
Task 1~11)를 마감한 시점의 `uv run pytest -q`는 **2722 passed, 285 skipped**다. 평가
레인(`scripts/gate_evaluation.sh`)은 이 브랜치가 만들지 않은 기존 red 상태다 — base
커밋 `fc8b766`(이 브랜치 분기점)에서도 그대로 재현되는 사전 존재 digest drift이며 이
브랜치의 회귀가 아니다.

replay·wire 테스트는 챕터 2 Golden 현행 `core-first-date-golden-v0.2.0`을 로드하며,
OPTION_SELECTED wire 왕복(validator→engine→ledger), ch2 runner stub 완주, first-date
prompt mirror의 컴파일 byte-일치까지 고정한다.

핵심 테스트는 다음을 고정한다.

- 일반 대사는 assessment를 기다리지 않고 연속 commit 가능
- assessment가 역순 도착해도 contiguous 순서로 한 번만 반영
- duplicate assessment idempotent, conflicting duplicate reject
- proposal 시 입력 freeze와 pending barrier
- proposal 직전 state만 정산
- character musical preference disclosure가 없으면 PASS 불가
- terminal blocker가 readiness보다 우선
- 15턴 비제안 경로는 강제 character proposal 없이 HOLD
- normal dialogue schema에는 assessment/objective 필드가 없음
- 명백한 character proactive offer는 validation failure와 1회 repair
- final writer가 engine act를 바꾸거나 반대 의미 대사를 쓰면 reject
- explicit proposal과 질문·추천·희망 표현의 router 구분

split provider 호출과 Langfuse 왕복 감사까지 수행했다. 대표 PASS
`split-v5-pass-smoke-20260805-01`은 Golden PASS였고, 조기 HOLD
`split-v5-hold-smoke-20260805-03`은 actual HOLD/DEFER지만 첫 질문을 assessor가 중립 처리해
Golden FAIL이었다. 각 3회 반복에서 PASS는 2/3 완주, HOLD actual outcome은 3/3이었고 Golden
전체 조건은 1/3이었다. 상세 근거는 `docs/evaluations/split-golden-v5-implementation-20260805.md`와
`docs/evaluations/split-v5-repeat-stability-20260805.md`다.

최종 정산 상태는 local `summary.json`의 `relationshipStateAtSettlement`, 종료 trace output,
Langfuse session의 `relationship_final_familiarity | trust | comfort | attraction` 네 Numeric score에
동일하게 기록한다. 마지막 live audit session은 `split-v5-hold-final-state-20260805-04`, terminal
trace는 `60fdabcdc35fd1ec8cf7a2f70e4f10a2`다. 이 run의 축 값은 모두 10이고 actual outcome은
HOLD/DEFER다. Golden 전체 FAIL은 첫 턴 positive impact 분류 변동 때문이므로 관측 오류로
해석하지 않는다. trace와 자동 score는 모두 `environment=evaluation`으로 저장됐다.

2026-08-05에는 Golden v5 전체 10개를 live 실행했다. 완료 결과의 actual outcome은 10/10
기대와 일치했고 Golden 전체 조건은 9/10 PASS였다. 최초 시도 완주는 9/10이며
`split_chance_slow_choice_pass_03`은 assessor의 invalid reason-axis mapping이 repair 뒤에도 반복돼
중단된 후 별도 retry ID로 PASS했다. 완료 run은 provider attempt 195회와 repair 6회를 사용했다.
Langfuse 관계 session score 40개와 terminal trace score 20개는 local artifact와 모두 일치했다.
이후 `chapter_final_character_act` Categorical session score를 추가해 전체 10개 session에
`ACCEPT_WITH_CONDITION 6 / DEFER 1 / DECLINE 2 / NO_ACT 1`로 backfill했다. 새 live run도 정산 시
같은 score를 자동 기록한다.
상세 결과와 transcript 1차 검토는
`docs/evaluations/split-v5-full-live-20260805.md`가 정본이다.

meaningful 엔진 파생 병합 직후 v5.1.0 전체와 v5.2.0 전체를 순차 live 실행했다(main
`36c2f5f`). 완료 23개 run의 actual outcome은 23/23 기대와 일치했고 Golden은 v5.1.0 9/10
(조기 HOLD 07 첫 질문 경계 1건), v5.2.0 완료분 13/13이다. 신규 경계값 시나리오 4개는 모두
설계대로 판정됐다(near-miss 14는 정확히 3/2에서 HOLD). 유일한 시스템 결함이던 final DECLINE
대사 계약(4회 중 3회 `FINAL_DIALOGUE_ACT_CONTRADICTION` 중단)은 같은 날 P0a로 수정했다.
명시적 거절 표현이 defer-token보다 우선하도록 validator를 고치고 실패 대사 3건을 회귀
fixture로 고정했으며, 수정 직후 v5.2 fail_09가 첫 시도에 완주해 v5.2.0 스윕이 14/14
outcome·Golden 일치로 완결됐다. 정본은
`docs/evaluations/split-v51-v52-full-live-20260805.md`다.

2026-08-06 Phase D에서 ch1 v5.3.0(persona r4) 전체 14개를 label `split-runtime-r4`로 live
재실행해 14/14 outcome·Golden 일치, 중단 0을 확인했다 — persona ByStage 재구조화는 ch1
거동을 바꾸지 않으며 v5.3.0이 현행 baseline이다. 같은 날 ch2 v0.2.0 12개를 최초 live
실행했다(완주 12/12, outcome 9/12, beat 12/12, `ACCEPT` session score 실기록). 정본은
`docs/evaluations/phase-d-ch1-v53-ch2-v02-live-20260806.md`다.

## 7. Langfuse와 Golden의 현재 상태

기존 Langfuse prompt mirror, Chapter Golden v1~v4, live runner는 모두 결합형
`dialogue + assessment + objective offer pacing` 구조다. 삭제하거나 결과를 수정하지 않는다
(코드는 `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/`에 격리, §5 참조).
특히 Golden v4는 성공 경로 절반이 `CHARACTER/PROPOSE`라서 현재 제품 승격 기준으로 실행할 수
없다. 과거 결과는 선제 제안 문제가 실제로 발생했다는 회귀 근거다.

split pipeline은 request metadata에 다음 operation name과 prompt version/hash를 넣는다.

```text
generate-character-dialogue
assess-character-turn
generate-final-dialogue
```

repair는 각 operation name 뒤에 `.repair`를 붙인다. split managed prompt 3종, Golden v5
dataset/loader, Langfuse DEV mirror와 사용자 턴별 live trace runner까지 repository에 구현됐다.

현재 Golden v5는 완성 대본이 아니라 고정 user strategy와 기대 envelope로 만들었다. 모든 PASS
시나리오는 사용자 proposal로 끝나며 다음을 포함한다.

- 소개팅과 우연한 초면
- 뮤지컬 직행, 직장·일상, 비전문가의 솔직함 등 의미 경로 다양성
- readiness 이전 proposal HOLD
- preference disclosure 이전 뜬금없는 proposal FAIL
- boundary/hostility proposal FAIL
- 15턴 무제안 HOLD
- 사과와 제한적 회복
- 선제 character proposal 금지 회귀

Golden 버전 정리: `v5.0.0`은 구 settlement pin(metrics v4/rules v1)이라 현행 loader에서
로드되지 않는 역사 자료다. `v5.1.0`은 같은 10개 시나리오를 새 pin(v5/v2)으로 재발급한
현행 baseline이며 P0 assessor candidate 비교에 사용한다. `v5.2.0`(14개, PASS 9/HOLD 3/
FAIL 2)은 v5.1.0의 10개를 구어체로 문체 수정하고 외모 칭찬 PASS, 취향 차이 PASS, 정산
경계값(정확히 4턴/2종) PASS, 경계 바로 아래 near-miss HOLD 4개를 추가한 확장판이다.
v5.2.0은 아직 live 미실행이며 상세는
`docs/evaluations/split-golden-v5.2-authoring-20260805.md`가 정본이다. `v5.3.0`은 v5.2.0과
scenario가 byte-동일하고 manifest의 personaRevision(r4)·chapterTemplateVersion(v2)만 다른
re-pin이다 — persona ByStage 재구조화 이후 split loader가 로드하는 유일한 ch1 버전이며,
r3 시대 live 기록(v5.1/v5.2 스윕)과의 비교 재검증이 Phase D다.

챕터 2 Golden 현행은 `core-first-date-golden-v0.2.0`(r4 pin, DRAFT_PRODUCT_CANDIDATE,
hold_08·hold_10 envelope 보강, 2026-08-06 live 1회 완료)이다. 챕터 3 Golden 현행은
`core-some-date-golden-v0.2.0`(야장 테마, r4 pin, DRAFT_PRE_RUNTIME, 2026-08-07 저작)이다.
ch2 v0.1.0(r3)과 ch3 v0.1.0(저녁 산책 테마)은 역사 자료로 불변 보존하며
`tests/test_chapter_draft_golden_datasets.py`가 네 dataset 모두의 구조를 고정한다. live에서
hold_08(HOLD→PASS)·hold_10(HOLD→FAIL)은 assessor v1의 meaningfulness 과대 credit 때문에
2/2 재현되는 systematic 이탈로 판정됐다 — envelope 재저작보다 assessor candidate 검증이
선행돼야 한다(평가 문서 §5).

**Langfuse 등록 상태(2026-08-06 승격 후)**: 현행 기본 label은 **`split-runtime-v2`**
(ch1 3종 v5 + first-date 3종 v4, 모두 persona r4 + assessor v2 wire, 왕복 검증·기본값
경로 smoke 완료)다. 역사 label: `split-runtime-v1`(r3·assessor v1), `split-runtime-r4`
(r4·assessor v1), `split-assessor-v2-r4`/`first-date-assessor-v2-candidate`(승격 전 A/B),
`split-assessor-v2-candidate`(r3 시절) — 전부 이동·삭제 금지. dataset mirror는 ch1
v5.0~v5.3 및 `core-first-meeting-split-chapter-golden-v5-3-1-dev`,
`core-first-date-split-chapter-golden-v0-2-0-dev`까지 있다. `chapter_final_character_act`
score config는 `ACCEPT`(value=4) 포함 신규 config로 재발급됐고 구 config는 복원 가능한
archive 상태다. 챕터 3 dataset mirror는 미등록이다.

기존 자료:

- `docs/evaluations/meeting-context-v4-smoke-20260804.md`
- `docs/evaluations/approach-diversity-v3.1-live-20260804.md`
- `docs/evaluations/proactive-character-offer-v2-live-20260804.md`
- `docs/evaluations/reasoning-effort-low-vs-medium-20260804.md`
- `docs/evaluations/evaluation-criteria-and-langfuse-runbook.md`
- `docs/evaluations/split-v5-full-live-20260805.md`
- `docs/evaluations/split-golden-v5.2-authoring-20260805.md`
- `docs/evaluations/split-v51-v52-full-live-20260805.md`
- `docs/evaluations/assessor-v2-candidate-20260805.md`
- `docs/evaluations/phase-d-ch1-v53-ch2-v02-live-20260806.md`
- `docs/evaluations/assessor-v2-cross-chapter-20260806.md`
- `docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md`

## 8. 다음 작업 순서

중요 작업은 사용자가 요구한 `계획 → 검증 → 실행` 순서를 지킨다.

### P0a — final DECLINE 계약 수정 (2026-08-05 완료)

validator 한 변수만 수정했다. 명시적 거절 표현이 defer-token보다 우선하고 `사양하/사양할`을
거절 표현에 추가했으며 live 실패 대사 3건을 회귀 fixture로 고정했다. v5.2 fail_09 재실행이
첫 시도에 완주했다. final writer의 시한부 핑계형 DECLINE 톤은 P1 사람 review 뒤 필요 시
별도 변수로 다룬다.

### P0 — assessor v2 (2026-08-06 챕터 교차 전체 검증 후 같은 날 승격 완료)

`first-meeting-turn-assessor-v2`(near-output REASON_AXIS_MATRIX)를 ch1 v5.3.0 전체 14개에,
신규 `first-date-turn-assessor-v2`(v1 + 과대 credit 2클래스 무변화 명시 — 장면 운영 질문,
단일 톤 감탄 반복)를 ch2 v0.2.0 전체 12개에 각각 단일 변수로 걸어 당일 v1 스윕과 비교했다.
결과: ch1 14/14 outcome·Golden 동급 유지(hold_07 안정), **ch2 outcome 9/12 → 11/12**
(systematic이던 hold_08 해소, hold_10은 readiness 절반 해소·호감 여지 부재만 잔존 = 순수
envelope 문제). 유효성은 소폭 하락(중단 4/28, 전부 retry 회복 — evidence 복사·actor 라벨
클래스). 사용자 결정으로 같은 날 승격했다: `DEFAULT_ASSESSOR_PROMPT_VERSION`/
`DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION`이 v2를 가리키고(컴파일러·CLI·gateway 기본값),
ch1 dataset pin은 `core-split-chapter-golden-v5.3.1`(assessor v2 pin, 시나리오 byte-동일)로
재발급했으며, 승격 wire는 Langfuse 기본 label `split-runtime-v2`(ch1 3종 v5, ch2 3종 v4)로
등록·왕복 검증 후 양 챕터 기본값 경로 live smoke(hold_07 각 1건, Golden PASS)까지 확인했다.
정본은 `docs/evaluations/assessor-v2-cross-chapter-20260806.md`
(1차 candidate 검증은 `docs/evaluations/assessor-v2-candidate-20260805.md`).

### P1 — 사람 대화 품질 검토 (Langfuse annotation queue)

척도·차원·집계 방식과 근거는 `docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md`가
정본이다. 요지는 세 가지다.

- **1~5가 아니라 1~3**이다. 1~5로 운영해 보니 실제로는 3~5만 쓰였다(관대성 편향). 점수 개수만
  줄이면 여전히 가운데로 몰리므로 각 점수를 행동으로 정의했다 — `3` 이대로 나가도 됨,
  `2` 거슬리지만 치명적이지 않음, `1` 불합격·회귀 항목으로 기록.
- **차원은 4개**다. `naturalness_v2`, `persona_consistency_v2`, `response_grounding_v2`,
  `settlement_plausibility_v2`. 앞의 3개는 전사만 보면 되어 judge 위임이 가능하고
  (`JUDGE_ELIGIBLE_TRIAGE_CONFIGS`), 마지막 1개는 엔진 판정을 알아야 하므로 사람 전용이다.
- **집계는 차원별로 평균과 1점 비율을 함께** 낸다. 차원을 합친 종합 점수는 만들지 않는다.

`settlement_plausibility_v2`는 신규 차원이다. dialogue writer는 장부(blocker·관계 점수)를 받지
않으므로 대사 톤과 엔진 판정이 어긋날 구조적 여지가 있는데 이를 관측하는 지표가 없었다.

작업 순서:

1. (완료) 1~3 score config 4종을 `score_catalog.py`에 추가. 앵커는 `description`에 넣어 채점
   화면에서 바로 보이게 했다. `SCORE_CATALOG_VERSION`은 올리지 않는다 — 아래 §9 참조.
2. (완료) 종단 트레이스 output에 전사 전체 적재(`_review_transcript`). annotation queue와 이후
   judge가 같은 트레이스를 읽게 하는 공통 전제다. ch2 러너는 상속으로 함께 적용된다.
3. (완료) `evaluation/annotation_queue.py`의 `TranscriptReviewQueue`와 CLI
   `sync-langfuse-annotation-queue` / `push-annotation-queue`. 두 연산 모두 idempotent이고,
   끝난 run의 `summary.json`에서 `terminalTraceId`를 읽는다. **queue object type 기본값은
   `SESSION`이다** — 세션만이 한 run의 모든 턴을 담으므로 전사 단위 채점의 단위가 된다.
   `--object-type`으로 `TRACE`/`OBSERVATION`도 지정 가능하다(SDK 4.14.2에서 셋 다 지원).
   처음에는 `TRACE`를 기본값으로 잡았다가 실사용에서 뒤집혔다: 과거 run의 종단 트레이스에는
   마지막 턴만 있어 전체 맥락이 안 보인다(A2는 이후 실행되는 run에만 적용된다). A2 자체는
   유지한다 — Phase C의 judge가 트레이스를 읽기 때문이다.
   원격 반영 완료(2026-08-07): 큐 `split-transcript-review`(`cmshqr216003iad0drugep418`)에
   rubric 4종 부착, ch1 v5.3.0 `split-v53-av2-*` 14건이 `SESSION`·`PENDING`으로 등록됨.
   재실행 시 `enqueued 0 / skipped 14`로 idempotency 실증.
4. **사람이 큐 14건을 소진한다.** 14건 × 4차원 = 56개 점수. 1점 항목은 회귀 후보로 기록하고,
   특히 `settlement_plausibility_v2`의 1점은 dialogue writer가 장부를 보지 못해 생기는 톤·판정
   괴리의 첫 실측이므로 따로 모은다.
5. 전체 live에서 발견한 소개팅 장면 정본, hostility 경계 반응, 사과의 제한적 회복,
   fail_11 후보 밖 작품 grounding 위반, pass_05/06 호감 공개 변동을 우선 regression으로 기록한다.
6. final proposal의 cutoff, pending count, wait time과 결정 digest 관측을 보강한다.

### P2 — Golden 전체 반복 (Langfuse dataset run으로 비교)

1. P0 assessor candidate와 P1 dialogue 품질 변경을 각각 한 변수씩 검증한다.
2. **dataset run 연결**: split 러너는 독립 트레이스만 만들고 dataset은 미러로만 존재해, 버전 간
   비교를 로컬 `summary.json` 손집계로 하고 있다. 종단 트레이스를 `dataset-run-items create`로
   run에 링크하면 실행 간 비교가 Langfuse 화면에서 된다. 레거시 `live.py`는 이미
   `run_experiment`로 이 구조를 갖췄으므로 새 개념이 아니라 복원이다.
3. **observation 레벨 score**: `assess-character-turn`에 `first_attempt_valid` / `repair_used`를
   붙인다. 지금은 최초 시도 유효율과 repair 수를 사람이 세고 있고, observation score는 하나도
   없어 이 축이 비어 있다.
4. **run 레벨 집계**: 차원별 평균·1점 비율, `assessment_first_attempt_rate`, 완주율, provider
   시도 수. 레거시 `deterministic_pass_rate`와 같은 패턴이다.
5. 고정 시나리오 전체를 3회 반복하고 outcome, Golden, first-attempt completion을 따로 집계한다.
6. schema success만 보지 말고 Langfuse transcript와 사람 score를 함께 비교한다.
7. HOLDOUT은 DEV 전체 반복이 안정화된 뒤에만 연다.

### P2.5 — LLM-as-a-judge (게이트 아님)

P1로 사람 점수가 30~50건 쌓인 뒤에만 착수한다. 비교 대상 없이 도입한 judge는 관측이 아니라
소음이다. 사람과 **글자 그대로 같은 앵커·같은 1~3 척도**를 주고, 대상은 실시간 트래픽이 아니라
실험(dataset run) 데이터로 잡는다. 같은 트레이스에 사람 점수와 judge 점수가 나란히 붙으므로
일치율을 바로 계측할 수 있고, 합의된 차원만 전수 스캔을 맡기고 사람은 1점 판정과 불일치만
확인한다. **judge 점수는 어떤 경우에도 챕터 진행이나 승격 판정의 입력이 되지 않는다.**

설계·구현 정본은
`docs/superpowers/specs/2026-08-07-llm-judge-persona-grounding-design.md`와
`docs/superpowers/plans/2026-08-07-llm-judge-persona-grounding.md`다. judge 위임 대상은
`persona_consistency_v2`·`response_grounding_v2` 2종이며 `naturalness_v2`는 참조물이 없어
사람 전용으로 되돌렸다. 저장소는 evaluator 정본(`data/evaluators/`), 드리프트 검증
(`verify-judge-evaluators`), run 단위 판정(`judge-report`)을 소유하고 채점 실행은 Langfuse가 한다.

실행 전 선행 조건: 프로젝트에 LLM Connection이 있어야 한다(현재 0개). 없으면 evaluator 생성이
`422 evaluator_preflight_failed`로 실패한다.

### P3 — background worker와 DB (2026-08-12 1~3단계 구현 완료)

`dialogue_turns`, `turn_assessments`, `relationship_events`, `topic_events`,
`objective_events`, `chapter_run_aggregate`, `final_proposals`, `settlements`,
`assessment_jobs` 영속 adapter가 붙었다. assessment idempotency key는
`(run_id, turn_no, assessor_version)`이고 projector는 `assessed_through_turn` optimistic
lock을, 턴 전이는 `chapter_runs.state_version` CAS를 쓴다(쓰기 분할 — 두 경로가 서로의
컬럼을 쓰지 않는다).

- 구현 정본: `docs/superpowers/plans/2026-08-12-chat-db-persistence.md`(스펙 §5 DDL과의
  의도적 편차 D0~D7 표 포함). 작업일지는
  `docs/evaluations/chat-db-persistence-implementation-20260812.md`.
- 스펙 §11 1단계(영속화)·2단계(clientMessageId 멱등·X-User-Id 소유)·3단계(outbox + 워커)
  구현 완료. 인라인 assessment 경로와 `RQC_ASSESSMENT_MODE`는 제거됐다 — 평가는 항상
  outbox 잡으로 커밋되고 `assessment_worker`가 비운다. 턴 응답에 `reaction`은 없다(finalize
  응답에는 있다).
  테스트는 `tests/support/assessment_drain.py`로 같은 프로세스에서 워커를 돌린다
  (`UidRunStore`는 다음 입력 전에 자동 드레인).
- 실행: `docker compose up -d postgres` → `RQC_DATABASE_URL=...` +
  `uv run alembic upgrade head` → API는 그대로, 워커는
  `uv run relationship-quest-assessment-worker`. DB 게이트 테스트는 marker `pg`이고
  `RQC_DATABASE_URL`이 없으면 skip한다(기본 스위트는 도커 없이 전부 통과).
- 이후: 스펙 §4 스트리밍은 08-26/27/28(`writer-plain-text`·`gemini-native-streaming`·
  `inline-sse-generation`)로 구현·배포됐고(api 역할 `GENERATION_EXECUTION_MODE=inline`),
  통화 지원과 회차 제거 마이그레이션이 더해졌다. 남은 것은
  `docs/superpowers/specs/2026-09-04-generation-pipeline-simplification-design.md`(generation
  워커·이중 실행 모드 제거, 미착수)이며 스펙 §12 "팀 합의 대기" 항목은 더 이상 유효하지
  않다. 알려진 제한은 작업일지 §5가 정본.

### Phase D — 챕터 2 live 승격 + 챕터 1 v5.3.0(r4) 전체 재검증 (2026-08-06 완료)

5개 항목 모두 수행했다. 정본은 `docs/evaluations/phase-d-ch1-v53-ch2-v02-live-20260806.md`.

1. ch1 v5.3.0 전체 14개 live: 14/14 outcome·Golden 일치, 중단 0 — persona r4는 ch1 거동을
   바꾸지 않음. v5.3.0이 현행 baseline.
2. `OPTION_SELECTED` wire(candidateId + userMessage grounding + 왕복 테스트) 선행 배선 후
   live에서 실증(assessor가 candidateId 실제 산출, beat 12/12 설계 일치).
3. ch2 Golden v0.2.0 재발급 후 smoke → 전체 12개 live 완주. outcome 9/12 — 이탈 3건 중
   hold_08·hold_10은 assessor v1 과대 credit의 systematic 클래스(2/2 재현), pass_06은
   호감 공개 변동의 확률적 클래스(retry PASS).
4. Langfuse mirror(first-date 3종 + ch1 r4 wire, label `split-runtime-r4`)·dataset 2종·score
   config 재발급, 전부 wire 왕복 검증.
5. `chapter_final_character_act`의 `ACCEPT` 세션 score 실기록 확인(API 재조회로 로컬 일치).

발견·수정한 시스템 결함 1건(P0b): ch1 튜닝 lexical guard가 ch2 정당 대사("같이 보는
공연… 받아들였나 봐요")를 차단해 fail_11이 중단 — ch2+에서는 미래 신호가 있는 초대만
차단하도록 `future_signal_required`를 추가하고 live 실패 대사를 회귀 fixture로 고정, retry
첫 시도 완주.

### hex 패키지·이름 정렬 (2026-08-16 A~E 완료)

`docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16이 정본.
포트는 application을 보지 않고(스냅샷은 domain), 이름은 역할을 말한다(`RunStore`,
`assessment_worker`, `adapters/outbound`, `Chapter*`), 결합형 Core는 `legacy/`, Langfuse
mirror는 `evaluation/observability/`. 경계는 `tests/architecture/test_hexagonal_boundaries.py`
(src import 방향)와 `tests/architecture/test_test_layers.py`(테스트 디렉터리별 허용 레이어)가
잠근다. **구 이름·껍데기 모듈은 전부 삭제됐다**(별칭 삭제 사이클, 실행일 2026-08-16).
재도입을 막던 부재·별칭 가드는 2026-09-10 테스트 정리에서 지웠다 — 다시 실패할 경로가 없고,
새 모듈이 생겨도 import 방향 규칙이 잡는다.

**평가 패키지 분리 (2026-08-17)**: `evaluation/`·`legacy/`는 uv workspace 멤버
`packages/relationship-quest-eval`(import `relationship_quest_eval`)로 나갔다. 루트 dev 그룹만
의존하므로 서빙 이미지(`--no-dev`)에는 없다. 규칙: 서빙 `tests/`는 eval을 import하지 않는다,
eval tests는 서빙을 import해도 된다. 정본은
`docs/superpowers/specs/2026-08-17-evaluation-package-split-design.md`, 옛→새 경로 대조는 그
§16. hex 경계 테스트는 20건(`test_application_holds_no_prompt_prose` 추가 — 프롬프트·코드
분리가 `application/`에 한글 프롬프트 라벨이 없음을 고정).

### 프롬프트·코드 분리 (2026-08-19 완료)

서빙 프롬프트 산문이 `domain/prompting/split.py`·`modular_frames.py`(코드)와
`data/split_prompt_bundles/`(콘텐츠)에 이중으로 흩어져 있고, 그마저 byte-일치 테스트로
서로를 고정하던 문제를 없앴다. 새 콘텐츠 kind `prompt_frame`(6챕터 공유 고정 산문)을
번들 스키마 v2의 `frameRevision`으로 묶고, r5 서빙 컴파일 경로에서 한국어 프롬프트 상수를
전부 제거했다(legacy r3/r4 컴파일 분기와 Langfuse mirror는 그대로 둠 — §2-8). 재발급은
`uv run python -m scripts.db_ops.content_release bump`로 체인화했고, 6챕터 wire가
byte-동일하다는 것을
`tests/domain/prompting/test_served_wire_snapshot.py` 스냅샷으로 상시 고정한다. 정본은
`docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`, 실행 계획은
`docs/superpowers/plans/2026-08-19-prompt-code-separation.md`, 작업일지는
`docs/evaluations/prompt-code-separation-implementation-20260819.md`, 협업자용 절차는
`docs/content/prompt-authoring-guide.md`다.

### legacy 프롬프트 컴파일 경로 이관 (2026-08-19 완료)

프롬프트·코드 분리 사이클이 §2-8에서 미뤄 둔 항목(legacy r3/r4 컴파일 분기와 Langfuse
mirror는 이동하지 않는다)을 이 후속 사이클이 처리했다. 서빙 `domain/prompting/`에
남아 있던 서빙 도달 불가 코드 두 층 — ① `split.py`의 r3/r4 flat persona 컴파일 갈래와
legacy 프롬프트 텍스트·상수, ② 결합형 PromptIR 파이프라인(`frames.py`·`builder.py`·
`compiler.py`의 legacy 절반·`policy.py`의 `BehaviorPolicyCompiler`·`models.py`의
`PromptBundle`/`PromptBuildInput`/`PromptIR`/`CompiledPrompt`·`local_registries.py`의
`LocalPromptRegistry`) — 를 전부
`packages/relationship-quest-eval/src/relationship_quest_eval/legacy/`로 이관했다.
`split.py`는 1932→1180줄로 줄어 `SplitPromptCompiler`가 완전한 r5 전용(`PersonaSpecV5`+
`ChapterRelationshipProfileSpec` 필수, flat persona는 `ValueError`)이 됐고, r3/r4 컴파일은
새 `LegacySplitPromptCompiler`(`PersonaSpecV5`면 서빙 컴파일러로 위임, flat persona면
이관된 legacy 본문)가 `SplitPromptCompilerPort`(신규, `ports/prompt_compiler.py`)를 통해
`ChapterModelPipeline`에 그대로 갈아끼워진다. `hash_messages`는 서빙 필수라 새
`hashing.py`로 분리해 남겼다. 서빙 wire byte-동일(`tests/domain/prompting/test_served_wire_snapshot.py`)·
legacy-r4 해시·PromptIR golden·Langfuse mirror byte 테스트 전부 불변 통과로 검증했다.
정본은 `docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md`, 실행
계획은 `docs/superpowers/plans/2026-08-19-legacy-prompting-extraction.md`, 작업일지는
`docs/evaluations/legacy-prompting-extraction-20260819.md`다.

### 다음 — 잔여 저작·리뷰 (assessor v2 승격 완료 후)

1. hold_10 재저작: readiness는 v2로 해결됐고, 호감 공개 여지를 여는 얕은 온기 턴 1~2개
   추가만 남음(hold_08에서 검증된 패턴). ch2 Golden v0.3.0 재발급 사이클에서 처리.
2. fail_11 blocker envelope: outcome은 불변이므로 `HOSTILITY_UNRESOLVED` 특정 요구를
   "적대 계열 1개 이상"으로 완화할지 저작 결정(같은 v0.3.0 사이클).
3. P1 사람 review: fail_11 초회의 후보 밖 작품 grounding 위반, pass_05/06의 호감 공개
   변동("몽글몽글" 미기록 사례) transcript 포함.
4. P2 반복(3회)에서 v2의 유효성 중단률(evidence 복사·actor 라벨 클래스)을 계측한다.

## 9. 알려진 제한과 함정

1. `FinalProposalRouter`는 false positive를 줄인 explicit Korean pattern v1이다. 생략·대명사·간접
   제안 recall은 아직 낮으며 Golden 없이 regex를 넓히지 않는다. 제품 turn 경로에서는 쓰이지
   않는다(terminal은 `/finalize`) — eval·레거시 명시 제안 경로 전용.
2. inline 일반 턴은 provider 평문 스트림을 `draft_delta` SSE로 그대로 relay하고, 검증·commit
   뒤 확정 텍스트를 `sentence`로 다시 보낸다(`draft_reset` = `FINAL_RECONCILIATION`). draft는
   DB에 쓰지 않고 TTS·video에도 쓰지 않는다 — 클라이언트는 draft를 잠정 표시로만 다룬다.
3. normal dialogue proactive-offer guard는 명백한 문장을 막는 방어선이지 완전한 semantic judge가
   아니다. Golden의 `character_proactive_offer_rate=0` 검증이 함께 필요하다. ch2+에서는
   미래 신호 조건부(`future_signal_required`)다 — 데이트 장면 자체의 "같이 봐요" 어휘를
   ch1 규칙으로 다시 조이면 P0b 오탐이 재발한다.
4. assessor가 비동기여도 final proposal 시에는 cutoff까지 반드시 기다려야 한다. timeout 때
   추정 state로 PASS시키면 안 된다.
5. final proposal 자체를 일반 assessment에 넣거나 긍정 delta로 readiness를 넘기면 안 된다.
6. deterministic PASS는 대사의 자연스러움을 증명하지 않는다. 사람 trace review가 필요하다.
7. 기존 v1~v4 dataset과 evaluation run은 실패 분석 근거이므로 삭제·덮어쓰기 금지다.
8. `.env`의 key를 로그·artifact·대화에 출력하지 않는다.
9. 저장소는 커밋 히스토리를 가진다. destructive Git 명령(`reset --hard`, force push, `clean -f`
   등)을 사용하지 않고, commit/push는 사용자가 명시적으로 요청할 때만 한다.
10. `SCORE_CATALOG_VERSION`을 올리면 안 된다. `_description()`이 카탈로그 버전을 설명 문자열에
    포함하고 `_assert_matches()`가 설명을 바이트 단위로 비교하는데 `sync()`에는 갱신 경로가 없다.
    버전을 올리는 순간 라이브 프로젝트의 기존 config가 전부 "description differs"로 거부된다.
    새 세대는 `HUMAN_RUBRIC_CATALOG_VERSION`처럼 별도 상수로 분리하고 기존 정의는 건드리지 않는다.
11. 사람 rubric은 1~5(`HUMAN_QUALITY_CONFIGS`)와 1~3(`HUMAN_TRIAGE_CONFIGS`) 두 세대가 공존한다.
    신규 리뷰는 1~3만 쓰고, 1~5 config는 과거 점수 보존용이므로 수정·삭제하지 않는다.
    두 스케일의 점수를 한 지표로 섞어 집계하지 않는다.
12. Langfuse Hobby 플랜은 **annotation queue를 프로젝트당 1개**만 허용하고, **큐 삭제·수정 API가
    없다**(생성·조회·항목 추가/삭제/할당만 존재). 챕터별·후보별로 큐를 나누는 설계는 현재 플랜에서
    불가능하며, 큐를 교체하려면 UI 삭제가 선행돼야 한다. 교체해도 이미 입력된 점수는 트레이스·세션에
    붙어 있어 보존된다.
13. 관측 변경(트레이스에 필드를 더하는 등)은 **과거 run에 소급 적용되지 않는다.** 그 관측에
    의존하는 리뷰·평가 워크플로를 과거 데이터에 붙이기 전에 실제로 보이는지 확인한다. 전사 리뷰의
    기본 단위가 세션인 이유가 이것이다 — 세션은 러너 변경과 무관하게 항상 모든 턴을 담는다.
14. judge 점수는 **세션 id로 조회되지 않는다.** Langfuse의 score 조회에서 `sessionId`는 세션
    객체에 붙은 점수만 돌려주는 subject 선택자이고 `traceId`와 상호 배타적이다. run의 judge
    점수는 `summary.json`의 `traceIds`를 먼저 확보해 traceId로 읽는다. score payload에는
    observation 이름이 없으므로 base/`.repair` 구분에는 observation 조회가 별도로 필요하다.
15. evaluator를 **같은 이름으로 다시 만들면 돌아가던 rule이 새 버전으로 자동 이동한다.** 옛
    버전에 rule을 pin할 수 없으므로 A/B는 이름을 나눠서(`-v1`/`-v2`) 한다.
16. **runtime 릴리스는 migrate → serve, 콘텐츠 릴리스는 backoffice review → promotion이다.** `alembic upgrade head`로
    `0001_initial_schema` baseline과 그 위 head `0014_lifecycle_commands`를 적용하고 Aggregate release를 확인한 뒤 API와 worker를
    시작한다. 현재 baseline의 `0008_run_voice_id` DB에는 C2 migration을 additive in-place
    upgrade로 적용해 기존 authoring/runtime 데이터를 보존한다. baseline 이전 legacy
    migration DB와 승인된 reset 절차만 reset 대상이며, 실제 reset·최초 promotion에는 환경 확인과
    별도 승인이 필요하다. 새 release는 카탈로그와 이후 새 run에만 적용되고 진행 중
    run은 `runtime.run_content_snapshots`의 version ID를 계속 쓴다.
    역할별 model-config revision은 애플리케이션의 generation policy가 소유하고 promotion 시
    Generation Profile에 materialize된다. 환경변수 hot override는 없으며, 변경은 새
    애플리케이션 릴리스로 재발행한 이후의 새 run부터 적용된다.
17. **이미 발행된 revision의 내용을 고치면 publish가 전체 중단한다.** 이것이 "versioned
    asset 제자리 수정 금지"의 기계적 강제다. 내용을 바꾸려면 새 revision을 만든다.
18. **PostgreSQL 테스트는 disposable `rqc_test_*` DB에서만 실행한다.** `scripts/postgres_gate.py`가
    local admin URL로 고유 DB를 만들고 URL 일치를 검증한 뒤 test 종료 시 drop한다. dev/stage나
    실제 발행 DB를 PG test fixture에 연결하지 않는다.
19. **`apps/poc-web`에는 vitest가 있다**(`package.json` `"test": "vitest run"`, `vitest ^4.1.10`).
    다만 `tsconfig.app.json`의 `*.test.ts` `exclude`와 "vitest가 devDependency에 없어"라는 주석은
    아직 옛 상태라 지워야 한다(`docs/tech-debt.md` B3). 프론트 게이트는 `npm run build`
    (`tsc -b && vite build`)이고 `npm test`는 CI에 아직 배선되지 않았다.
20. **번들 `assessorVocabulary`와 규칙표 번호는 어긋난다.** `"v2"` = `relationship-rules-v1`
    (8코드), `"v3"` = `relationship-rules-v2`(13코드). 파서가 짝을 강제한다
    (`RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY`). 규칙표를 고르는 유일한 입력은 pin
    문자열이며, 진행 중 run의 장부는 규칙 버전 혼합을 거절하므로 프로세스 전역 기본값을
    바꾸는 방식으로 어휘를 올리지 않는다. 평가 CLI(`_split_compiler_for`)는
    authoring manifest-selected 번들을 라벨만 바꿔 쓰므로 콘텐츠 승격 뒤 기본 `--assessor-vocabulary`로
    live를 돌리면 본문(13코드)과 스키마·validator(8코드)가 어긋난다. re-pin
    사이클(작업일지 §5) 전에는 `v3` + v3 mirror 라벨로만 돌린다. **번들
    `assessment.contract`는 reason code를 나열하지 않으며 `validate_tree`도 그 포함을
    검사하지 않는다**(2026-08-19 reasonSemantics 이동으로 철회 — 잠깐 존재했던 loader
    부분문자열 강제는 삭제됐다). 코드 목록의 정본은 규칙표에서 파생되는 near-output
    `[REASON_AXIS_MATRIX]` 하나이고, 공유 설명 산문은 `prompt_frame.assessment.
    reasonSemantics`다 — reason code를 추가할 때 손대는 곳은 규칙표와 (필요하면) frame이지
    챕터 번들 20개가 아니다.
21. **평가 코드는 Backoffice `eval-svc`가 소유한다.** `relationship_quest_chat.evaluation`/
    `.legacy`는 존재하지 않고 shim도 없다(hex alias-gone). chat의 `uv sync`,
    `uv run pytest -q`, `scripts/gate_all.sh`와 Docker image는 평가 distribution을 설치하거나
    실행하지 않는다. 서빙 `SplitPromptCompiler`는 r5 전용이며 flat persona를 넘기면
    `ValueError`다. 옛 Golden runner와 legacy compiler는 Backoffice의 비설치 archive에
    source commit과 hash를 고정해 보존하며, 재현에는 그 commit의 chat checkout이 필요하다.
22. **채널 TTS는 commit 이후 확정 segments만 발송한다**(inline 경로 `dispatch_voice`,
    `docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md` §9.4·§12). 2026-08-17
    결정이던 "스트림 중 문장 닫힘 즉시 발송"과 그에 딸린 "버려진 프리픽스가 그대로 재생되는
    수용한 결함"은 inline 전환으로 구조적으로 사라졌다. `RQC_TTS_DISPATCH_MODE`의
    `sentence`(기본)/`utterance`는 요청을 문장별 N개로 쪼개느냐 1개로 보내느냐만 다르다.
    첫 오디오는 어느 모드든 commit 뒤에 나간다. `audio` 이벤트는 "수락"이지 "재생됨"이 아니고,
    chat-svc는 유실 발화를 재전송하지 않는다.
23. **번들의 `assessment.contract`가 서빙 SSOT다 — 파이썬 렌더가 아니다(2026-08-19).**
    `_assessor_contract*`·`_LEGACY_SERVICE_CONTRACTS`·`SHOW_BEGINS_TURN_BLOCKS` 등
    legacy(r3/r4) 컴파일 분기와 Langfuse mirror 전용 상수는 더 이상 서빙
    `domain/prompting/split.py`에 없다 — 2026-08-19 legacy-prompting-extraction 사이클로
    `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/split_compiler.py`
    로 이관됐고, eval Langfuse mirror는 이제 거기서 읽는다. 이 상수들을 고쳐도 서빙 wire는
    바뀌지 않는다 — 서빙 대사·assessment 계약을 바꾸려면 `data/split_prompt_bundles/`와
    `data/prompt_frames/`의 새 revision을 저작한다. 옛
    `tests/test_published_assessor_vocabulary.py`가 강제하던 "번들 본문과 파이썬 렌더가
    byte-동일"이라는 반대 방향 제약은 삭제됐다(§5 참고).
24. **wire를 바꾸는 PR은 `uv run python scripts/freeze_served_wire.py` 재생성 diff를
    포함해야 한다.** `tests/domain/prompting/test_served_wire_snapshot.py`가 authoring manifest-selected 6챕터의 컴파일
    해시를 `tests/fixtures/prompt_hashes/served-wire.json`과 비교한다 — frame/번들
    문구든 컴파일러 리팩터든, wire가 실제로 바뀌면 이 스냅샷이 실패로 알려준다. fixture
    diff 없이 이 테스트가 통과했다면 wire가 안 바뀐 것이지 검증을 건너뛴 게 아니다.
25. **프롬프트 재발급은 `uv run python -m scripts.db_ops.content_release bump`로만 한다.**
    quest·selection manifest·
    chapter_definition을 손으로(직접 JSON 편집으로) 만들지 않는다 — 다음 revision 이름
    계산, "같은 quest는 1회만" 규칙, 동시 작업 충돌 감지(이미 존재하는 이름이면 중단)를
    사람이 손으로 재현하면 어긋나기 쉽다. 새 번들 revision 파일 저작까지는 협업자 몫이고,
    그 위 체인 재발급은 `bump`가 한다(가이드: `docs/content/prompt-authoring-guide.md`).
26. **FREE_CHAT은 gate/turn_limit/assessment의 부재로 표현한다 — 런타임에 `mode` 분기를
    넣지 않는다.** 판별자는 항상 계약의 값 부재(`gate is None`, `turn_limit is None`,
    번들 `assessment is None`)이고, `ChapterMode.FREE_CHAT`은 카탈로그 표시·의도 문서화용일
    뿐 서빙 분기 조건이 아니다. 새 배경 자산은 같은 `chapterId`를 공유하므로
    `load_chapter_assets`는 두 개 이상의 파일이 매치되면 ambiguity로 `ValueError`를
    raise한다 — 배경마다 다른 자산 revision을 authoring하려면 챕터 정의의
    `scene.backgrounds` 매핑만 늘리고, 파일명이 `chapterId`로 유일하게 조회되던 기존
    가정을 이 챕터에서는 쓸 수 없다. 통화 전사는 요약·길이 제한 없이 원문을 그대로
    누적하므로(carryover와 같은 정책) 통화가 길어질수록 프롬프트가 계속 자라난다 —
    compaction은 아직 없고 후속 과제다.
    **[추적] 통화 길이·프롬프트 증가 상한 없음** — 사용자가 무제한 턴을 명시적으로
    요구했으므로 서버 턴 상한을 두지 않는다. compaction·상한은 사용자 결정 대기이며,
    그때까지 provider 비용과 지연이 통화 길이와 이전 통화 수에 비례해 커진다.
27. **[확인] 영상통화 `chapterUid`는 api-svc 원장이 소유하는 canonical UID다.**
    박세라의 `a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10`을 포함한 활성 캐릭터 다섯 명의
    4번 `FREE_CHAT` UID는 platform 원장의 정식 UID다. chat-svc는 UID를 발급하지 않고
    quest binding으로 소비한다. 발행은 backoffice validation/review/promotion을 우회하지 않으며,
    발행 전 `scripts/verify_platform_uid_alignment.py`로 활성 퀘스트의 1~4번
    `(number, chapterUid)`가 platform seed와 일치하는지 검증한다.

## 10. 작업 규칙

- PRD가 SSOT이고 SDD는 PRD에서 파생된다.
- versioned persona, prompt, model config, dataset과 rule set을 제자리 수정하지 않는다.
- prompt/model A/B는 한 번에 한 변수를 바꾼다.
- live provider 호출 전에 dry-run과 call budget을 확인한다.
- Golden은 exact character dialogue 대본이 아니라 동일 user input·intent와 기대 의미 envelope다.
- 사용자는 strict blind review를 요구하지 않는다. Langfuse에서 prompt version을 알고 transcript를
  읽고 기록해도 된다.
- 넓은 MVP보다 단일 챕터 핵심 실패 원인을 먼저 좁혀 검증한다.
- 커밋 메시지는 아래 템플릿을 따른다(`.gitmessage`에도 같은 내용이 있다).

```text
<type>(<scope>): <50자 이내 요약, 명령형, 마침표 없음>

[왜]
이 변경이 필요한 이유 / 기존 동작의 문제점

[무엇을]
- 핵심 변경 사항 1
- 핵심 변경 사항 2

[영향]
API 변경, 마이그레이션 필요 여부, 사이드 이펙트

Refs: #123
```

  `[왜]`가 이 템플릿의 핵심이다. 무엇을 바꿨는지는 diff가 말해주지만 왜 바꿨는지는
  커밋 메시지에만 남는다. 이 저장소는 관측으로 판단을 뒤집는 일이 잦아서, 그 근거가
  사라지면 다음 작업자가 같은 결정을 다시 저울질하게 된다. `Refs:`는 이슈 트래커를
  쓰지 않는 동안 생략한다 — 없는 번호를 적지 않는다.

## 11. 문서 읽기 순서

1. `CLAUDE.md`
2. `docs/superpowers/specs/README.md` — 결정 인덱스. 어느 설계 정본이 `current`이고 무엇이
   무엇에 대체됐는지
3. `docs/product/relationship-quest-character-chat-prd.md`
4. `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`(2026-08-27 이전
   모델 — §1-19; 정산·턴 예산은 인덱스의 `current` 문서 우선)
5. `docs/specs/core-development-sdd-index.md`
6. `docs/specs/02-core-reason-magnitude-evidence-ledger-sdd-v1.md`
7. `docs/evaluations/README.md` — Backoffice 평가 문서·archive 이동 색인
8. `README.md`

작업 재개 시 먼저 실행한다.

```bash
git status --short
scripts/gate_all.sh          # 서빙 레인
# 평가는 Backoffice eval-svc의 독립 gate에서 검증한다.
```
