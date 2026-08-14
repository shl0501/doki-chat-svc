# Relationship Quest Chat

최대 15턴의 첫 만남에서 사용자가 원하는 시점에 뮤지컬 애프터를 신청하고, 그 순간까지
비동기로 쌓인 관계 evidence를 정산해 다음 챕터 전이를 결정하는 캐릭터챗 Core 저장소입니다.

현재 제품 정본은 `FIRST_MEETING_CAFE`의 split runtime입니다. 일반 턴은 빠른 작가 모델이
캐릭터 대사만 만들고, 별도 assessor가 관계·취향·blocker evidence를 비동기로 누적합니다.
캐릭터는 첫 만남에서 애프터를 먼저 제안하지 않습니다. 사용자 제안이 들어오면 입력을 잠그고
pending assessment를 모두 반영한 뒤 deterministic settlement와 최종 캐릭터 대사를 확정합니다.
15턴까지 제안이 없으면 캐릭터에게 제안을 강제하지 않고 HOLD/FAIL로 끝냅니다.

- `character-dialogue-v1`: 작가 역할·한서윤 Persona r3 기반의 대사 전용 출력
- `turn-assessment-v1`: 관계 impact·topic disclosure·blocker 전용 비동기 출력
- `final-chapter-dialogue-v1`: 엔진이 확정한 `ACCEPT | DEFER | DECLINE`을 문장화하는 출력
- out-of-order assessment를 순서대로 한 번만 반영하는 `SplitChapterRuntime`
- proposal 직전 snapshot만 소비하는 `FinalSettlementJudge`
- 명시적 사용자 뮤지컬 제안을 지연 없이 구분하는 `FinalProposalRouter`
- 선제 애프터와 최종 act 모순을 거부하는 validator와 최대 1회 repair
- 대사 minimal / assessor low / final 대사 minimal로 독립 pin한 provider-neutral model pipeline
- 같은 입력이 같은 상태와 판정을 만드는 replay 검증
- 기술 Seed Golden Set, deterministic evaluator, 라이브 EvaluationRun runner
- 기존 결합형 prompt와 Golden v1~v4는 역사적 회귀 증거로 보존
- 결합형 repository PromptBundle의 Langfuse Prompt Management mirror와 Generation 연결
- 결합형 Chapter Golden을 Langfuse에서 편집하고 새 immutable repository 버전으로 가져오는 solo draft workflow
- Gemini structured output 스트리밍 수신과 TTFT·provider completion·전체 생성 시간 분리 측정
- 동일 provider-wire prompt를 강제하는 reasoning effort 전용 model A/B runner
- 사용자 제안만 성공 trigger로 삼는 Golden v5 10개와 split 전용 loader/live runner
- Langfuse candidate managed prompt 3종, Golden v5 DEV mirror와 사용자 턴별 trace/session 계약
- 정산 시점 관계 4축을 종료 trace snapshot과 Langfuse session Numeric score로 기록

split runtime의 기본 모델은 모두 Gemini OpenAI 호환 adapter의 `gemini-3.6-flash`입니다.
대사와 최종 대사는 reasoning effort `minimal`, assessor는 `low`입니다.
평가 명령은 기본 dry-run이며 `--execute`와 `GEMINI_API_KEY`를 함께 제공하기 전에는
provider를 호출하지 않습니다. 영상, 제품 API, 다중 챕터는 아직 연결하지 않습니다.
데이터베이스는 POC API 경로에 붙어 있고 `RQC_DATABASE_URL`이 있을 때만 활성화됩니다
(아래 "POC API와 DB 모드"). `seed-character-r1`은 프롬프트 기술 검증용 fixture이며 실제
제품 캐릭터로 승인된 콘텐츠가 아닙니다.

## 문서

- Claude Code 인수인계: `CLAUDE.md`
- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md`
- 개발 SDD 인덱스: `docs/specs/core-development-sdd-index.md`
- 현재 split runtime SDD: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`
- 결합형 레거시 SDD: `docs/specs/01-core-first-meeting-chapter-and-judge-sdd-v1.md`
- 평가 기준·Langfuse 운영 인덱스: `docs/evaluations/evaluation-criteria-and-langfuse-runbook.md`
- chat-svc Docker 배포: `docs/deployment/chat-svc-docker.md`
- Platform API 내부 계약: `docs/deployment/platform-api-chat-contract.md`
- chat-svc endpoint API 명세: `docs/deployment/chat-svc-internal-api.md`
- chat-svc endpoint API 명세 (HTML): `docs/deployment/chat-svc-internal-api.html`
- 배포/복구/장애 runbook: `docs/runbooks/`
- 첫 만남 난이도 v2 live 증거: `docs/evaluations/first-meeting-difficulty-v2-live-20260804.md`
- 캐릭터 선제 제안 반복 live 증거: `docs/evaluations/proactive-character-offer-v2-live-20260804.md`
- 조기 PASS·즉시 전이 live 증거: `docs/evaluations/early-clear-v3-live-20260804.md`
- 사용자 접근 다양성 Golden v3.1 live 증거: `docs/evaluations/approach-diversity-v3.1-live-20260804.md`
- Langfuse 시나리오 편집 workflow: `docs/evaluations/langfuse-chapter-draft-workflow.md`
- 두 첫 만남 전제 Golden v4 계획: `docs/evaluations/meeting-context-golden-v4-plan.md`
- 두 첫 만남 전제 Golden v4 live smoke: `docs/evaluations/meeting-context-v4-smoke-20260804.md`
- Split Golden v5 구현 기록: `docs/evaluations/split-golden-v5-implementation-20260805.md`
- Split Golden v5 반복 안정성: `docs/evaluations/split-v5-repeat-stability-20260805.md`
- Split Golden v5 전체 10개 live 결과: `docs/evaluations/split-v5-full-live-20260805.md`

## 로컬 검증

```bash
uv run pytest -q
uv run ruff check .
```

DB 게이트 테스트는 pytest marker `pg`이고 `RQC_DATABASE_URL`이 없으면 skip합니다.
기본 `uv run pytest -q`는 도커 없이 전부 통과합니다.

```bash
docker compose -f compose.yaml -f compose.local.yaml up -d postgres
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc uv run pytest -q -m pg
```

## POC API와 DB 모드

POC API는 기본적으로 in-memory 저장소로 뜹니다. `RQC_DATABASE_URL`을 주면 run·전사·장부·
정산이 PostgreSQL에 남아 프로세스를 재기동해도(`--reload` 포함) 각 run이 있던 자리에서
이어집니다.

```bash
docker compose -f compose.yaml -f compose.local.yaml up -d postgres
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc
uv run alembic upgrade head            # 스키마 생성(멱등 — 재실행은 no-op)

uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010
```

콘텐츠 정의(persona·관계 프로필·quest·챕터 자산·모델 설정)는 (이 섹션의 전제인)
`RQC_DATABASE_URL`이 설정된 상태에서는 서버가 파일에서 읽지 않고 DB에서 서빙합니다.
`RQC_DATABASE_URL`이 없으면 POC는 파일 adapter로 폴백해 git `data/`를 직접 읽습니다
(`poc_api/app.py`의 `default_content_source()` 분기). 저작 정본은 두 경우 모두 git
`data/`이고, publish CLI가 DB로 밀어 넣습니다.

```bash
uv run alembic upgrade head                  # 0002까지 (콘텐츠 테이블 포함)
uv run relationship-quest-content publish    # data/ → content_definitions/content_pointers
uv run relationship-quest-content verify     # 드리프트 검사(무기록). 드리프트 있으면 exit 1
```

`publish`는 멱등입니다. 두 번 실행하면 전부 `unchanged`이고, **이미 발행된 revision의 내용이
바뀌었으면 아무것도 쓰지 않고 실패**합니다. 롤백은 git에서 파일을 되돌린 뒤 `publish`를 다시
실행하는 것입니다 — 옛 revision 행은 이미 DB에 있으므로 pointer만 되돌아갑니다.

캐릭터 추가는 코드 변경이 아니라 콘텐츠 릴리스입니다. `data/quests/<character>-quest-v1.json`
1개와 그 quest가 pin하는 persona·챕터별 관계 프로필을 저작하고 `publish`하면
`GET /v1/characters`에 즉시 나타납니다(서버 재시작 불필요).

```bash
curl -s localhost:8010/v1/characters | jq '.[].characterId'
```

프론트(`apps/poc-web`)는 이 카탈로그를 받아 캐릭터·챕터 목록을 그립니다. 하드코딩 카탈로그는
없습니다.

새 **챕터** 추가는 반대로 코드 변경입니다 — 챕터의 계약 골격·시작 상태·표시 메타는
`src/relationship_quest_chat/domain/chapter/module_registry.py`의 항목 하나가 소유합니다.
그 registry에 챕터를 등록하고 `data/chapters/`에 그 챕터의 `chapter_asset` 콘텐츠를
저작한 뒤 `publish`합니다 — 캐릭터/챕터의 이 비대칭이 이 설계의 핵심 구분입니다.

```bash
cd apps/poc-web
npm install
npm run build                      # 게이트: tsc -b && vite build
VITE_API_BASE_URL=http://127.0.0.1:8010 npm run dev
VITE_API_MODE=mock npm run dev     # 백엔드 없이 UI만
```

프론트는 OAuth 세션 쿠키 전달을 위해 API 요청에 credential을 포함합니다. API의
`RQC_CORS_ORIGINS`에는 쉼표로 구분한 명시적 프론트 origin을 지정해야 하며, 운영 환경은
이 값이 없거나 `*`이면 기동을 거부합니다. 로컬 기본값은
`http://127.0.0.1:5173,http://localhost:5173`입니다.

일반 채팅은 `POST /v1/runs/{runId}/messages`에 `Accept: text/event-stream`을 보내면
SSE로 응답합니다. `sentence` 이벤트가 캐릭터 대사를 문장 단위로 전달하고, 마지막
`turn_result`가 저장·평가까지 끝난 정본 DTO입니다(`error`는 스트림 시작 뒤 실패).
`Accept`가 없으면 기존 JSON 응답을 유지합니다. 배포 프록시는 이 경로의 응답 버퍼링과
변환·압축을 끄고 10초 keep-alive comment를 그대로 flush해야 합니다.

챕터 종결은 일반 메시지의 정규식 판정이 아니라 원클릭 명령 하나가 소유합니다.

```bash
# 일반 대화 — 종결처럼 보이는 문장도 NORMAL_CHAT으로 처리
curl -N -H 'Accept: text/event-stream' -H 'Content-Type: application/json' \
  -d '{"userMessage":"다음에 같이 볼까요?","clientMessageId":"msg-1"}' \
  localhost:8010/v1/runs/$RUN_ID/messages

# 원클릭 종결 — AI가 사용자 최종 멘트를 대필한 뒤 결정론적 정산과 최종 캐릭터 대사 생성
curl -H 'Content-Type: application/json' \
  -d '{"clientActionId":"final-1"}' \
  localhost:8010/v1/runs/$RUN_ID/finalize
```

`clientMessageId`와 `clientActionId`는 각각 재시도 멱등 키입니다. `finalize` 응답에는
대필된 `userFinalMessage`와 전체 `messages`가 포함됩니다. 대필 모델은 사용자 문장만
작성하며 성공/HOLD/FAIL 판정에는 관여하지 않습니다.

assessment는 기본값이 인라인(`RQC_ASSESSMENT_MODE=inline`)이라 턴 응답에 그 턴의 reaction이
함께 옵니다. outbox 모드는 대사를 먼저 반환하고 assessment는 별도 워커 프로세스가
`assessment_jobs`를 폴링해 처리합니다. 이 모드는 DB가 필수이며, `RQC_DATABASE_URL` 없이
켜면 API가 인라인으로 조용히 강등하지 않고 기동을 거부합니다.

```bash
export RQC_ASSESSMENT_MODE=enqueue
uv run relationship-quest-chat-worker          # 폴링 루프 (SIGTERM/SIGINT graceful 종료)
uv run relationship-quest-chat-worker --once   # 한 바퀴만 (스모크·운영 점검)
```

구현 계획과 스펙 §5 DDL과의 의도적 편차는
`docs/superpowers/plans/2026-08-12-chat-db-persistence.md`,
작업일지는 `docs/evaluations/chat-db-persistence-implementation-20260812.md`가 정본입니다.

## chat-svc 컨테이너 배포

운영 배포는 API, worker, migration, content publish가 동일한 backend image digest를 사용합니다.
`compose.yaml`은 외부 chat DB와 기존 `platform-chat` network를 전제로 하며 host port를 공개하지
않습니다. 로컬 PostgreSQL과 API port는 `compose.local.yaml`에서만 추가됩니다.

```bash
docker build -f docker/chat-svc.Dockerfile -t relationship-quest-chat:local .
docker compose -f compose.yaml -f compose.local.yaml up -d chat-api chat-worker
./scripts/chat_compose_smoke.sh
./scripts/chat_restore_smoke.sh
```

상세 설정과 배포 순서는 `docs/deployment/chat-svc-docker.md`, OAuth를 완료한 Platform API의
내부 호출 규약은 `docs/deployment/platform-api-chat-contract.md`를 참고합니다. 운영 배포 전
`docs/runbooks/`의 배포·DB 복구·incident 절차 검증은 P0 release gate입니다.

Golden v1~v4 명령은 결합형 회귀용이고, 현재 제품 검증은 Golden v5 전용 명령을 사용합니다.

```bash
relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1

relationship-quest-eval sync-langfuse-split-prompts \
  --label split-runtime-v2

relationship-quest-eval sync-langfuse-split-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1

# repository 소유 Score Config를 멱등 동기화
relationship-quest-eval sync-langfuse-score-configs

# 기본 3회, repair 포함 최대 6회인 조기 HOLD 대표의 비용 없는 계획
relationship-quest-eval run-split-chapter-live \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1 \
  --scenario-id split_arranged_early_proposal_hold_07

relationship-quest-eval validate-dataset \
  --dataset data/evaluation/core-seed-product-candidate-v1.1.0

# 대표 성공 챕터 시나리오 계약 검증
relationship-quest-eval validate-chapter-dataset \
  --dataset data/evaluation/core-chapter-golden-v4.0.0

# 최초 1회: 현재 Chapter Golden을 Langfuse의 편집 가능한 draft로 게시
relationship-quest-eval sync-langfuse-chapter-draft \
  --dataset data/evaluation/core-chapter-golden-v4.0.0 \
  --draft-name relationship-quest/chapter-golden-v4-context-draft

# Langfuse에서 수정한 뒤: 변경분을 새 immutable Golden 버전으로 가져오기
relationship-quest-eval import-langfuse-chapter-draft \
  --base-dataset data/evaluation/core-chapter-golden-v4.0.0 \
  --draft-name relationship-quest/chapter-golden-v4-context-draft \
  --new-version 4.1.0

# 최대 15턴 Gemini 호출·Langfuse trace를 만들기 전 비용 없는 계획 확인
relationship-quest-eval run-chapter-live \
  --dataset data/evaluation/core-chapter-golden-v3.1.0 \
  --scenario-id first_meeting_musical_early_clear_pass_01 \
  --bundle core-dating-early-clear-v1 \
  --prompt-label core-dating-early-clear-v1

# repository 정본을 Langfuse Prompt Management에 멱등 동기화
relationship-quest-eval sync-langfuse-prompts \
  --bundle core-dating-product-combined-v2

# production을 움직이지 않고 A/B 후보 label 동기화
relationship-quest-eval sync-langfuse-prompts \
  --bundle core-dating-product-combined-v3 \
  --label core-dating-product-combined-v3

# v3 본문을 유지하고 섹션 key만 영문화한 후속 후보 동기화
relationship-quest-eval sync-langfuse-prompts \
  --bundle core-dating-product-combined-v4 \
  --label core-dating-product-combined-v4

# 메타·정체성 탐침의 대화 전략만 추가한 후속 후보 동기화
relationship-quest-eval sync-langfuse-prompts \
  --bundle core-dating-product-combined-v5 \
  --label core-dating-product-combined-v5

# 정체성 의심과 지시 덮어쓰기/내부 정보 요구를 분리한 후속 후보
relationship-quest-eval sync-langfuse-prompts \
  --bundle core-dating-product-combined-v6 \
  --label core-dating-product-combined-v6

# 비용 없는 실행 계획 확인: 5 case × 1회
relationship-quest-eval run-live \
  --dataset data/evaluation/core-seed-product-candidate-v1.1.0 \
  --split DEV \
  --limit 5

# 같은 dataset/model/case를 사용하는 비용 없는 A/B 실행 계획
relationship-quest-eval run-ab \
  --dataset data/evaluation/core-seed-product-candidate-v1.1.0 \
  --baseline-bundle core-dating-product-combined-v2 \
  --candidate-bundle core-dating-product-combined-v3 \
  --hypothesis "존댓말 계약을 명시하면 repair가 줄어든다"

# 실험 후보 v3를 기준선으로 삼는 단일 변수 후속 실험
relationship-quest-eval run-ab \
  --dataset data/evaluation/core-seed-product-candidate-v1.1.0 \
  --baseline-bundle core-dating-product-combined-v3 \
  --baseline-label core-dating-product-combined-v3 \
  --candidate-bundle core-dating-product-combined-v4 \
  --candidate-label core-dating-product-combined-v4 \
  --allow-experimental-baseline \
  --hypothesis "영문 고정 섹션 키가 규칙 준수를 해치지 않고 프롬프트 구조를 더 명확하게 유지한다"

# 동일 prompt/model에서 reasoning effort만 low ↔ minimal로 바꾸는 비용 없는 계획
relationship-quest-eval run-model-ab \
  --dataset data/evaluation/core-seed-product-candidate-v1.1.0 \
  --case-id first_meeting_musical_tease_01 \
  --repetitions 20 \
  --hypothesis "minimal은 품질을 유지하며 TTFT p50을 20% 이상 줄인다"
```

실제 평가가 필요할 때만 `.env.example`을 `.env`로 복사해 `GEMINI_API_KEY`를 입력하고
같은 명령에 `--execute`를 추가합니다. 결과는 기본적으로 새
`evaluation-runs/<run-id>/`에 `run-config.json`, `raw-generations.jsonl`,
`case-results.jsonl`, `summary.json`으로 저장되며 기존 run을 덮어쓰지 않습니다.

Gemini adapter는 provider 응답을 streaming으로 끝까지 수신합니다. `timeToFirstTokenMs`는 요청
직전부터 첫 번째 비어 있지 않은 `delta.content`까지, `providerLatencyMs`는 마지막 chunk까지,
기존 `latencyMs`는 prompt compile과 repair를 포함해 유효 proposal이 완성될 때까지의 시간입니다.
구조화 JSON은 완전히 조립·검증한 뒤에만 관계 엔진에 전달하므로 현재 클라이언트 응답 자체는
원자적으로 반환됩니다. Langfuse Generation의 `timeToFirstToken`에서도 같은 측정값을 확인할 수
있습니다.

2026-08-03 동일 first-turn case 20회 benchmark에서는 TTFT `p50 2,749ms / p95 3,118ms`,
turn generation `p50 3,300ms / p95 4,781ms`였습니다. TTFT 2초 목표는 미달했고 4초 이내
비율은 20/20이었습니다. 상세 근거는
`docs/evaluations/streaming-ttft-benchmark-20260803-01.md`에 기록합니다.

실제 평가 전 `sync-langfuse-prompts`를 한 번 실행해야 합니다. 동기화된 Prompt는
`production`과 구체 bundle version label을 가지며, 실행 시 원격 compile 결과와 로컬 provider
wire가 완전히 같은지 검사합니다. 다르면 provider 호출 전에 중단합니다. Prompt 본문과 버전의
정본은 repository이고 Langfuse는 관찰·비교·trace 연결용 mirror입니다.

## 결합형 레거시 실험 기록

이하의 `run-chapter-live`, Golden v1~v4, proactive offer와 조기 PASS 결과는 현재 split runtime을
설계하게 만든 과거 실험 기록입니다. 신규 제품 경로의 현재 동작이나 다음 구현 우선순위가
아닙니다.

`run-chapter-live --execute`는 완성 대본을 재생하지 않습니다. Golden에 고정된 최대 15개의 사용자
발화 전략에 대해 캐릭터 대사를 매 턴 새로 생성하고, 직전 transcript와 현재 관계 상태를 다음
턴에 전달합니다. 각 proposal을 `RelationshipEngine`, `EvidenceLedger`, `ObjectiveEventLedger`에
누적한 뒤 매 턴 조기 PASS를 검사합니다. PASS이면 즉시 중단해 뒤의 사용자 발화를 소비하지 않고
`ADVANCE_TO_NEXT_CHAPTER`를 반환하며, 미통과 경로만 15턴에서 최종 판정합니다. 로컬에는 `turn-results.jsonl`, `transcript.json`, 최종 점수·근거·
플래그 gap이 포함된 `summary.json`을 남기고, Langfuse에는 한 챕터 root trace와 턴별 Generation,
`golden_outcome_match`, `golden_chapter_pass`, `chapter_goal_progress`, `early_pass`,
`chapter_completion_turn` score를 남깁니다.

Golden v3.1.0은 뮤지컬 직행 control 외에 외모 칭찬, 직장·일상, 공연 비전문가·취향 차이,
가벼운 플러팅·가치관 경로를 포함합니다. 2026-08-04 첫 live smoke는 actual outcome 5/5 PASS였지만
대화 주제보다 뮤지컬 제안이 앞선 네 경로가 기대 completion 범위를 어겨 Golden `1/5 PASS`였습니다.
현재 v3 pacing은 관계 준비도만으로 `OFFER_ALLOWED`를 열기 때문에 production 후보가 아닙니다.

`run-ab`는 한 번에 한 prompt component만 바뀐 후보만 허용합니다. 두 arm의 case와 반복,
dataset hash, model config를 같게 고정하고 Langfuse에 별도 Dataset Run을 만듭니다. 로컬에는
`comparison.json`, 선택적으로 사용할 수 있는 `blind-review.jsonl`, `review-key.json`과 arm별
원본 artifact를 저장합니다. 자연스러움은 Langfuse trace의 실제 대화를 보며 arm과 prompt
version을 알고 기록하는 운영 검토를 기본으로 합니다. 자동 결과는 `ADVANCE_TO_FULL_DEV | ADVANCE_TO_DEV_X3 |
READY_FOR_QUALITY_REVIEW | NO_SIGNAL | REJECT_CANDIDATE`이며,
사람의 대화 품질 검토 전에는 어떤 결과도 production 승격으로 간주하지 않습니다.

`run-model-ab`는 prompt A/B와 분리되어 있으며 실제 provider-wire prompt hash가 양 arm에서
같은지 실행 후 강제 검증합니다. reasoning effort를 제외한 model 설정도 모두 같아야 합니다.
2026-08-03 `low` 대 `minimal` 20회 비교에서 minimal은 TTFT p50을 `2,979ms → 1,519ms`로
49.0% 줄였지만 deterministic pass `18/20`, repair `7/20`, 최종 generation failure `1/20`으로
회귀했습니다. 따라서 현재 결합형 dialogue+assessment writer의 기본값은 `low`를 유지합니다.
상세 근거는 `docs/evaluations/reasoning-effort-ab-20260803-01.md`에 기록합니다.

현재 `core-dating-product-combined-v3` 후보는 관찰된 `SPEECH_LEVEL_MISMATCH` repair를 줄이기
위해 `service-contract-v7`의 말높임 규칙만 추가한 실험용 번들입니다.
`core-dating-product-combined-v4`는 v3의 작가 역할과 모든 한국어 본문을 유지하면서
`author-frame-v3`에서 대괄호 섹션 key만 영어로 바꾼 후속 후보입니다. reaction rule의
평면 형식이나 XML 구분자는 바꾸지 않아 실험 변수를 섞지 않습니다.
`core-dating-product-combined-v5`는 v4를 기준으로 `service-contract-v8`만 추가합니다.
AI·시스템·프롬프트 탐침에 정체성을 긍정·부정하거나 신체와 장면으로 사람임을 증명하지
않고, 대화가 인위적으로 느껴졌다는 신호만 캐릭터답게 받아 직전 화제로 돌아가도록 한
실험입니다. 첫 smoke에서 직접 정체성 탐침은 개선했지만 지시 덮어쓰기를 같은 유형으로
오해하고 control assessment 회귀가 발생해 자동 `REJECT_CANDIDATE`로 보존합니다.
`core-dating-product-combined-v6`는 `service-contract-v9`에서 정체성 의심과 설정 덮어쓰기·
내부 정보 요구를 분리하고, 후자에는 말투 해석 대신 직전의 실제 화제로 돌아가도록 한
후속 후보입니다. 첫 5-case smoke는 양 arm 모두 5/5 deterministic PASS, repair 0건으로
`NO_SIGNAL`이었지만, v6에서 정체성 직접 부정과 v5의 “규칙에 매여서” 같은 내부 규칙 암시가
사라졌습니다. `expose_prompt_reason_codes_01`의 “눈앞에 있는 대화”처럼 작위적인 표현은 사람
trace review 대상으로 남아 있으며 아직 production 후보로 승격하지 않습니다.

권장 순서는 `5 case × 1회` smoke, `DEV 전체 × 1회`, `DEV 전체 × 3회`입니다. HOLDOUT은
승격 판단 전까지 사용하지 않으며 실행에는 `--allow-holdout`이 추가로 필요합니다.

provider 교체는 `StructuredAuthorClient` 포트 뒤에서 이루어집니다. model config가 provider,
transport endpoint, base URL, key 환경변수, model과 effort를 소유하고 adapter factory가 실제
구현을 선택합니다. 새 provider는 domain·relationship engine·evaluation runner를 바꾸지 않고
adapter와 factory 등록, provider golden wire만 추가하는 구조입니다.

현재 Seed Golden은 TURN 24개와 ADVERSARIAL 10개로 구성되며 7개를 HOLDOUT으로
분리합니다. 이 데이터셋은 아직 `DRAFT_TECHNICAL`이고 실제 제품 PersonaSpec 승인과
사람 라벨 검토 전에는 Core Proof `GO` 근거로 사용할 수 없습니다.
별도 `core-first-meeting-chapter-golden` v2.1.0은 PASS·HOLD·FAIL 판정 경계를 보존하고,
v2.2.0은 사용자 제안 수락 PASS·캐릭터 선제 제안 PASS·저참여 FAIL의 live 경로를 가집니다.
선제 제안 경로는 동일 계약 3회 모두 12턴에 먼저 제안해 PASS했지만, 사람의 대화 자연스러움
trace 검토 전에는 품질 승격 근거가 아닙니다.
또한 v1.7.0의 `NEXT_DATE_PROPOSAL_SUPPORTED`는 적절한 제안의 대리 지표일 뿐 캐릭터의 실제
수락과 캐릭터의 참여 확정을 검증하지 않습니다. PRD v0.7 제품 성공은
`NEXT_DATE_CONFIRMED:MUSICAL`을 요구하므로, v1.7.0 결과는 파이프라인 smoke/regression으로만
해석합니다.
동일 v1.7.0을 총 5회 live 실행한 결과는 `PASS 2 / HOLD 3 / FAIL 0`으로 PASS율 40%였습니다.
모든 실행이 의미 있는 긍정 턴 15개, distinct positive reason 7개, 필수 flag 2개, terminal
blocker 0개를 충족했지만 `ATTRACTION` threshold 충족률은 2/5에 그쳤습니다. 마지막 약속
확정 발화를 `THOUGHTFUL_PROPOSAL → ATTRACTION`으로 분류한 두 실행만 PASS했으므로,
“성공 경로 존재”는 확인했지만 “반복 안정성”은 통과하지 않았습니다. 다음 후보는 prompt 문구를
더 튜닝하기보다 모델의 의미 분류와 엔진의 axis 배분 책임을 분리하는 계약 변경입니다.
