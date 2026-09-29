# chat-svc 설계 결정 인덱스

이 디렉터리의 설계 정본(`*-design.md`)이 chat-svc의 결정 기록(ADR) 역할을 한다. 한 문서가 한 줄이다.
줄을 읽고 펼칠 문서를 고른다. 각 줄은 **현재 상태**와 **번복 관계**를 말하고, 근거 인용은 문서 본문에 둔다.
감사 기준일은 2026-09-07이다(코드·`data/`·마이그레이션 실측 대조).

## 상태 어휘

- `current` — 현행 정본. 코드와 일치한다.
- `implemented` — 구현 완료. 여전히 정본이나 문서 헤더가 "구현 전/DRAFT"로 남아 있을 수 있다(헤더는 고치지 않는다).
- `superseded by <파일>` — 후행 문서가 이 결정을 대체했다. 본문은 역사 기록.
- `partially superseded by <파일>` — 메커니즘은 살아 있고 일부 결정만 뒤집혔다. 괄호에 살아남은 부분을 적는다.
- `abandoned` — 선언만 있고 집행이 없거나(계획 0%), 철회됐다. `superseded`로 적으면 현행을 오판하므로 구분한다.
- `held` — 승인됐으나 구현 보류.
- `open` — 어느 문서도 결론을 내지 않았다. 결정 필요.

## 번복 규칙

1. 후행 스펙은 뒤집는 선행 스펙을 **파일명으로** 지목한다. "현행 동작"만 서술하고 선행을 부르지 않으면 번복이 기록되지 않는다.
2. 선행 스펙 머리말에 `- 대체됨(...): → <후행 파일>` 한 줄을 붙인다. 본문은 한 글자도 고치지 않는다.
3. 본문에 "YYYY-MM-DD 개정" 절이나 주석을 끼워 넣지 않는다. 개정은 새 문서다. (제자리 개정 4건 — 08-17 tts, 08-19 prompt-code §3.3, 08-28 09-03 주석, 09-03 park-sera §2.10 — 이 추적을 가장 어렵게 만들었다.)
4. 스펙 밖(`docs/evaluations/`, `docs/agents/current-state.md`, `docs/deployment/`)에서만 번복이 일어났다면 이 인덱스 말미 절에 한 줄 남긴다.

## 결정 목록 (날짜순)

- [2026-09-28 페르소나 저작 구조와 persona v6](../../character-authoring/persona-decision-model-v1.md) — **implemented, 미발행**. 일곱 저작 항목을 여덟 칸 `character-persona-v6`(항목 id·loop 없음)과 frame `personaSectionsV6`로 담는다. ko 다섯 명은 작업 트리에서 v6·frame v40이며 en·ja는 v5다. "persona는 v5만 서빙" 전제를 대체한다. 근거: 가설 보드 K59·K60, `outputs/persona-v6-20260928/report.md`.

- [2026-09-20 매 캐릭터 응답 뒤 추천 답변](2026-09-20-opening-reply-suggestions-design.md) — **current**. chat-svc 생성·저장, api-svc 소유권 확인, 클라이언트 입력창 선택. 기본 비활성화이며 실측 품질 평가는 별도다.

- [2026-08-05 ch2 Runtime 구현 설계 — 일반화 리팩토링 + persona 재구조화](2026-08-05-ch2-runtime-generalization-design.md) — **partially superseded by** `2026-08-09-poc-live-play-r5-carryover-design.md` (persona "전 챕터 r4" → r5 고정). `ChapterContract`/게이트 표 인터프리터·라우터 레지스트리는 implemented(SDD 07).
- [2026-08-05 챕터 2·3 Golden 시나리오 저작 설계](2026-08-05-chapter-2-3-golden-scenarios-design.md) — **partially superseded by** `2026-08-07-chapter-3-yajang-golden-redesign-design.md` (ch3 dataset v0.1.0 저녁 산책 → v0.2.0 야장). ch2 dataset·12개 구성은 implemented.
- [2026-08-05 챕터 2·3 Settlement 계약 확정 — PRD v0.18 개정](2026-08-05-chapter-2-3-settlement-contracts-design.md) — **superseded by** `2026-08-07-chapter-3-yajang-golden-redesign-design.md`(ch3 장면), `2026-08-21-binary-chapter-outcome-design.md`(PASS/HOLD/FAIL → PASS/FAIL), `2026-08-27-settlement-only-finalize-design.md`(15턴 → 10턴), `2026-08-27-pdf-canonical-five-character-pack-design.md`(ch3 5/3+필수 reason·prerequisite → 전 챕터 4/2, prerequisite 없음). 7-슬롯 골격만 생존.
- [2026-08-05 Meaningful Turn 정의 확정 — PRD v0.17 개정](2026-08-05-meaningful-turn-definition-design.md) — **current**. `meaningful = has_evidence` 엔진 파생 정의가 코드 현행(`domain/relationship/engine.py`). `2026-08-22-…-evidence-redesign-design.md`가 대체를 선언했으나 미착수(아래 open).
- [2026-08-07 챕터 3 Golden 재설계 — 야장 술자리 고백](2026-08-07-chapter-3-yajang-golden-redesign-design.md) — **current**. 저녁 산책 테마를 명시적으로 대체한 모범 선언. 야장 테마는 5인 팩의 ch3으로 이어진다.
- [2026-08-07 LLM-as-a-judge — persona consistency와 response grounding](2026-08-07-llm-judge-persona-grounding-design.md) — **implemented**(헤더는 "미구현"). `data/evaluators/`에 judge v1/v2 + 문서에 없던 response-contract-judge까지 존재, `judge_report.py` 구현.
- [2026-08-09 POC 실배선 — r5 라이브 플레이 + 성공 세션 carryover](2026-08-09-poc-live-play-r5-carryover-design.md) — **partially superseded** (carryover 메커니즘 `successful-chapter-transcript-v1`은 current). 뒤집힌 것: "기본은 기억 없는 독립 플레이" → 자동 predecessor(스펙 없음, 구 `CLAUDE.md` §1-13 → 현행 `docs/agents/current-state.md`), "in-memory 재시작 시 소멸" → DB 영속화(`plans/2026-08-12-chat-db-persistence.md`), 한서윤 r5 → 5인 팩.
- [2026-08-10 Assessor v3 — 기류 어휘 + 사유-축 매트릭스 리밸런싱](2026-08-10-assessor-v3-reason-axis-rebalance-design.md) — **implemented**. 후보 5종 정의·검증. 서빙 승격은 `2026-08-16-assessor-vocab-13-promotion-design.md`.
- [2026-08-10 llm service 프로덕션 부착 아키텍처 설계](2026-08-10-llm-service-production-architecture-design.md) — **partially superseded**. §5 스키마·§11 1~3단계(영속화·멱등·outbox)는 implemented. §4 스트리밍은 헤더의 "합의 전 착수 금지"가 해제된 기록 없이 `2026-08-14-chat-svc-async-turn-output-design.md`·`2026-08-26-…`·`2026-08-27-gemini-native-…`·`2026-08-28-inline-sse-…`로 전부 구현됨. PASS/HOLD/FAIL → `2026-08-21-binary-…`, 15턴 → `2026-08-27-settlement-only-…`, "조합 모듈"(§11-5)은 abandoned.
- [2026-08-11 Writer r5-v2 — 구어체 규범 + 사용자 이름 주입](2026-08-11-writer-spoken-register-username-design.md) — **superseded by** `2026-09-05-natural-character-dialogue-design.md`. 규범(예시 문장 금지·길이 목표 미고정)은 동일, 소유 위치가 코드 프롬프트 상수 → 번들 `writerRegister=v3`/frame으로 이동.
- [2026-08-12 콘텐츠 정의 DB 서빙 설계](2026-08-12-content-definitions-db-serving-design.md) — **superseded by** `2026-08-13-content-schema-v2-design.md` → `2026-09-01-aggregate-content-storage-cutover-design.md`. `content_definitions` 테이블은 더 이상 없다. publish/verify 발행 규율만 09-01에 승계. 구 `CLAUDE.md` §2가 이 문서를 "콘텐츠 정의 설계 정본"으로 지목한 적 있다(2026-09-18 CLAUDE.md 개편으로 소멸).
- [2026-08-13 콘텐츠 저장소·런 pin 스키마 v2](2026-08-13-content-schema-v2-design.md) — **superseded by** `2026-09-01-aggregate-content-storage-cutover-design.md` (09-01은 이 문서를 지목하지 않았다). `content_kinds`·`content_releases`·`run_content_pins`·`run_generation_pins` 전부 제거, §11에서 기각한 kind별 분해가 채택됨.
- [2026-08-14 chat-svc 비동기 턴 출력 오케스트레이션](2026-08-14-chat-svc-async-turn-output-design.md) — **superseded by** `2026-08-28-inline-sse-generation-design.md`(202+`GET /events` 단일 수송 → 인라인 POST SSE), `2026-09-04-generation-pipeline-simplification-design.md`(5상태 기계·presentation 단계·`presentation_jobs`/`turn_outputs` 제거). `GET /events`는 복구용으로만 생존.
- [2026-08-14 generation-worker 동시 job 처리](2026-08-14-generation-worker-concurrent-jobs-design.md) — **superseded by** `2026-08-28-inline-sse-generation-design.md`("API가 LLM 스트림을 열지 않는다" 뒤집힘), `2026-09-04-generation-pipeline-simplification-design.md`(worker 제거 결정, 미구현 — 코드·`pyproject` 엔트리·runbook에 잔존).
- [2026-08-14 로컬 Live LLM 테스트 프록시](2026-08-14-local-live-test-proxy-design.md) — **implemented**. 예시 경로는 `2026-08-31-…uid-…` 이전 슬러그 기준.
- [2026-08-14 Swagger operation descriptions](2026-08-14-swagger-operation-descriptions-design.md) — **implemented**. 대상 파일은 hex 정렬 후 `adapters/http/app.py`(문서는 `poc_api/app.py`).
- [2026-08-15 application 협업 객체 분리](2026-08-15-application-collaborator-split-design.md) — **implemented**(헤더는 DRAFT). `RunHandle`·`collaborators.py` 존재.
- [2026-08-15 application 서비스 직접 테스트](2026-08-15-application-service-tests-design.md) — **implemented**(헤더는 DRAFT). `application/assembly.py` 존재.
- [2026-08-15 챕터 시작 고정 오프닝 대사](2026-08-15-chapter-opening-line-design.md) — **superseded by** `2026-08-29-generated-session-opening-design.md` → 현행 authored opening(스펙 없음, `docs/deployment/chat-svc-internal-api.md`). 고정 문구는 결정론적 fallback으로만 생존.
- [2026-08-15 캐릭터 팩·단건 카탈로그·왕다경 전용 챕터](2026-08-15-character-pack-catalog-design.md) — **partially superseded by** `2026-08-27-pdf-canonical-five-character-pack-design.md`(왕다경·한서윤 → 5인, 15턴 → 10턴, terminal action → settlement-only), `2026-09-03-park-sera-free-video-call-design.md`·`2026-09-04-active-character-r5-reauthoring-design.md`("정확히 3챕터" → 3 + FREE_CHAT). 단건 카탈로그 API·`chapterId` 유일성은 current.
- [2026-08-15 chat-svc 헥사고날 애플리케이션 경계](2026-08-15-hexagonal-application-boundary-design.md) — **current**. 계층 화살표·아키텍처 테스트.
- [2026-08-15 chat-svc 헥사고날 패키지·이름 정렬](2026-08-15-hexagonal-package-alignment-design.md) — **implemented**. §16 패키지 표는 `2026-08-17-evaluation-package-split-design.md`가 명시 개정(모범 선언).
- [2026-08-15 HTTP 예외 시스템](2026-08-15-http-exception-system-design.md) — **implemented**. 중앙 매핑 표 하나.
- [2026-08-15 구 콘텐츠 경로 퇴역](2026-08-15-legacy-content-path-retirement-design.md) — **current**. 파이썬 폴백·`chapter_asset` pointer 퇴역, pin 없는 재수화 실패.
- [2026-08-15 공개 generation 계약 정합](2026-08-15-public-generation-contract-align-design.md) — **partially superseded by** `2026-08-26-postgres-notify-draft-delta-streaming-design.md`·`2026-08-28-inline-sse-generation-design.md`("한 가지 수송, POST SSE 삭제" → POST SSE가 정상 경로). 공개 상태 3종·`clientMessageId` 필수·이벤트 집합은 current. `platform-api-chat-contract.md`는 이 문서 지시대로 POST-SSE를 지운 상태.
- [2026-08-16 Assessor 사유 어휘 13종 승격](2026-08-16-assessor-vocab-13-promotion-design.md) — **partially superseded by** `2026-09-14-affinity-score-evidence-vocab-v3-design.md`(2026-09-15 Phase A 발행: 활성 15챕터가 `assessorVocabulary v4` = `relationship-rules-v3` 22코드). 13코드 정의 자체는 v3 안에 바이트 동일하게 살아 있고, 그 13코드를 pin한 이전 run과 아카이브 계약은 `relationship-rules-v2`를 그대로 탄다. `2026-08-22-…-evidence-redesign-design.md`의 "13코드 교체"는 끝내 착수되지 않았다 — 어휘를 실제로 넓힌 문서는 09-14다.
- [2026-08-17 평가 하네스 패키지 분리](2026-08-17-evaluation-package-split-design.md) — **current**. `packages/relationship-quest-eval` workspace.
- [2026-08-17 chat-svc → tts-svc 음성 채널 발송](2026-08-17-tts-voice-channel-dispatch-design.md) — **partially superseded by** `2026-08-28-inline-sse-generation-design.md` §9.4·§12 ("스트림 중 문장 닫힘 즉시 발송, 프리픽스 재생은 수용한 결함" → draft는 TTS에 쓰지 않고 커밋 후 발송; `sentence` 모드 의미가 바뀜). `RQC_TTS_DISPATCH_MODE`는 current. 음성 선택 wire(`character_id`·`user_id` → voice-service 쪽 매핑·오버라이드)는 `voice_id` 직접 지정으로 대체됨 — 현행 wire는 `docs/deployment/chat-svc-outbound-internal-api.md`, 연결 정본은 api-svc `character.voice_id`(ADR-0018). 구 `CLAUDE.md` §9-22가 옛 결정을 진술했었다(2026-09-18 개편으로 소멸). 본문에 08-18 제자리 개정 2회.
- [2026-08-19 chat-svc admin API](2026-08-19-chat-svc-admin-api-design.md) — **abandoned** → `2026-08-24-character-pack-admin-control-plane-design.md`. 운영 조치 6개 엔드포인트·`runtime.admin_actions`·migration 0012는 만들어지지 않았다. 08-24가 "the earlier operational Admin proposal"로만 지칭.
- [2026-08-19 콘텐츠 문서 vs 관계형 정규화 — 결정 스펙](2026-08-19-content-document-vs-relational-design.md) — **superseded by** `2026-09-01-aggregate-content-storage-cutover-design.md` §14(명시). "서빙 본문은 불변 `(kind, revision, content TEXT)` 문서, 이 아키텍처는 잠긴다" → 3 Aggregate로 분해. reason 3직무(장부·규칙표·frame) 원칙은 생존.
- [2026-08-19 legacy 프롬프트 컴파일 경로 이관](2026-08-19-legacy-prompting-extraction-design.md) — **current**. `domain/prompting`은 r5 전용.
- [2026-08-19 프롬프트·코드 분리 — prompt_frame kind](2026-08-19-prompt-code-separation-design.md) — **implemented**(헤더는 "구현 대기"). §3.3은 09-02 제자리 개정(`characterContext` 블록 → frame v10). 그 블록의 revision 헤더는 `2026-09-03-assembled-prompt-omits-content-revision.md`가 제거(지목 없음).
- [2026-08-21 Backend PostgreSQL Reset and CI](2026-08-21-backend-postgres-reset-and-ci-design.md) — **implemented**. reset-only 정책·격리 테스트 DB. 지목한 head `0013`은 `2026-09-01-…cutover` baseline 재작성으로 소멸(현행 head `0007_authoring_workspace`).
- [2026-08-21 Binary Chapter Outcome](2026-08-21-binary-chapter-outcome-design.md) — **current**. `ChapterOutcome = PASS | FAIL`. SDD 05/06, `chat-svc-internal-api.md`, `platform-api-chat-contract.md`가 아직 HOLD를 진술(낡음 — CLAUDE.md는 2026-09-18 개편으로 현행화).
- [2026-08-22 Research-Grounded Relationship Evidence Redesign](2026-08-22-research-grounded-relationship-evidence-redesign-design.md) — **open**(계속/중단 미결). 14-reason `relationship-rules-v3`·`turn-assessment-v2` 선언, 구현 계획 79항목 중 0 완료, 코드·`data/` 0건. 현행은 `2026-08-16-…` 13코드.
- [2026-08-23 Terminal Expression Policy v2](2026-08-23-terminal-expression-policy-v2-design.md) — **partially superseded by** `2026-08-27-settlement-only-finalize-design.md` (제품 `/finalize` 경로에서 final writer 호출 제거 → 이 정책과 Wang 33케이스 게이트는 레거시 명시 제안 경로에만 유효). `chapter-relationship-profile-v2` 스키마 자체는 implemented.
- [2026-08-24 Assessment Lease Fencing](2026-08-24-assessment-lease-fencing-design.md) — **current**. `claim_version`. `2026-08-29-assessment-worker-concurrency-design.md` §3.2가 명시 보존.
- [2026-08-24 Character Pack Admin Control Plane](2026-08-24-character-pack-admin-control-plane-design.md) — **partially superseded by** `2026-08-30-admin-control-plane-extraction-design.md`. 검증·독립 승인·expected-head 발행 규율은 유지하고 실행 주체는 backoffice로 이관했다. 현행 계약은 `docs/deployment/chat-svc-admin-content-api.md`와 `docs/runbooks/agent-character-onboarding.md`다.
- [2026-08-24 Character Pack v1 / Content Release P0](2026-08-24-character-pack-release-contract-design.md) — **partially superseded by** `2026-09-03-park-sera-free-video-call-design.md`·`2026-09-04-active-character-r5-reauthoring-design.md` (§12 "4번째 챕터는 비목표" 해제). 현행 backoffice 저작 검증은 고정 3+1이 아니라 api-svc UID 원장 편성을 따르고, 3+1은 기본 생성 템플릿으로만 유지한다(`docs/runbooks/agent-character-onboarding.md`).
- [2026-08-24 Track A: text/API limited-beta readiness](2026-08-24-limited-beta-readiness-track-a-design.md) — **implemented**(헤더는 not started). `application/safety.py`·`operations/`·증거 문서 존재.
- [2026-08-24 Research-Grounded Persona/Writer Standard](2026-08-24-research-grounded-persona-writer-standard-design.md) — **implemented**. 산출물 `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`. Final Character Brief 실패 실험이 09-05의 근거.
- [2026-08-25 Public Deployment Documentation Site](2026-08-25-public-deployment-docs-site-design.md) — **open**(계속/폐기 미결). `apps/deploy-docs` 부재.
- [2026-08-26 PostgreSQL NOTIFY Draft Delta Streaming (PR2)](2026-08-26-postgres-notify-draft-delta-streaming-design.md) — **superseded by** `2026-08-28-inline-sse-generation-design.md` 결정 1(inline 모드는 NOTIFY 미사용; 08-28은 이 경로를 08-27 gemini 문서에 오귀속). 구현은 됐고 worker 롤백 모드에서만 기동. 은퇴 선언 없음(아래 open).
- [2026-08-26 Writer Plain-Text Output](2026-08-26-writer-plain-text-design.md) — **current**. `character-dialogue-text-v1`.
- [2026-08-27 chat-svc 확장형 실시간 아키텍처 목표](2026-08-27-chat-svc-scalable-realtime-target-design.md) — **held**. `2026-08-28-inline-sse-…` §2·§20이 "1단계, 목표 유효"로 유예를 명시.
- [2026-08-27 Gemini Native Dialogue Streaming](2026-08-27-gemini-native-streaming-design.md) — **partially superseded by** `2026-08-28-inline-sse-generation-design.md` (§5 `DraftDeltaEmitter → NOTIFY → hub` 홉 미사용). native `streamGenerateContent` 전환 자체는 implemented.
- [2026-08-27 PDF 정본 5인 캐릭터 팩](2026-08-27-pdf-canonical-five-character-pack-design.md) — **current**. 활성 5인(한서윤·왕다경 RETIRED), 10턴, settlement-only, 전 챕터 4/2·prerequisite 없음. 슬러그 `chat_character_id` 연결은 `2026-08-31-…uid-…`가 대체. 구 `CLAUDE.md` §1-1·§1-6~8·§1-16·§3이 옛 모델을 진술했었다(2026-09-18 개편으로 소멸).
- [2026-08-27 Settlement-Only Finalize and Ten-Turn Chapters](2026-08-27-settlement-only-finalize-design.md) — **current**. `CHAPTER_TURN_LIMIT = 10`, `/finalize`는 final 대사 생성·발송 없음. 선행 목록 없이 08-10·08-23·SDD 06·구 `CLAUDE.md` §1-9~12를 뒤집음.
- [2026-08-28 일반 대화 인라인 SSE 생성 1단계](2026-08-28-inline-sse-generation-design.md) — **partially superseded by** `2026-09-04-generation-pipeline-simplification-design.md` (결정 9·§19 "worker 경로 롤백용 존치" → worker·이중 실행 모드 제거). 인라인 SSE 자체는 운영 배포(`GENERATION_EXECUTION_MODE=inline`). 본문에 09-03 사후 주석 2개.
- [2026-08-29 Assessment Worker 프로세스 내 동시성](2026-08-29-assessment-worker-concurrency-design.md) — **held**. `RQC_WORKER_MAX_CONCURRENCY` 코드 없음.
- [2026-08-29 세션 시작 캐릭터 오프닝 생성](2026-08-29-generated-session-opening-design.md) — **superseded by** 현행 authored opening(스펙 없음 — `docs/deployment/chat-svc-internal-api.md`가 유일한 정본). 플래그 `RQC_GENERATED_SESSION_OPENING_ENABLED` 폐지, 첫 마디 정본은 챕터 콘텐츠 `opening{text,audioRef}`, 음성 참조는 voice-svc 자산 UUID, migration `0017`은 baseline 재작성으로 소멸. `opening:stream` 엔드포인트는 생존.
- [2026-08-30 Admin 제어 평면 분리](2026-08-30-admin-control-plane-extraction-design.md) — **superseded by** backoffice `docs/superpowers/specs/2026-09-05-chat-authoring-control-plane-design.md`(다른 저장소; 구현 완료). 별도 저장소·내부 publish API 대신 backoffice가 chat RDS에 직접 접속한다. chat-svc Admin 실행 코드·배포 역할·publisher entrypoint는 퇴역했고 DB 스키마·migration 소유권은 chat-svc에 남는다. api-svc가 UID 원장의 정본이며 backoffice는 관리·동기화와 저작·승인을 담당한다(`docs/deployment/chat-svc-admin-content-api.md`).
- [2026-08-31 캐릭터·챕터 UID 단일 정본 전환](2026-08-31-character-chapter-uid-canonical-identity-design.md) — **partially superseded by** `2026-09-01-aggregate-content-storage-cutover-design.md` §10(`400 CHAPTER_NOT_IN_CHARACTER` → `404`). UID 정본·슬러그 비권위·콜드 전환은 implemented.
- [2026-09-01 chat-svc Aggregate 중심 콘텐츠 저장 구조 전환](2026-09-01-aggregate-content-storage-cutover-design.md) — **current**(콘텐츠 저장 정본). `character_versions`/`chapter_versions`/`generation_profile_versions` + `run_content_snapshots`, baseline `0001_initial_schema`. 08-19·`chat-svc-schema.md`를 명시 대체, 08-13은 무언 대체.
- [2026-09-03 Assembled Prompt Omits Content Revision](2026-09-03-assembled-prompt-omits-content-revision.md) — **implemented**. frame v12.
- [2026-09-03 박세라 연인 단계 자율 영상통화(FREE_CHAT)](2026-09-03-park-sera-free-video-call-design.md) — **implemented**. §2.10이 §3.5(frame v13)·§5.4(`FREE_CHAT_ENDED`)를 자기 폐기.
- [2026-09-04 활성 캐릭터 박세라 r5 재저작과 FREE_CHAT 온보딩 정비](2026-09-04-active-character-r5-reauthoring-design.md) — **partially superseded by** backoffice `docs/superpowers/specs/2026-09-04-free-chat-ledger-cutover-design.md`(다른 저장소; 3슬롯 동기화 절차 폐기). 이 저장소에서 선행 헤더가 갱신된 유일한 선례.
- [2026-09-04 Chat-svc CI Sustainability](2026-09-04-chat-svc-ci-sustainability-design.md) — **current**(진행 중). Change 1·3 흔적 있음, Change 2 `scripts/gate_contracts.sh` 미확인.
- [2026-09-04 인라인 생성 파이프라인 단일화 및 결과 동기화](2026-09-04-generation-pipeline-simplification-design.md) — **current**(승인, 미구현). worker·이중 모드·presentation 테이블 제거. NOTIFY 경로 언급 없음(아래 open).
- [2026-09-05 Natural character dialogue: implementation contract](2026-09-05-natural-character-dialogue-design.md) — **current**. `writerRegister=v3`, 고정 예시 금지, "추가 런타임 호출 금지".
- [2026-09-07 Selective spoken dialogue](2026-09-07-selective-spoken-dialogue-design.md) — **abandoned**(발행 당일 철회). frame v25 `writer.speechEdit` 문장 선택 후처리 → 커밋 `a6a066de`가 v26 단일 호출로 복원. 기록은 `docs/evaluations/2026-09-07-single-call-speech-acts.md`뿐. 본문의 "frame v25 → active pointers" 주장은 사실과 다름(활성은 v26). 09-05의 "추가 호출 금지"와의 충돌도 미인지.
- [2026-09-14 공략도 단일 진행도 · 관계 근거 어휘 v3](2026-09-14-affinity-score-evidence-vocab-v3-design.md) — **implemented**(Phase A, 2026-09-15). 구현 계약은 `docs/specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md`, 계획은 `docs/superpowers/plans/2026-09-15-affinity-progression-phase-a.md`. Phase A가 실은 것: 공략도 누적기 `AffinityLedger`(`affinity-rules-v1`), `GateTable.affinity`와 점수 기반 정산 readiness, 어휘 22종(`relationship-rules-v3`)과 assessor 스키마 `turn-assessment-v2`, frame v30, 활성 15챕터 발행(챕터 기본 가중치 × 캐릭터 계수 1.0, 목표 50/50/55), run·정산 DTO의 `affinity` 블록. 앞서 §10.1 assessor 캐릭터 문맥 제거(`assessment.contextMode`, frame v29, 20챕터 재발급)와 §10.2 OpenAI 호환 어댑터 system 블록 병합(`adapters/llm/chat_messages.py`; 그 전까지 assessor·최종 대사 writer는 마지막 system 블록만 받고 있었다)이 먼저 들어갔다. 아직 아닌 것: §10.3 병렬 assessor와 턴 칩의 턴 응답 전달(Phase B), 캐릭터 계수·api-svc 원장 교체·앱 게이지(Phase C), 골든 v6.0.0 재고정과 `metric_catalog_version`·`settlement_rule_set_version` 상향. 통과 게이트 4/2(`2026-08-27-pdf-canonical-five-character-pack-design.md`) → 공략도 점수 게이트, 어휘 13종(`2026-08-16-assessor-vocab-13-promotion-design.md`) → 22종. 네 축은 내부 유지. 08-22 evidence 재설계 open 항목을 이 문서로 닫는다.

- [2026-09-19 콘텐츠 locale 배선 — 유저 국적 선택과 EN 프롬프트 로딩](2026-09-19-content-locale-wiring-design.md) — **partially superseded by** `2026-09-21-content-locale-redesign-design.md`(§5 M2 "persona·bundle만 갈아낀다" → 트리 전체 locale별 revision + 구조 동일성 게이트). M1 배선은 current: membership 키에 `locale` 포함(migration `0025_release_chapter_locale`), 토큰 문법 `^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$`, 발행 여부 판정은 콘텐츠 존재로만, 캐릭터 단위 완전성 게이트, HTTP `locale` 계약.
- [2026-09-21 콘텐츠 언어 재설계 — 언어 설정 위치, 도메인 분리 여부, 저장 모델, 로딩 체인](2026-09-21-content-locale-redesign-design.md) — **implemented**(chat-svc, 2026-09-22; 앱 설정 UI·api-svc 설정 저장·일본어 저작은 후속). 언어는 api-svc 유저 프로필 → run pin, 도메인 분리 없음(리전은 직교 축), quest→chapter→persona→profile→bundle→frame 트리를 locale별 revision으로 두고 rule set·model config만 공유, 구조 동일성 게이트, pointer manifest v2 `(kind, key, locale)`, speech level enum 중립화(`POLITE`/`CASUAL`), 카탈로그 `availableLocales`, 폴백 없음, 캐릭터 locale membership을 위한 migration `0027_release_character_locale`. assessor 지시문은 현행 한국어 유지(영어화는 후속). 추천 답변 locale만 아래 open으로 남는다.

## 미결 (open) — 결정 필요

- **NOTIFY draft 경로 은퇴 주체가 없다.** `2026-08-26-…`가 도입, `2026-08-28-…` 결정 1이 inline 미사용·롤백용 존치, `2026-09-04-…`가 worker 모드를 제거하면서 NOTIFY 언급 0회. `adapters/draft_stream/postgres.py`와 `adapters/http/app.py`의 WORKER 조건부 hub 기동이 잔존. 09-04 구현 시 함께 지울지 별도 선언할지 결정 필요.
- ~~**08-22 14코드 어휘 계속/중단.**~~ 닫힘(2026-09-15). 2026-09-14 문서가 대체를 선언했고(축 재설계 대신 표시·판정 층 추가) 08-22 머리말에 `대체됨` 한 줄이 붙었다. 어휘는 09-14의 22종으로 갔다.
- **08-25 배포 문서 사이트 계속/폐기.** `apps/deploy-docs` 부재. 문서가 미구현인지 폐기인지 말하지 않는다.
- **09-21 추천 답변 locale.** ~~(1) assessor 지시문 언어~~ 닫힘(2026-09-21, 현행 한국어 지시문을 모든 locale에 그대로 복사. 영어화는 별도 후속 릴리스). (2) 09-20 추천 답변을 locale 자산으로 편입할지. ~~(3) speech level enum 중립화 시점~~ 닫힘(2026-09-22, ko·en 새 revision으로 반영; 기존 pinned 출력 보존).

## 스펙 밖에서만 기록된 번복

- **통화 이어하기(api-svc 소유)**: api-svc `docs/superpowers/specs/2026-09-22-resumable-call-design.md`. 이탈한 통화는 finalize·포기 전까지 같은 call_id·같은 run으로 이어진다. chat-svc의 "접속은 늘 새 run" 세션 규칙은 그대로이고 코드 변경 없음 — api-svc가 열린 통화 동안 묶인 run을 재사용한다. 이 저장소에는 스펙 없음.
- **오프닝 소유권**: 08-15 고정 → 08-29 생성 → 현행 authored opening(챕터 콘텐츠 + voice-svc 자산 UUID `audioRef`; api-svc가 voice-svc를 통해 URL을 조회). 옛 상대 경로는 runtime에서 음성 없음으로 읽는다. 마지막 전환의 정본은 `docs/deployment/chat-svc-internal-api.md`뿐. 스펙 없음.
- **09-07 문장 선택 철회**: `docs/evaluations/2026-09-07-single-call-speech-acts.md`(frame v26). 스펙 계층에는 기록 없음.
- **음성 선택 wire → `voice_id` 직접 지정**: 08-17 §"2026-08-18 wire 확정"의 `character_id`·`user_id` 전송과 voice-service 쪽 캐릭터 매핑·사용자 오버라이드 → api-svc `character.voice_id`(api-svc `llmwiki/decisions/ADR-0018-character-voice-id-uuid.md`)를 세션 `voiceId`로 받아 run에 pin하고 발화 접수에 `voice_id`로 보낸다. chat-svc·voice-service는 연결 정보를 갖지 않는다. 정본은 `docs/deployment/chat-svc-outbound-internal-api.md`. 스펙 없음.
- **carryover 기본 정책 → 자동 predecessor**: 구 `CLAUDE.md` §1-13(2026-09-06 수정 포함), 현행 서술은 `docs/agents/current-state.md`의 carryover 절. 08-09 스펙의 "선택형" 결정을 뒤집었으나 스펙 없음.
