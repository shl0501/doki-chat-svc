# generation-worker Concurrent Jobs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let one generation-worker process run up to K dialogue jobs at the same time so later users are not blocked from reaching the LLM until earlier turns finish.

**Architecture:** Keep PostgreSQL jobs, leases, and events as the source of truth. Change only the generation-worker scheduler: an asyncio loop owns at most K in-flight Tasks; each Task runs the existing sentence/TTS/media pipeline; blocking `generate` / TTS / media / sync repository calls go through `asyncio.to_thread` on one shared executor. Assessment stays on `chat-worker`. Deploy two generation replicas; do not rewrite the repository to AsyncEngine.

**Tech Stack:** Python 3.12 asyncio, existing FastAPI/SQLAlchemy sync adapters, pytest, Docker Compose.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-08-14-generation-worker-concurrent-jobs-design.md`
- PostgreSQL remains canonical; do not add Redis or `LISTEN/NOTIFY`.
- `SplitRunRepository` stays a sync contract. Tests may keep calling it directly.
- One active generation job per run. `409 GENERATION_IN_PROGRESS` is unchanged.
- Provider calls stay outside database transactions.
- TTS/media do not wait for the assessor. Assessment is enqueued only at text commit.
- Live tts-svc/media-svc HTTP adapters are out of scope.
- Do not put the K+2 pool formula into `validate_worker()` (assessment shares that method).
- Commit only when the user asks. Plan steps still name the intended commit message.

---

## File structure

- Modify `src/relationship_quest_chat/config.py`: `generation_max_in_flight`, `validate_generation()`.
- Modify `src/relationship_quest_chat/chat_generation_worker/loop.py`: asyncio scheduler, shared executor, no per-job thread pool.
- Modify `src/relationship_quest_chat/chat_generation_worker/__main__.py`: settings, executor, SIGTERM, `asyncio.run`.
- Modify `compose.yaml`, `compose.local.yaml`, `.env.chat.example`: K and generation-worker pool override.
- Modify `docs/deployment/chat-svc-docker.md`, `docs/runbooks/chat-svc-deploy-rollback.md`: five roles, replica 2, capacity formula.
- Test: `tests/test_runtime_config.py`, `tests/test_chat_generation_worker.py`.

### Task 1: Typed K and generation-only pool validation

**Files:**
- Modify: `src/relationship_quest_chat/config.py`
- Modify: `tests/test_runtime_config.py`

**Interfaces:**
- Consumes: existing `RuntimeSettings.from_env()` / `validate_worker()`.
- Produces: `RuntimeSettings.generation_max_in_flight: int` default `32` from `RQC_GENERATION_MAX_IN_FLIGHT`; `validate_generation()` which runs `validate_worker()` then rejects when `db_pool_size + db_max_overflow < generation_max_in_flight + 2`.

- [ ] **Step 1: Write failing config tests**

```python
def test_generation_max_in_flight_defaults_to_32(monkeypatch) -> None:
    monkeypatch.delenv("RQC_GENERATION_MAX_IN_FLIGHT", raising=False)
    assert RuntimeSettings.from_env().generation_max_in_flight == 32


def test_validate_generation_rejects_a_pool_smaller_than_k_plus_two(
    monkeypatch, production_env
) -> None:
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "32")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")
    with pytest.raises(SettingsError, match="RQC_GENERATION_MAX_IN_FLIGHT"):
        RuntimeSettings.from_env().validate_generation()


def test_validate_worker_does_not_apply_the_generation_pool_rule(
    monkeypatch, production_env
) -> None:
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "32")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")
    RuntimeSettings.from_env().validate_worker()
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_runtime_config.py::test_generation_max_in_flight_defaults_to_32 tests/test_runtime_config.py::test_validate_generation_rejects_a_pool_smaller_than_k_plus_two tests/test_runtime_config.py::test_validate_worker_does_not_apply_the_generation_pool_rule`

Expected: `generation_max_in_flight` / `validate_generation` missing.

- [ ] **Step 3: Implement the setting**

Add `generation_max_in_flight: int` to the dataclass. Parse with `_positive_int(env, "RQC_GENERATION_MAX_IN_FLIGHT", 32)`.

```python
def validate_generation(self) -> None:
    self.validate_worker()
    minimum = self.generation_max_in_flight + 2
    if self.db_pool_size + self.db_max_overflow < minimum:
        raise SettingsError(
            "RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW must be >= "
            "RQC_GENERATION_MAX_IN_FLIGHT + 2 for chat-generation-worker"
        )
```

- [ ] **Step 4: Run the config tests**

Run: `uv run pytest -q tests/test_runtime_config.py`

Expected: PASS.

- [ ] **Step 5: Commit if the user asked**

```text
feat(config): add generation in-flight cap and pool check
```

### Task 2: Overlap K jobs in one generation-worker process

**Files:**
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `tests/test_chat_generation_worker.py`

**Interfaces:**
- Consumes: `generation_max_in_flight` as constructor `max_in_flight` (replace sequential `batch_size` for this worker). Keep `lease_seconds`, `max_attempts`, `backoff_base_seconds`.
- Produces: `GenerationWorker.run_once() -> int` still works in tests (`asyncio.run` of one drain that claims up to free slots and awaits those Tasks). `async def run_forever(self, stop: asyncio.Event)`. In-flight count never exceeds `max_in_flight`.

- [ ] **Step 1: Write failing overlap tests**

```python
def test_two_jobs_start_generate_before_either_finishes() -> None:
    first_started = threading.Event()
    second_started = threading.Event()
    release = threading.Event()

    class GatedText:
        def generate(self, job, *, on_sentence=None):
            if job.run_id == "run_1":
                first_started.set()
            else:
                second_started.set()
            assert release.wait(timeout=2)
            segment = TextSegment("s0", "대사.")
            if on_sentence is not None:
                on_sentence(segment)
            return (segment,)

    # two runs, enqueue both, worker max_in_flight=2
    # run_once()
    # assert first_started and second_started before release.set()


def test_third_job_waits_until_an_in_flight_slot_is_free() -> None:
    # max_in_flight=2, three enqueued jobs on three runs
    # after one drain with gates holding the first two generates,
    # the third job must still be PENDING (not claimed)


def test_one_failed_job_does_not_block_a_sibling_output_ready() -> None:
    # max_in_flight=2; one FailingText, one FakeText
    # FakeText job reaches output_ready; failed job emits failed
```

Use two (or three) `_created(repository, run_id)` calls and `enqueue_generation` on each. Hold the first generate with an Event so the second can start. `release.set()` at the end so the worker can finish.

- [ ] **Step 2: Run the new tests and confirm they fail**

Run: `uv run pytest -q tests/test_chat_generation_worker.py::test_two_jobs_start_generate_before_either_finishes tests/test_chat_generation_worker.py::test_third_job_waits_until_an_in_flight_slot_is_free tests/test_chat_generation_worker.py::test_one_failed_job_does_not_block_a_sibling_output_ready`

Expected: FAIL because `run_once` still processes jobs sequentially (second generate starts only after the first wait times out or finishes).

- [ ] **Step 3: Implement the asyncio scheduler**

Replace sequential `for job in jobs: self._process(job)` with:

```python
def run_once(self) -> int:
    return asyncio.run(self._drain_claimed())

async def _drain_claimed(self) -> int:
    await asyncio.to_thread(self._repository.recover_expired_generation_leases)
    slots = self._max_in_flight - len(self._in_flight)
    if slots < 1:
        return 0
    jobs = await asyncio.to_thread(
        self._repository.claim_generation_jobs,
        batch=slots,
        lease_seconds=self._lease_seconds,
    )
    tasks = [asyncio.create_task(self._process(job)) for job in jobs]
    self._in_flight.update(tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
        self._in_flight.difference_update(tasks)
    return len(jobs)
```

`_process` becomes `async def`. Keep the current pipeline (stream sentences, TTS overlap, commit, media, `output_ready`). Changes inside `_process`:

- Drop `ThreadPoolExecutor(max_workers=8)` per job.
- Run `_text.generate`, `_synthesize_or_fallback`, `_render_or_fallback`, and repository writes with `await asyncio.to_thread(...)`.
- `on_sentence` runs on the generate worker thread. It must not call repository/TTS there. Schedule work onto the loop:

```python
loop = asyncio.get_running_loop()
future = asyncio.run_coroutine_threadsafe(
    self._accept_sentence(job, segment, ...),
    loop,
)
future.result()  # or wait with timeout; do not do DB/TTS in the generate thread
```

`_accept_sentence` becomes async: emit event + `asyncio.create_task`/`await to_thread` for TTS. Serialize repository calls per job (one in-flight repo call per Task) so the pool formula `K+2` holds.

Replace constructor `batch_size` with `max_in_flight: int = 32`. Existing tests that pass `batch_size=` must be updated to `max_in_flight=` or a deprecated alias.

Keep `_retry` synchronous and call it inside `to_thread` lambdas, or make a thin async wrapper. Do not nest a new executor.

Heartbeat: keep the existing thread heartbeat **or** convert to an asyncio task that `await asyncio.sleep(interval)` then `to_thread(renew)`. Prefer an asyncio task so SIGTERM can cancel it cleanly. Stop it in `finally`.

- [ ] **Step 4: Run the generation-worker suite**

Run: `uv run pytest -q tests/test_chat_generation_worker.py tests/test_async_turn_output_api.py tests/test_poc_identity_idempotency.py`

Expected: PASS, including the three new overlap tests.

- [ ] **Step 5: Commit if the user asked**

```text
feat(generation-worker): run up to K jobs concurrently
```

### Task 3: Entrypoint, signals, and compose pool override

**Files:**
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `tests/test_chat_generation_worker.py` (`test_generation_worker_executable_builds_runtime_engine`)
- Modify: `compose.yaml` (`chat-generation-worker` environment only)
- Modify: `compose.local.yaml` (same overrides if needed)
- Modify: `.env.chat.example`

**Interfaces:**
- Consumes: `RuntimeSettings.validate_generation()`, `generation_max_in_flight`, `worker_poll_seconds`, `worker_lease_seconds`, `worker_max_attempts`, `worker_backoff_base_seconds`.
- Produces: `asyncio.run(main_async())`; SIGTERM/SIGINT set `asyncio.Event`; default executor `ThreadPoolExecutor(max_workers=K + 8)`; compose generation-worker pool `≥ K+2`.

- [ ] **Step 1: Write the failing entrypoint assertion**

Extend `test_generation_worker_executable_builds_runtime_engine` so the fake settings expose `validate_generation`, `generation_max_in_flight=32`, poll/lease/attempts, and assert `GenerationWorker` was constructed with `max_in_flight=32` (not implicit `batch_size=1`).

```python
captured = {}

def fake_worker(*args, **kwargs):
    captured.update(kwargs)
    class Worker:
        def run_once(self) -> int:
            return 0
        async def run_forever(self, stop):
            return None
    return Worker()
```

If `__main__` still calls `GenerationWorker(..., text=..., tts=..., media=...)` with no `max_in_flight`, the assertion fails.

- [ ] **Step 2: Run the entrypoint test**

Run: `uv run pytest -q tests/test_chat_generation_worker.py::test_generation_worker_executable_builds_runtime_engine`

Expected: FAIL on missing `validate_generation` / `max_in_flight`.

- [ ] **Step 3: Wire the process**

```python
def main(argv=None) -> int:
    args = _parse_args(argv)
    settings = RuntimeSettings.from_env()
    settings.validate_generation()
    loop = asyncio.new_event_loop()
    executor = ThreadPoolExecutor(
        max_workers=settings.generation_max_in_flight + 8
    )
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(_async_main(args, settings))
    finally:
        executor.shutdown(wait=True)
        loop.close()
```

`_async_main` builds engine/repository/factory/worker with `max_in_flight=settings.generation_max_in_flight`, `lease_seconds=settings.worker_lease_seconds`, etc. `--once` awaits `worker._drain_claimed()`. Otherwise install SIGTERM/SIGINT to `stop.set()`, then `await worker.run_forever(stop)`.

`run_forever`:

```python
async def run_forever(self, stop: asyncio.Event) -> None:
    while not stop.is_set():
        claimed = await self._claim_and_spawn()
        if self._in_flight:
            _, pending = await asyncio.wait(
                self._in_flight,
                timeout=self._poll_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            self._in_flight = set(pending)
            continue
        if claimed == 0:
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._poll_seconds)
            except TimeoutError:
                continue
    if self._in_flight:
        await asyncio.gather(*self._in_flight, return_exceptions=True)
```

`_claim_and_spawn` recovers, claims `K - len(in_flight)`, creates Tasks, does not await them.

In `compose.yaml` **only** `chat-generation-worker.environment`, add:

```yaml
RQC_GENERATION_MAX_IN_FLIGHT: ${RQC_GENERATION_MAX_IN_FLIGHT:-32}
RQC_DB_POOL_SIZE: ${RQC_GENERATION_DB_POOL_SIZE:-34}
RQC_DB_MAX_OVERFLOW: ${RQC_GENERATION_DB_MAX_OVERFLOW:-8}
```

Do not change the shared `x-runtime-environment` pool (API and assessment stay at 5+5).

`.env.chat.example`:

```text
RQC_GENERATION_MAX_IN_FLIGHT=32
# generation-worker only; API/assessment keep the smaller shared pool
RQC_GENERATION_DB_POOL_SIZE=34
RQC_GENERATION_DB_MAX_OVERFLOW=8
```

- [ ] **Step 4: Run worker and config suites**

Run: `uv run pytest -q tests/test_chat_generation_worker.py tests/test_runtime_config.py`

Expected: PASS. `docker compose config --quiet` still succeeds if docker is available; if not, skip compose and rely on yaml review.

- [ ] **Step 5: Commit if the user asked**

```text
feat(generation-worker): honor K, pool, and SIGTERM
```

### Task 4: Deploy docs and regression gate

**Files:**
- Modify: `docs/deployment/chat-svc-docker.md`
- Modify: `docs/runbooks/chat-svc-deploy-rollback.md`
- Modify: `docs/deployment/chat-svc-internal-api.md` (one sentence: generation-worker runs up to K jobs; Platform does not change)

**Interfaces:**
- Consumes: Task 1–3 names (`RQC_GENERATION_MAX_IN_FLIGHT`, replica 2, `validate_generation`).
- Produces: docs that list five process roles and `동시 생성 ≈ replica × K`.

- [ ] **Step 1: Update the docker and rollback docs**

In `chat-svc-docker.md`:

- Roles are API, assessment worker, **generation worker**, migrate, content.
- Supported command includes `relationship-quest-generation-worker`.
- `docker compose up -d chat-api chat-worker chat-generation-worker`.
- Capacity: generation-worker `RQC_DB_POOL_SIZE + overflow ≥ K + 2`. Recommended `replica=2`, `K=8` → 16 concurrent generations. K=32 was an earlier target and does not fit the default generation box.
- `RQC_WORKER_BATCH_SIZE` is assessment-only.

In `chat-svc-deploy-rollback.md`: after API is stable, roll assessment-worker then generation-worker. Generation-worker also gets SIGTERM drain time (90s). Same image digest for all five roles.

- [ ] **Step 2: Run the focused plus identity suites**

Run:

```bash
uv run pytest -q tests/test_runtime_config.py tests/test_chat_generation_worker.py tests/test_async_turn_output_api.py tests/test_poc_identity_idempotency.py tests/test_turn_output_repository_contract.py
uv run ruff check src/relationship_quest_chat/config.py src/relationship_quest_chat/chat_generation_worker tests/test_runtime_config.py tests/test_chat_generation_worker.py
```

Expected: all PASS; ruff clean.

- [ ] **Step 3: Spec coverage check**

Confirm each spec §10 completion item has a test or doc line:

1. K concurrent provider calls — Task 2 overlap test
2. same-run 409 — existing API test, do not regress
3. assessor after text commit — existing worker test
4. sync repository — no adapter signature change
5. replica 2 + digest — Task 4 docs

- [ ] **Step 4: Commit if the user asked**

```text
docs: document generation-worker concurrency and replica 2
```

---

## Spec coverage

| Spec section | Task |
|---|---|
| §1 서버가 LLM 줄을 세우지 않음 | 2 |
| §2 asyncio loop, to_thread, no AsyncEngine, no NOTIFY | 2, 3 |
| §4 job = Task, claim slots = K − in_flight | 2 |
| §5 K, poll, lease, validate_generation, batch vs K | 1, 3 |
| §6 shared executor K+8, no per-job pool, threadsafe on_sentence | 2, 3 |
| §7 SIGTERM drain, one Task fails independently, 202 on saturation | 2, 3 |
| §9 tests 1–5 | 1, 2, 3 |
| §10 replica 2 docs | 4 |
