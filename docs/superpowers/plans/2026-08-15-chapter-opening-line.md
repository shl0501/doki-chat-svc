# Chapter Opening Line Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** New chapter sessions start with one pinned character line `안녕하세요, 반가워요.` at `turnNo: 0`, without spending a turn or calling the generation pipeline.

**Architecture:** Author the string on `ChapterModule` (same place as `title`/`goal_summary`). Copy it onto `SplitChapterSnapshot.opening_dialogue` at `start`/`create`. Persist as nullable `chapter_runs.opening_dialogue`. The Run DTO prepends that string to `messages`; `dialogue_turns` stay user/character pairs. Old rows with NULL have no opening.

**Tech Stack:** Python 3.12, SQLAlchemy Core, Alembic, existing `PocRunStore` / serde / pytest.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-08-15-chapter-opening-line-design.md`
- Exact copy: `안녕하세요, 반가워요.`
- All three modules use that same string this release.
- Do not put the opening in `dialogue_turns`. Do not invent a userMessage. Do not enqueue assessment or generation.
- `turn.used` stays 0 until a real user turn commits. `turnNo: 0` is outside the 15-turn budget.
- Do not edit published `data/chapter_definitions/*.json`. Do not add required `display.openingLine` (that would break `_exact` on existing revisions).
- Do not add opening to `GET /v1/characters`. Catalog stays `goal` only.
- Do not change `POST /messages`, `GET /events`, or `/finalize`.
- Commit messages follow `.gitmessage`. Commit when the user asks; steps still name the intended message.

---

## File structure

- Modify `src/relationship_quest_chat/domain/chapter/module_registry.py`: `opening_line` on `ChapterModule`.
- Modify `src/relationship_quest_chat/application/split_runtime.py`: `opening_dialogue` on the snapshot; `start(..., opening_dialogue=)`.
- Modify `src/relationship_quest_chat/adapters/storage/split_serde.py`: `run_fields["opening_dialogue"]`.
- Modify `src/relationship_quest_chat/adapters/storage/postgres/schema.py` and `repository.py` (`_RUN_FIELD_COLUMNS`).
- Create `migrations/versions/0010_chapter_run_opening_dialogue.py`.
- Modify `src/relationship_quest_chat/poc_api/service.py`: `create` passes the module line; `_dto` prepends it.
- Modify contract docs + `tests/test_chat_svc_contract_docs.py`.
- Test: `tests/test_chapter_module_registry.py`, `tests/test_split_serde.py` (or a small new runtime test), `tests/test_chapter_opening_line.py`.

### Task 1: Module opening line

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/module_registry.py`
- Modify: `tests/test_chapter_module_registry.py`

**Interfaces:**
- Consumes: existing `ChapterModule` fields.
- Produces: `ChapterModule.opening_line: str`; constant `CHAPTER_OPENING_LINE = "안녕하세요, 반가워요."` used by all three modules.

- [ ] **Step 1: Write the failing module test**

Add to `tests/test_chapter_module_registry.py`:

```python
from relationship_quest_chat.domain.chapter.module_registry import (
    CHAPTER_OPENING_LINE,
    chapter_module,
    chapter_module_ids,
)


def test_every_chapter_module_pins_the_same_opening_line() -> None:
    """Catch a chapter that starts without the authored greeting."""
    assert CHAPTER_OPENING_LINE == "안녕하세요, 반가워요."
    for chapter_id in chapter_module_ids():
        assert chapter_module(chapter_id).opening_line == CHAPTER_OPENING_LINE
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `uv run pytest -q tests/test_chapter_module_registry.py::test_every_chapter_module_pins_the_same_opening_line`

Expected: `ImportError` or `ChapterModule` has no `opening_line`.

- [ ] **Step 3: Add the field**

```python
CHAPTER_OPENING_LINE = "안녕하세요, 반가워요."


@dataclass(frozen=True, slots=True)
class ChapterModule:
    # existing fields...
    opening_line: str
```

Pass `opening_line=CHAPTER_OPENING_LINE` to all three `ChapterModule(...)` constructors.

- [ ] **Step 4: Run module tests**

Run: `uv run pytest -q tests/test_chapter_module_registry.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/chapter/module_registry.py \
  tests/test_chapter_module_registry.py
git commit -m "$(cat <<'EOF'
feat(chapter): author a shared opening line

[왜]
챕터에 들어가자마자 쓸 고정 인사는 콘텐츠 revision이 아니라
모듈 표시 메타가 가진다. 발행본을 고치면 publish가 중단된다.

[무엇을]
- ChapterModule.opening_line과 CHAPTER_OPENING_LINE을 세 챕터에 둠

[영향]
런타임 동작은 아직 안 바뀜.
EOF
)"
```

### Task 2: Snapshot pin and persistence

**Files:**
- Modify: `src/relationship_quest_chat/application/split_runtime.py` (`SplitChapterSnapshot`, `start`)
- Modify: `src/relationship_quest_chat/adapters/storage/split_serde.py` (`run_fields` in `snapshot_to_rows` / `snapshot_from_rows`)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py` (`chapter_runs`)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py` (`_RUN_FIELD_COLUMNS`)
- Create: `migrations/versions/0010_chapter_run_opening_dialogue.py`
- Modify: `tests/test_split_serde.py` (add one round-trip case)

**Interfaces:**
- Consumes: `ChapterModule.opening_line` is not required here; `start` only stores what it is given.
- Produces: `SplitChapterSnapshot.opening_dialogue: str | None = None`; `start(..., opening_dialogue: str | None = None)`; `run_fields["opening_dialogue"]`; DB column `runtime.chapter_runs.opening_dialogue` TEXT NULL. Do **not** add it to `_TRANSITION_RUN_FIELDS`.

- [ ] **Step 1: Write a failing serde test**

```python
def test_opening_dialogue_survives_row_round_trip() -> None:
    """Catch a pin that dies because run_fields omit opening_dialogue."""
    snapshot = SplitChapterRuntime().start(
        "run_open",
        opening_dialogue="안녕하세요, 반가워요.",
    )
    rows = snapshot_to_rows(snapshot)
    assert rows.run_fields["opening_dialogue"] == "안녕하세요, 반가워요."
    rebuilt = snapshot_from_rows(
        run_id="run_open",
        chapter_id=snapshot.contract.chapter_id,
        rows=rows,
    )
    assert rebuilt.opening_dialogue == "안녕하세요, 반가워요."
    assert rebuilt.dialogue_turns == ()
```

If `start` for FIRST_MEETING_CAFE needs no `initial_state`, keep that. Import `snapshot_to_rows` / `snapshot_from_rows` / `SplitChapterRuntime` the same way the file already does.

Also add:

```python
def test_missing_opening_dialogue_round_trips_as_none() -> None:
    snapshot = SplitChapterRuntime().start("run_old")
    rebuilt = snapshot_from_rows(
        run_id="run_old",
        chapter_id=snapshot.contract.chapter_id,
        rows=snapshot_to_rows(snapshot),
    )
    assert rebuilt.opening_dialogue is None
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_split_serde.py::test_opening_dialogue_survives_row_round_trip tests/test_split_serde.py::test_missing_opening_dialogue_round_trips_as_none`

Expected: `start()` unexpected keyword or snapshot has no `opening_dialogue`.

- [ ] **Step 3: Implement snapshot, serde, schema, migration**

On `SplitChapterSnapshot` add `opening_dialogue: str | None = None` (keep it after existing optional fields).

`start` signature gains `opening_dialogue: str | None = None` and passes it into the snapshot constructor.

`snapshot_to_rows` `run_fields`:

```python
        run_fields={
            "status": snapshot.status.value,
            "current_turn_no": (
                snapshot.final_proposal.turn_no
                if snapshot.final_proposal is not None
                else len(snapshot.dialogue_turns)
            ),
            "assessed_through_turn": snapshot.assessed_through_turn,
            "opening_dialogue": snapshot.opening_dialogue,
        },
```

`snapshot_from_rows` `replace(...)` must set
`opening_dialogue=rows.run_fields.get("opening_dialogue")`.

`schema.py` `chapter_runs`: `sa.Column("opening_dialogue", sa.Text)`.

`_RUN_FIELD_COLUMNS = ("status", "current_turn_no", "assessed_through_turn", "opening_dialogue")`.

Leave `_TRANSITION_RUN_FIELDS` as `("status", "current_turn_no")`.

Alembic `migrations/versions/0010_chapter_run_opening_dialogue.py`:

```python
"""add pinned chapter opening dialogue on chapter_runs

Revision ID: 0010_chapter_run_opening_dialogue
Revises: 0009_generation_text_committed
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_chapter_run_opening_dialogue"
down_revision = "0009_generation_text_committed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chapter_runs",
        sa.Column("opening_dialogue", sa.Text(), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("chapter_runs", "opening_dialogue", schema="runtime")
```

In-memory create already stores `rows.run_fields`; no extra field if serde emits the key.

- [ ] **Step 4: Run serde tests**

Run: `uv run pytest -q tests/test_split_serde.py tests/test_split_chapter_runtime.py tests/test_turn_output_repository_contract.py`

Expected: PASS. If `start()` call sites break on the new kw-only argument they will not — it defaults to `None`.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/split_runtime.py \
  src/relationship_quest_chat/adapters/storage/split_serde.py \
  src/relationship_quest_chat/adapters/storage/postgres/schema.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  migrations/versions/0010_chapter_run_opening_dialogue.py \
  tests/test_split_serde.py
git commit -m "$(cat <<'EOF'
feat(storage): persist pinned opening dialogue

[왜]
오프닝은 턴이 아니라 run에 붙는 인사다. dialogue_turns에 넣으면
유저 쌍과 15턴 예산이 깨진다.

[무엇을]
- snapshot.opening_dialogue와 chapter_runs.opening_dialogue를 왕복
- 구 행은 NULL

[영향]
Alembic 0010. 구 이미지와 nullable 공존. API는 아직 안 실음.
EOF
)"
```

### Task 3: Session create and Run DTO

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`create`, `_dto`)
- Create: `tests/test_chapter_opening_line.py`

**Interfaces:**
- Consumes: `chapter_module(chapter_id).opening_line`; `start(..., opening_dialogue=...)`; `snapshot.opening_dialogue`.
- Produces: new-session DTO `messages[0] == {"turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요."}`; `turn.used == 0`.

- [ ] **Step 1: Write failing store tests**

```python
from relationship_quest_chat.domain.chapter.module_registry import CHAPTER_OPENING_LINE
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

OPENING = {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}


def _store() -> PocRunStore:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    return store


def test_new_session_starts_with_pinned_character_opening() -> None:
    store = _store()
    created = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id="run_open",
        user_id="user_1",
    )

    assert created["messages"] == [OPENING]
    assert created["turn"]["used"] == 0
    loaded = store.get("run_open", user_id="user_1")
    assert loaded["messages"] == [OPENING]
    rec = store._repository.load_run("run_open")
    assert rec.snapshot.opening_dialogue == CHAPTER_OPENING_LINE
    assert rec.snapshot.dialogue_turns == ()


def test_resumed_session_does_not_duplicate_the_opening() -> None:
    store = _store()
    store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id="run_open",
        user_id="user_1",
    )
    # Resume is GET, not a second create of the same open run.
    again = store.get("run_open", user_id="user_1")
    assert again["messages"] == [OPENING]


def test_committed_turn_follows_the_opening() -> None:
    """Catch an opening that is dropped when dialogue_turns become non-empty."""
    store = _store()
    store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id="run_open",
        user_id="user_1",
    )
    rec = store._repository.load_run("run_open")
    after = store._runtime.commit_dialogue(
        rec.snapshot, user_message="안녕", character_dialogue="네, 반가워요."
    )
    store._repository.record_turn(
        "run_open",
        before=rec.snapshot,
        after=after,
        expected_state_version=rec.state_version,
    )
    body = store.get("run_open", user_id="user_1")
    assert body["messages"][0] == OPENING
    assert body["messages"][1] == {"turnNo": 1, "role": "user", "text": "안녕"}
    assert body["messages"][2]["role"] == "character"
    assert body["turn"]["used"] == 1
```

If `record_turn` is not the persist method name, use the same helper existing tests use to commit one dialogue turn (`project` / `commit_turn` — grep `commit_dialogue` in `tests/test_poc_*.py` and match that call). The assertion that matters is: opening stays at index 0 after a real turn exists.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_chapter_opening_line.py`

Expected: FAIL — `messages == []` on create.

- [ ] **Step 3: Wire create and `_dto`**

In `create`, after `contract`/`initial_state` are known:

```python
        opening = chapter_module(chapter_id).opening_line
        snapshot = self._runtime.start(
            run_id,
            contract=contract,
            initial_state=initial_state,
            assets=assets,
            opening_dialogue=opening,
        )
```

In `_dto`, before the `dialogue_turns` loop:

```python
        messages = []
        if snap.opening_dialogue:
            messages.append(
                {"turnNo": 0, "role": "character", "text": snap.opening_dialogue}
            )
        for t in snap.dialogue_turns:
            ...
```

Do not increment `used` for the opening. Do not enqueue jobs.

- [ ] **Step 4: Run opening tests and a create/DTO slice**

Run: `uv run pytest -q tests/test_chapter_opening_line.py tests/test_poc_api_service.py tests/test_poc_character_catalog.py tests/test_async_turn_output_api.py tests/test_poc_identity_idempotency.py`

If another test assumed a brand-new run has `messages == []`, update it to expect the opening first. Do not remove the opening to keep an old assertion.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/service.py \
  tests/test_chapter_opening_line.py
git commit -m "$(cat <<'EOF'
feat(poc): show pinned opening on new sessions

[왜]
세션을 열면 전사가 비어 캐릭터가 먼저 말하지 않는다. 고정 인사를
run에 pin해 말풍선만 채운다.

[무엇을]
- create가 module.opening_line을 start에 넘김
- DTO messages 앞에 turnNo 0 캐릭터 줄을 붙임

[영향]
새 run만 오프닝이 있다. 구 run은 NULL. SSE/턴 예산 불변.
EOF
)"
```

### Task 4: Contract docs

**Files:**
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Modify: `docs/superpowers/specs/2026-08-15-chapter-opening-line-design.md` header to APPROVED + this plan path

**Interfaces:**
- Consumes: spec §3 public shape.
- Produces: docs that say new runs start with `turnNo: 0` character `안녕하세요, 반가워요.`; catalog has no opening field.

- [ ] **Step 1: Write failing doc assertions**

Append to `tests/test_chat_svc_contract_docs.py`:

```python
def test_contracts_document_the_pinned_chapter_opening() -> None:
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    platform = _read("platform-api-chat-contract.md")
    for text in (md, html, platform):
        assert "turnNo" in text and "0" in text
        assert "안녕하세요, 반가워요." in text
    assert "catalog" in md.lower() or "GET /v1/characters" in md
    assert "opening" in md.lower() or "오프닝" in md
```

Tighten after you pick the exact Korean/English sentence you will write (must fail on current files because the greeting is absent).

- [ ] **Step 2: Run the test and confirm it fails**

Run: `uv run pytest -q tests/test_chat_svc_contract_docs.py::test_contracts_document_the_pinned_chapter_opening`

Expected: FAIL — greeting string missing.

- [ ] **Step 3: Edit the three docs**

Internal md, near Run DTO / session:

- A newly created run's `messages` starts with
  `{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }`.
- `turnNo: 0` is not a budgeted turn; `turn.used` is still 0.
- Resume returns the same pinned line. Catalog `GET /v1/characters` does not include the opening.

Html: same facts on the session/run snapshot section.

Platform summary: one short paragraph after the chapter-select `goal` sentence.

Flip spec header:

```text
- 상태: APPROVED — 2026-08-15 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-15-chapter-opening-line.md`
```

- [ ] **Step 4: Run doc + opening tests**

Run: `uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_chapter_opening_line.py tests/test_chapter_module_registry.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/deployment/chat-svc-internal-api.md \
  docs/deployment/chat-svc-internal-api.html \
  docs/deployment/platform-api-chat-contract.md \
  docs/superpowers/specs/2026-08-15-chapter-opening-line-design.md \
  tests/test_chat_svc_contract_docs.py
git commit -m "$(cat <<'EOF'
docs(contract): document turnNo 0 chapter opening

[왜]
타 팀이 빈 전사만 보면 선택 직후 말풍선이 없는 줄 안다.

[무엇을]
- 내부 API와 플랫폼 요약에 pin된 오프닝을 적음
- 카탈로그에는 오프닝이 없다고 명시

[영향]
문서와 계약 테스트만.
EOF
)"
```

---

## Self-review

| Spec § | Task |
|---|---|
| §3 public `turnNo: 0` message | 3, 4 |
| §4 module authorship, no published JSON edit | 1 (and explicit exclusion of `display.openingLine`) |
| §5 snapshot + nullable column + serde | 2 |
| §6 test table | 1, 2, 3, 4 |
| §8 no TTS / no backfill / no catalog opening | not tasked |

`display.openingLine` “if present wins” is deferred: adding it now requires either editing published revisions or changing `_exact`. Module is the live SSOT this release.

No TBD. Names: `opening_line` (module), `opening_dialogue` (snapshot/column), `CHAPTER_OPENING_LINE` (constant) — used consistently.
