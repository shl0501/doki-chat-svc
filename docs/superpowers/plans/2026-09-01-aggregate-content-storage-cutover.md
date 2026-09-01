# chat-svc Aggregate Content Storage Cutover Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** api-svc가 원장 UID로 선택한 캐릭터·챕터를 chat-svc가 인덱스로 즉시 찾고, 한 챕터 대화에 필요한 콘텐츠를 Character·Chapter·Generation Profile 세 Aggregate 버전으로 고정하도록 저장·발행·실행 구조를 직접 전환한다.

**Architecture:** Git의 Quest v4 콘텐츠 트리는 저작 정본으로 유지하고 publisher가 이를 세 개의 불변 Aggregate와 release membership으로 컴파일한다. production API와 worker는 범용 `(kind, revision)` 문서 저장소를 읽지 않고 `ContentRepository`의 typed bundle만 사용한다. 새 playthrough는 현재 release를, 이어지는 run은 그 playthrough가 고정한 release를 선택하고 세 version ID를 `runtime.run_content_snapshots` 한 행에 저장한다. 이후 모든 복원은 이 snapshot과 불변 version PK만 사용한다. api-svc가 캐릭터·챕터 원장을 계속 소유하며 chat-svc의 identity 테이블은 그 UID를 위한 로컬 projection이다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 Core, PostgreSQL JSONB/UUID/BIGINT identity, Alembic baseline, pytest, Ruff, Swift/XCTest 회귀 검증.

**Spec:** `docs/superpowers/specs/2026-09-01-aggregate-content-storage-cutover-design.md`

## Global Constraints

- 주 구현 저장소와 작업 루트는 `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration`이다. 이 계획은 이 worktree의 `codex/uid-canonical-main-integration` branch에서 순서대로 실행한다.
- `api-svc`의 `/Users/johnhuh619/projects/api-svc`와 iOS의 `/Users/johnhuh619/projects/frontend`는 코드 변경 대상이 아니다. 마지막 task에서 현행 계약을 읽고 회귀 테스트만 실행한다.
- api-svc가 캐릭터·챕터 원장이다. chat-svc는 원장에 쓰거나 원장 데이터를 별도 권위로 재정의하지 않는다. `content.characters`와 `content.chapters`는 발행 콘텐츠를 원장 UID로 찾기 위한 local projection이다.
- 공개 journey/session/run/message/opening/SSE/finalize 요청·응답, 인증 헤더, 멱등 키, `voiceSet`, `userDisplayName`의 의미를 변경하지 않는다. chat-svc 내부 `GET /v1/characters` 목록만 승인된 summary+cursor 모양으로 바꾼다.
- 직접 전환한다. 구형 table, dual read/write, JSONB pin fallback, 과거 run 변환, archive migration과 feature flag를 만들지 않는다.
- production API·generation worker·assessment worker·presentation worker는 `FileContentSource`로 fallback하지 않는다. 파일 adapter와 범용 resolver는 authoring/compiler/golden/unit-test 경계에서만 사용할 수 있다.
- Character/Chapter/Generation Profile version은 append-only다. 같은 version key와 다른 `payload_hash`는 반드시 전체 publish transaction을 실패시킨다.
- raw 파일 공백이나 JSON key 순서가 Aggregate version을 바꾸지 않게 canonical JSON(`ensure_ascii=False`, `sort_keys=True`, `separators=(",", ":")`)으로 SHA-256을 계산한다.
- 네 model-config revision override는 제거하지 않는다. publisher가 발행 시점의 `RuntimeSettings` 기본값/override를 Generation Profile에 materialize하고, API와 worker는 run에 pin된 profile만 사용한다. 따라서 override 변경은 재발행 뒤 새 run부터 적용되고 기존 run은 바뀌지 않는다.
- `character_uid`·`chapter_uid`는 Python에서 `UUID`, PostgreSQL에서 `uuid`, HTTP에서 canonical 문자열을 사용한다. slug는 nullable 표시 메타데이터이며 identity, FK, cache key와 조회 조건에 사용하지 않는다.
- 기존 `0001`~`0020` migration을 새 baseline 하나로 합친다. 첫 배포 전 전환이므로 기존 DB upgrade path를 유지하지 않는다.
- 원격 DB 삭제, volume 제거, 실제 publish, 서비스 재시작과 배포는 이 구현 계획에 포함하지 않는다. 구현 완료 뒤 대상 환경을 확인하고 별도 승인을 받아야 한다.
- 모든 task는 실패 테스트를 먼저 확인하고 최소 구현으로 통과시킨다. 각 task 커밋에는 그 task의 파일만 포함한다.
- 중간 task의 `-m pg` 명령은 `RQC_DATABASE_URL`, `RQC_MIGRATION_DATABASE_URL`, `RQC_CONTENT_DATABASE_URL`, `RQC_ADMIN_DATABASE_URL`과 `RQC_PG_TEST_DATABASE`가 동일한 disposable `rqc_test_*` DB를 가리키는 검증된 개발 세션에서 실행한다. 환경이 없어서 skip되면 pass evidence로 세지 않고 Task 9의 안전한 전체 PostgreSQL gate에서 반드시 실행한다.
- 역사 문서인 기존 `docs/superpowers/specs/`, `docs/superpowers/plans/`, `docs/evaluations/`는 구형 용어가 있어도 재작성하지 않는다. 현재 운영 문서인 `README.md`, `docs/deployment/`, `docs/runbooks/`만 최종 구조에 맞춘다.

## Target Runtime Types

`src/relationship_quest_chat/domain/content/aggregates.py`가 compiler와 runtime이 공유하는 다음 경계를 소유한다.

```python
@dataclass(frozen=True, slots=True)
class AggregateVersionRef:
    release_id: str
    character_version_id: int
    chapter_version_id: int
    generation_profile_version_id: int


@dataclass(frozen=True, slots=True)
class CharacterContent:
    version_id: int
    character_uid: UUID
    revision: str
    character_slug: str | None
    name: str
    tagline: str
    display_order: int
    persona: PersonaSpecV5


@dataclass(frozen=True, slots=True)
class ChapterContent:
    version_id: int
    chapter_uid: UUID
    revision: str
    source_chapter_revision: str
    chapter_slug: str | None
    number: int
    definition: ChapterDefinition
    assets: ChapterPromptAssets
    activity: ActivityDefinition | None
    relationship_profile: ChapterRelationshipProfileSpec
    prompt_bundle: SplitPromptBundle
    contract: ChapterContract
    required_predecessors: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class GenerationProfile:
    version_id: int
    revision: str
    prompt_frame: PromptFrame
    model_configs: Mapping[str, WriterModelConfig]


@dataclass(frozen=True, slots=True)
class RunContentBundle:
    ref: AggregateVersionRef
    character: CharacterContent
    chapter: ChapterContent
    generation: GenerationProfile
    journey_chapters: tuple[ChapterCatalogItem, ...]
```

`GenerationProfile.model_configs`는 `dialogue`, `assessor`, `final`을 필수로 갖고, 기존 user-final writer의 동작을 보존하기 위해 `user_final`을 보조 config로 함께 materialize한다. `user_final`은 새 prompt role을 뜻하지 않으며 공개 provenance에 노출하지 않는다.

---

### Task 1: Aggregate compiler와 canonical hash 계약

**Files:**

- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/domain/content/aggregates.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/content_cli/compiler.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/content_cli/loader.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_aggregate_compiler.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_loader.py`

**Interfaces:**

- `canonical_json(value: object) -> bytes`
- `canonical_hash(value: object) -> str`
- `aggregate_revision(sources: Collection[tuple[str, str]]) -> str`
- `AggregateCompiler.compile(tree: LoadedTree, model_configs: GenerationModelConfigSelection) -> CompiledRelease`
- `CompiledRelease`는 `characters`, `chapters`, `generation_profiles`, `memberships`, `manifest_hash`를 immutable tuple로 제공한다.
- persistence candidate는 관계형 컬럼 값, JSONB payload, 정렬된 source revision tuple, `revision`, `payload_hash`를 모두 가진다.

- [ ] **Step 1: compiler 실패 테스트를 작성한다.**

  `tests/test_aggregate_compiler.py`에 현재 `data/`를 컴파일하여 다섯 캐릭터, 각 세 챕터, 공유 가능한 Generation Profile 수를 검증한다. 같은 JSON을 key 순서와 공백만 바꿔 컴파일했을 때 Aggregate revision과 payload hash가 같고, persona 문장을 바꾸면 Character payload hash만 바뀌며 source revision 이름을 바꾸면 Aggregate revision이 바뀌는 테스트를 작성한다.

  ```python
  selected_models = GenerationModelConfigSelection.defaults()
  compiled = AggregateCompiler(DATA).compile(load_data_tree(DATA), selected_models)
  character = compiled.character(ACTIVE_CHARACTER_UID)
  chapter = compiled.chapter(ACTIVE_CH1_UID)

  assert character.character_uid == ACTIVE_CHARACTER_UID
  assert chapter.character_uid == ACTIVE_CHARACTER_UID
  assert chapter.number == 1
  assert chapter.required_predecessors == ()
  assert len(character.payload_hash) == 64
  assert compiled.manifest_hash == canonical_hash(compiled.manifest_material())
  ```

- [ ] **Step 2: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration
  uv run pytest -q tests/test_aggregate_compiler.py tests/test_content_loader.py
  ```

  Expected: `compiler`와 Aggregate 타입이 없어 collection 또는 import 단계에서 실패한다.

- [ ] **Step 3: canonical hash와 persistence candidate를 구현한다.**

  `aggregates.py`에 Target Runtime Types와 별도로 `GenerationModelConfigSelection`, `CompiledCharacterVersion`, `CompiledChapterVersion`, `CompiledGenerationProfileVersion`, `CompiledReleaseCharacter`, `CompiledReleaseChapter`, `CompiledRelease`를 정의한다. model selection은 dialogue/assessor/final/user-final revision 네 개를 필수로 갖는다. revision material은 다음처럼 source `(kind, revision)`만 정렬한다.

  ```python
  def aggregate_revision(sources: Collection[tuple[str, str]]) -> str:
      material = {"sources": sorted([list(item) for item in sources])}
      return canonical_hash(material)
  ```

  payload hash에는 관계형 projection과 JSONB payload를 함께 넣어 slug/name/order/title/number 변경도 불변성 검증 대상이 되게 한다.

- [ ] **Step 4: 현재 Quest v4 closure를 세 Aggregate로 컴파일한다.**

  기존 `FileContentSource`, `resolve_character_pack`, `resolve_quest_chapter`와 parser를 authoring 입력에서 재사용한다. Character payload에는 persona 원문을, Chapter payload에는 relationship profile·chapter definition·asset·materialized activity·chapter-specific split prompt bundle과 predecessor UID를, Generation payload에는 prompt frame·세 역할 계약·세 모델 config와 보조 user-final config를 넣는다. compiler는 raw dict를 저장 후보로 만들면서 동시에 기존 parser로 typed object까지 왕복 검증한다.

- [ ] **Step 5: 전체 트리 불변식을 compiler 진입점에 고정한다.**

  다음을 DB write 전에 거부한다: 중복 character/chapter UID, 한 chapter의 owner 변경, Quest v4가 아닌 active quest, 누락된 character display order, 누락된 참조, character별 chapter 순서·number 불일치, 역할 config 누락, placeholder, parser/schema 오류. 같은 display order는 UID tie-break로 허용한다. 오류에는 secret/prompt 본문이 아니라 source path·owner UID·revision과 원인만 포함한다.

- [ ] **Step 6: focused test와 lint를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_aggregate_compiler.py tests/test_content_loader.py tests/test_character_pack.py tests/test_content_resolvers.py
  uv run ruff check src/relationship_quest_chat/domain/content/aggregates.py src/relationship_quest_chat/content_cli/compiler.py src/relationship_quest_chat/content_cli/loader.py tests/test_aggregate_compiler.py
  ```

  Expected: 모두 exit 0.

- [ ] **Step 7: 커밋한다.**

  ```bash
  git add src/relationship_quest_chat/domain/content/aggregates.py src/relationship_quest_chat/content_cli/compiler.py src/relationship_quest_chat/content_cli/loader.py tests/test_aggregate_compiler.py tests/test_content_loader.py
  git commit -m "feat(content): compile authored tree into aggregates"
  ```

---

### Task 2: 새 content/runtime schema와 단일 Alembic baseline

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/storage/postgres/content_schema.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0001_initial_schema.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0001_chat_schema.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0002_content_definitions.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0003_status_abandoned.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0004_content_integrity_v2.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0005_namespaced_playthroughs.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0006_normalized_run_provenance.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0007_canonical_active_playthrough.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0008_async_turn_output.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0009_generation_text_committed.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0010_chapter_run_opening_dialogue.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0011_generation_job_tts_client_id.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0012_prompt_frame_kind.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0013_binary_chapter_outcome.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0014_assessment_lease_fencing.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0015_admin_control_plane.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0016_inline_generation.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0017_opening_generation_singleton.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0018_run_voice_set.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0019_run_user_display_name.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/migrations/versions/0020_uid_runtime_identity.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_schema.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chat_schema_migration.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_admin_schema_migration.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_fresh_migration_path.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_schema_migration.py`

**Schema contract:**

```text
content.characters(character_uid PK)
content.chapters(chapter_uid PK, character_uid FK)
content.character_versions(id identity PK, character_uid FK, revision, slug, name,
                           tagline, display_order, persona JSONB, payload_hash)
content.chapter_versions(id identity PK, chapter_uid FK, revision,
                         source_chapter_revision, slug, number, title, goal,
                         turn_limit, entry_stage, kernel_ready, payload JSONB, payload_hash)
content.generation_profile_versions(id identity PK, revision UNIQUE,
                                    payload JSONB, payload_hash)
content.content_releases(...)
content.release_characters(release_id, character_uid, character_version_id, display_order)
content.release_chapters(release_id, character_uid, chapter_uid, chapter_version_id,
                         generation_profile_version_id, number)
content.content_release_head(singleton=1, release_id)
runtime.run_content_snapshots(run_id PK, release_id, character_uid, chapter_uid,
                              character_version_id, chapter_version_id,
                              generation_profile_version_id)
```

- [ ] **Step 1: 새 schema shape와 구형 table 부재 테스트를 먼저 작성한다.**

  `tests/test_content_schema.py`는 모든 PK/FK/unique/check/index 이름을 SQLAlchemy metadata로 검증한다. `tests/test_fresh_migration_path.py`는 빈 임시 DB에 head를 적용한 뒤 다음을 확인한다.

  ```python
  assert {
      "characters", "chapters", "character_versions", "chapter_versions",
      "generation_profile_versions", "content_releases", "release_characters",
      "release_chapters", "content_release_head",
  } == set(inspector.get_table_names(schema="content"))
  assert "run_content_snapshots" in inspector.get_table_names(schema="runtime")
  assert {"run_content_pins", "run_generation_pins"}.isdisjoint(
      inspector.get_table_names(schema="runtime")
  )
  ```

- [ ] **Step 2: 기존 head에서 새 테스트가 실패하는지 확인한다.**

  ```bash
  uv run pytest -q tests/test_content_schema.py tests/test_chat_schema_migration.py tests/test_fresh_migration_path.py
  ```

  Expected: 새 Aggregate table과 snapshot이 없고 구형 table이 남아 실패한다.

- [ ] **Step 3: SQLAlchemy metadata를 최종 schema로 교체한다.**

  `content_schema.py`의 generic registry/pointer/definition table을 제거하고 위 table을 정의한다. 필수 index와 candidate key는 다음 이름으로 고정한다.

  ```text
  uq_character_versions_owner_revision
  uq_character_versions_release_projection       (id, character_uid, display_order)
  uq_chapter_versions_owner_revision
  uq_chapter_versions_release_projection         (id, chapter_uid, number)
  idx_release_characters_page                    (release_id, display_order, character_uid)
  idx_release_chapters_character                 (release_id, character_uid, number, chapter_uid)
  uq_release_characters_snapshot_target          (release_id, character_uid, character_version_id)
  uq_release_chapters_snapshot_target            (release_id, character_uid, chapter_uid,
                                                   chapter_version_id,
                                                   generation_profile_version_id)
  ```

  `runtime.run_content_snapshots`는 run/release composite FK와 두 release mapping candidate key를 참조한다. `chapter_runs.content_release_id`와 `quest_playthroughs.content_release_id`는 유지하여 기존 lineage release invariant를 보존한다.

- [ ] **Step 4: baseline 하나로 migration을 합친다.**

  `0001_initial_schema.py`의 `revision = "0001_initial_schema"`, `down_revision = None`로 고정한다. 현재 최종 runtime/admin table을 그대로 생성하되 pin table만 snapshot으로 교체하고, content schema는 새 Aggregate table만 생성한다. downgrade는 FK 역순으로 admin → runtime → content schema를 제거한다. 기존 20개 migration 파일은 삭제한다.

- [ ] **Step 5: 빈 DB migration과 실제 제약을 검증한다.**

  ```bash
  uv run pytest -q -m pg tests/test_fresh_migration_path.py tests/test_chat_schema_migration.py tests/test_admin_schema_migration.py
  ```

  Expected: gate가 disposable `rqc_test_*` DB를 만들고 모든 테스트가 PASS한 뒤 DB를 제거한다. 구형 DB upgrade는 테스트하지 않는다.

- [ ] **Step 6: metadata test와 lint를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_content_schema.py tests/test_chat_schema_migration.py tests/test_admin_schema_migration.py
  uv run ruff check src/relationship_quest_chat/adapters/storage/postgres/content_schema.py src/relationship_quest_chat/adapters/storage/postgres/schema.py migrations/versions/0001_initial_schema.py tests/test_content_schema.py tests/test_fresh_migration_path.py
  ```

- [ ] **Step 7: 커밋한다.**

  ```bash
  git add -A migrations/versions src/relationship_quest_chat/adapters/storage/postgres/content_schema.py src/relationship_quest_chat/adapters/storage/postgres/schema.py tests/test_content_schema.py tests/test_chat_schema_migration.py tests/test_admin_schema_migration.py tests/test_fresh_migration_path.py tests/test_content_schema_migration.py
  git commit -m "feat(storage): replace content schema with aggregate baseline"
  ```

---

### Task 3: Aggregate publisher, verify와 Admin publication adapter

**Files:**

- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/content_cli/publish.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/content_cli/__main__.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/content/admin_publication.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/ports/content_publication.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_publish.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_publish_expected_head.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_cli_main.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_admin_publication_adapter.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_control_pg.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_admin_character_pack_promotion.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/conftest.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_character_pack_publish.py`

**Interfaces:**

```python
@dataclass(frozen=True, slots=True)
class PublishReport:
    release_id: str
    release_created: bool
    versions_created: int
    versions_reused: int
    characters: int
    chapters: int


@dataclass(frozen=True, slots=True)
class DriftFinding:
    aggregate: str
    owner: str
    reason: Literal["head_missing", "version_missing", "hash_mismatch", "membership_mismatch"]
```

- [ ] **Step 1: publisher transaction 테스트를 새 schema 기준으로 작성한다.**

  다음 케이스를 고정한다: 최초 발행, 같은 manifest 멱등 재발행, persona만 변경한 새 Character Version, generation config만 변경한 새 Generation Profile, 과거 조합 rollback release, 같은 version key/different hash 충돌 rollback, expected head conflict, first-publish concurrency와 subsequent concurrency.

- [ ] **Step 2: 새 테스트의 실패를 확인한다.**

  ```bash
  uv run pytest -q -m pg tests/test_content_publish.py tests/test_content_publish_expected_head.py tests/test_admin_publication_adapter.py
  ```

  Expected: publisher가 구형 `content_definitions`를 조회하여 실패한다.

- [ ] **Step 3: publish를 compiler → immutable upsert → release mapping → head 순서로 구현한다.**

  DB transaction을 열기 전에 tree 전체를 compile한다. transaction 안에서는 advisory lock과 expected-head 확인 뒤 identity를 먼저 삽입하고, 각 version key를 조회하여 hash가 같으면 재사용하고 다르면 `ImmutableContentChanged`를 발생시킨다. 모든 release mapping 삽입이 끝난 뒤에만 singleton head를 갱신한다.

  version insert helper는 다음 계약을 공유한다.

  ```python
  def _reuse_or_insert_version(
      conn: sa.Connection,
      *,
      table: sa.Table,
      key: Mapping[str, object],
      values: Mapping[str, object],
      payload_hash: str,
  ) -> tuple[int, bool]:
      """Return (version_id, created); reject a same key with a different hash."""
  ```

- [ ] **Step 4: verify와 Admin reconcile을 release manifest 기준으로 바꾼다.**

  `verify`는 현재 Git compiler 결과와 DB head의 version key/hash/membership을 비교하며 본문을 읽거나 반환하지 않는다. CLI와 Admin adapter는 `RuntimeSettings`의 네 model-config revision을 `GenerationModelConfigSelection`으로 전달하여 발행·검증이 같은 후보를 보게 한다. `PostgresContentPublicationGateway.reconcile`은 successor release의 `release_characters`·`release_chapters`와 세 version table의 hash로 snapshot digest를 계산한다. 기존 `ContentPublicationGateway`의 head/publish/verify/reconcile public method shape는 유지하여 Admin application 코드를 바꾸지 않는다.

- [ ] **Step 5: CLI 출력과 테스트 fixture 정리를 갱신한다.**

  publish 출력은 다음 key를 사용한다.

  ```json
  {"releaseId":"release-...","releaseCreated":true,"versionsCreated":21,"versionsReused":0,"characters":5,"chapters":15}
  ```

  `tests/conftest.py::truncate_content_tables`는 `TRUNCATE content.content_releases CASCADE`와 identity table 정리로 새 schema를 비우며 registry seed가 있다는 가정을 제거한다.

- [ ] **Step 6: focused PG와 non-PG 테스트를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_content_cli_main.py tests/test_content_control_service.py tests/test_content_control_api.py
  uv run pytest -q -m pg tests/test_content_publish.py tests/test_content_publish_expected_head.py tests/test_admin_publication_adapter.py tests/test_content_control_pg.py tests/test_admin_character_pack_promotion.py tests/test_character_pack_publish.py
  uv run ruff check src/relationship_quest_chat/content_cli src/relationship_quest_chat/adapters/content/admin_publication.py src/relationship_quest_chat/ports/content_publication.py tests/test_content_publish.py tests/test_content_publish_expected_head.py
  ```

- [ ] **Step 7: 커밋한다.**

  ```bash
  git add src/relationship_quest_chat/content_cli src/relationship_quest_chat/adapters/content/admin_publication.py src/relationship_quest_chat/ports/content_publication.py tests/test_content_publish.py tests/test_content_publish_expected_head.py tests/test_content_cli_main.py tests/test_admin_publication_adapter.py tests/test_content_control_pg.py tests/test_admin_character_pack_promotion.py tests/test_character_pack_publish.py tests/conftest.py
  git commit -m "feat(content): publish immutable aggregate releases"
  ```

---

### Task 4: typed ContentRepository, catalog query와 cursor

**Files:**

- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/ports/content_repository.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/content/aggregate_repository.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/content/compiled_repository.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/errors.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_aggregate_content_repository.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_poc_character_catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_fixture_character.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_pg_content_fixture.py`

**Port contract:**

```python
class ContentRepository(Protocol):
    def list_characters(self, *, limit: int, cursor: str | None) -> CatalogPage: ...
    def character_detail(
        self, character_uid: UUID, *, release_id: str | None = None
    ) -> CharacterDetail: ...
    def run_content(
        self, *, character_uid: UUID, chapter_uid: UUID, release_id: str | None = None
    ) -> RunContentBundle: ...
    def pinned_run_content(self, ref: AggregateVersionRef) -> RunContentBundle: ...
    def current_head(self) -> str | None: ...
```

- [ ] **Step 1: port contract와 SQL query 실패 테스트를 작성한다.**

  list 테스트는 default 20/max 100, `(display_order, character_uid)` 순서, 마지막 page의 `nextCursor=None`, cursor가 pin한 과거 release 유지, 변조/다른 schema/없는 release cursor의 `InvalidPagination`을 검증한다. detail 테스트는 한 character와 정렬된 chapter metadata만 반환하고 JSONB prompt/persona를 DTO에 넣지 않는지 검증한다.

- [ ] **Step 2: query plan assertion을 먼저 실패시킨다.**

  PostgreSQL 통합 테스트에서 transaction-local `SET LOCAL enable_seqscan = off` 뒤 `EXPLAIN (FORMAT JSON)`을 실행하여 목록이 `idx_release_characters_page`, 단건 membership이 PK/unique index 조건을 사용하고 `chapter_versions.payload`, `character_versions.persona`를 SELECT하지 않는지 statement의 selected columns와 plan으로 검증한다.

- [ ] **Step 3: opaque cursor와 오류 타입을 구현한다.**

  cursor payload는 아래 JSON을 canonical Base64URL(no padding)로 인코딩한다.

  ```json
  {"v":1,"releaseId":"release-...","displayOrder":20,"characterUid":"..."}
  ```

  `limit < 1`, `limit > 100`, malformed cursor, schema version 불일치와 release 미존재는 `InvalidPagination`; head가 없으면 `ContentNotPublished`; character/chapter membership 부재는 각각 `CharacterNotFound`, `ChapterNotFound`; FK로 보장되어야 할 payload parse 실패는 `ContentReleaseInvalid`로 구분한다.

- [ ] **Step 4: PostgreSQL과 compiled in-memory adapter를 구현한다.**

  `PostgresContentRepository`는 list/detail/run-content/pinned 각각 한 read transaction을 사용한다. `release_id=None`이면 current head를 한 번 읽고, 값이 있으면 그 immutable release만 조회한다. `CompiledContentRepository`는 Task 1의 `CompiledRelease`를 같은 typed 모델로 materialize하여 unit/golden 테스트에서만 사용한다. 둘의 contract test를 같은 parametrized suite로 실행한다.

- [ ] **Step 5: CatalogService를 port delegation으로 축소한다.**

  `CatalogService.list_characters(limit, cursor)`는 `CatalogPage`를 camelCase DTO로 변환하고, `character_catalog(uid)`는 detail projection만 변환한다. 범용 resolver, `RunHandle`와 provider factory에 의존하지 않는다.

- [ ] **Step 6: 테스트와 lint를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_poc_character_catalog.py tests/test_application_services.py
  uv run pytest -q -m pg tests/test_aggregate_content_repository.py tests/test_content_fixture_character.py tests/test_pg_content_fixture.py
  uv run ruff check src/relationship_quest_chat/ports/content_repository.py src/relationship_quest_chat/adapters/content/aggregate_repository.py src/relationship_quest_chat/adapters/content/compiled_repository.py src/relationship_quest_chat/application/catalog.py tests/test_aggregate_content_repository.py tests/test_poc_character_catalog.py
  ```

- [ ] **Step 7: 커밋한다.**

  ```bash
  git add src/relationship_quest_chat/ports/content_repository.py src/relationship_quest_chat/adapters/content/aggregate_repository.py src/relationship_quest_chat/adapters/content/compiled_repository.py src/relationship_quest_chat/application/catalog.py src/relationship_quest_chat/application/errors.py tests/test_aggregate_content_repository.py tests/test_poc_character_catalog.py tests/test_application_services.py tests/test_content_fixture_character.py tests/test_pg_content_fixture.py
  git commit -m "feat(catalog): query published aggregates by uid"
  ```

---

### Task 5: run snapshot 저장과 PostgreSQL/in-memory repository 전환

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/ports/chapter_run_repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/storage/in_memory.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_run_content_pins_v2.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_run_content_snapshot.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_split_run_repository_contract.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_split_run_repository_postgres.py`

**Port changes:**

- `NewRun`에서 `persona_revision`, `prompt_versions`, `model_configs`, `content_revisions`, `content_pin_version`, `content_release_id`, `generation_pins`를 제거한다.
- `NewRun.content: RunContentBundle`을 추가한다.
- `PersistedRun`에서 구형 pin mapping을 제거하고 `content: RunContentBundle`과 `assessor_version`을 제공한다.
- `PostgresChapterRunRepository`는 같은 engine의 `PostgresContentRepository`를 주입받는다.

- [ ] **Step 1: snapshot contract test를 작성한다.**

  run 생성 뒤 `runtime.run_content_snapshots`가 정확히 한 행이고 세 version ID와 release/UID가 `NewRun.content.ref`와 같은지 확인한다. 다른 release의 version ID를 섞기, 같은 release의 다른 character version을 섞기, chapter owner를 바꾸기는 DB FK 또는 repository error로 거부되어야 한다.

- [ ] **Step 2: 기존 repository에서 실패를 확인한다.**

  ```bash
  uv run pytest -q tests/test_split_run_repository_contract.py
  uv run pytest -q -m pg tests/test_run_content_snapshot.py tests/test_split_run_repository_postgres.py
  ```

  Expected: 새 `NewRun.content`와 snapshot table을 지원하지 않아 실패한다.

- [ ] **Step 3: run 생성 transaction에 exact release selection 검증을 넣는다.**

  `create_run`은 playthrough, chapter run, `run_content_snapshots`, aggregate row/event rows를 하나의 transaction에 쓴다. snapshot insert는 전달받은 version ID를 무조건 쓰지 않고 exact mapping을 `INSERT ... SELECT`로 다시 검증한다.

  ```sql
  INSERT INTO runtime.run_content_snapshots (...)
  SELECT :run_id, rc.release_id, rc.character_uid, rch.chapter_uid,
         rc.character_version_id, rch.chapter_version_id,
         rch.generation_profile_version_id
  FROM content.release_characters rc
  JOIN content.release_chapters rch
    ON rch.release_id = rc.release_id
   AND rch.character_uid = rc.character_uid
  WHERE rc.release_id = :release_id
    AND rc.character_uid = :character_uid
    AND rch.chapter_uid = :chapter_uid
    AND rc.character_version_id = :character_version_id
    AND rch.chapter_version_id = :chapter_version_id
    AND rch.generation_profile_version_id = :generation_profile_version_id
  ```

  rowcount가 1이 아니면 전체 transaction을 rollback한다. 이 방식은 application이 initial snapshot을 만들기 위해 bundle을 먼저 읽더라도, run과 snapshot을 쓸 때 같은 release membership을 다시 검증하여 head 변경 race에 영향을 받지 않게 한다.

- [ ] **Step 4: load path를 version PK 기반으로 바꾼다.**

  `_header_query`에서 `run_generation_pins` join을 제거한다. `_persisted`는 snapshot ref를 읽고 `content_repository.pinned_run_content(ref)`로 typed bundle을 복원한다. `assessor_version`은 `content.chapter.prompt_bundle.assessment.prompt_version`에서 도출하고 `snapshot_from_rows`에는 pin된 Chapter Aggregate의 assets/contract/initial state를 준다.

- [ ] **Step 5: in-memory repository도 같은 의미로 바꾼다.**

  메모리 row는 `RunContentBundle`을 생성 시점에 그대로 보관한다. pointer/current fallback과 `content_pin_version=1` legacy 분기를 삭제한다. contract helper `_new_run`은 `CompiledContentRepository.current_run_content`로 bundle을 만들어 사용한다.

- [ ] **Step 6: focused repository suite를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_split_run_repository_contract.py tests/test_session_opening_repository.py tests/test_inline_generation.py
  uv run pytest -q -m pg tests/test_run_content_snapshot.py tests/test_split_run_repository_postgres.py tests/test_turn_output_repository_contract.py
  uv run ruff check src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/postgres/repository.py tests/test_run_content_snapshot.py tests/test_split_run_repository_contract.py
  ```

- [ ] **Step 7: 커밋한다.**

  ```bash
  git add -A src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/postgres/repository.py tests/test_run_content_pins_v2.py tests/test_run_content_snapshot.py tests/test_split_run_repository_contract.py tests/test_split_run_repository_postgres.py tests/test_session_opening_repository.py tests/test_inline_generation.py
  git commit -m "feat(runtime): pin aggregate versions per run"
  ```

---

### Task 6: application journey와 pipeline을 typed bundle로 전환

**Files:**

- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/run_handle.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/journey.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/run_support.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/pipeline.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/application/assembly.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/http/service.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/ports/author.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/llm/role_clients.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/support/uid_run_store.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_poc_journey.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_cross_chapter_carryover.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_session_opening_generation.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_role_client_factory.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chapter_opening_line.py`

- [ ] **Step 1: new run과 재시작 parity 테스트를 먼저 작성한다.**

  같은 UID 쌍으로 세션을 생성했을 때 현재 release bundle을 사용하고, 이후 새 release를 발행한 뒤에도 기존 run 재수화·메시지·assessment가 기존 version ID와 prompt wire를 쓰는지 검증한다. 새 run만 새 release를 사용해야 한다. chapter UID가 다른 character에 속하면 `ChapterNotFound`여야 한다.

- [ ] **Step 2: application focused test 실패를 확인한다.**

  ```bash
  uv run pytest -q tests/test_poc_journey.py tests/test_cross_chapter_carryover.py tests/test_session_opening_generation.py tests/test_application_services.py
  ```

  Expected: `RunHandle`과 `JourneyService`가 `ContentDefinitionSource`와 quest revision pin을 요구하여 실패한다.

- [ ] **Step 3: AppContext와 RunHandle을 ContentRepository 중심으로 바꾼다.**

  `AppContext.content_source`를 `content_repository`로 바꾼다. `RunHandle.current_content(character_uid, chapter_uid)`는 current release bundle을 반환하고, `rehydrate`는 `PersistedRun.content`를 그대로 사용한다. `resolve_quest`, `resolve_quest_chapter`, pin validation과 pointer fallback을 제거한다. pipeline cache key는 다음으로 축소한다.

  ```python
  key = (
      content.ref.character_version_id,
      content.ref.chapter_version_id,
      content.ref.generation_profile_version_id,
      tuple(archive_digest(item) for item in prior_archives),
  )
  ```

- [ ] **Step 4: journey progression을 release projection으로 바꾼다.**

  `JourneyService.create`는 bundle의 `journey_chapters`, `required_predecessors`, selected chapter number를 사용한다. fresh playthrough는 current head를 선택하지만 기존 ACTIVE playthrough, retry와 carryover는 `PlaythroughSummary.content_release_id`의 immutable release를 선택한다. current quest를 다시 resolve하지 않는다. run 생성 DTO와 card title/goal은 pin된 Chapter Aggregate에서 만든다. `character_journey`와 carryover도 선택된 playthrough release의 chapter UID 순서로 predecessor를 계산한다.

- [ ] **Step 5: PipelineFactory와 RoleClientFactory를 typed payload로 바꾼다.**

  ```python
  class RoleClientFactory(Protocol):
      def clients_for(
          self,
          *,
          prompt_bundle: SplitPromptBundle,
          generation_profile: GenerationProfile,
      ) -> RoleClients: ...


  def PipelineFactory.make(
      self,
      *,
      content: RunContentBundle,
      prior_archives: tuple[ChapterDialogueArchive, ...],
  ) -> ChapterModelPipeline: ...
  ```

  persona/profile/frame/model config를 범용 source로 재조회하지 않는다. `EnvRoleClientFactory`는 Generation Profile에 materialize된 `WriterModelConfig`의 `api_key_env`만 환경에서 읽는다. prompt bundle의 역할 provenance와 Generation Profile 역할 metadata가 다르면 pipeline 생성 전에 fail-closed한다.

  `RuntimeSettings`의 네 model-config override는 runtime lookup이 아니라 publish 입력으로만 사용한다. 어느 config 본문을 썼는지는 pin된 Generation Profile이 소유하고, API/worker 프로세스 환경은 그 config가 지목한 credential 값만 제공한다.

- [ ] **Step 6: RunStore의 테스트 기본값을 compiled adapter로 바꾼다.**

  `default_content_source()`를 제거하고 `default_content_repository()`가 `data/`를 compile한 `CompiledContentRepository`를 반환하게 한다. production path는 다음 task에서 PostgreSQL adapter로만 배선한다. 기존 test double이 `PipelineFactory` 전체를 흉내 내는 경우에는 `content=` keyword를 받도록 고친다.

- [ ] **Step 7: application suite와 prompt golden을 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_poc_journey.py tests/test_cross_chapter_carryover.py tests/test_session_opening_generation.py tests/test_chapter_opening_line.py tests/test_poc_live_generation.py tests/test_split_prompting.py tests/test_served_bundle_invariants.py tests/test_application_services.py tests/test_role_client_factory.py
  uv run ruff check src/relationship_quest_chat/application src/relationship_quest_chat/adapters/http/service.py src/relationship_quest_chat/adapters/llm/role_clients.py src/relationship_quest_chat/ports/author.py tests/support/uid_run_store.py
  ```

  Expected: prompt/generation golden이 저장 구조 변경 전과 byte-equivalent이고 모두 exit 0.

- [ ] **Step 8: 커밋한다.**

  ```bash
  git add src/relationship_quest_chat/application/run_handle.py src/relationship_quest_chat/application/journey.py src/relationship_quest_chat/application/run_support.py src/relationship_quest_chat/application/pipeline.py src/relationship_quest_chat/application/assembly.py src/relationship_quest_chat/adapters/http/service.py src/relationship_quest_chat/ports/author.py src/relationship_quest_chat/adapters/llm/role_clients.py tests/support/uid_run_store.py tests/test_poc_journey.py tests/test_cross_chapter_carryover.py tests/test_session_opening_generation.py tests/test_chapter_opening_line.py tests/test_application_services.py tests/test_poc_live_generation.py tests/test_role_client_factory.py
  git commit -m "refactor(runtime): consume typed aggregate content"
  ```

---

### Task 7: generation·assessment worker와 운영 점검 전환

**Files:**

- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/assessment_worker/loop.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/assessment_worker/__main__.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/presentation_worker/__main__.py`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/operations/worker_check.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/operations/canary.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/http/readiness.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/admin/canary_reset.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chat_generation_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chat_generation_worker_main.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chat_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chat_worker_main.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_presentation_worker_main.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_poc_api_ready.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_canary_reset.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_canary_reset_integration.py`

- [ ] **Step 1: worker restart/publish-race 테스트를 작성한다.**

  generation과 assessment worker가 `repository.load_run()`의 `persisted.content`만 사용하고 current head를 읽지 않는지 double로 검증한다. run 생성 뒤 head를 바꿔도 worker가 원래 version ID로 pipeline을 만들고, version payload가 손상되면 재시도 가능한 provider 오류로 감추지 않고 content corruption으로 실패해야 한다.

- [ ] **Step 2: 기존 worker에서 실패를 확인한다.**

  ```bash
  uv run pytest -q tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_presentation_worker_main.py tests/test_poc_api_ready.py
  ```

  Expected: worker constructor와 main이 `ContentDefinitionSource`/`PostgresContentSource`를 요구하여 실패한다.

- [ ] **Step 3: generation과 assessment rehydration을 bundle 기반으로 바꾼다.**

  `PipelineTextGenerator`와 `AssessmentWorker`에서 `_pins`, `_persona_revision`, `resolve_quest*`를 제거한다. pipeline과 persona는 `persisted.content`에서 만들고 cache key는 version ID 세 개와 carryover archive digest만 사용한다.

- [ ] **Step 4: process wiring과 health check를 바꾼다.**

  API/worker main은 engine 하나로 `PostgresContentRepository`와 `PostgresChapterRunRepository`를 조립한다. presentation worker는 transcript/voice만 처리하므로 content repository를 만들지 않는다. `check_worker_dependencies`는 migration head, release head 존재, character/chapter membership 비어 있지 않음, head에서 참조한 모든 model config의 credential을 검사한다.

- [ ] **Step 5: readiness/canary의 구형 table query를 제거한다.**

  readiness는 `content_release_head`와 release membership count만 읽고, API canary와 admin canary reset은 새 baseline의 Aggregate table·run snapshot을 인식한다. 운영 응답의 `contentReleaseId` 필드는 유지한다.

- [ ] **Step 6: worker suite를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_presentation_worker.py tests/test_presentation_worker_main.py tests/test_poc_api_ready.py tests/test_chat_canaries.py tests/test_canary_reset.py tests/test_canary_reset_integration.py
  uv run ruff check src/relationship_quest_chat/chat_generation_worker src/relationship_quest_chat/assessment_worker src/relationship_quest_chat/presentation_worker src/relationship_quest_chat/operations src/relationship_quest_chat/adapters/http/readiness.py src/relationship_quest_chat/admin/canary_reset.py
  ```

- [ ] **Step 7: 커밋한다.**

  ```bash
  git add src/relationship_quest_chat/chat_generation_worker src/relationship_quest_chat/assessment_worker src/relationship_quest_chat/presentation_worker src/relationship_quest_chat/operations src/relationship_quest_chat/adapters/http/readiness.py src/relationship_quest_chat/admin/canary_reset.py tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_presentation_worker_main.py tests/test_poc_api_ready.py tests/test_chat_canaries.py tests/test_canary_reset.py tests/test_canary_reset_integration.py
  git commit -m "refactor(workers): rehydrate pinned aggregates"
  ```

---

### Task 8: HTTP catalog 계약, 오류 mapping과 production wiring

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/http/app.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/http/http_errors.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_poc_character_catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_http_exception_system.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_poc_store_facade.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_poc_quest_wiring.py`

- [ ] **Step 1: 새 목록 wire contract와 오류 테스트를 작성한다.**

  ```python
  response = client.get("/v1/characters", params={"limit": 2})
  assert response.json() == {
      "items": [
          {
              "characterUid": str(ACTIVE_CHARACTER_UID),
              "characterSlug": "lee-seoyeon",
              "name": "이서연",
              "tagline": ANY,
              "displayOrder": 1,
          },
          ANY,
      ],
      "nextCursor": ANY,
  }
  assert "chapters" not in response.json()["items"][0]
  ```

  detail은 기존 chapter 필드와 `displayOrder`를 반환한다. invalid limit/cursor는 400 `INVALID_PAGINATION`, 미발행은 503 `CONTENT_NOT_PUBLISHED`, 손상 release는 500 `CONTENT_RELEASE_INVALID`, 캐릭터/챕터 부재는 각각 404 machine code를 검증한다.

- [ ] **Step 2: route test 실패를 확인한다.**

  ```bash
  uv run pytest -q tests/test_poc_character_catalog.py tests/test_http_exception_system.py tests/test_poc_store_facade.py tests/test_poc_quest_wiring.py
  ```

  Expected: 목록 route가 배열을 반환하고 pagination query를 받지 않아 실패한다.

- [ ] **Step 3: route와 exception mapping을 구현한다.**

  `GET /v1/characters?limit=20&cursor=...`를 `dict[str, Any]` 응답으로 바꾸고 `CatalogService`에 전달한다. 상세/세션 route의 `CanonicalUUID` validation은 그대로 둔다. 기존 `ChapterNotInCharacter` 400 mapping은 session 경로에서 제거하고 새 `ChapterNotFound` 404 mapping을 사용한다.

- [ ] **Step 4: production API wiring에서 파일 fallback을 제거한다.**

  database URL이 있는 production path는 반드시 `PostgresContentRepository`를 만들고 RunStore에 주입한다. database URL 없는 local/test path만 `CompiledContentRepository`를 사용한다. `tests/test_poc_quest_wiring.py`는 production store 생성 중 `Path.read_*`, `FileContentSource`, compiler가 호출되면 실패하도록 고정한다.

- [ ] **Step 5: HTTP와 session 회귀 suite를 통과시킨다.**

  ```bash
  uv run pytest -q tests/test_poc_character_catalog.py tests/test_http_exception_system.py tests/test_poc_store_facade.py tests/test_poc_quest_wiring.py tests/test_poc_app.py tests/test_poc_journey.py tests/test_inline_generation.py tests/test_session_opening_generation.py
  uv run ruff check src/relationship_quest_chat/adapters/http/app.py src/relationship_quest_chat/adapters/http/http_errors.py tests/test_poc_character_catalog.py tests/test_http_exception_system.py
  ```

- [ ] **Step 6: 커밋한다.**

  ```bash
  git add src/relationship_quest_chat/adapters/http/app.py src/relationship_quest_chat/adapters/http/http_errors.py tests/test_poc_character_catalog.py tests/test_http_exception_system.py tests/test_poc_store_facade.py tests/test_poc_quest_wiring.py
  git commit -m "feat(api): paginate internal character catalog"
  ```

---

### Task 9: 구형 runtime 저장소 제거, 운영 문서와 전체 회귀 gate

**Files:**

- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/content/pg_source.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/domain/content/run_pins.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/ports/content_registry.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/content/local_registries.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/domain/prompting/registry.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/src/relationship_quest_chat/adapters/storage/chapter_assets.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_pg_content_source.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_registry_port.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_content_registry_contract.py`
- Delete: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chapter_asset_resolution.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/README.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/CLAUDE.md`
- Rewrite: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/docs/deployment/chat-svc-schema.md`
- Regenerate: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/docs/deployment/chat-svc-schema.html`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/docs/runbooks/character-chapter-uid-cutover.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/scripts/chat_restore_smoke.sh`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_chat_svc_contract_docs.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration/tests/test_legacy_path_retired.py`

- [ ] **Step 1: production import와 구형 symbol 부재 gate를 작성한다.**

  `tests/test_legacy_path_retired.py`에 production module graph가 `PostgresContentSource`, `run_content_pins`, `run_generation_pins`, `content_definitions`, `content_pointers`, `content_pin_version`을 참조하지 않는지 검증한다. authoring 전용 `FileContentSource`와 `domain/content/resolvers.py`는 허용하되 API/worker entrypoint에서 import하면 실패한다.

- [ ] **Step 2: 구형 adapter와 dead compatibility code를 제거한다.**

  `pg_source.py`, `run_pins.py`, `adapters/storage/chapter_assets.py`, legacy pin validator와 PG parity 테스트를 삭제한다. `ContentDefinitionSource` 이름은 저작 resolver 호환을 위해 유지하되 `ports/content_registry.py`와 `local_registries.py`의 문서에서 authoring/compiler/test 전용임을 명시한다. `tests/test_content_registry_port.py`는 file authoring contract만 검사하고 PG parity suite는 삭제한다.

- [ ] **Step 3: 현재 운영 문서와 restore smoke를 새 baseline으로 바꾼다.**

  README/CLAUDE/schema/runbook은 api-svc 원장 → UID → chat-svc release mapping → run snapshot 흐름, 새 table, `migrate → publish → serve` 순서와 “기존 DB는 reset 대상”을 설명한다. model-config override는 publish가 Generation Profile에 고정하며 runtime hot override가 아니라는 점을 기록한다. restore smoke는 `0001_initial_schema`, Aggregate head와 snapshot FK를 검사한다. 실제 reset 명령을 실행하지 않는다.

- [ ] **Step 4: source 전체에서 구형 runtime symbol이 제거됐는지 확인한다.**

  ```bash
  rg -n "PostgresContentSource|run_content_pins|run_generation_pins|content_pin_version|content_revisions|generation_pins" src/relationship_quest_chat migrations tests scripts README.md CLAUDE.md docs/deployment docs/runbooks
  ```

  Expected: 역사 설명이나 명시적인 absence assertion 외에는 결과가 없다. `content_definitions`/`content_pointers`도 같은 범위에서 현재 구조 설명으로 남지 않는다.

- [ ] **Step 5: chat-svc 전체 non-PG gate를 실행한다.**

  ```bash
  uv run ruff check .
  uv run pytest -q -m "not pg"
  ```

  Expected: 모두 exit 0.

- [ ] **Step 6: disposable PostgreSQL 전체 gate를 실행한다.**

  ```bash
  RQC_PG_TEST_ADMIN_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/postgres uv run python scripts/postgres_gate.py
  ```

  Expected: migration, publisher, repository, runtime, admin과 worker의 모든 `pg` test가 PASS한다. skip된 pg test가 있으면 완료로 보지 않는다.

- [ ] **Step 7: api-svc 원장·chat delegation 회귀를 실행한다.**

  `/Users/johnhuh619/projects/api-svc`에서 코드가 변경되지 않았음을 먼저 확인한 뒤 다음을 실행한다.

  ```bash
  cd /Users/johnhuh619/projects/api-svc
  git status --short
  uv run pytest -q tests/routes/test_characters_list.py tests/test_character_ledger.py tests/test_character_chapter_sync.py tests/test_character_chapter_api.py
  ```

  Expected: `git status --short`에는 이 구현이 만든 변경이 없고, api-svc의 로컬 원장 목록·Admin 단건 catalog sync·UID session delegation 테스트가 모두 PASS한다.

- [ ] **Step 8: iOS 공개 계약 회귀를 실행한다.**

  `/Users/johnhuh619/projects/frontend`에서 이 구현이 만든 변경이 없는지 확인하고 booted iPhone 17 Pro simulator로 XCTest를 실행한다.

  ```bash
  cd /Users/johnhuh619/projects/frontend
  git status --short
  xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' test
  ```

  Expected: `ExploreAPI`의 `{characters,next_cursor}`와 `CharacterProfileAPI` DTO가 그대로 compile/test되고, 이 구현이 iOS 파일을 변경하지 않았다.

- [ ] **Step 9: scope와 diff를 최종 검토한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-main-integration
  git status --short
  git diff --stat origin/main...HEAD
  git diff --check origin/main...HEAD
  ```

  확인 항목:

  - api-svc/iOS 공개 DTO 변경이 없다.
  - release와 version row UPDATE/DELETE 코드가 없다.
  - session 응답에 internal release/version ID가 노출되지 않는다.
  - production runtime에 file fallback이 없다.
  - 구형 migration/table/pin compatibility가 없다.
  - 원격 DB reset/deploy 명령을 실행하지 않았다.

- [ ] **Step 10: 최종 정리 커밋을 만든다.**

  ```bash
  git add -A src/relationship_quest_chat migrations tests README.md CLAUDE.md docs/deployment docs/runbooks scripts/chat_restore_smoke.sh
  git commit -m "chore(content): retire generic runtime storage"
  ```

---

## Completion Evidence

구현 완료 보고에는 다음만 포함한다.

1. 새 baseline revision과 chat-svc commit 목록.
2. non-PG suite, disposable PostgreSQL gate, api-svc focused suite와 iOS XCTest의 실제 pass 수·exit code.
3. `EXPLAIN`으로 확인한 목록/UID membership index 이름.
4. 동일 release 재발행 멱등성, head 변경 뒤 기존 run 재수화, 잘못된 owner UID 쌍 404의 테스트 이름.
5. api-svc와 iOS에 구현 변경이 없다는 `git status`/diff 확인.
6. 아직 수행하지 않은 별도 운영 작업: 개발·스테이징 DB reset, 최초 Aggregate publish, 배포와 end-to-end smoke.
