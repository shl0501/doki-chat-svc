# Canonical History Batch Read Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** API의 메시지 이력 페이지가 필요한 Chat 정본을 제한된 집합 조회로 가져오도록 변경해, turn 수에 비례하는 HTTP·DB 호출을 줄입니다.

**Architecture:** Chat에 읽기 전용 내부 batch endpoint를 추가하고 API의 `list_messages` hydration에 연결합니다. 원문 소유권, 정확한 완료 attempt, 기존 커서와 선행 reconciliation은 유지합니다.

**Tech Stack:** Python, FastAPI, Pydantic, SQLAlchemy, PostgreSQL, asyncio, httpx, pytest입니다.

**Spec:** [통화·이력 개선 설계](../specs/2026-09-09-call-lifecycle-history-capacity-design.md)의 B 영역을 구현합니다.

상태: **현재 구현 상태를 반영해 보존하는 계획입니다.** Task 1–4의 제품 구현과 회귀 검증은 완료되었습니다. 아래 체크리스트는 원래 TDD·검토 순서를 남기기 위한 기록이므로, 오래된 pseudocode나 당시 확인 명령을 소급해 완료 표시하지 않습니다. 현재 통합 기준은 [durable call lifecycle 계획](2026-09-09-durable-call-lifecycle.md)의 Task 3 및 Task 5, 그리고 [durable lifecycle 결과 문서](../../durable-lifecycle-results-20260909.md)에 둡니다.

[개선 우선순위](../../call-history-improvement-priorities-20260909.md)에 따라 계측과 함께 먼저 수행한 구현입니다. lifecycle claim·HTTP scheduler 재작성은 이 계획의 선행 조건이 아니며, durable finite execution과 같은 예산의 병렬 receiver 경로를 선택했습니다. 기존 공개 통화 계약을 유지하므로 종료·정산 분리에 관한 iOS 제품 결정도 이력 개선을 막지 않습니다.

현재 상태 매핑:

- Task 1–4: Chat 정본 batch 읽기, PostgreSQL 제한 조회, bounded HTTP endpoint, API page hydration 연결과 관련 회귀 검증이 구현되었습니다.
- Task 5: capacity harness 계측, 운영 evidence reducer, 보충 archive 감사 준비와 실행이 완료되었습니다. 원격 호환성 조사와 legacy 48KiB 확인은 아직 남아 있습니다. 최종 후보는 Chat `675e56d`와 API `4873632` 기준으로 Chat 일반 회귀 2858, Chat PG 459(b9), API 1047, capacity/tooling 383을 통과했습니다. FREE 12/100, backlog, faults 100, overload 100도 PASS했고, 특히 `high100-02`는 800/800 성공, 0 실패, server added p95 196.216ms, end p95 2120.986ms였습니다. 최종 4개 archive의 1501개 lifecycle command 감사도 PASS했습니다. 다만 `normal1000-03`은 예정 4500턴 중 4468턴 시작, 32회 누락, 292회 실패한 attempt로 1,000 논리 통화 자격 판정이 FAIL입니다. 실패한 attempt는 opening 145회, message 14회, end 133회였고, server added p95는 1301.429ms, end p95는 17027.803ms였습니다.
- 기존 체크박스는 작업 당시의 상세 절차와 검토 질문을 남기는 용도입니다. 현재 결과 문서와 상태 매핑이 실행 여부의 기준입니다.

## Global Constraints

- 공개 계약은 통화 생성 HTTP 201, 오프닝 POST/SSE, 완료된 동일 call의 종료 HTTP 200을 유지합니다. 공개 202 응답은 도입하지 않습니다.
- 생성·종료 의도, 고정 session 요청과 멱등키, 정확한 run/job/attempt/terminal 연결, DB lease와 fencing을 유지합니다.
- API에는 새 대화 원문을 저장하지 않습니다. 원문 조회 결과는 해당 HTTP 요청이 끝나면 해제합니다.
- batch는 최대 20개, 요청 64KiB, 결과 항목 48KiB, 응답 1MiB를 새 검증 후보로 둡니다. 페이지 최대 100개와 기존 커서를 유지합니다.
- DB pool, generation·assessment·provider 예산, replica 수를 이 변경의 통과를 위해 늘리지 않습니다.
- 기존 실패 기록과 [출시 검증 기준](../../release-verification-20260909.md)을 유지합니다. 재시도 성공으로 정상 부하의 최초 실패를 상쇄하지 않습니다.

Chat 기준 경로는 `/private/tmp/rqc-capacity-1-5-20260908`, API 기준 경로는 `/private/tmp/api-capacity-1-5-20260908`입니다. 기존 읽기 endpoint는 reconciliation·종료·미리보기 호환용으로 유지합니다. 독립된 로컬 커밋으로 검토하고 원격 배포는 마지막에 별도로 확인받습니다.

## Task 1: 정본 참조와 읽기 계약을 정의합니다

**Files:** Chat에 신규 `src/relationship_quest_chat/application/canonical_generation_read.py`, 기존 `ports/chapter_run_repository.py`, `application/run_query.py`, `adapters/http/service.py`, 신규 `tests/test_canonical_generation_read.py`를 변경합니다.

**Interfaces:** 다음 불변 타입을 정의합니다. `CanonicalGenerationResult`의 `body`는 기존 point-read와 같은 `runId/clientMessageId/generationJobId/turnNo/attempt/executionMode/status/userMessage/terminal` JSON입니다. `terminal`의 eventId·eventType·occurredAt·data도 기존 형태를 유지합니다.

```python
@dataclass(frozen=True)
class GenerationReference:
    run_id: str
    client_message_id: str
    generation_job_id: str
    attempt: int
    terminal_event_id: int
    execution_mode: GenerationExecutionMode

@dataclass(frozen=True)
class CanonicalGenerationResult:
    reference: GenerationReference
    body: Mapping[str, object]

# ChapterRunRepository에 추가할 동기 읽기 메서드입니다.
def canonical_generation_results(
    self, references: tuple[GenerationReference, ...], *,
    user_id: str, deadline_monotonic: float,
) -> tuple[CanonicalGenerationResult, ...]:
    """Return all exact READY results in input order, or raise a typed error."""
```

- [ ] contract 테스트에 1개·20개 성공, 빈 요청·21개·중복 참조, 잘못된 tuple, READY가 아닌 결과, 다른 사용자의 참조를 추가합니다. point-read를 반복 호출하거나 RunHandle의 전체 run을 읽으면 실패하는 spy를 둡니다.
- [ ] `uv run pytest tests/test_canonical_generation_read.py -q`를 실행해 새 계약이 없는 상태의 실패를 확인합니다.
- [ ] `CanonicalResultsUnavailable`, `CanonicalResultsConflict`, `CanonicalResultsTooLarge`, `CanonicalReadCapacityExceeded`, `CanonicalReadDeadlineExceeded`의 typed 오류를 정의합니다. owner 미일치와 누락은 같은 unavailable 오류를 사용하고, 모든 항목을 검증하기 전 부분 결과를 반환하지 않습니다.
- [ ] application 계층은 tuple 순서·개수·정체성을 검증하고 repository의 제한된 결과만 DTO로 변환합니다. 새 run/작업 생성, mutating reconcile, provider 호출이나 공유 cache는 사용하지 않습니다. in-memory 구현도 동일한 입력·출력·오류 계약을 제공하게 합니다.
- [ ] 결과 body를 사용하는 API decoder와 이름·타입을 맞추고 contract 테스트를 통과시켜 커밋합니다.

## Task 2: PostgreSQL의 제한된 snapshot 조회를 구현합니다

**Files:** Chat 신규 `src/relationship_quest_chat/adapters/storage/postgres/canonical_generation_read.py`, 기존 `adapters/storage/postgres/repository.py`, `adapters/storage/in_memory.py`, 신규 `tests/test_canonical_generation_read_postgres.py`, 기존 `tests/test_generation_result_postgres.py`를 변경합니다.

**Interfaces:** Task 1의 repository 메서드를 구현합니다. 20개 이하 참조를 ordinal이 있는 VALUES 관계로 만들고, 하나의 기존 engine connection에서 조회합니다. 별도 DB pool은 만들지 않습니다.

- [ ] 실제 PG에서 혼합 owner, 과거 attempt, 다른 job/client/run, 틀린 terminal ID와 READY 없는 결과를 seed합니다. 누락과 타인 소유 결과가 같은 오류인지, 성공한 앞 항목을 부분 반환하지 않는지 검사합니다.
- [ ] 오래 열린 snapshot 중 다른 connection이 retry/terminal을 commit하는 경합을 작성합니다. 어떤 결과도 서로 다른 snapshot의 job과 terminal을 조합할 수 없어야 합니다. 기존 point-read가 선택하는 **current attempt의 마지막 terminal**과 같은 결과만 허용합니다.
- [ ] 다음 transaction 순서로 구현합니다. 각 단계에서 남은 deadline을 계산하고 pool checkout 후 시간이 지났으면 SQL을 시작하지 않습니다.

```text
existing engine connection
  → REPEATABLE READ transaction, SET TRANSACTION READ ONLY
  → SET LOCAL statement_timeout = min(remaining_ms, 1500)
  → SELECT ordinal, owner/identity/status match flags, serialized_size
  → every reference passes, every item including reserve <= 48 KiB
  → SELECT only required user text and matching terminal payload
  → commit, return ordered immutable results
```

- [ ] 첫 query는 입력 관계를 owner-scoped run·job·해당 attempt의 최신 terminal에 연결하고, payload 자체는 반환하지 않습니다. SQL의 JSON escaping을 반영한 UTF-8 바이트 크기와 envelope 4KiB 여유를 계산합니다. `pg_column_size`만으로 wire 크기를 추정하지 않습니다. 큰 JSON을 Python으로 가져와 검사하는 구현을 금지합니다.
- [ ] 두 번째 query는 같은 참조와 snapshot에서 필요한 열만 가져옵니다. run/aggregate 또는 job 행 잠금을 추가하지 않습니다. unrelated run lock을 잡은 별도 연결과 병행해 batch가 기다리지 않는지 확인합니다.
- [ ] oversized 저장 payload가 있을 때 두 번째 payload SELECT와 Python JSON materialization이 실행되지 않는지 검사합니다. quote·control character·한글·emoji와 최대 길이 사용자 입력을 포함해 실제 직렬화가 예산 안인지 검증합니다. DB 내부의 JSON 크기 계산 비용은 SQL deadline과 별도 측정으로 관리합니다.
- [ ] task 전용 PostgreSQL의 `RQC_DATABASE_URL`과 기존 PG fixture의 관련 URL을 설정한 뒤 `uv run pytest tests/test_canonical_generation_read_postgres.py tests/test_generation_result_postgres.py -q`를 실행합니다. skip은 허용하지 않습니다. SQL count는 payload SELECT 최대 2회이며 transaction 설정 문장은 별도 집계합니다.
- [ ] 대화가 오래된 fixture에서도 20개 참조에 대한 query plan·실제 rows·buffer read가 전체 run 길이에 비례하지 않는지 확인합니다. schema 변경은 기본적으로 필요 없으며, index 필요성이 확인되면 별도 근거와 migration 검토를 남깁니다. 이 작업을 커밋합니다.

## Task 3: 본문·실행·취소가 제한된 내부 endpoint를 추가합니다

**Files:** Chat `src/relationship_quest_chat/adapters/http/app.py`, 신규 `adapters/http/canonical_generation_read.py`, 기존 `adapters/http/bounded_calls.py`, `config.py`, 신규 `tests/test_canonical_generation_batch_http.py`, `tests/test_canonical_generation_read_capacity.py`, `docs/deployment/platform-api-chat-contract.md`를 변경합니다.

**Interfaces:** `POST /v1/generation-results:batchGet`은 기존 내부 token과 회원 header 인증을 적용합니다. Pydantic model은 extra fields를 거절하고 body owner를 받지 않습니다. run/job/client 문자열은 1–128자, attempt는 strict 양의 32-bit integer, terminalEventId는 strict 양의 64-bit integer, executionMode는 기존 enum으로 검증합니다. bool을 integer로 받지 않습니다. 과거 worker 결과 조회는 허용하지만 worker 실행은 하지 않습니다.

- [ ] chunked request, 없는/거짓 Content-Length, 64KiB 초과, 잘못된 JSON·필드·ID, 내부 인증 누락을 HTTP 테스트에 추가합니다. auth와 body 제한을 통과하기 전 repository가 실행되면 실패하도록 합니다.
- [ ] body를 수동으로 제한해서 읽은 뒤 JSON/model 검증을 수행합니다. streaming 요청이라도 다음 누적 상한을 넘지 않게 합니다.

```python
body = bytearray()
async with asyncio.timeout(1.0):
    async for chunk in request.stream():
        if len(body) + len(chunk) > 64 * 1024:
            raise CanonicalResultsTooLarge
        body.extend(chunk)
```

- [ ] batch 전용 실행 2개·대기자 8개·대기 250ms의 유한 admission을 구현합니다. 기존 `BoundedCallRunner`의 future 완료 후 permit 반환·shield 원칙을 재사용합니다. 새 제한은 기존 inline runner 호출의 동작을 바꾸지 않습니다. 취소된 HTTP 요청의 동기 SQL이 남아 있으면 계속 실행 자리를 차감합니다.
- [ ] 실행과 응답 준비 deadline은 2.5초이며, repository에 동일 monotonic deadline을 전달합니다. 전체 body를 직렬화한 실제 길이를 항목 48KiB·응답 1MiB와 비교하고, 초과하면 413을 반환합니다. 결과 JSON은 UTF-8, `ensure_ascii=False`, compact separator로 만듭니다.
- [ ] malformed 요청은 422, 인증 실패는 기존 인증 오류, missing/foreign은 동일 404, 정확한 완료 참조 불일치는 409, byte 초과는 413, capacity/deadline/DB 일시 실패는 재시도 가능한 503으로 매핑합니다. 내부 payload나 다른 owner 정보를 오류에 넣지 않습니다. API는 이 응답들을 기존 history-unavailable 계약으로 매핑합니다.
- [ ] 느린 동기 repository future를 두 개 막고 HTTP를 모두 취소한 뒤 세 번째 실행이 시작되지 않는지 검사합니다. future 완료 후 permit과 task registry가 0인지 확인하고, shutdown이 남은 future를 drain하는지 검사합니다.

```python
assert runner.running == 2
await cancel_http_observers()
assert runner.running == 2  # HTTP 취소는 동기 DB 완료를 뜻하지 않습니다.
release_database_operations()
await runner.close()
assert runner.running == 0
assert runner.retained_futures == 0
```

위 검사에 필요한 read-only counters와 bounded fake DB helper는 신규 capacity 테스트 파일에서 정의합니다. counter를 맞추기 위해 실제 future를 먼저 지우지 않습니다.

- [ ] `uv run pytest tests/test_canonical_generation_batch_http.py tests/test_canonical_generation_read_capacity.py tests/test_canonical_generation_read.py -q`를 통과시키고 내부 계약 문서와 함께 커밋합니다.

## Task 4: API의 페이지 hydration을 batch에 연결합니다

**Files:** API 신규 `app/services/character/chat_svc_batch.py`, 기존 `chat_svc_http.py`, `chat_svc.py`, `app/services/chat_stream/retrieval.py`, `app/services/conversation/service.py`, `app/config.py`, 신규 `tests/test_chat_history_batch.py`, 기존 `tests/routes/test_conversations_api.py`, `tests/services/test_cursor.py`, `tests/test_chat_stream_persistence.py`를 변경합니다.

**Interfaces:** API의 `GenerationReference`는 Task 1과 동일한 여섯 필드와 enum wire 값을 사용합니다. `ChatSvcRest.batch_generation_results(references: tuple[GenerationReference, ...], *, member_id: int, timeout: float) -> tuple[CanonicalGenerationResult, ...]`를 추가합니다. API 타입/strict decoder는 `chat_svc_batch.py`에 둡니다. `hydrate_history`의 기존 point 경로와 별도로 `hydrate_history_page`를 추가해 `list_messages`만 전환합니다.

- [ ] 100개의 서로 다른 READY 참조를 가진 최대 페이지에서 batch 5회·point GET 0회, 같은 turn의 여러 segment에서는 참조 중복 제거를 검사합니다. 이는 hydration의 호출 수이며 기존 foreground reconciliation은 별도 stub/계측으로 분리합니다.
- [ ] 기존 cursor의 owner와 timestamp 검사를 유지하고, `(coalesce(occurred_at, created_at), id)` 순서로 limit+1을 고른 뒤 lookahead를 제외합니다. DB transaction을 반환한 다음 remote hydration을 수행합니다.
- [ ] 이미 request cache에 있는 결과는 full immutable tuple과 READY 정체성이 검증된 경우에만 사용합니다. pending/negative 결과나 과거 attempt는 사용하지 않습니다. 남은 tuple을 20개씩 순차 조회하고 확인한 텍스트만 detached DTO로 옮깁니다. chunk의 원본 body와 cache는 필요한 범위를 넘겨 보관하지 않습니다.

```python
deadline = asyncio.get_running_loop().time() + 5.0
async with asyncio.timeout_at(deadline):
    for offset in range(0, len(references), 20):
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise ChatStreamUnavailable
        results = await rest.batch_generation_results(
            references[offset:offset + 20], member_id=member_id,
            timeout=min(3.0, remaining),
        )
        # strict decoder 검증 후 해당 page DTO에만 투영합니다.
```

- [ ] transport는 explicit history lane과 기존 전역 history 8개 예산을 사용합니다. 기존 `"/generation?"` 경로 추론에 의존하지 않습니다. `httpx.stream()`의 decoded byte iterator에서 누적 1MiB를 넘기 전에 중단하고, outer deadline 안에서 JSON을 해석합니다. Content-Length는 조기 거절의 보조 수단입니다.
- [ ] 순서·개수·모든 참조 필드·terminal·user fingerprint·segment index를 다시 검증합니다. 누락·추가·중복·재정렬·잘못된 attempt·oversize·404·503·timeout 중 하나라도 발생하면 페이지 전체를 기존 typed history-unavailable로 반환합니다. 자동 point fallback은 호출 수 spy로 금지합니다.
- [ ] legacy plaintext 행, 사진, call marker, timestamp tie, 잘못된/타인 cursor, 지연된 opening persistence, 조회 중 새 메시지, FREE의 여러 페이지와 exact final history를 회귀로 검증합니다. 페이지 밖 원문을 조회하거나 ORM에 새 원문을 쓰면 실패하도록 합니다.
- [ ] rollout flag `CHAT_HISTORY_BATCH_ENABLED`의 기본값은 false로 둡니다. false는 기존 경로, true는 batch만 사용합니다. true에서 endpoint가 없으면 조용히 point 경로로 돌아가지 않습니다. `list_conversations` 미리보기, reconciliation과 end point read는 그대로 둡니다.
- [ ] `.venv/bin/python -m pytest tests/test_chat_history_batch.py tests/routes/test_conversations_api.py tests/services/test_cursor.py tests/test_chat_stream_persistence.py tests/test_call_finalization_worker.py -q`를 실행합니다. 지연 opening과 admission-clock PG 회귀도 실행하고 커밋합니다.

## Task 5: 호환성 조사와 같은 부하 조건으로 검증합니다

**Files:** API `llmwiki/decisions/ADR-0005-opaque-cursor.md`, `docs/api-capacity.md`, Chat `docs/deployment/platform-api-chat-contract.md`, `scripts/capacity/api_server.py`, `scripts/capacity/operational_evidence.py`, 신규 날짜별 결과 문서를 변경합니다.

- [ ] API ADR-0005의 ID-only 설명을 실제 logical timestamp+ID 커서 동작으로 수정합니다. API 문서에 rollout flag·strict batch 실패·reconciliation 별도 비용을 기록하고 wiki validation과 agent skills sync를 통과시킵니다.
- [ ] 활성화 전 persisted result 크기를 SQL 집계로 조사합니다. 건수·최대값·크기 분포만 기록하고 원문·회원 ID는 출력하지 않습니다. 48KiB를 넘는 과거 항목이 있으면 켜지 않고 호환 처리안을 별도로 제시합니다. 무단 삭제·잘라내기·과거 report 수정은 하지 않습니다.
- [ ] Chat 전체 Ruff와 기존 serving/PG gate, API 실제 PostgreSQL·migration 전체 suite를 실행합니다. 원본·batch JSON 결과 동등성은 격리 fixture에서 검사하고 live 요청마다 이중 조회하는 shadow 경로는 만들지 않습니다.
- [ ] Chat capacity 도구에 batch flag의 명시적 전달과 호출 수·byte·대기·DB 실행·취소 후 남은 future 지표를 추가합니다. mock과 fixture에서만 성공하는 결과를 load proof로 취급하지 않습니다.
- [ ] 통화 계획 Task 5와 통합한 새 후보에서 기존 FREE 12, faults 100, overload 100, reconciliation, FREE 100 시험을 실행합니다. 모든 정상/의도된 거절·retry·정본·최종 cursor·회수 검사를 통과해야 합니다.
- [ ] Chat 저장소에서 다음 기존 profile을 사전 검증하고, 새 evidence 경로에서 실행합니다. 예시 출력 경로가 이미 있으면 덮어쓰지 않고 새로운 식별자를 사용합니다. 필요한 전용 PG와 환경은 기존 `scripts/capacity/runtime.py` 절차로 준비하고 기존 개발 컨테이너는 건드리지 않습니다.

```bash
# 원래 계획의 명령 형태입니다. 현재 synthetic-local profile은
# confirmed_provider_quota=false를 사용하므로 --require-confirmed로 실제
# provider quota 확인을 주장할 수 없습니다. quota 확인은 별도 외부 근거로 다룹니다.
uv run python scripts/capacity/run.py --profile normal-1000-probe --check
uv run python scripts/capacity/run.py --profile normal-1000-probe --api-source /private/tmp/api-capacity-1-5-20260908 --output /private/tmp/capacity-call-history-20260909/normal1000-01
```

- [ ] 기존 1 API·1 Chat·7×4 assessment, 1,000 logical calls·300 actors·15TPS·300초·8턴 동시 교체와 예산을 유지합니다. 정상 오류·missed 0과 기존 지연 threshold를 요구하며, history final-page 완전성·순서·정본 일치, call/run 고아·중복 0, claim·observer·credit·cursor와 소유 자원 회수를 검사합니다.
- [ ] RSS v2의 절대량·기울기·작업 수·독립 재현 규칙을 유지합니다. 300초로 장시간 누수를 판정하지 않고, 작은 증가만으로 나머지 필수 검증을 중단하지 않습니다. 완료 객체의 무제한 보존이 확인되면 수치와 관계없이 차단합니다.
- [ ] 이전 `normal1000-v2-03` FAIL과 source pins를 보존한 채 새 구현·검증·미확인 위험을 기록합니다. 같은 기준을 통과하지 못하면 이 두 변경의 효과와 남은 실패를 분리해 보고합니다. 실제 iOS·음성·provider·원격·다중 replica 검증 완료로 확대 해석하지 않습니다.

배포는 Chat endpoint 준비 → 호환·크기 점검 → API batch 사용 순서입니다. 명시적으로 flag를 끄면 기존 point 경로로 돌아가며, 원문 정본과 기존 target-aware API/projector는 보존합니다. 기존 C2 drain·rollback 제한을 바꾸지 않습니다. 최종 원격 반영 전 사용자 확인을 한 번 받은 뒤 진행합니다.
