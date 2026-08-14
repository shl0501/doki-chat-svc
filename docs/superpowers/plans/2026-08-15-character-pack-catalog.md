# Character Pack Catalog Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 서비스 단위를 캐릭터 팩(퀘스트 1 + 챕터 3, ID 전역 유일)으로 고정하고, `/ready`·대화하기 API가 한서윤·공유 3슬롯을 전제하지 않게 하며, 왕다경은 뮤지컬이 아닌 전용 챕터 3장으로 서빙한다.

**Architecture:** 서빙 정본은 `content_definitions` 문서 행이다. `/ready`는 Postgres만 본다. 단건 `GET /v1/characters/{characterId}`가 챕터 카드 정본이다. v2 생성은 `chapter_definition.to_contract()`와 `CHAPTER_OPENING_LINE` 폴백으로 모듈 레지스트리 없이 새 `chapterId`를 연다. 왕다경 팩은 새 definition/asset/profile/bundle/quest-v3이며 `module_registry`에 등록하지 않는다.

**Tech Stack:** FastAPI, SQLAlchemy Core, Alembic, `content_pointers`/`content_definitions`, pytest (`pg` 마커), Vite/TS POC 웹.

## Global Constraints

- 스펙: `docs/superpowers/specs/2026-08-15-character-pack-catalog-design.md`
- 모든 팩의 챕터 슬롯은 동일하다: 1 친해지기, 2 썸타기, 3 고백하기. 새 팩 `title`은 이 세 단어. 장면·활동만 캐릭터 것.
- 한서윤 `chapterId` (`FIRST_MEETING_CAFE`, `FIRST_DATE_MUSICAL`, `SOME_DATE_YAJANG`)는 본명으로 유지. 제자리 수정 금지.
- 왕다경 기존 `*-r1` / `wang-dagyeong-quest-v2` / 옛 definition revision은 덮어쓰지 않는다. 새 파일 + pointer만 이동.
- 왕다경 ID를 `module_registry`에 넣지 않는다. `_REQUIRED_PREDECESSOR_CHAPTER_IDS`에 넣지 않는다.
- 저장된 run의 `chapter_id`를 UPDATE하지 않는다. 옛 ID 별칭 없음.
- 챕터 슬롯·페르소나·프로필을 SQL 컬럼으로 분해하지 않는다.
- git `data/`는 저작본이다. 배포 `/ready`와 서빙 생성은 DB 행을 당긴다.
- `/ready` 모델 키: `content_definitions`만 읽는다. `resolve_quest_chapter`·`FileContentSource`·`data/models` 금지. **ACTIVE quest pointer가 닫는 클로저의 model_config만** 검사한다(전체 평가용 모델의 `OPENAI_API_KEY`/`XAI_API_KEY`를 프로브가 요구하면 안 된다).
- 커밋 메시지 템플릿: `.gitmessage` (`[왜]`/`[무엇을]`/`[영향]`). `Refs:` 없음.
- 한서윤 Golden/live는 통과 조건이 아니다.

## File map

| 파일 | 책임 |
|---|---|
| `src/relationship_quest_chat/poc_api/readiness.py` | DB-only `/ready` 검사 |
| `src/relationship_quest_chat/poc_api/app.py` | `/ready`, 단건 카탈로그, carryover `characterId` |
| `src/relationship_quest_chat/poc_api/service.py` | `character_catalog`, `opening_line_for`, create |
| `src/relationship_quest_chat/content_cli/loader.py` | ACTIVE 팩 불변식(정확히 3, ID 유일) |
| `src/relationship_quest_chat/domain/objective/models.py` | `ObjectiveActivity.PHOTO` |
| `src/relationship_quest_chat/domain/topic/models.py` | `TopicActivity.PHOTO` |
| `data/activities/photo-v1.json` | 즉석사진 활동 |
| `data/chapter_definitions/wang-*.json` | 왕다경 3 계약 |
| `data/chapters/wang-*-v1.json` | 왕다경 전용 에셋 |
| `data/relationship_profiles/wang-dagyeong-*-r1.json` | 새 chapterId용 프로필 (옛 r1 유지) |
| `data/split_prompt_bundles/wang-*-r1.json` | 장면 문장 교체 번들 |
| `data/quests/wang-dagyeong-quest-v3.json` | 새 바인딩 |
| `data/pointers/content-pointers-v1.json` | wang quest → v3 |
| `apps/poc-web/src/types/api.ts` | `chapterId: string` |
| `apps/poc-web/src/api/catalog.ts` | `fetchCharacter` |
| `docs/deployment/chat-svc-internal-api.md` `.html` `platform-api-chat-contract.md` | 단건 카탈로그·프로브 |

---

### Task 1: `/ready`는 DB만 본다

**Files:**
- Create: `src/relationship_quest_chat/poc_api/readiness.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py` (`_assert_ready`)
- Test: `tests/test_poc_api_ready.py`

**Interfaces:**
- Consumes: `content_pointers`, `content_definitions` (schema `content`)
- Produces: `assert_ready(engine: sa.Engine, *, getenv: Callable[[str], str | None] = os.getenv) -> None`

- [ ] **Step 1: Write the failing tests**

`tests/test_poc_api_ready.py`:

```python
from __future__ import annotations

import json
import hashlib

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_kinds,
    content_pointer_kinds,
    content_pointers,
    content_releases,
    content_release_head,
)
from relationship_quest_chat.poc_api.readiness import assert_ready


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _seed_kind(conn, kind: str) -> None:
    conn.execute(content_kinds.insert().values(kind=kind, description=kind))


@pytest.mark.pg
def test_ready_fails_when_no_active_quest_pointer(pg_content_clean) -> None:
    with pytest.raises(RuntimeError, match="quest"):
        assert_ready(pg_content_clean, getenv=lambda _name: "set")


@pytest.mark.pg
def test_ready_does_not_require_han_seoyun(pg_content_clean) -> None:
    env = {"GEMINI_API_KEY": "x"}
    _seed_active_pack(
        pg_content_clean,
        character_id="wang-dagyeong",
        quest_revision="fixture-ready-quest-v1",
        bundle_models=("dialogue-gemini-3-6-flash-minimal-v1",),
        model_api_key_env="GEMINI_API_KEY",
    )
    assert_ready(pg_content_clean, getenv=env.get)


@pytest.mark.pg
def test_ready_fails_when_reachable_model_key_missing(pg_content_clean) -> None:
    _seed_active_pack(
        pg_content_clean,
        character_id="wang-dagyeong",
        quest_revision="fixture-ready-quest-v1",
        bundle_models=("dialogue-gemini-3-6-flash-minimal-v1",),
        model_api_key_env="GEMINI_API_KEY",
    )
    with pytest.raises(RuntimeError, match="credential"):
        assert_ready(pg_content_clean, getenv=lambda _name: None)
```

`_seed_active_pack`은 테스트 파일 안의 헬퍼다. 최소 행:

1. `content_kinds` / `content_pointer_kinds`에 `quest`, `chapter_definition`, `split_prompt_bundle`, `model_config` (이미 `pg_content_clean`이 kind registry를 채우면 생략 — `tests/conftest.py`의 content bootstrap을 읽고 있으면 그걸 재사용).
2. `content_definitions`에 quest JSON (`chapters: [{chapterRevision: "fix-ch-v1"}]`), chapter_definition (`splitPromptBundleRevision: "fix-bundle-v1"`), split_prompt_bundle (`dialogue.modelConfigRevision`만 검사에 쓰면 된다 — 구현은 번들의 dialogue/assessment/final 세 revision을 모은다), model_config (`{"apiKeyEnv": "GEMINI_API_KEY"}` 포함, `parse_model_config` exact-field를 우회하려면 readiness가 **JSON에서 `apiKeyEnv` 키만** 읽게 한다. 전체 model_config 스키마를 시드하지 말 것).
3. `content_pointers` ACTIVE `(quest, wang-dagyeong) → fixture-ready-quest-v1`. `updated_by_release_id` FK가 있으면 더미 `content_releases` 한 행을 먼저 넣는다.

구현이 `han-seoyun` 문자열을 보면 `test_ready_does_not_require_han_seoyun`이 실패한다.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_poc_api_ready.py -q`
Expected: FAIL — `poc_api.readiness` 없음. (`-m pg`가 기본 skip이면 `RQC_DATABASE_URL` 있는 환경에서 실행. 없으면 테스트가 skip되지 않게 import 실패로 끝나야 한다.)

- [ ] **Step 3: Implement `assert_ready`**

`src/relationship_quest_chat/poc_api/readiness.py`:

```python
from __future__ import annotations

import json
import os
from collections.abc import Callable

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
)


def assert_ready(
    engine: sa.Engine,
    *,
    getenv: Callable[[str], str | None] = os.getenv,
) -> None:
    with engine.connect() as connection:
        connection.execute(sa.text("SELECT 1"))
        database_revision = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    if database_revision != script.get_current_head():
        raise RuntimeError("database migration revision is not at the application head")

    with engine.connect() as connection:
        quest_count = connection.execute(
            sa.select(sa.func.count())
            .select_from(content_pointers)
            .where(
                content_pointers.c.kind == "quest",
                content_pointers.c.state == "ACTIVE",
            )
        ).scalar_one()
        if quest_count == 0:
            raise RuntimeError("no active quest pointer")
        env_names = _reachable_api_key_envs(connection)
    for name in env_names:
        if not getenv(name):
            raise RuntimeError("a provider credential is not configured")


def _reachable_api_key_envs(connection: sa.Connection) -> set[str]:
    quest_revisions = connection.execute(
        sa.select(content_pointers.c.revision).where(
            content_pointers.c.kind == "quest",
            content_pointers.c.state == "ACTIVE",
            content_pointers.c.revision.is_not(None),
        )
    ).scalars()
    model_revisions: set[str] = set()
    for quest_revision in quest_revisions:
        quest = _payload(connection, "quest", quest_revision)
        for binding in quest.get("chapters") or ():
            chapter_revision = binding.get("chapterRevision")
            if not isinstance(chapter_revision, str):
                continue
            chapter = _payload(connection, "chapter_definition", chapter_revision)
            bundle_revision = chapter.get("splitPromptBundleRevision")
            if not isinstance(bundle_revision, str):
                continue
            bundle = _payload(connection, "split_prompt_bundle", bundle_revision)
            for role in ("dialogue", "assessment", "finalDialogue"):
                revision = (bundle.get(role) or {}).get("modelConfigRevision")
                if isinstance(revision, str):
                    model_revisions.add(revision)
    names: set[str] = set()
    for revision in model_revisions:
        payload = _payload(connection, "model_config", revision)
        env_name = payload.get("apiKeyEnv")
        if isinstance(env_name, str) and env_name:
            names.add(env_name)
    return names


def _payload(connection: sa.Connection, kind: str, revision: str) -> dict:
    text = connection.execute(
        sa.select(content_definitions.c.content).where(
            content_definitions.c.kind == kind,
            content_definitions.c.revision == revision,
        )
    ).scalar_one()
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise RuntimeError("content definition is not an object")
    return payload
```

`app.py`의 `_assert_ready`:

```python
def _assert_ready() -> None:
    engine = _database_engine()
    if engine is None:
        raise RuntimeError("database repository is not configured")
    from relationship_quest_chat.poc_api.readiness import assert_ready

    assert_ready(engine)
```

`pointer_with_release`, `list_quests`, `resolve_quest_chapter`, `resolve_model_config` 호출을 `_assert_ready`에서 전부 삭제한다. `han-seoyun` 문자열을 이 함수에 두지 않는다.

시드 헬퍼는 `pg_content_clean`이 kind/release를 어떻게 쓰는지 `tests/conftest.py`를 보고 FK를 맞춘다. 기존 `test_pg_content_fixture.py`의 `_seed`를 참고한다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_poc_api_ready.py tests/test_poc_api_health.py -q`
Expected: PASS (`pg` 테스트는 DB 있을 때).

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/readiness.py \
  src/relationship_quest_chat/poc_api/app.py tests/test_poc_api_ready.py
git commit -m "$(cat <<'EOF'
fix(api): check readiness from postgres content only

[왜]
/ready가 han-seoyun pointer와 파일 콘텐츠를 보면 배포 프로브가
한 캐릭터와 git 트리를 서비스로 취급한다.

[무엇을]
- assert_ready는 content_pointers/definitions만 읽는다
- ACTIVE 퀘스트 클로저의 apiKeyEnv만 검사한다

[영향]
무DB 프로세스는 계속 503. 평가용 OpenAI/xAI 키는 프로브가 요구하지 않음
EOF
)"
```

---

### Task 2: 단건 카탈로그와 필수 `characterId`

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`list_characters` 루프를 `_catalog_entry`로 추출, `character_catalog` 추가)
- Modify: `src/relationship_quest_chat/poc_api/app.py` (`GET /v1/characters/{characterId}`, `carryover_options`)
- Test: `tests/test_poc_character_catalog.py`, `tests/test_poc_identity_idempotency.py` (carryover 호출이 있으면 `characterId` 쿼리 유지)

**Interfaces:**
- Consumes: `PocRunStore._quest_with_release`, 기존 `list_characters` 챕터 조립
- Produces: `PocRunStore.character_catalog(self, character_id: str) -> dict[str, Any]`
  - 없으면 `KeyError` (기존 `_quest`와 동일)
  - 이 팩만 해석 실패면 기존처럼 `ContentSourceError` / `ValueError`

- [ ] **Step 1: Write the failing tests**

`tests/test_poc_character_catalog.py`에 추가:

```python
def test_character_catalog_returns_one_pack() -> None:
    body = _store().character_catalog("han-seoyun")
    assert body["characterId"] == "han-seoyun"
    assert [c["chapterId"] for c in body["chapters"]] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]
    catalog = _store().list_characters()
    assert body == next(e for e in catalog if e["characterId"] == "han-seoyun")


def test_character_catalog_unknown_id_is_key_error() -> None:
    with pytest.raises(KeyError):
        _store().character_catalog("no-such-character")


class _OneCharacterStub(_CatalogStubStore):
    def character_catalog(self, character_id: str) -> dict[str, object]:
        if self._failure is not None:
            raise self._failure
        match = next(
            (row for row in self._payload if row["characterId"] == character_id),
            None,
        )
        if match is None:
            raise KeyError(character_id)
        return match


def test_character_catalog_route_returns_one_pack(monkeypatch) -> None:
    payload = [
        {
            "characterId": "wang-dagyeong",
            "name": "왕다경",
            "tagline": "x",
            "chapters": [],
        }
    ]
    monkeypatch.setattr(app_module, "_store", _OneCharacterStub(payload))
    response = TestClient(app_module.app).get("/v1/characters/wang-dagyeong")
    assert response.status_code == 200
    assert response.json()["characterId"] == "wang-dagyeong"


def test_character_catalog_route_404(monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_store", _OneCharacterStub([]))
    response = TestClient(app_module.app).get("/v1/characters/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"]["code"] == "CHARACTER_NOT_FOUND"


def test_carryover_options_require_character_id() -> None:
    client = TestClient(app_module.app)
    missing = client.get("/v1/carryover-options", params={"chapterId": "FIRST_DATE_MUSICAL"})
    assert missing.status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_poc_character_catalog.py::test_character_catalog_returns_one_pack tests/test_poc_character_catalog.py::test_carryover_options_require_character_id -q`
Expected: FAIL — `character_catalog` 없음, carryover는 기본값으로 200/400.

- [ ] **Step 3: Implement**

`list_characters`의 퀘스트 루프 본문을 `_catalog_entry(self, quest: QuestSpec) -> dict[str, Any]`로 옮긴다. `list_characters`는 `[_catalog_entry(q) for q in list_quests(...)]`.

```python
def character_catalog(self, character_id: str) -> dict[str, Any]:
    quest, _ = self._quest_with_release(character_id)
    return self._catalog_entry(quest)
```

라우트 (`list_characters` 바로 아래, FastAPI는 정적 `/v1/characters`가 먼저 있어야 한다):

```python
@app.get("/v1/characters/{characterId}", tags=["Catalog"], summary="한 캐릭터의 발행 팩")
def get_character(characterId: str) -> dict[str, Any]:
    try:
        return _store.character_catalog(characterId)
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "CHARACTER_NOT_FOUND", "message": str(exc), "retryable": False}},
        ) from exc
    except (ContentSourceError, ValueError) as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": {"code": "CATALOG_UNRESOLVABLE", "message": str(exc), "retryable": False}},
        ) from exc
```

`carryover_options`:

```python
def carryover_options(
    chapterId: str,
    characterId: str,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
```

`characterId` 기본값을 삭제한다. 공백은 FastAPI `min_length=1` Query로 막거나, 뷰에서 `characterId.strip()` 후 빈 문자열이면 422.

기존 테스트가 `GET /v1/carryover-options?chapterId=`만 호출하면 `characterId`를 쿼리에 추가한다. grep `carryover-options`로 고친다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_poc_character_catalog.py tests/test_poc_identity_idempotency.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/service.py \
  src/relationship_quest_chat/poc_api/app.py tests/test_poc_character_catalog.py
git commit -m "$(cat <<'EOF'
feat(api): add single-character catalog and require characterId

[왜]
대화하기는 프로필에서 한 캐릭으로 들어온다. 전체 목록을 풀면 다른
팩이 깨져도 그 화면이 500이 된다.

[무엇을]
- GET /v1/characters/{characterId}
- carryover-options의 characterId 기본값 제거

[영향]
쿼리 없는 carryover는 422. 전체 GET /v1/characters는 유지(비권장)
EOF
)"
```

---

### Task 3: 모듈 없이 오프닝·생성

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`create`의 `chapter_module(chapter_id).opening_line`)
- Test: `tests/test_chapter_opening_line.py`

**Interfaces:**
- Consumes: `CHAPTER_OPENING_LINE`, `UnknownChapterModule`, `chapter_module`
- Produces: `opening_line_for(chapter_id: str) -> str`

- [ ] **Step 1: Write the failing test**

```python
from relationship_quest_chat.poc_api.service import opening_line_for

def test_opening_line_without_a_module_uses_the_shared_greeting() -> None:
    assert opening_line_for("WANG_FIRST_MEETING_NIGHT_STORE") == CHAPTER_OPENING_LINE
    assert opening_line_for("FIRST_MEETING_CAFE") == CHAPTER_OPENING_LINE
```

한서윤 모듈도 같은 문구라 둘 다 `CHAPTER_OPENING_LINE`이다. 첫 줄이 모듈 조회 예외를 삼키는지가 핵심이다.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_chapter_opening_line.py::test_opening_line_without_a_module_uses_the_shared_greeting -q`
Expected: FAIL — `opening_line_for` 없음.

- [ ] **Step 3: Implement**

`service.py`:

```python
from relationship_quest_chat.domain.chapter.module_registry import (
    CHAPTER_OPENING_LINE,
    UnknownChapterModule,
    chapter_module,
)

def opening_line_for(chapter_id: str) -> str:
    try:
        return chapter_module(chapter_id).opening_line
    except UnknownChapterModule:
        return CHAPTER_OPENING_LINE
```

`create()`의 `opening = chapter_module(chapter_id).opening_line`을 `opening = opening_line_for(chapter_id)`로 바꾼다. v2 분기는 이미 definition 계약을 쓴다. 모듈을 create의 필수 경로에서 제거한다.

`_binding`의 v1 `chapter_module(chapter_id)`는 `chapter_revision is None`일 때만 남긴다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_chapter_opening_line.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/service.py tests/test_chapter_opening_line.py
git commit -m "$(cat <<'EOF'
fix(poc): open sessions without a chapter module

[왜]
새 chapterId는 콘텐츠 정의만으로 계약이 생기는데, 오프닝 한 줄이
모듈을 강제해 세션을 막았다.

[무엇을]
- opening_line_for: 모듈 없으면 CHAPTER_OPENING_LINE

[영향]
왕다경 전용 ID로 create 가능(콘텐츠만 있으면). 모듈 레지스트리 불변
EOF
)"
```

---

### Task 4: publish 팩 불변식 — ACTIVE 퀘스트는 챕터 3개

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/loader.py` (`validate_tree`)
- Test: `tests/test_content_loader.py`

**Interfaces:**
- Consumes: `LoadedTree.pointers`, `LoadedTree.explicit_pointer_manifest`, `parse_quest`
- Produces: `ContentLoadError` when an ACTIVE quest pointer target does not have exactly 3 chapters

이 태스크에서는 **ID 유일 검사를 넣지 않는다.** 지금 ACTIVE 왕다경 v2가 한서윤과 ID를 공유하므로, 유일 검사는 Task 7과 같이  ind는다.

- [ ] **Step 1: Write the failing test**

`tests/test_content_loader.py`에, 매니페스트가 있는 트리를 만든다.

```python
def test_rejects_an_active_quest_that_does_not_have_three_chapters(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = quest["chapters"][:2]
    write_json(data_dir / "quests" / f"{FIXTURE_QUEST_REVISION}.json", quest)
    write_json(
        data_dir / "pointers" / "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": FIXTURE_CHARACTER_ID,
                    "state": "ACTIVE",
                    "revision": FIXTURE_QUEST_REVISION,
                }
            ],
        },
    )
    with pytest.raises(ContentLoadError, match="exactly 3 chapters"):
        validate_tree(load_data_tree(data_dir))
```

매니페스트 없는 기존 픽스처 테스트(`test_rejects_a_quest_chapter_outside_the_module_registry` 등)는 깨지면 안 된다 — 불변식은 `explicit_pointer_manifest`일 때만.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_content_loader.py::test_rejects_an_active_quest_that_does_not_have_three_chapters -q`
Expected: FAIL — 매치 문자열 없음.

- [ ] **Step 3: Implement**

`validate_tree` 끝, 퀘스트 루프 뒤에:

```python
    if tree.explicit_pointer_manifest:
        _validate_active_quest_packs(tree, definitions)
```

```python
def _validate_active_quest_packs(
    tree: LoadedTree,
    definitions: dict[tuple[str, str], LoadedDefinition],
) -> None:
    for kind, _key, revision in tree.pointers:
        if kind != "quest":
            continue
        definition = definitions[("quest", revision)]
        quest = parse_quest(revision, definition.payload, definition.content_hash)
        if len(quest.chapters) != 3:
            raise ContentLoadError(
                f"active quest {quest.quest_revision} must bind exactly 3 chapters"
            )
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_content_loader.py tests/test_quest_assets.py -q`
Expected: PASS (`data/` ACTIVE 퀘스트는 이미 각 3장).

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/content_cli/loader.py tests/test_content_loader.py
git commit -m "$(cat <<'EOF'
feat(content): require active quests to bind three chapters

[왜]
서비스 계약은 캐릭 1 + 챕터 3이다. publish가 이를 안 보면 2장 팩이
서빙된다.

[무엇을]
- explicit pointer manifest의 ACTIVE quest는 챕터 정확히 3개

[영향]
매니페스트 없는 픽스처 트리는 그대로. ID 유일은 왕다경 분리와 같이 착수
EOF
)"
```

---

### Task 5: `PHOTO` 활동

**Files:**
- Modify: `src/relationship_quest_chat/domain/objective/models.py` (`ObjectiveActivity`)
- Modify: `src/relationship_quest_chat/domain/topic/models.py` (`TopicActivity`)
- Create: `data/activities/photo-v1.json`
- Test: `tests/test_final_proposal_router.py`

**Interfaces:**
- Consumes: `FinalProposalRouter(activity: ActivityDefinition)`
- Produces: `ObjectiveActivity.PHOTO == "PHOTO"`, `TopicActivity.PHOTO == "PHOTO"`
- `photo-v1` → `_objective_activity("photo-v1")`는 `split("-", 1)[0].upper()`로 `PHOTO`

- [ ] **Step 1: Write the failing tests**

```python
from relationship_quest_chat.domain.activity.models import parse_activity_definition
from relationship_quest_chat.domain.objective.models import ObjectiveActivity
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)

PHOTO_PAYLOAD = {
    "schemaVersion": "activity-v1",
    "activityRevision": "photo-v1",
    "activityId": "PHOTO",
    "displayName": "즉석사진",
    "aliases": ["즉석사진", "사진 부스", "사진", "포토"],
    "participationTerms": ["같이", "함께", "저랑", "저와", "우리 둘", "우리", "데이트"],
    "invitationEndings": [
        "찍으러 갈래요",
        "찍으러 갈까요",
        "찍으러 가요",
        "찍으러 가자",
        "찍을래요",
        "찍을까요",
        "찍어요",
        "찍자",
        "사진 어때요",
        "사진은 어때요",
        "사진이 어때요",
        "찍을 수 있을까요",
    ],
}

def test_photo_invitation_is_final_and_musical_is_not() -> None:
    activity = parse_activity_definition("photo-v1", PHOTO_PAYLOAD, "d" * 64)
    router = FinalProposalRouter(activity)
    hit = router.route("저랑 즉석사진 찍으러 갈래요?")
    assert hit.route is ProposalRoute.FINAL_PROPOSAL
    assert hit.activity is ObjectiveActivity.PHOTO
    miss = router.route("저랑 뮤지컬 보러 가실래요?")
    assert miss.route is ProposalRoute.NORMAL_CHAT
```

지금은 `ObjectiveActivity.PHOTO`가 없어 `ObjectiveActivity(self._activity.activity_id)`가 ValueError가 된다.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_final_proposal_router.py::test_photo_invitation_is_final_and_musical_is_not -q`
Expected: FAIL

- [ ] **Step 3: Implement**

`ObjectiveActivity`에 `PHOTO = "PHOTO"`.
`TopicActivity`에 `PHOTO = "PHOTO"`.
`TopicEventCandidate.derived_key`의 뮤지컬 분기는 **그대로** 둔다.

`data/activities/photo-v1.json`은 위 `PHOTO_PAYLOAD`에서 `digest`를 빼고 파일로 저장한다. indent 2, LF, trailing newline. `activityRevision` == 파일 stem `photo-v1`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_final_proposal_router.py tests/test_content_loader.py -q`
Expected: PASS (`validate_tree`가 새 activity를 파싱한다).

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/objective/models.py \
  src/relationship_quest_chat/domain/topic/models.py \
  data/activities/photo-v1.json tests/test_final_proposal_router.py
git commit -m "$(cat <<'EOF'
feat(chapter): add PHOTO activity for non-musical invitations

[왜]
왕다경 1챕터 터미널은 뮤지컬이 아니다. 활동 enum이 MUSICAL뿐이면
콘텐츠로 즉석사진을 넣을 수 없다.

[무엇을]
- ObjectiveActivity.PHOTO, TopicActivity.PHOTO, photo-v1

[영향]
새 터미널 타입 없음. 기존 뮤지컬 라우터 불변
EOF
)"
```

---

### Task 6: 왕다경 전용 챕터 콘텐츠

**Files:**
- Create: 아래 revision 파일들 (기존 wang r1 / quest-v2 / cafe-wang definition은 수정하지 않음)
- Modify: 없음 (pointer는 Task 7)

**Interfaces:**
- Produces content revisions consumed by Task 7 pointer and tests:

| kind | revision |
|---|---|
| chapter_asset | `wang-first-meeting-night-store-context-v1` |
| chapter_asset | `wang-first-date-photo-booth-context-v1` |
| chapter_asset | `wang-some-date-pojang-context-v1` |
| chapter_definition | `wang-first-meeting-night-store-v1` |
| chapter_definition | `wang-first-date-photo-booth-v1` |
| chapter_definition | `wang-some-date-pojang-v1` |
| relationship_profile | `wang-dagyeong-first-meeting-night-store-r1` |
| relationship_profile | `wang-dagyeong-first-date-photo-booth-r1` |
| relationship_profile | `wang-dagyeong-some-date-pojang-r1` |
| split_prompt_bundle | `wang-first-meeting-night-store-r1` |
| split_prompt_bundle | `wang-first-date-photo-booth-r1` |
| split_prompt_bundle | `wang-some-date-pojang-r1` |
| quest | `wang-dagyeong-quest-v3` |

chapterId:

- `WANG_FIRST_MEETING_NIGHT_STORE`
- `WANG_FIRST_DATE_PHOTO_BOOTH`
- `WANG_SOME_DATE_POJANG`

- [ ] **Step 1: Write a loader test that fails until the tree is complete**

`tests/test_wang_pack_assets.py`:

```python
from pathlib import Path
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.objective.models import ObjectiveActivity

DATA = Path(__file__).resolve().parents[1] / "data"

def test_wang_quest_v3_closes_photo_not_musical() -> None:
    source = FileContentSource(DATA)
    quest = resolve_quest(source, "wang-dagyeong-quest-v3")
    assert [b.chapter_id for b in quest.chapters] == [
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    ]
    ch1 = resolve_quest_chapter(source, quest, "WANG_FIRST_MEETING_NIGHT_STORE")
    assert ch1.contract.objective_activity is ObjectiveActivity.PHOTO
    assert ch1.contract.gate_table.prerequisite_kind is None
    assert ch1.definition.display.title == "친해지기"
    assert "즉석사진" in ch1.definition.display.goal_summary
    assert ch1.definition.beats == ()
    ch2 = resolve_quest_chapter(source, quest, "WANG_FIRST_DATE_PHOTO_BOOTH")
    assert ch2.definition.beats == ()
    assert ch2.definition.display.title == "썸타기"
```

이 테스트는 **pointer를 읽지 않는다.** `quest_for_character`가 아직 v2를 가리켜도 v3 파일만 검사한다.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_wang_pack_assets.py -q`
Expected: FAIL — revision 없음.

- [ ] **Step 3: Author the files**

**에셋** — `data/chapters/first-meeting-cafe-v2.json` 골격을 복사해 `chapterId`와 장면 문장만 교체. `chapterAssetId`는 위 context revision과 같아야 한다.

ch1 장면 사실 예:

- 장면은 충주 연수동 심야 편의점 앞이다. 가게 안으로 자리를 옮기거나 행동 지문을 만들지 않는다.
- 다경은 객실 방역 교대를 마치고 이온음료를 사러 나온 참이다.

ch2: 충주 시내 즉석사진 부스. `activityCandidates`는 `[]` (`ChapterPromptAssets`는 빈 목록을 허용한다).

ch3: 연수동 골목 포장마차. 야장 에셋 문장을 충주 골목으로 바꾼다.

**definition ch1** — `first-meeting-cafe-wang-musical-v1.json`을 새 파일로 복사한 뒤:

- `chapterRevision`: `wang-first-meeting-night-store-v1`
- `chapterId`: `WANG_FIRST_MEETING_NIGHT_STORE`
- `display.title`: `친해지기`
- `display.goalSummary`: `대화를 나누고 다음 만남을 신청해 수락받는다`
- `scene.sceneKey`: `NIGHT_STORE_FIRST_MEETING`
- `scene.chapterAssetRevision`: `wang-first-meeting-night-store-context-v1`
- `scene.activityRevision`: `photo-v1`
- `meetingContexts` 두 값을 편의점 문장으로
- `terminalAction.activityRevision`: `photo-v1`
- `gate.prerequisiteKind`: `null` 유지
- `completionEvents`: `USER/PROPOSE:PHOTO`, `CHARACTER/ACCEPT_WITH_CONDITION:PHOTO`, `NEXT_DATE_CONFIRMED:PHOTO`
- `splitPromptBundleRevision`: `wang-first-meeting-night-store-r1`
- 정산/메트릭 버전은 한서윤 1챕터와 동일

**definition ch2** — `first-date-musical-v1.json` 복사:

- 새 revision/id, `title`: `썸타기`, `goalSummary`: `상호 호감을 확인하고 썸으로 진입한다`
- `sceneKey`: `PHOTO_BOOTH_FIRST_DATE`
- `beats`: `[]`
- `scene.activityRevision`: `null`. 터미널은 `USER_CONFIRM_MUTUAL_INTEREST` 유지
- `runtime.beats`: `[]`
- `runtime.gate.phaseGate`: `null` (정산은 `phase_gate is not None`일 때만 이른 제안을 HOLD한다. beat가 없으면 이 게이트도 끈다)
- completion은 한서윤 ch2와 동일 (`USER/CONFIRM_MUTUAL_INTEREST` 등)
- bundle: `wang-first-date-photo-booth-r1`

**definition ch3** — `some-date-yajang-v1.json` 복사:

- `title`: `고백하기`, `goalSummary`: `고백으로 연인 관계를 확정한다`
- `sceneKey`: `POJANG_SOME_DATE`
- completion 한서윤 ch3와 동일
- bundle: `wang-some-date-pojang-r1`

**프로필 3개** — 기존 `wang-dagyeong-first-meeting-cafe-r1.json` 등을 새 파일로 복사.

- `profileId` / `revision` / 파일명을 위 표와 일치
- `chapterId`를 새 ID로
- 장면이 카페/공연/야장이라고 단정하는 문장만 편의점/부스/포차로 고친다. 루프 ID·modifier 구조는 유지
- placeholder 0개

**번들 3개** — 한서윤 `first-meeting-generic-r5-v3.json`, `first-date-musical-r5-v2.json`, `some-date-yajang-r5-v2.json`을 복사.

- `splitPromptBundleRevision`을 새 이름과 일치
- 대화 contract의 장소 문장: 카페→심야 편의점, 뮤지컬 공연장→즉석사진 부스, 야장→골목 포장마차
- assessor의 `CHARACTER/PREFERENCE_DISCLOSED/MUSICAL` 줄을 ch1에서 제거하거나 “이 챕터는 preference disclosure topic을 만들지 않는다”로 교체
- ch2의 작품 후보·공연 시작 문장을 삭제
- 한서윤 원본 파일은 바이트 불변

**quest v3:**

```json
{
  "schemaVersion": "character-quest-v2",
  "questRevision": "wang-dagyeong-quest-v3",
  "characterId": "wang-dagyeong",
  "display": {
    "name": "왕다경",
    "tagline": "겁 없고 직설적인 객실 방역원",
    "order": 2
  },
  "personaRevision": "wang-dagyeong-r1",
  "chapters": [
    {
      "chapterId": "WANG_FIRST_MEETING_NIGHT_STORE",
      "chapterRevision": "wang-first-meeting-night-store-v1",
      "profileRevision": "wang-dagyeong-first-meeting-night-store-r1"
    },
    {
      "chapterId": "WANG_FIRST_DATE_PHOTO_BOOTH",
      "chapterRevision": "wang-first-date-photo-booth-v1",
      "profileRevision": "wang-dagyeong-first-date-photo-booth-r1"
    },
    {
      "chapterId": "WANG_SOME_DATE_POJANG",
      "chapterRevision": "wang-some-date-pojang-v1",
      "profileRevision": "wang-dagyeong-some-date-pojang-r1"
    }
  ]
}
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_wang_pack_assets.py tests/test_quest_assets.py -q`
Expected: `test_wang_pack_assets` PASS. `test_quest_assets`는 아직 pointer가 v2라 기존 공유 ID로 통과.

- [ ] **Step 5: Commit**

```bash
git add data/chapters/wang-*.json data/chapter_definitions/wang-*.json \
  data/relationship_profiles/wang-dagyeong-first-meeting-night-store-r1.json \
  data/relationship_profiles/wang-dagyeong-first-date-photo-booth-r1.json \
  data/relationship_profiles/wang-dagyeong-some-date-pojang-r1.json \
  data/split_prompt_bundles/wang-*.json data/quests/wang-dagyeong-quest-v3.json \
  tests/test_wang_pack_assets.py
git commit -m "$(cat <<'EOF'
feat(content): author wang dagyeong photo-store pack

[왜]
왕다경이 한서윤 카페/뮤지컬/야장 ID를 빌려 입고 있어 자기 계약을
가질 수 없다.

[무엇을]
- 편의점/포토부스/포차 definition·에셋·프로필·번들·quest-v3
- pointer는 아직 v2 (유일 ID 검사와 같이 옮김)

[영향]
발행본은 아직 옛 ID. 새 파일만 추가, 기존 revision 불변
EOF
)"
```

---

### Task 7: pointer v3 + ACTIVE `chapterId` 전역 유일

**Files:**
- Modify: `data/pointers/content-pointers-v1.json` (wang quest → `wang-dagyeong-quest-v3`)
- Modify: `src/relationship_quest_chat/content_cli/loader.py` (`_validate_active_quest_packs`)
- Test: `tests/test_content_loader.py`, `tests/test_poc_character_catalog.py`, `tests/test_content_runtime_definitions.py`

**Interfaces:**
- Consumes: Task 4의 `_validate_active_quest_packs`, Task 6의 quest-v3
- Produces: ACTIVE quest 사이 `chapterId` 중복 시 `ContentLoadError` (`duplicate chapterId`)

- [ ] **Step 1: Write the failing uniqueness test**

```python
def test_rejects_active_quests_that_share_a_chapter_id(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    other = dict(FIXTURE_QUEST_PAYLOAD)
    other["questRevision"] = "fixture-other-quest-v1"
    other["characterId"] = "fixture-other"
    write_json(data_dir / "quests" / "fixture-other-quest-v1.json", other)
    write_json(
        data_dir / "pointers" / "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": FIXTURE_CHARACTER_ID,
                    "state": "ACTIVE",
                    "revision": FIXTURE_QUEST_REVISION,
                },
                {
                    "kind": "quest",
                    "key": "fixture-other",
                    "state": "ACTIVE",
                    "revision": "fixture-other-quest-v1",
                },
            ],
        },
    )
    with pytest.raises(ContentLoadError, match="duplicate chapterId"):
        validate_tree(load_data_tree(data_dir))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_content_loader.py::test_rejects_active_quests_that_share_a_chapter_id -q`
Expected: FAIL

- [ ] **Step 3: Implement uniqueness + move pointer**

`_validate_active_quest_packs`에서 ACTIVE quest들을 파싱한 뒤:

```python
    seen: dict[str, str] = {}
    for quest in active_quests:
        if len(quest.chapters) != 3:
            raise ContentLoadError(
                f"active quest {quest.quest_revision} must bind exactly 3 chapters"
            )
        for binding in quest.chapters:
            previous = seen.get(binding.chapter_id)
            if previous is not None:
                raise ContentLoadError(
                    f"duplicate chapterId {binding.chapter_id} in {previous} and "
                    f"{quest.quest_revision}"
                )
            seen[binding.chapter_id] = quest.quest_revision
```

`data/pointers/content-pointers-v1.json`의 wang quest revision만 `wang-dagyeong-quest-v3`. 한서윤과 chapter_asset pointer는 그대로.

`test_catalog_lists_authored_characters...` 다음 왕다경 챕터를 단언하는 테스트가 있으면 새 ID로 갱신.

`tests/test_content_runtime_definitions.py`의 wang + `FIRST_MEETING_CAFE` / 뮤지컬 초대는:

```python
wang = resolve_quest_chapter(
    source, quest_for_character(source, "wang-dagyeong"), "WANG_FIRST_MEETING_NIGHT_STORE"
)
assert invitation.route("저랑 즉석사진 찍으러 갈래요?").route is ProposalRoute.FINAL_PROPOSAL
assert invitation.route("저랑 뮤지컬 보러 가실래요?").route is ProposalRoute.NORMAL_CHAT
```

grep `wang-dagyeong` + `FIRST_MEETING_CAFE`로 테스트·문서를 새 ID에 맞춘다. 한서윤 테스트는 건드리지 않는다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_content_loader.py tests/test_quest_assets.py tests/test_poc_character_catalog.py tests/test_content_runtime_definitions.py tests/test_wang_pack_assets.py -q`
Expected: PASS. `validate_tree(data/)`는 한서윤 3 ID와 왕다경 3 ID가 겹치지 않아 통과.

- [ ] **Step 5: Commit**

```bash
git add data/pointers/content-pointers-v1.json \
  src/relationship_quest_chat/content_cli/loader.py \
  tests/test_content_loader.py tests/test_content_runtime_definitions.py \
  tests/test_poc_character_catalog.py
git commit -m "$(cat <<'EOF'
feat(content): serve wang pack v3 with unique chapter ids

[왜]
ACTIVE 두 퀘스트가 FIRST_MEETING_CAFE를 공유하면 캐릭 소유 ID
계약이 거짓이다.

[무엇을]
- wang pointer → quest-v3
- ACTIVE 퀘스트 사이 chapterId 중복 금지

[영향]
새 왕다경 세션은 새 ID. 옛 run 행은 그대로. 왕다경+옛 ID 생성은 400
EOF
)"
```

---

### Task 8: 왕다경 세션·카탈로그 통합과 옛 ID 거절

**Files:**
- Test: `tests/test_wang_pack_runtime.py`
- Modify: 없음 (Task 2–7이 동작이어야 함)

**Interfaces:**
- Consumes: `PocRunStore.character_catalog`, `PocRunStore.create`, `opening_line_for`
- Produces: 회귀 고정

- [ ] **Step 1: Write the failing tests if anything is still wired to the old IDs**

```python
from relationship_quest_chat.domain.chapter.module_registry import (
    CHAPTER_OPENING_LINE,
    UnknownChapterModule,
    chapter_module,
)
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

def test_wang_catalog_is_the_photo_pack() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    body = store.character_catalog("wang-dagyeong")
    assert [c["chapterId"] for c in body["chapters"]] == [
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    ]
    assert "FIRST_MEETING_CAFE" not in {c["chapterId"] for c in body["chapters"]}
    assert body["chapters"][0]["title"] == "친해지기"
    assert "즉석사진" in body["chapters"][0]["goal"]


def test_wang_session_opens_without_a_module() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    try:
        chapter_module("WANG_FIRST_MEETING_NIGHT_STORE")
        raise AssertionError("wang chapter must not be registered")
    except UnknownChapterModule:
        pass
    created = store.create(
        character_id="wang-dagyeong",
        chapter_id="WANG_FIRST_MEETING_NIGHT_STORE",
        run_id="run_wang_open",
        user_id="user_wang",
    )
    assert created["messages"] == [
        {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}
    ]
    assert created["chapter"]["title"] == "친해지기"


def test_wang_cannot_start_han_seoyun_chapter_id() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    try:
        store.create(
            character_id="wang-dagyeong",
            chapter_id="FIRST_MEETING_CAFE",
            run_id="run_wang_old",
            user_id="user_wang",
        )
    except ValueError as exc:
        assert "quest" in str(exc).lower() or "chapter" in str(exc).lower()
    else:
        raise AssertionError("shared han id must not create a wang run")
```

- [ ] **Step 2: Run tests**

Run: `uv run pytest tests/test_wang_pack_runtime.py -q`
Expected: PASS (구현이 Task 2–7에 있으면). FAIL이면 구멍을 이 태스크에서 고친다 — 보통 `create`가 모듈을 아직 부르거나 카탈로그가 v2를 읽음.

- [ ] **Step 3: Commit**

```bash
git add tests/test_wang_pack_runtime.py
git commit -m "$(cat <<'EOF'
test(poc): lock wang pack catalog and module-free session

[왜]
pointer만 옮기고 생성/카탈로그가 옛 ID를 쓰면 제품 계약이 다시 거짓이 된다.

[무엇을]
- 왕다경 단건 카탈로그·오프닝 세션·한서윤 ID 거절

[영향]
테스트만
EOF
)"
```

---

### Task 9: 계약 문서와 POC 웹 `chapterId` 문자열

**Files:**
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Modify: `apps/poc-web/src/types/api.ts`
- Modify: `apps/poc-web/src/api/catalog.ts`
- Modify: `apps/poc-web/src/state/CatalogContext.tsx` 또는 `ChapterSelectPage.tsx`
- Modify: `apps/poc-web/src/pages/ChatPage.tsx` (챕터 1 판별을 리터럴 ID가 아니라 `number === 1`)

**Interfaces:**
- Consumes: Task 2의 `GET /v1/characters/{characterId}`
- Produces: `fetchCharacter(characterId: string): Promise<CatalogCharacter>`, `export type ChapterId = string`

- [ ] **Step 1: Write the failing contract assertions**

`tests/test_chat_svc_contract_docs.py`에:

```python
def test_contracts_prefer_single_character_catalog() -> None:
    md = _read("chat-svc-internal-api.md")
    platform = _read("platform-api-chat-contract.md")
    html = _read("chat-svc-internal-api.html")
    for text in (md, html, platform):
        assert "GET  /v1/characters/{characterId}" in text or "GET /v1/characters/{characterId}" in text
    assert "챕터 선택" in platform and "/v1/characters/{characterId}" in platform
    assert "비권장" in platform or "not the chapter-select" in md.lower() or "not chapter select" in md.lower()
    assert "WANG_FIRST_MEETING_NIGHT_STORE" in md
```

문구는 문서에 실제로 넣을 문장과 글자 그대로 맞춘다. 추천 문장:

- 플랫폼: `챕터 선택(카드 3장)은 GET /v1/characters/{characterId}의 chapters[].goal을 표시한다. GET /v1/characters 전체 목록은 챕터 선택 계약이 아니다.`
- internal md: 단건 path를 Catalog 절에 추가. `/ready`는 `DB, alembic head, ACTIVE quest pointer, reachable model apiKeyEnv. Does not resolve every chapter pack. Does not read git data/.`
- 왕다경 예시 ID 하나.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_chat_svc_contract_docs.py::test_contracts_prefer_single_character_catalog -q`
Expected: FAIL

- [ ] **Step 3: Update docs and POC web**

문서 세 파일을 위 문장으로 맞춘다. 호출 순서 맨 위를 `GET /v1/characters/{characterId}`로 바꾼다. 전체 목록은 남겨 두고 비권장이라고 쓴다.

`apps/poc-web/src/types/api.ts`:

```typescript
export type ChapterId = string;
export function isChapterId(value: unknown): value is ChapterId {
  return typeof value === "string" && value.length > 0;
}
```

`CHAPTER_IDS` 배열은 삭제하거나 한서윤 예시용으로만 남기지 않는다 — `isChapterId`가 그 배열로 왕다경 ID를 버리면 안 된다.

`catalog.ts`의 `narrow`에서 `isChapterId` 필터로 장을 버리지 않는다. `chapterId`는 서버 문자열.

`fetchCharacter`:

```typescript
export async function fetchCharacter(characterId: string): Promise<CatalogCharacter> {
  if (env.apiMode === "mock") {
    const all = await mock.fetchCatalog();
    const found = all.find((row) => row.characterId === characterId);
    if (!found) throw new Error("CHARACTER_NOT_FOUND");
    return found;
  }
  return apiFetch<CatalogCharacter>(`/v1/characters/${characterId}`);
}
```

`ChapterSelectPage`는 `useCatalog()` 전체 목록 find 대신 `fetchCharacter(characterId)`를 쓴다 (로컬 state).

`ChatPage.tsx`의 `routeChapterId === "FIRST_MEETING_CAFE"`는 `ch?.number === 1`로 바꾼다.

`npm run build`가 타입 에러 나면 `ChapterId` 유니온에 묶인 switch만 문자열 비교로 푼다.

- [ ] **Step 4: Run tests and front build**

Run: `uv run pytest tests/test_chat_svc_contract_docs.py -q && (cd apps/poc-web && npm run build)`
Expected: PASS, `tsc -b` 성공.

- [ ] **Step 5: Commit**

```bash
git add docs/deployment/chat-svc-internal-api.md \
  docs/deployment/chat-svc-internal-api.html \
  docs/deployment/platform-api-chat-contract.md \
  tests/test_chat_svc_contract_docs.py \
  apps/poc-web/src
git commit -m "$(cat <<'EOF'
docs(contract): make chapter select a per-character catalog

[왜]
타 팀이 전체 GET /v1/characters를 대화하기 계약으로 읽으면 한 팩이
깨져도 전 캐릭 화면이 죽는다.

[무엇을]
- 단건 카탈로그를 챕터 카드 정본으로 문서화
- POC chapterId를 서버 문자열로 품

[영향]
전체 목록 path는 유지(비권장). 프론트 빌드가 게이트
EOF
)"
```

---

## Self-review

| 스펙 | 태스크 |
|---|---|
| `/ready` DB-only, no han-seoyun, no files | 1 |
| 단건 카탈로그, carryover `characterId` 필수 | 2 |
| v2 생성·오프닝 모듈 폴백 | 3, 8 |
| 팩 정확히 3 | 4 |
| ID 전역 유일 | 7 |
| PHOTO, 뮤지컬 아님 | 5, 6 |
| 왕다경 3장 저작 | 6 |
| pointer v3, 옛 ID 400 | 7, 8 |
| 문서·POC 유니온 | 9 |
| 문서 행 / 컬럼 분해 안 함 | 전 태스크 (DDL 없음) |
| 어드민 없음 | 제외 준수 |
| 한서윤 ID·Golden 불변 | 준수 |

스펙 문장 “모든 model_config 행”은 평가용 OpenAI/xAI 키를 프로브가 요구하게 되므로 Task 1에서 **ACTIVE 퀘스트 클로저**로 구체화했다.
)
