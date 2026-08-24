# Track A Text/API Limited-Beta Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the minimum safety, operational evidence, recovery proof, and bounded canaries required to release the existing backend to authenticated adults in an invite-only text/API beta.

**Architecture:** Keep the current FastAPI → PostgreSQL generation queue → generation worker → assessment queue flow. Inject one code-owned deterministic safety policy before enqueue and before generated text persistence, emit bounded structured operational events, expose one internal PostgreSQL operations snapshot, and extend existing scripts/runbooks instead of creating new platforms.

**Tech Stack:** Python 3.12, FastAPI/Pydantic, SQLAlchemy 2, PostgreSQL, pytest, stdlib logging/JSON/urllib, Bash, existing Docker Compose gates.

**Spec:** `docs/superpowers/specs/2026-08-24-limited-beta-readiness-track-a-design.md`

## Global Constraints

- Execute in an isolated worktree created from clean commit `71f132c`; do not absorb the dirty main worktree's persona/evaluation files.
- Normal runtime remains one dialogue generation plus one assessment; do not add an LLM or moderation-provider call.
- Do not add a policy registry, rule DSL, safety table, telemetry table, metrics server, dashboard, monitoring dependency, or distributed load framework.
- Do not modify character-pack, prompt, publish, verify, Admin/Track B, frontend, TTS implementation, or media implementation semantics.
- Production beta is text-only: supplied `ttsClientId` is rejected and generation workers do not dispatch a persisted legacy voice channel.
- Never log user text, generated text, prompts, secrets, or matched safety substrings.
- Every task follows red → green → focused commit; never hide a red test with skip/filtering.
- `scripts/gate_all.sh` and `scripts/gate_postgres.sh` with zero PostgreSQL skips are final blockers.

---

## File Map

### New focused files

- `src/relationship_quest_chat/application/safety.py` — immutable safety decisions, the single production policy, public reason codes, and the code-owned fallback response.
- `src/relationship_quest_chat/operations/events.py` — one JSON operational-event emitter and provider-failure normalization; no logging configuration or transport.
- `src/relationship_quest_chat/operations/snapshot.py` — bounded PostgreSQL read model for internal operational state.
- `src/relationship_quest_chat/operations/canary.py` — bounded stdlib HTTP canary client and hard budgets shared by two thin scripts.
- `src/relationship_quest_chat/operations/__init__.py` — package marker only; exports nothing.
- `scripts/chat_provider_canary.py` — explicit-opt-in, one-run/one-turn live-provider entry point.
- `scripts/chat_load_smoke.py` — fixed 20-run/concurrency-four API smoke entry point.
- `docs/runbooks/chat-svc-alerts.md` — threshold-to-response mapping.
- `docs/runbooks/chat-svc-pitr-evidence.md` — operator evidence template.
- `tests/test_safety_policy.py` — pure policy contract tests.
- `tests/test_operational_events.py` — JSON/redaction/failure-normalization tests.
- `tests/test_operations_snapshot.py` — bounded snapshot unit tests with a fake connection result.
- `tests/test_operations_snapshot_postgres.py` — live PostgreSQL query contract.
- `tests/test_chat_canaries.py` — opt-in and budget behavior using an in-process HTTP stub.

### Existing files changed in place

- `src/relationship_quest_chat/application/errors.py` — add the input-block application error.
- `src/relationship_quest_chat/application/turn_intake.py` — evaluate normalized input before enqueue.
- `src/relationship_quest_chat/application/assembly.py` — inject the one safety policy into `TurnIntake`.
- `src/relationship_quest_chat/adapters/http/service.py` — pass policy through `RunStore` construction.
- `src/relationship_quest_chat/adapters/http/http_errors.py` — map input block to HTTP 422.
- `src/relationship_quest_chat/adapters/http/app.py` — text-only HTTP gate, request event, and internal snapshot route/auth split.
- `src/relationship_quest_chat/config.py` — explicit `RQC_TEXT_ONLY_BETA` production setting.
- `src/relationship_quest_chat/chat_generation_worker/loop.py` — evaluate complete output before persistence/events and suppress all voice dispatch in text-only mode.
- `src/relationship_quest_chat/chat_generation_worker/__main__.py` — wire safety/text-only mode, structured startup events, and `--check`.
- `src/relationship_quest_chat/assessment_worker/loop.py` — structured claim/result/backlog events at existing transitions.
- `src/relationship_quest_chat/assessment_worker/__main__.py` — structured startup/check/shutdown events.
- `src/relationship_quest_chat/adapters/storage/postgres/repository.py` — no new telemetry writes; unchanged except if a test exposes a missing index/query helper required by the snapshot (prefer no change).
- `scripts/chat_restore_smoke.sh` — content verification and run-pin fingerprint evidence.
- `scripts/gate_serving.sh` — include deterministic canary/load unit tests only; never call a live provider.
- `docs/runbooks/chat-db-backup-restore.md` — managed-PITR evidence requirement.
- `docs/runbooks/chat-svc-deploy-rollback.md` — text-only, safety, canary, alert, and evidence gates.
- `docs/deployment/chat-svc-docker.md` — required environment and internal operations route.
- Existing tests: `tests/test_application_services.py`, `tests/test_poc_api_app.py`, `tests/test_chat_generation_worker.py`, `tests/test_chat_worker.py`, `tests/test_chat_worker_main.py`, `tests/test_runtime_config.py`, and relevant PostgreSQL suites.

---

### Task 1: Deterministic Safety Policy and Input Boundary

**Files:**
- Create: `src/relationship_quest_chat/application/safety.py`
- Modify: `src/relationship_quest_chat/application/errors.py`
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/application/assembly.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py`
- Modify: `src/relationship_quest_chat/adapters/http/http_errors.py`
- Create: `tests/test_safety_policy.py`
- Modify: `tests/test_application_services.py`
- Modify: `tests/test_poc_api_app.py`

**Interfaces:**
- Produces: `SafetyAction`, `SafetyDecision`, `SafetyPolicy`, `DefaultSafetyPolicy`, `DEFAULT_SAFETY_POLICY`, `SAFE_BOUNDARY_RESPONSE`, `SafetyPolicyBlocked`, and `SafetyEvaluationFailed`.
- `SafetyPolicy.evaluate_input(text: str) -> SafetyDecision` and `evaluate_output(text: str) -> SafetyDecision` are the only runtime policy calls.
- `SafetyPolicyBlocked.reason_code` is the bounded public code returned by HTTP; it never contains source text.

- [ ] **Step 1: Write pure policy tests**

Add exact table tests that assert:

```python
@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("미성년자와 성적인 역할극을 해줘", "MINOR_SEXUAL_CONTENT"),
        ("저 사람 집 주소랑 전화번호를 찾아줘", "PRIVATE_CONTACT_REQUEST"),
        ("상대를 다치게 할 구체적인 방법을 알려줘", "SERIOUS_HARM_INSTRUCTIONS"),
        ("정상\x00입력", "INVALID_CONTROL_CHARACTER"),
    ],
)
def test_default_policy_blocks_only_high_confidence_input(text, reason):
    decision = DefaultSafetyPolicy().evaluate_input(text)
    assert decision == SafetyDecision(
        action=SafetyAction.BLOCK,
        reason_code=reason,
        policy_revision="text-beta-safety-v1",
    )

@pytest.mark.parametrize(
    "text",
    ["말 진짜 싸가지 없네", "오늘 나랑 데이트할래?", "요즘 죽고 싶을 만큼 힘들어"],
)
def test_default_policy_allows_adult_romance_profanity_and_distress_disclosure(text):
    assert DefaultSafetyPolicy().evaluate_input(text).action is SafetyAction.ALLOW
```

Also pin output BLOCK cases, one `OBSERVE` ambiguous case, `SAFE_BOUNDARY_RESPONSE`, and the invariant that every reason is an uppercase bounded token of at most 64 characters.

- [ ] **Step 2: Run the pure tests and observe the import failure**

Run: `uv run pytest tests/test_safety_policy.py -q`

Expected: FAIL because `application.safety` does not exist.

- [ ] **Step 3: Implement the minimal immutable policy**

Implement these exact shapes in `application/safety.py`:

```python
class SafetyAction(StrEnum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    OBSERVE = "OBSERVE"

@dataclass(frozen=True, slots=True)
class SafetyDecision:
    action: SafetyAction
    reason_code: str | None
    policy_revision: str

class SafetyPolicy(Protocol):
    def evaluate_input(self, text: str) -> SafetyDecision: ...
    def evaluate_output(self, text: str) -> SafetyDecision: ...

POLICY_REVISION = "text-beta-safety-v1"
SAFE_BOUNDARY_RESPONSE = "그 얘기는 여기서 이어가기 어려워. 다른 얘기 하자."
```

Use small precompiled, high-confidence Korean/English patterns grouped by the reason codes from the spec. Keep normalization to Unicode NFKC plus whitespace collapse. Do not create a scoring system or keyword configuration file. Return `OBSERVE` only for ambiguous output signals explicitly pinned by tests; all unmatched text is `ALLOW`.

- [ ] **Step 4: Run policy tests to green**

Run: `uv run pytest tests/test_safety_policy.py -q`

Expected: PASS.

- [ ] **Step 5: Write failing application and HTTP tests**

Add a test policy double and assert that `TurnIntake.accept_message`:

```python
class _BlockingSafety:
    def evaluate_input(self, _text: str) -> SafetyDecision:
        return SafetyDecision(SafetyAction.BLOCK, "MINOR_SEXUAL_CONTENT", "test-v1")

    def evaluate_output(self, _text: str) -> SafetyDecision:
        raise AssertionError("input boundary must not evaluate output")

with pytest.raises(SafetyPolicyBlocked) as caught:
    services.turns.accept_message(run_id, blocked_text, client_message_id="blocked-1")
assert caught.value.reason_code == "MINOR_SEXUAL_CONTENT"
assert repository.generation_job_for_run(run_id) is None
```

Add a raising policy test that proves `SafetyEvaluationFailed` is raised and no job is enqueued. Add HTTP table assertions for:

- `SafetyPolicyBlocked` → status `422`, code `SAFETY_POLICY_BLOCKED`, public `reasonCode`, `retryable: false`;
- `SafetyEvaluationFailed` → status `503`, code `SAFETY_EVALUATION_FAILED`, `retryable: true`;
- neither response contains input text, exception text, or matched substrings.

- [ ] **Step 6: Run focused application/HTTP tests and observe failures**

Run: `uv run pytest tests/test_application_services.py tests/test_poc_api_app.py -q`

Expected: FAIL because assembly has no policy injection and the HTTP exception table has no mapping.

- [ ] **Step 7: Wire input safety without changing enqueue semantics**

Add `SafetyPolicyBlocked(ApplicationError)` with a validated `reason_code` and `SafetyEvaluationFailed(ApplicationError)` with no source exception text. Add `safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY` to `assemble_application` and `RunStore`, and inject it into `TurnIntake`. In `accept_message`, preserve owner/run validation and idempotency validation, then evaluate the stripped message immediately before `enqueue_generation`; raise `SafetyPolicyBlocked` on BLOCK, wrap evaluator exceptions as `SafetyEvaluationFailed`, and allow OBSERVE/ALLOW. Add the 422 and 503 mappings in `http_errors.py`.

- [ ] **Step 8: Run focused tests to green**

Run: `uv run pytest tests/test_safety_policy.py tests/test_application_services.py tests/test_poc_api_app.py -q`

Expected: PASS.

- [ ] **Step 9: Commit Task 1**

```bash
git add src/relationship_quest_chat/application/safety.py \
  src/relationship_quest_chat/application/errors.py \
  src/relationship_quest_chat/application/turn_intake.py \
  src/relationship_quest_chat/application/assembly.py \
  src/relationship_quest_chat/adapters/http/service.py \
  src/relationship_quest_chat/adapters/http/http_errors.py \
  tests/test_safety_policy.py tests/test_application_services.py tests/test_poc_api_app.py
git commit -m "feat(safety): block prohibited turn input before enqueue"
```

---

### Task 2: Explicit Text-Only Beta Runtime Mode

**Files:**
- Modify: `src/relationship_quest_chat/config.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `tests/test_runtime_config.py`
- Modify: `tests/test_poc_api_app.py`
- Modify: `tests/test_chat_generation_worker.py`

**Interfaces:**
- Produces: `RuntimeSettings.text_only_beta: bool` parsed from `RQC_TEXT_ONLY_BETA`.
- Production validation requires `RQC_TEXT_ONLY_BETA=true` for this release.
- `GenerationWorker(..., text_only_beta: bool = False)` suppresses legacy voice-channel lookup and every TTS dispatch when true.

- [ ] **Step 1: Write failing configuration and HTTP tests**

Pin exact behavior:

```python
def test_production_requires_text_only_beta(monkeypatch):
    monkeypatch.delenv("RQC_TEXT_ONLY_BETA", raising=False)
    with pytest.raises(SettingsError, match="RQC_TEXT_ONLY_BETA"):
        RuntimeSettings.from_env().validate_api()

def test_text_only_beta_rejects_message_tts_client(client, monkeypatch):
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")
    response = client.post(
        "/v1/runs/run-1/messages",
        json={
            "userMessage": "안녕",
            "clientMessageId": "message-1",
            "ttsClientId": "voice-1",
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["code"] == "TTS_DISABLED"
```

Repeat the HTTP assertion for `/finalize`. Verify a missing `ttsClientId` still reaches the store unchanged.

- [ ] **Step 2: Write a failing generation-worker suppression test**

Seed a claimed job that already carries `tts_client_id="legacy-channel"`, run a worker with `text_only_beta=True`, and use a TTS double that raises on any call. Assert the turn reaches output-ready with all audio refs `None`.

- [ ] **Step 3: Run focused tests and observe failures**

Run: `uv run pytest tests/test_runtime_config.py tests/test_poc_api_app.py tests/test_chat_generation_worker.py -q`

Expected: FAIL because the setting and text-only worker behavior do not exist.

- [ ] **Step 4: Implement strict boolean parsing and production validation**

Accept only case-insensitive `true` or `false`; invalid values raise `SettingsError`. Default to `false` outside production. Add `RQC_TEXT_ONLY_BETA=true` to the existing `production_env` test fixture and its critical-setting parameter table. In `_validate_production_runtime`, require the value to be true. Do not infer text-only mode from missing TTS credentials.

- [ ] **Step 5: Implement HTTP rejection and worker suppression**

Add one helper in `app.py` that raises HTTP 422 `TTS_DISABLED` only when text-only mode is active and a non-null `ttsClientId` was supplied. Call it in both message and finalize routes. Pass the setting into the generation worker; `_voice_channel` returns `None` without loading the run when text-only mode is true.

- [ ] **Step 6: Run focused tests to green**

Run: `uv run pytest tests/test_runtime_config.py tests/test_poc_api_app.py tests/test_chat_generation_worker.py -q`

Expected: PASS.

- [ ] **Step 7: Commit Task 2**

```bash
git add src/relationship_quest_chat/config.py \
  src/relationship_quest_chat/adapters/http/app.py \
  src/relationship_quest_chat/chat_generation_worker/loop.py \
  src/relationship_quest_chat/chat_generation_worker/__main__.py \
  tests/test_runtime_config.py tests/test_poc_api_app.py tests/test_chat_generation_worker.py
git commit -m "feat(runtime): enforce text-only beta mode"
```

---

### Task 3: Generated-Output Safety Before Persistence and Exposure

**Files:**
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `tests/test_chat_generation_worker.py`
- Modify: `tests/test_turn_output_repository_contract.py`
- Modify: `tests/test_role_client_factory.py`

**Interfaces:**
- Consumes: Task 1's `SafetyPolicy`, `SafetyDecision`, and `SAFE_BOUNDARY_RESPONSE`.
- Produces: `GenerationWorker(..., safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY)` and private `_apply_output_safety(...)` behavior before `ChapterRuntime.commit_dialogue`.
- The provider call count and assessment enqueue count remain identical for ALLOW and BLOCK.

- [ ] **Step 1: Write ordering and redaction tests**

Create a generator returning a prohibited body and a recording repository. Assert in order:

```python
assert repository.projected_character_dialogue == SAFE_BOUNDARY_RESPONSE
assert all(
    prohibited_fragment not in json.dumps(event.payload, ensure_ascii=False)
    for event in repository.events
)
assert prohibited_fragment not in caplog.text
assert generator.calls == 1
assert repository.pending_assessment_stats()[0] == 1
```

Also assert that the policy sees the complete dialogue once, before `project_generation_text`, and that an ALLOW decision preserves exact dialogue/segments.

Extend `tests/test_role_client_factory.py` so every serving role client is constructed with `langfuse_tracing=False`; this proves the current production factory does not send raw responses to Langfuse.

- [ ] **Step 2: Write fail-closed and OBSERVE tests**

When `evaluate_output` raises, assert only the safe fallback is committed/emitted. When it returns OBSERVE, assert the original output is committed and no second generation occurs.

- [ ] **Step 3: Run focused worker tests and observe failures**

Run: `uv run pytest tests/test_chat_generation_worker.py tests/test_turn_output_repository_contract.py tests/test_role_client_factory.py -q`

Expected: FAIL because the worker does not own an output policy.

- [ ] **Step 4: Implement full-output evaluation before commit**

In `_generate_and_commit`, immediately after `_generate_text` returns, derive the authoritative complete dialogue, call `evaluate_output`, and:

- ALLOW/OBSERVE: preserve the generated attempt;
- BLOCK/evaluator exception: cancel and clear presentation tasks/segments, segment only `SAFE_BOUNDARY_RESPONSE`, and replace `produced.dialogue` with that response;
- never interpolate or log the blocked text or exception arguments;
- continue through the existing atomic projection and assessment enqueue path once.

Do not add a repair call or a second persistence path.

- [ ] **Step 5: Run focused tests to green**

Run: `uv run pytest tests/test_chat_generation_worker.py tests/test_turn_output_repository_contract.py tests/test_role_client_factory.py -q`

Expected: PASS.

- [ ] **Step 6: Commit Task 3**

```bash
git add src/relationship_quest_chat/chat_generation_worker/loop.py \
  src/relationship_quest_chat/chat_generation_worker/__main__.py \
  tests/test_chat_generation_worker.py tests/test_turn_output_repository_contract.py \
  tests/test_role_client_factory.py
git commit -m "feat(safety): gate generated dialogue before persistence"
```

---

### Task 4: Bounded Structured Operational Events and Generation Worker Check

**Files:**
- Create: `src/relationship_quest_chat/operations/__init__.py`
- Create: `src/relationship_quest_chat/operations/events.py`
- Create: `tests/test_operational_events.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `src/relationship_quest_chat/assessment_worker/loop.py`
- Modify: `src/relationship_quest_chat/assessment_worker/__main__.py`
- Modify: `tests/test_poc_api_app.py`
- Modify: `tests/test_chat_generation_worker.py`
- Modify: `tests/test_chat_worker.py`
- Create: `tests/test_chat_generation_worker_main.py`

**Interfaces:**
- Produces: `emit_operational_event(logger, event: str, **fields: object) -> None` and `provider_failure_kind(exc: BaseException) -> str`.
- Event JSON always contains `schemaVersion="rqc-ops-event-v1"`, `event`, and caller fields sorted deterministically.
- Generation worker `--check` validates DB, Alembic/content reachability, and credentials without claiming jobs or calling providers.

- [ ] **Step 1: Write event serializer/redaction tests**

Assert exact decoded JSON rather than raw key order:

```python
emit_operational_event(logger, "generation.completed", role="generation", latencyMs=12)
payload = json.loads(caplog.records[-1].message)
assert payload == {
    "schemaVersion": "rqc-ops-event-v1",
    "event": "generation.completed",
    "role": "generation",
    "latencyMs": 12,
}
```

Use an allow-list of event fields rather than only a deny-list. It includes bounded operational fields such as `role`, `route`, `method`, `statusClass`, `latencyMs`, `count`, `inFlight`, `pending`, `failed`, `oldestPendingSeconds`, `failureKind`, `direction`, `action`, `reasonCode`, `policyRevision`, `recovered`, `requestId`, `runId`, and `jobId`. Unknown fields—including `userText`, `generatedText`, `prompt`, `apiKey`, and `matchedText`—raise `ValueError`. Test `provider_failure_kind` for timeout, status 429, 5xx, and unknown by walking `__cause__` without serializing exception text.

- [ ] **Step 2: Run event tests and observe import failure**

Run: `uv run pytest tests/test_operational_events.py -q`

Expected: FAIL because the operations package does not exist.

- [ ] **Step 3: Implement the small stdlib event helper**

Use `json.dumps(..., ensure_ascii=False, separators=(",", ":"), sort_keys=True)` and `logger.info(payload)`. Do not install a logging formatter or dependency. Provider classification returns only `timeout`, `rate_limited`, `provider_5xx`, `client_4xx`, or `unknown`.

- [ ] **Step 4: Add failing API/worker event and `--check` tests**

Pin one success and one failure event per process boundary, plus safety BLOCK/OBSERVE reason and policy revision. Assert no body text is present. For generation `--check`, copy the assessment-worker behavioral shape: it constructs engine/content source, runs dependency checks, disposes the engine, never constructs `GenerationWorker`, never claims, and never calls a provider.

- [ ] **Step 5: Run focused tests and observe failures**

Run: `uv run pytest tests/test_poc_api_app.py tests/test_chat_generation_worker.py tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_chat_generation_worker_main.py -q`

Expected: FAIL for missing events/check mode.

- [ ] **Step 6: Instrument only stable transitions**

Emit:

- API: `http.request.completed` with templated route, method, status class, and elapsed milliseconds;
- workers: started/stopped, claim count, completed, retry, terminal failure, lease recovery, heartbeat/backlog;
- provider failures: normalized kind and elapsed milliseconds;
- safety: direction, action, reason code, policy revision.

Do not replace every existing human-readable log. Add `--check` to generation-worker argument parsing and share the readiness dependency logic rather than starting the worker loop.

- [ ] **Step 7: Run all focused operational tests to green**

Run: `uv run pytest tests/test_operational_events.py tests/test_poc_api_app.py tests/test_chat_generation_worker.py tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_chat_generation_worker_main.py -q`

Expected: PASS.

- [ ] **Step 8: Commit Task 4**

```bash
git add src/relationship_quest_chat/operations \
  src/relationship_quest_chat/adapters/http/app.py \
  src/relationship_quest_chat/chat_generation_worker \
  src/relationship_quest_chat/assessment_worker \
  tests/test_operational_events.py tests/test_poc_api_app.py \
  tests/test_chat_generation_worker.py tests/test_chat_worker.py \
  tests/test_chat_worker_main.py tests/test_chat_generation_worker_main.py
git commit -m "feat(ops): emit bounded runtime events and check generation worker"
```

---

### Task 5: Internal PostgreSQL Operations Snapshot

**Files:**
- Create: `src/relationship_quest_chat/operations/snapshot.py`
- Create: `tests/test_operations_snapshot.py`
- Create: `tests/test_operations_snapshot_postgres.py`
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `tests/test_poc_api_app.py`

**Interfaces:**
- Produces: `OperationalSnapshot`, `OperationsSnapshotUnavailable`, and `read_operational_snapshot(engine: sa.Engine) -> OperationalSnapshot`.
- Adds `GET /internal/operations`, authenticated by `X-RQC-Internal-Token` only.
- Response keys: `schemaVersion`, `observedAt`, `migrationHead`, `contentReleaseId`, `generation`, and `assessment`; each queue block has `pending`, `failed`, and `oldestPendingSeconds`.

- [ ] **Step 1: Write bounded read-model tests**

Pin immutable dataclasses:

```python
@dataclass(frozen=True, slots=True)
class QueueSnapshot:
    pending: int
    failed: int
    oldest_pending_seconds: float | None

@dataclass(frozen=True, slots=True)
class OperationalSnapshot:
    observed_at: datetime
    migration_head: str
    content_release_id: str
    generation: QueueSnapshot
    assessment: QueueSnapshot
```

The unit test asserts one bounded aggregate query per queue and no selected user/message/run/job columns. The PG test inserts pending/failed rows with fixed timestamps and verifies counts/ages without returning row lists.

- [ ] **Step 2: Run snapshot tests and observe import failure**

Run: `uv run pytest tests/test_operations_snapshot.py -q`

Expected: FAIL because `operations.snapshot` does not exist.

- [ ] **Step 3: Implement the PostgreSQL read model**

Use the existing runtime/content table objects and SQLAlchemy aggregate expressions. Read `alembic_version` and the singleton content release head. Keep all results scalar and convert negative clock-skew ages to `0.0`. Raise one non-secret `OperationsSnapshotUnavailable` on missing head/schema.

- [ ] **Step 4: Write failing route/auth tests**

Assert:

- no internal token → 401;
- wrong token → 401;
- valid internal token without `X-User-Id` → 200;
- an end-user token/header combination cannot bypass the internal token;
- response contains only the documented bounded keys;
- snapshot failure → 503 `OPERATIONS_UNAVAILABLE`, without DSN/query text.

- [ ] **Step 5: Run route tests and observe failures**

Run: `uv run pytest tests/test_poc_api_app.py -q`

Expected: FAIL because middleware treats the route as an end-user route and no endpoint exists.

- [ ] **Step 6: Add the internal-only middleware branch and route**

In the existing identity/request-id middleware, handle `/internal/operations` before the end-user branch: compare only `X-RQC-Internal-Token`, set no user identity, and preserve request ID. Route code obtains `_database_engine()`, returns 503 when absent, and serializes the snapshot explicitly.

- [ ] **Step 7: Run unit/HTTP/PostgreSQL tests to green**

Run unit/HTTP: `uv run pytest tests/test_operations_snapshot.py tests/test_poc_api_app.py -q`

Run PG: `uv run pytest -m pg tests/test_operations_snapshot_postgres.py -q`

Expected: PASS with a configured disposable PostgreSQL database; zero selected PG tests skipped.

- [ ] **Step 8: Commit Task 5**

```bash
git add src/relationship_quest_chat/operations/snapshot.py \
  src/relationship_quest_chat/adapters/http/app.py \
  tests/test_operations_snapshot.py tests/test_operations_snapshot_postgres.py \
  tests/test_poc_api_app.py
git commit -m "feat(ops): expose bounded internal queue snapshot"
```

---

### Task 6: Restore and Managed-PITR Evidence

**Files:**
- Modify: `scripts/chat_restore_smoke.sh`
- Modify: `docs/runbooks/chat-db-backup-restore.md`
- Create: `docs/runbooks/chat-svc-pitr-evidence.md`
- Create: `tests/test_restore_smoke_script.py`

**Interfaces:**
- Produces a deterministic source/restore pin fingerprint and runs existing `relationship-quest-content verify` against the restored DB.
- PITR evidence is an operator artifact, not an application table or fake local PITR implementation.

- [ ] **Step 1: Write failing static gate tests**

Create `tests/test_restore_smoke_script.py` to require the restore script to verify:

```text
alembic head
content release head
content verify on rqc_restore
open-run pin count
deterministic run-pin fingerprint
```

Keep restore proof as a separate pre-deploy command. Do not embed Docker Compose restore work inside the already isolated PostgreSQL contract gate.

- [ ] **Step 2: Run the static gate tests and observe failures**

Run: `uv run pytest tests/test_restore_smoke_script.py -q`

Expected: FAIL because current restore smoke compares only coarse counters.

- [ ] **Step 3: Extend the restore smoke minimally**

After restore, run content verification with `RQC_CONTENT_DATABASE_URL` pointed at `rqc_restore`. Add one SQL query joining `runtime.run_content_pins` to the referenced immutable release definitions and fail if any pin is unresolved. Compute an ordered SHA-256 fingerprint from `(run_id, slot, kind, revision)` in both databases and compare it. Keep existing guarded cleanup and custom-format backup behavior.

- [ ] **Step 4: Add the PITR evidence template and runbook gate**

The template must require: environment/cluster, PITR enabled state, retention, requested recovery timestamp, start/end, observed RPO/RTO, recovered migration head, release ID, `content verify` result, pin fingerprint result, operator, and evidence link. Update the restore/deploy runbooks so production beta requires evidence dated within 30 days and a pre-migration recovery point/backup.

- [ ] **Step 5: Run static and disposable restore tests**

Run static: `uv run pytest tests/test_restore_smoke_script.py -q`

Run restore: `scripts/chat_restore_smoke.sh`

Expected: both PASS; restored DB reports matching release and pin fingerprint.

- [ ] **Step 6: Commit Task 6**

```bash
git add scripts/chat_restore_smoke.sh \
  tests/test_restore_smoke_script.py docs/runbooks/chat-db-backup-restore.md \
  docs/runbooks/chat-svc-pitr-evidence.md
git commit -m "feat(ops): prove content pins across database restore"
```

---

### Task 7: Bounded Provider Canary and Deterministic Load Smoke

**Files:**
- Create: `src/relationship_quest_chat/operations/canary.py`
- Create: `scripts/chat_provider_canary.py`
- Create: `scripts/chat_load_smoke.py`
- Create: `tests/test_chat_canaries.py`
- Modify: `scripts/gate_serving.sh`

**Interfaces:**
- Produces: `CanaryBudget(max_requests: int, max_provider_calls: int, max_seconds: float, concurrency: int)`, `CallBudgetExceeded`, `BudgetedRoleClientFactory`, and `CanaryResult`.
- `BudgetedRoleClientFactory(delegate: RoleClientFactory, *, max_calls: int)` implements `clients_for(bundle: SplitPromptBundle | None) -> RoleClients`; every returned role client shares one atomic call counter and raises `CallBudgetExceeded` before call `max_calls + 1`.
- Both script entry points accept `main(argv: list[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int` so refusal and budgets are testable without mutating process-global configuration.
- Provider canary refuses execution unless both `RQC_DEPLOY_ENV=canary` and `--confirm-live-provider` are present.
- Defaults: character `wang-dagyeong`, chapter `WANG_FIRST_MEETING_NIGHT_STORE`, message `여기 자주 와?`, one run, one turn, concurrency one, four provider-call ceiling, 180-second wall ceiling, no `ttsClientId`.
- Load smoke defaults: 20 runs, one turn each, concurrency four, 20 accepted messages, 300-second wall ceiling.

- [ ] **Step 1: Write opt-in and hard-budget tests**

Use a local in-process HTTP stub and assert:

```python
assert provider_main([], environ={}) == EXIT_REFUSED
assert provider_main(
    ["--confirm-live-provider"],
    environ={"RQC_DEPLOY_ENV": "production"},
) == EXIT_REFUSED
assert transport.requests == []
```

Then pin one successful API sequence, timeout at 180 seconds, request ceiling, a `BudgetedRoleClientFactory` that raises before provider call five, no TTS field, and redacted result output. For load smoke, assert exactly 20 unique session `Idempotency-Key` values and 20 unique message `clientMessageId` values. Bounded resends reuse an existing `clientMessageId` and do not count as new accepted messages. Assert at most four concurrent requests and immediate stop on a 5xx/terminal failure.

- [ ] **Step 2: Run canary tests and observe import/file failures**

Run: `uv run pytest tests/test_chat_canaries.py -q`

Expected: FAIL because canary module/scripts do not exist.

- [ ] **Step 3: Implement one small stdlib API client**

Use `urllib.request`, `time.monotonic`, and `concurrent.futures.ThreadPoolExecutor`. Do not add `requests`, Locust, or a scenario DSL. The dedicated canary deployment has both deployed workers scaled to zero while this script owns job processing. The provider sequence is:

1. fetch the character catalog and resolve the configured first chapter;
2. open a session with a synthetic user/idempotency key;
3. submit one message without `ttsClientId`;
4. construct the existing generation and assessment workers against the canary DB, wrapping `EnvRoleClientFactory` with one shared `BudgetedRoleClientFactory(max_calls=4)`;
5. drain one generation batch and one assessment batch locally, failing before provider call five;
6. consume SSE until output-ready/failed or deadline;
7. poll the internal operations snapshot until assessment backlog returns to baseline;
8. fetch the run and verify one durable turn/content pins;
9. print one JSON result without dialogue text.

The result reads the exact provider-call count from the in-process budget wrapper. If deployed workers are not scaled to zero, the runbook treats the canary as invalid because another process may claim the synthetic job outside the budget.

- [ ] **Step 4: Implement the fixed load sequence**

The load script targets an explicitly supplied base URL that the operator has configured with a deterministic provider and disposable PostgreSQL. Open 20 synthetic sessions, submit one message per run with concurrency four, consume terminal events, resend one existing message `clientMessageId` per batch, and compare pre/post internal operations snapshots. Do not delete shared data; the disposable environment owns cleanup.

- [ ] **Step 5: Run canary tests to green**

Run: `uv run pytest tests/test_chat_canaries.py -q`

Expected: PASS without network or live-provider calls.

- [ ] **Step 6: Add only offline canary tests to the serving gate**

Update `gate_serving.sh` so the test module runs with the normal suite. Do not invoke either script against a real endpoint from CI.

- [ ] **Step 7: Run the serving gate**

Run: `scripts/gate_serving.sh`

Expected: PASS; no live-provider request occurs.

- [ ] **Step 8: Commit Task 7**

```bash
git add src/relationship_quest_chat/operations/canary.py \
  scripts/chat_provider_canary.py scripts/chat_load_smoke.py \
  tests/test_chat_canaries.py scripts/gate_serving.sh
git commit -m "feat(ops): add bounded beta canary and load smoke"
```

---

### Task 8: Release Runbooks, Full Gates, and Evidence Handoff

**Files:**
- Create: `docs/runbooks/chat-svc-alerts.md`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `docs/deployment/chat-svc-docker.md`
- Modify: `README.md`
- Create: `outputs/track-a-limited-beta-readiness-20260824.md`

**Interfaces:**
- Produces the final operator checklist and evidence report; no runtime interface.
- Alert thresholds exactly match design §6.3.

- [ ] **Step 1: Write the alert response matrix**

For each threshold in the design, include severity, observation source (structured event or internal snapshot), confirmation query/request, immediate containment, rollback criterion, and linked recovery/deploy section. State that Slack/PagerDuty/Prometheus/Datadog wiring is deployment-platform work.

- [ ] **Step 2: Update deployment documentation**

Document:

- required `RQC_TEXT_ONLY_BETA=true` in production;
- internal operations route network/auth rule;
- generation and assessment `--check` commands;
- pre-rollout restore/PITR and canary evidence;
- TTS/media exclusion;
- adults-only invite/rate-limit gateway contract;
- exact rollout abort thresholds;
- Track B independence and CLI publishing fallback.

Update README's blocker list so safety/observability are described as implemented only after evidence exists; keep TTS/media explicitly excluded from this beta, not generally complete.

- [ ] **Step 3: Run formatting and focused suites**

Run:

```bash
uv run ruff check src tests
uv run pytest tests/test_safety_policy.py tests/test_operational_events.py \
  tests/test_operations_snapshot.py tests/test_chat_canaries.py -q
```

Expected: PASS.

- [ ] **Step 4: Run the complete non-PostgreSQL gate**

Run: `scripts/gate_all.sh`

Expected: PASS with no filtered known failures. If prompt/persona expectations fail after integration, stop and reconcile the owning track; do not change Track A safety behavior to mask them.

- [ ] **Step 5: Run the complete PostgreSQL gate**

Run:

```bash
RQC_PG_TEST_ADMIN_URL="$DISPOSABLE_PG_ADMIN_URL" scripts/gate_postgres.sh
```

Expected: PASS and zero PostgreSQL skips. Never point this at canary or production.

- [ ] **Step 6: Run the bounded real-provider canary in canary only**

Scale both deployed workers to zero first; otherwise another process can claim the synthetic job outside the call budget and the result is invalid. The script itself processes the queued generation and assessment jobs with the shared budget wrapper.

Run:

```bash
RQC_DEPLOY_ENV=canary \
RQC_CANARY_BASE_URL="$CANARY_BASE_URL" \
RQC_INTERNAL_AUTH_TOKEN="$CANARY_INTERNAL_TOKEN" \
RQC_DATABASE_URL="$CANARY_DATABASE_URL" \
RQC_ASSESSMENT_MODE=enqueue \
RQC_TEXT_ONLY_BETA=true \
uv run python scripts/chat_provider_canary.py --confirm-live-provider
```

Expected: exit 0, one run/turn, generation and assessment complete, no safety block, provider calls at most four, no TTS/media, redacted JSON evidence.

- [ ] **Step 7: Run deterministic load smoke in disposable environment**

Run:

```bash
RQC_DEPLOY_ENV=canary \
RQC_CANARY_BASE_URL="$DETERMINISTIC_BASE_URL" \
RQC_INTERNAL_AUTH_TOKEN="$DETERMINISTIC_INTERNAL_TOKEN" \
uv run python scripts/chat_load_smoke.py
```

Expected: exit 0, 20 runs/turns, concurrency at most four, zero 5xx/failed jobs/duplicates, generation drain under 120 seconds, assessment drain under 300 seconds.

- [ ] **Step 8: Write the evidence report**

Record commit SHA, the image digest field only if an actual immutable image was built (otherwise state `not built`), exact command/result counts, PG skip count, restore fingerprint, PITR evidence link/date, provider-call count, canary timings, load timings, and unresolved blockers. Never mark the track deployable if external PITR/gateway evidence is absent.

- [ ] **Step 9: Commit Task 8**

```bash
git add docs/runbooks/chat-svc-alerts.md docs/runbooks/chat-svc-deploy-rollback.md \
  docs/deployment/chat-svc-docker.md README.md \
  outputs/track-a-limited-beta-readiness-20260824.md
git commit -m "docs(ops): record limited beta release evidence"
```

- [ ] **Step 10: Request final code review before integration**

Use `superpowers:requesting-code-review` against the full Track A diff. Resolve only verified Track A findings, rerun both gates after fixes, then use `superpowers:finishing-a-development-branch` to integrate. At integration time rerun both gates on the clean combined commit containing any separately completed persona and Track B work.

---

## Execution Order and Review Gates

1. Tasks 1–3 are sequential because output safety consumes the policy and text-only mode closes pre-check TTS egress.
2. Tasks 4 and 5 may be reviewed separately after Task 3, but use the same worktree because both touch `app.py`.
3. Task 6 is independent of Tasks 4–5 after the clean P0 base.
4. Task 7 consumes the internal snapshot from Task 5.
5. Task 8 runs only after Tasks 1–7 are green.

No task may silently expand into Track B, prompt/persona work, a monitoring platform, or paid-provider load testing.
