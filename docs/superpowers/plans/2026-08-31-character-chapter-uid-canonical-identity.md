# Canonical Character and Chapter UID Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 캐릭터와 챕터의 서비스 간 정체성을 `characterUid`·`chapterUid`로 완전히 전환하고, 슬러그는 누락·중복·변경되어도 기능에 영향을 주지 않는 선택적 메타데이터로만 남긴다.

**Architecture:** chat-svc는 Quest v4와 UID 포인터를 정본으로 사용하고 runtime PostgreSQL·in-memory 저장소·journey·session·carryover·TTS 추적을 UUID로 통일한다. api-svc는 로컬 숫자 FK를 유지하되 `chat_character_id`를 제거하고 원장 UUID로 chat-svc를 직접 호출하며, 세 chapter slot의 동기화 상태로 `chat-ready`를 계산한다. 전환 시 chat-svc runtime 데이터는 비우고 구·신 API 병행이나 UID→슬러그 변환 경로는 만들지 않는다.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLAlchemy 2, PostgreSQL, Alembic, httpx, pytest, Ruff, JSON content artifacts.

**Spec:** `docs/superpowers/specs/2026-08-31-character-chapter-uid-canonical-identity-design.md`

## Global Constraints

- 작업 저장소는 `/Users/johnhuh619/projects/relationship-quest-chat`, `/Users/johnhuh619/projects/backend-deprecated`, `/Users/johnhuh619/projects/backoffice` 세 곳이다.
- 각 저장소의 기존 미커밋 변경은 사용자 소유다. 이 계획에서 명시한 파일만 stage하고 저장소별로 커밋한다.
- `X-User-Id`, `X-RQC-Internal-Token`, `Idempotency-Key`, `runId`, turn ID, 콘텐츠 revision, `voiceSet`의 의미는 변경하지 않는다.
- `characterUid`와 `chapterUid`는 Python 내부에서 `uuid.UUID`, PostgreSQL에서 `uuid`, JSON·HTTP 경계에서 소문자 하이픈 문자열로 표현한다.
- `characterSlug`와 `chapterSlug`는 선택적 nullable 메타데이터다. FK, 소유권 검사, 멱등성 material, runtime cache key, 서비스 간 필수 입력, prompt, 분기, 정렬, 필터, 검색, 발행·활성화 gate에 사용하지 않는다.
- Quest v1~v3와 기존 chapter definition JSON은 이력으로 읽을 수 있지만, 활성 pointer와 신규 run은 `character-quest-v4`만 허용한다.
- 활성 API는 정체성 필드로 `characterId`, `chapterId`를 받거나 반환하지 않는다. api-svc 공개 제품 경로의 로컬 숫자 `characterId`는 api-svc 내부 원장 조회 계약이므로 유지한다.
- chat-svc migration은 runtime 데이터만 비운다. api-svc의 회원·미디어·대화방·숫자 FK와 콘텐츠 이력은 보존한다.
- 원격 DB truncate, 유지보수 모드, 실제 발행, 배포, 트래픽 재개는 구현 범위 밖이다. 실행 직전 대상 환경과 명령을 제시하고 별도 승인을 받는다.
- 각 task는 테스트 실패를 먼저 확인하고 최소 구현으로 통과시킨다. task 마지막에는 해당 저장소의 변경 파일만 stage한다.
- `voice-service`와 `streaming-gateway`는 코드 변경 대상이 아니다. voice-service 선택 키는 계속 `set`, streaming-gateway 경계는 계속 캐릭터·챕터 식별자를 갖지 않는다.

## Parallel Execution Contract

이 계획은 하나의 working tree에서 Task 번호 순서대로 실행하지 않는다. 공통 계약을 먼저 고정한 뒤 파일 소유권이 겹치지 않는 lane을 별도 Git worktree에서 실행하고, 의존성 barrier마다 검토와 focused test를 통과한 커밋만 integration worktree로 가져온다.

### Dependency graph

```mermaid
flowchart LR
    T1[Task 1: Quest v4 contract] --> T2[Task 2: chat content]
    T1 --> T3[Task 3: chat runtime core]
    T3 --> T4[Task 4: chat PostgreSQL]
    T2 --> T5[Task 5: chat application integration]
    T3 --> T5
    T4 --> T5
    T5 --> T6[Task 6: chat HTTP and TTS]
    T7[Task 7: api ledger schema] --> T8[Task 8: api catalog and readiness]
    T8 --> T9[Task 9: api runtime delegation]
    T8 --> T10[Task 10: api docs]
    T2 --> T12[Task 12: cross-repo alignment]
    T7 --> T12
    T6 --> T13[Task 13: final integration gate]
    T9 --> T13
    T10 --> T13
    T11[Task 11: backoffice docs] --> T13
    T12 --> T13
```

### Wave schedule

| Wave | 동시에 실행할 task | 시작 조건 | 완료 barrier |
|---|---|---|---|
| 0 | Task 1 | 없음 | Quest v4 모델과 fixture 계약 커밋을 모든 chat-svc lane의 동일한 base로 사용한다. |
| 1 | Task 2, Task 3, Task 7, Task 11 | Task 2·3은 Task 1 완료, Task 7·11은 확정된 spec만 필요 | 각 task의 focused test와 파일 소유권 검토를 통과한다. |
| 2 | Task 4, Task 8, Task 12 | 각각 Task 3, Task 7, Tasks 2·7 완료 | Task 12는 Task 2·7의 검토 완료 커밋을 읽는 전용 worktree에서 실행한다. |
| 3 | Task 5, Task 9, Task 10 | 각각 Tasks 2·3·4, Task 8, Task 8 완료 | chat application, api runtime, api 문서 결과를 독립적으로 검토한다. |
| 4 | Task 6 | Task 5 완료 | chat-svc의 HTTP·worker·TTS focused suite를 통과한다. |
| 5 | Task 13 | Tasks 1~12의 커밋이 integration branch에 반영됨 | 세 저장소 전체 gate와 최종 scope 검토를 통과한다. |

### Worktree and ownership rules

- 실제 실행을 시작할 때 `superpowers:using-git-worktrees`를 먼저 사용한다. 두 agent가 같은 worktree나 같은 branch에서 작업하지 않는다.
- Task의 `Files` 목록은 배타적 소유권이다. 다른 lane이 그 파일을 수정해야 하면 독자적으로 고치지 않고 해당 소유 task에 실패 재현과 요구사항을 돌려보낸다.
- relationship-quest-chat은 coordinator `codex/uid-canonical-rollout`, content `codex/uid-chat-content`, runtime `codex/uid-chat-runtime`, alignment `codex/uid-chat-alignment` branch를 사용한다. Task 3과 Task 4는 같은 runtime lane에서 연속 실행하며, Task 5를 시작하기 전에 Task 2·4의 검토 완료 커밋을 coordinator integration worktree에 반영한다. alignment worktree는 Task 2 커밋에서 시작한다.
- backend-deprecated는 coordinator `codex/uid-api-rollout`, ledger/control-plane `codex/uid-api-ledger`, runtime `codex/uid-api-runtime`, docs `codex/uid-api-docs` branch를 사용한다. Task 7과 Task 8은 같은 ledger lane에서 연속 실행하고, Task 9와 Task 10은 Task 8 커밋에서 각각 분기한다.
- backoffice는 coordinator `codex/uid-backoffice-rollout`, docs `codex/uid-backoffice-docs` branch를 사용한다.
- 이 문서의 `Files` 절에 적힌 절대 경로는 저장소와 파일 소유권을 식별하는 기준이다. 실행 agent는 worktree 생성 결과로 받은 절대 경로를 `WORKTREE_ROOT`로 사용하고, 명령에 적힌 해당 저장소의 기본 checkout prefix를 자신의 `WORKTREE_ROOT`로 치환한다. 사용자 작업이 있는 기본 checkout에서 task 명령을 실행하지 않는다.
- 각 agent는 자신의 task 커밋 hash, 변경 파일 목록, focused test 결과를 coordinator에게 반환한다. coordinator는 diff review를 통과한 커밋만 cherry-pick하고 barrier test를 다시 실행한다.
- PostgreSQL을 사용하는 lane은 서로 다른 로컬 DB 이름과 `RQC_DATABASE_URL`을 사용한다. mutable DB를 공유하지 않으며 원격 DB를 migration·truncate 대상으로 사용하지 않는다.
- coordinator는 worktree 생성 직후 Task 12에 Task 7 커밋이 적용된 backend-deprecated worktree의 절대 경로를 `BACKEND_UID_WORKTREE`로 전달한다. Task 12는 그 seed 경로를 `--platform-seed`에 명시하고, 아직 변경되지 않은 형제 저장소 기본 checkout을 암묵적으로 읽지 않는다.

---

### Task 1: Quest v4와 UUID 도메인 계약 추가

**Lane:** Foundation · **Wave:** 0 · **Depends on:** 없음

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/quest/models.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_quest_models.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/content_contracts.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/support/character_pack_template.py`

**Interfaces:**

- `QUEST_SCHEMA_VERSION_V4 = "character-quest-v4"`
- `QuestSpec.character_uid: UUID | None`
- `QuestSpec.character_slug: str | None`
- `QuestChapterBinding.chapter_uid: UUID | None`
- `QuestChapterBinding.chapter_slug: str | None`
- `QuestSpec.binding_for(chapter_uid: UUID)`와 `QuestSpec.predecessors(chapter_uid: UUID)`는 UID로 동작한다.
- v1~v3 JSON의 `characterId`·`chapterId`는 파싱 시 legacy metadata로 들어간다. v4 JSON은 `characterUid`·`chapterUid`를 요구하고 `characterSlug`·`chapterSlug`는 생략과 `null`을 허용한다.

- [ ] **Step 1: Quest v4 실패 테스트를 작성한다.**

  `tests/test_quest_models.py`에 다음 경우를 추가한다.

  - 정상 v4 payload가 `UUID` 객체와 slug를 분리해 반환한다.
  - `characterUid` 또는 `chapterUid`가 없으면 required-field 오류다.
  - `characterSlug`와 `chapterSlug`가 없거나 `null`이어도 정상 파싱된다.
  - 대문자 UUID, 하이픈 없는 UUID, 잘못된 UUID는 거부한다.
  - 같은 Quest 안의 chapter UID 중복은 거부하지만 chapter slug 중복은 허용한다.
  - v3 payload는 계속 파싱되지만 `character_id`·`chapter_id` 속성을 제공하지 않는다.

  핵심 assertion은 다음 형태로 고정한다.

  ```python
  quest = parse_quest("fixture-quest-v4", payload, "a" * 64)
  assert quest.character_uid == UUID("11111111-1111-4111-8111-111111111111")
  assert quest.character_slug == "fixture-character"
  assert quest.chapters[0].chapter_uid == UUID("21111111-1111-4111-8111-111111111111")
  assert quest.chapters[0].chapter_slug == "fixture-first-meeting"
  assert not hasattr(quest, "character_id")
  assert not hasattr(quest.chapters[0], "chapter_id")
  ```

- [ ] **Step 2: 새 테스트가 현재 구현에서 실패하는지 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_quest_models.py
  ```

  Expected: `character-quest-v4` 미지원 또는 `character_slug` 속성 부재로 실패한다.

- [ ] **Step 3: v4 모델과 파서를 구현한다.**

  dataclass의 정체성·별칭 필드를 다음 모양으로 바꾼다.

  ```python
  @dataclass(frozen=True, slots=True)
  class QuestChapterBinding:
      chapter_slug: str | None
      profile_revision: str
      chapter_revision: str | None = None
      chapter_uid: UUID | None = None


  @dataclass(frozen=True, slots=True)
  class QuestSpec:
      schema_version: str
      quest_revision: str
      character_slug: str | None
      display_name: str
      tagline: str
      display_order: int | None
      persona_revision: str
      chapters: tuple[QuestChapterBinding, ...]
      source_digest: str
      character_uid: UUID | None = None
  ```

  v4 required field와 optional field 집합은 다음으로 고정한다.

  ```python
  _ROOT_REQUIRED_FIELDS_V4 = frozenset(
      {
          "schemaVersion",
          "questRevision",
          "characterUid",
          "display",
          "personaRevision",
          "chapters",
      }
  )
  _ROOT_OPTIONAL_FIELDS_V4 = frozenset({"characterSlug"})
  _CHAPTER_REQUIRED_FIELDS_V4 = frozenset(
      {"chapterUid", "chapterRevision", "profileRevision"}
  )
  _CHAPTER_OPTIONAL_FIELDS_V4 = frozenset({"chapterSlug"})
  ```

  v4 parser는 required key 누락과 required+optional 밖의 unknown key만 거부한다. optional slug는 key가 없거나 값이 `null`이면 `None`, 문자열이면 빈 값과 길이에 관계없이 그대로 파싱한다. slug에는 정규식, 길이와 유일성 검증을 적용하지 않는다. `_uuid` helper는 기존 정규식으로 소문자 하이픈 형태를 먼저 검증한 뒤 `UUID(text)`를 반환한다. v1~v3 branch는 기존 JSON 키를 legacy metadata로 읽고 v3 UID도 `UUID`로 변환한다. `__all__`에 v4 상수를 추가한다.

- [ ] **Step 4: fixture builder를 v4 기본값으로 바꾼다.**

  `tests/content_contracts.py`와 `tests/support/character_pack_template.py`가 새 fixture를 만들 때 `characterUid`와 각 `chapterUid`를 반드시 넣고 slug는 test parameter로 선택해 넣게 한다. legacy parser 테스트에서만 v1~v3 payload를 직접 만든다.

- [ ] **Step 5: Quest 단위 테스트를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_quest_models.py
  uv run ruff check src/relationship_quest_chat/domain/quest/models.py tests/test_quest_models.py tests/content_contracts.py tests/support/character_pack_template.py
  ```

  Expected: 두 명령 모두 exit 0.

- [ ] **Step 6: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add src/relationship_quest_chat/domain/quest/models.py tests/test_quest_models.py tests/content_contracts.py tests/support/character_pack_template.py
  git commit -m "feat: add uid canonical quest v4 schema"
  ```

---

### Task 2: 콘텐츠 조회·검증과 활성 다섯 Quest를 UID 포인터로 전환

**Lane:** Chat Content · **Wave:** 1 · **Depends on:** Task 1

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/content/resolvers.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/content/character_pack.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/admin_control_plane.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/contract.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/definitions.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/module_registry.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/template_assets.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/prompting/modular_frames.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/prompting/relationship_profiles.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/prompting/split.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/content/chapter_files.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/content/file_source.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/chapter_assets.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/content_cli/__main__.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/content_cli/bump.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/content_cli/loader.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/data/pointers/content-pointers-v1.json`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/data/quests/lee-seoyeon-quest-v5.json`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/data/quests/lee-haeun-quest-v5.json`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/data/quests/han-somin-quest-v5.json`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/data/quests/park-sera-quest-v6.json`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/data/quests/seo-jian-quest-v6.json`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_content_resolvers.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_character_pack.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_character_pack_publish.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_file_content_source.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_pdf_five_character_pack.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_admin_character_pack_promotion.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_content_bump.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_content_cli_main.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_content_loader.py`

**Interfaces:**

- `quest_for_character_uid(source, character_uid: UUID)`와 Quest pointer key `str(character_uid)`.
- `resolve_quest_chapter(source, quest, chapter_uid: UUID)`는 UID로 binding을 고른 뒤 binding이 pin한 chapter revision을 직접 해석한다.
- 활성 pack은 Quest v4만 허용하고 전체 active catalog에서 character UID와 chapter UID만 유일해야 한다. slug는 누락과 중복을 허용한다.
- 기존 versioned chapter definition JSON의 `chapterId`는 신규 slug와 동일성을 요구하지 않는 내부 저작 키 `chapter_key`로 읽는다.

- [ ] **Step 1: UID pointer와 alias 분리 실패 테스트를 추가한다.**

  다음을 검증한다.

  - `quest_for_character_uid`가 UUID 문자열 pointer를 한 번만 조회한다.
  - slug pointer만 존재할 때 UID 조회는 실패하며 slug 재시도를 하지 않는다.
  - `resolve_quest_chapter`가 chapter UID로 binding을 선택하고, `chapterSlug`가 바뀌어도 같은 pinned chapter revision을 해석한다.
  - active pointer가 가리키는 v1~v3 Quest를 pack publish가 거부한다.
  - 서로 다른 active Quest 사이 character UID와 chapter UID 중복은 거부한다.
  - character slug와 chapter slug가 누락되거나 여러 active Quest에서 중복되어도 publish가 통과한다.
  - slug만 변경해도 active catalog의 순서와 resolved chapter·persona·profile revision은 그대로다.
  - active `quest` pointer key가 UUID가 아니면 거부한다.
  - active `chapter_asset` pointer key가 UUID가 아니면 거부한다.

- [ ] **Step 2: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_content_resolvers.py tests/test_character_pack.py tests/test_character_pack_publish.py tests/test_file_content_source.py
  ```

  Expected: slug pointer 조회와 v3 active 허용 때문에 새 assertion이 실패한다.

- [ ] **Step 3: 콘텐츠 조회와 authored alias 어휘를 구현한다.**

  기계적 이름 변경은 다음 표를 따른다.

  | 현재 Python 이름 | 새 Python 이름 | 값의 의미 |
  |---|---|---|
  | `QuestSpec.character_id` | `character_slug` | optional metadata |
  | `QuestChapterBinding.chapter_id` | `chapter_slug` | optional metadata |
  | `ChapterDefinition.chapter_id` | `chapter_key` | immutable authored module key |
  | `ChapterContract.chapter_id` | `chapter_key` | authored contract key |
  | module registry의 `chapter_id` 인자 | `chapter_key` | authored module lookup |

  resolver는 다음 순서를 사용한다.

  ```python
  def quest_for_character_uid(source: ContentDefinitionSource, character_uid: UUID) -> QuestSpec:
      revision = source.pointer("quest", str(character_uid))
      quest = resolve_quest(source, revision)
      if quest.schema_version != QUEST_SCHEMA_VERSION_V4:
          raise ContentResolutionError("active quest must use character-quest-v4")
      if quest.character_uid != character_uid:
          raise ContentResolutionError("quest pointer key and characterUid differ")
      return quest
  ```

  `resolve_quest_chapter`는 `quest.binding_for(chapter_uid)`를 호출하고 binding이 pin한 revision으로 definition을 읽는다. legacy definition의 `chapterId`는 `chapter_key`로만 사용하며 binding의 `chapter_slug`와 비교하지 않는다. pointer 조회 실패에서 character slug나 chapter slug로 두 번째 조회를 하지 않는다.

  `list_quests`의 tie-breaker는 slug가 아니라 UID다. 정렬 key는 다음과 같이 고정한다.

  ```python
  def _quest_sort_key(quest: QuestSpec) -> tuple[bool, int, str]:
      return (
          quest.display_order is None,
          quest.display_order if quest.display_order is not None else 0,
          str(quest.character_uid),
      )
  ```

- [ ] **Step 4: 다섯 활성 Quest v4 파일을 만든다.**

  기존 display, persona revision, chapter revision, profile revision은 그대로 복사한다. UID는 다음 표와 정확히 일치시킨다. 표의 slug는 선택적 메타데이터 예시로 유지하며 삭제하거나 중복시켜도 발행과 런타임 결과가 달라지지 않아야 한다.

  | Quest revision | characterUid | characterSlug | chapterUid → chapterSlug |
  |---|---|---|---|
  | `lee-seoyeon-quest-v5` | `c6fca6ba-406f-4ec2-a3dd-9677f7215dfe` | `lee-seoyeon` | `74d2ca6b-83b0-4cc4-94c2-5d61e0962166` → `lee-seoyeon-first-meeting-cafe`; `4b0be885-922a-406c-9f66-31a048155c93` → `lee-seoyeon-first-date-exhibition`; `d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5` → `lee-seoyeon-some-date-yajang` |
  | `lee-haeun-quest-v5` | `481c1c0e-d1c8-46c1-bd9c-823660c1e39a` | `lee-haeun` | `4a0d2292-c644-42ad-852f-97a892854fdd` → `lee-haeun-reunion-cafe`; `6eb9ae63-edb9-474f-98ce-53157c52098c` → `lee-haeun-date-bookstore`; `d6d0bf24-001e-4b74-9990-a1307f684c57` → `lee-haeun-date-home` |
  | `han-somin-quest-v5` | `b505a441-2f48-4616-9c87-d6a16589d7b5` | `han-somin` | `495aea8d-fd46-474b-a1b3-62d718020e03` → `han-somin-first-meeting-cafe`; `e9558ae6-4120-4e5c-a683-9d578d428cf6` → `han-somin-date-park`; `75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1` → `han-somin-date-rehearsal-room` |
  | `park-sera-quest-v6` | `79a8a81a-aa02-4a97-b4de-36e37bd923ae` | `park-sera` | `8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9` → `park-sera-first-meeting-club`; `e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1` → `park-sera-date-hotel-cafe`; `63d777c8-a83c-430f-b58b-8dd2911e3c4a` → `park-sera-date-hotel-lounge` |
  | `seo-jian-quest-v6` | `d52fae6c-e439-4b47-beb7-8c00485be58f` | `seo-jian` | `d999f04d-58ec-47d5-863f-551d92f977b2` → `seo-jian-study-library`; `a680cd90-ccf9-4e4e-9001-be0b2a9c95b3` → `seo-jian-walk-campus-street`; `290a798c-aa11-4d8b-815f-a69594e25f01` → `seo-jian-date-walk-home` |

- [ ] **Step 5: pointer manifest를 UID key로 바꾼다.**

  기존 다섯 slug-key Quest pointer와 세 legacy `chapter_asset` pointer는 `RETIRED`로 바꾼다. 위 다섯 character UID를 key로 하고 새 Quest revision을 가리키는 `ACTIVE` pointer를 추가한다. active pointer에는 slug key를 남기지 않는다.

- [ ] **Step 6: 콘텐츠 회귀 테스트를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_content_resolvers.py tests/test_character_pack.py tests/test_character_pack_publish.py tests/test_file_content_source.py tests/test_pdf_five_character_pack.py tests/test_admin_character_pack_promotion.py tests/test_content_bump.py tests/test_content_cli_main.py tests/test_content_loader.py
  uv run ruff check src/relationship_quest_chat/domain/content src/relationship_quest_chat/domain/admin_control_plane.py src/relationship_quest_chat/domain/chapter src/relationship_quest_chat/domain/prompting src/relationship_quest_chat/adapters/content src/relationship_quest_chat/adapters/storage/chapter_assets.py src/relationship_quest_chat/content_cli
  ```

  Expected: 두 명령 모두 exit 0이며 active pointer 목록은 UUID key 다섯 개다.

- [ ] **Step 7: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add src/relationship_quest_chat/domain/content/resolvers.py src/relationship_quest_chat/domain/content/character_pack.py src/relationship_quest_chat/domain/admin_control_plane.py src/relationship_quest_chat/domain/chapter/contract.py src/relationship_quest_chat/domain/chapter/definitions.py src/relationship_quest_chat/domain/chapter/module_registry.py src/relationship_quest_chat/domain/chapter/template_assets.py src/relationship_quest_chat/domain/prompting/modular_frames.py src/relationship_quest_chat/domain/prompting/relationship_profiles.py src/relationship_quest_chat/domain/prompting/split.py src/relationship_quest_chat/adapters/content/chapter_files.py src/relationship_quest_chat/adapters/content/file_source.py src/relationship_quest_chat/adapters/storage/chapter_assets.py src/relationship_quest_chat/content_cli/__main__.py src/relationship_quest_chat/content_cli/bump.py src/relationship_quest_chat/content_cli/loader.py data/pointers/content-pointers-v1.json data/quests/lee-seoyeon-quest-v5.json data/quests/lee-haeun-quest-v5.json data/quests/han-somin-quest-v5.json data/quests/park-sera-quest-v6.json data/quests/seo-jian-quest-v6.json tests/test_content_resolvers.py tests/test_character_pack.py tests/test_character_pack_publish.py tests/test_file_content_source.py tests/test_pdf_five_character_pack.py tests/test_admin_character_pack_promotion.py tests/test_content_bump.py tests/test_content_cli_main.py tests/test_content_loader.py
  git commit -m "feat: publish uid keyed active character quests"
  ```

---

### Task 3: Runtime port와 in-memory 상태를 UUID로 전환

**Lane:** Chat Runtime · **Wave:** 1 · **Depends on:** Task 1

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/ports/chapter_run_repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/in_memory.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/chapter_serde.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/run_support.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/transcript.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/snapshot.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/settlement.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/judge.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/domain/chapter/models.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_split_run_repository_contract.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_store_persistence.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_store_facade.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chapter_snapshot.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chapter_transcript.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_split_serde.py`

**Interfaces:**

- `NewRun`, `PersistedRun`, `PlaythroughSummary`, `RunRecord`는 `character_uid: UUID`와 `chapter_uid: UUID`를 사용한다. `ChapterDialogueArchive`는 `chapter_uid: UUID`로 predecessor identity를 보존한다. API metadata를 만드는 `RunRecord`만 nullable `character_slug`·`chapter_slug`를 보유할 수 있다.
- repository 조회 메서드는 `character_uid: UUID`를 받으며 `latest_chapter_uid: UUID | None`을 반환한다.
- settlement의 다음 챕터는 `next_chapter_uid: UUID | None`이다.
- authored prompt/module 선택에는 definition의 `chapter_key`를 사용하고 slug는 전달하지 않는다.

- [ ] **Step 1: repository contract 실패 테스트를 UUID assertion으로 바꾼다.**

  `NewRun` fixture를 다음 형태로 만들고 create/load/list/find 결과가 같은 UUID 객체를 보존하는지 검증한다.

  ```python
  new_run = NewRun(
      run_id="run_uid_contract",
      user_id="user-1",
      quest_session_id="quest_uid_contract",
      new_quest_session=True,
      character_uid=UUID("11111111-1111-4111-8111-111111111111"),
      chapter_uid=UUID("21111111-1111-4111-8111-111111111111"),
      meeting_context=None,
      carryover_from_run_id=None,
      persona_revision="persona-r1",
      prompt_versions={},
      model_configs={},
  )
  ```

  slug 문자열을 `character_uid` 또는 `chapter_uid` 자리에 넘기면 type-aware code path에서 실패하도록 테스트한다.

- [ ] **Step 2: 현재 구현의 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_split_run_repository_contract.py tests/test_poc_store_persistence.py tests/test_poc_store_facade.py tests/test_chapter_snapshot.py tests/test_chapter_transcript.py
  ```

  Expected: 새 keyword와 UUID 필드 부재로 실패한다.

- [ ] **Step 3: port와 runtime record를 UUID로 바꾼다.**

  주요 port 정의는 다음 모양을 갖는다.

  ```python
  @dataclass(frozen=True, slots=True)
  class NewRun:
      run_id: str
      user_id: str
      quest_session_id: str
      new_quest_session: bool
      character_uid: UUID
      chapter_uid: UUID
      meeting_context: str | None
      carryover_from_run_id: str | None
      persona_revision: str
      prompt_versions: Mapping[str, Mapping[str, str]]
      model_configs: Mapping[str, str]
      content_revisions: Mapping[str, str] = field(default_factory=dict)
      content_pin_version: int = 1
      content_release_id: str | None = None
      generation_pins: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
      voice_set: str | None = None
  ```

  `find_active_playthrough`, `find_latest_completed_playthrough`, `list_runs`, `list_playthroughs`의 keyword를 `character_uid`로 바꾼다. in-memory dict/index key는 `(user_id, character_uid)`로 바꾼다.

- [ ] **Step 4: progression과 archive 비교를 chapter UID로 바꾼다.**

  `next_chapter_id`는 `next_chapter_uid`, archive의 `chapter_id`는 `chapter_uid`로 바꾼다. prompt facts와 authored module 분기에는 definition의 `chapter_key`와 사람이 읽는 display title을 사용하며 slug는 넣지 않는다. idempotent run ID material은 다음과 같이 UUID 문자열을 사용한다.

  ```python
  material = "\x1f".join(
      (user_id, str(character_uid), str(chapter_uid), idempotency_key)
  )
  ```

- [ ] **Step 5: contract 테스트를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_split_run_repository_contract.py tests/test_poc_store_persistence.py tests/test_poc_store_facade.py tests/test_chapter_snapshot.py tests/test_chapter_transcript.py tests/test_split_serde.py
  uv run ruff check src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/chapter_serde.py src/relationship_quest_chat/application/run_support.py src/relationship_quest_chat/domain/chapter
  ```

  Expected: 두 명령 모두 exit 0.

- [ ] **Step 6: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/chapter_serde.py src/relationship_quest_chat/application/run_support.py src/relationship_quest_chat/domain/chapter/transcript.py src/relationship_quest_chat/domain/chapter/snapshot.py src/relationship_quest_chat/domain/chapter/settlement.py src/relationship_quest_chat/domain/chapter/judge.py src/relationship_quest_chat/domain/chapter/models.py tests/test_split_run_repository_contract.py tests/test_poc_store_persistence.py tests/test_poc_store_facade.py tests/test_chapter_snapshot.py tests/test_chapter_transcript.py tests/test_split_serde.py
  git commit -m "refactor: make runtime identity uuid canonical"
  ```

---

### Task 4: chat-svc PostgreSQL runtime을 파괴적 UID migration으로 전환

**Lane:** Chat Runtime · **Wave:** 2 · **Depends on:** Task 3

**Files:**

- Create: `/Users/johnhuh619/projects/relationship-quest-chat/migrations/versions/0020_uid_runtime_identity.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_schema_migration.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_fresh_migration_path.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_split_run_repository_postgres.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_pg_content_fixture.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_operations_snapshot_postgres.py`

**Interfaces:**

- `runtime.quest_playthroughs.character_uid uuid NOT NULL`
- `runtime.chapter_runs.chapter_uid uuid NOT NULL`
- `idx_quest_playthroughs_user_character(user_id, character_uid, status)`
- `uq_quest_playthroughs_active(user_id, character_uid) WHERE status = 'ACTIVE'`
- migration revision `0020_uid_runtime_identity`, down revision `0018_run_voice_set`.

- [ ] **Step 1: migration schema 실패 테스트를 작성한다.**

  다음을 확인한다.

  - fresh head에 `character_uid`·`chapter_uid`가 PostgreSQL `uuid`와 non-null로 존재한다.
  - `character_id`·`chapter_id` 컬럼은 존재하지 않는다.
  - old head에 runtime 행과 하위 turn/event 행을 넣은 뒤 0019 upgrade하면 모든 runtime 행이 비워지고 새 컬럼이 생긴다.
  - downgrade도 runtime을 비운 뒤 text `character_id`·`chapter_id` 계약을 복원한다.
  - 새 index의 실제 column과 partial predicate가 schema.py와 일치한다.

- [ ] **Step 2: PostgreSQL 테스트의 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run pytest -q -m pg tests/test_chat_schema_migration.py tests/test_fresh_migration_path.py tests/test_split_run_repository_postgres.py
  ```

  Expected: 0019 revision과 UID column 부재로 실패한다. `RQC_DATABASE_URL`이 비어 있으면 먼저 로컬 compose PostgreSQL을 시작한 뒤 같은 명령을 다시 실행한다.

- [ ] **Step 3: 0019 migration을 구현한다.**

  `upgrade()` 순서를 다음과 같이 고정한다.

  1. `TRUNCATE TABLE runtime.quest_playthroughs CASCADE`로 playthrough, run, turn, event, job, pin을 비운다.
  2. `idx_quest_playthroughs_user_character`와 `uq_quest_playthroughs_active`를 drop한다.
  3. 비어 있는 `quest_playthroughs.character_id`를 drop하고 `character_uid postgresql.UUID(as_uuid=True) NOT NULL`을 추가한다.
  4. 비어 있는 `chapter_runs.chapter_id`를 drop하고 `chapter_uid postgresql.UUID(as_uuid=True) NOT NULL`을 추가한다.
  5. 새 column 이름으로 두 index를 다시 만든다.

  빈 테이블 전제의 새 column은 다음을 사용한다.

  ```python
  op.drop_column("quest_playthroughs", "character_id", schema="runtime")
  op.add_column(
      "quest_playthroughs",
      sa.Column("character_uid", postgresql.UUID(as_uuid=True), nullable=False),
      schema="runtime",
  )
  ```

  `downgrade()`도 먼저 같은 runtime truncate를 실행하고 index drop → UID column drop → text ID column 추가 → 구 index 재생성 순서로 작성한다.

- [ ] **Step 4: schema.py와 repository mapping을 맞춘다.**

  schema column은 `sa.Uuid(as_uuid=True)`를 사용한다. repository row 변환에서 UUID를 문자열로 바꿨다가 다시 파싱하는 왕복 변환을 만들지 않고 driver가 준 `UUID`를 그대로 dataclass에 넣는다. insert/select/filter keyword는 모두 `character_uid`·`chapter_uid`로 바꾼다.

- [ ] **Step 5: PostgreSQL 검증을 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run pytest -q -m pg tests/test_chat_schema_migration.py tests/test_fresh_migration_path.py tests/test_split_run_repository_postgres.py tests/test_pg_content_fixture.py tests/test_operations_snapshot_postgres.py
  uv run ruff check migrations/versions/0020_uid_runtime_identity.py src/relationship_quest_chat/adapters/storage/postgres
  ```

  Expected: 두 명령 모두 exit 0.

- [ ] **Step 6: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add migrations/versions/0020_uid_runtime_identity.py src/relationship_quest_chat/adapters/storage/postgres/schema.py src/relationship_quest_chat/adapters/storage/postgres/repository.py tests/test_chat_schema_migration.py tests/test_fresh_migration_path.py tests/test_split_run_repository_postgres.py tests/test_pg_content_fixture.py tests/test_operations_snapshot_postgres.py
  git commit -m "feat: migrate chat runtime storage to uid keys"
  ```

---

### Task 5: chat-svc application journey·run·carryover를 UID로 전환

**Lane:** Chat Integration · **Wave:** 3 · **Depends on:** Tasks 2, 3, 4

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/journey.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/run_handle.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/run_query.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/chapter_progression.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/chapter_close.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/chapter_generation.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/assessment_input.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/pipeline.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/turn_intake.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/application/errors.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_application_services.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_journey.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_carryover_lineage.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_cross_chapter_carryover.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_identity_idempotency.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_run_content_pins_v2.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_pass_archive_projection.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_quest_wiring.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_character_catalog.py`

**Interfaces:**

- `JourneyService.create`의 `character_uid`와 `chapter_uid` parameter type은 `UUID`다.
- `character_journey(character_uid: UUID, user_id: str)`
- `resume_or_create_session`의 첫 두 parameter는 `character_uid: UUID`, `chapter_uid: UUID`다.
- `carryover_options`의 첫 두 parameter는 `character_uid: UUID`, `chapter_uid: UUID`다.
- `RunHandle.quest_with_release(character_uid: UUID)`는 UID pointer를 조회하고 v4만 허용한다.
- pipeline cache key와 carryover ownership 비교는 UUID를 사용한다.

- [ ] **Step 1: UID 기반 journey와 slug 불변성 테스트를 작성한다.**

  다음 동작을 고정한다.

  - 동일 UID와 다른 slug를 가진 새 Quest revision을 pointer로 전환해도 기존 사용자의 같은 playthrough와 관계 상태를 반환한다.
  - slug가 없거나 중복되어도 pipeline cache key, generated prompt payload, chapter 선택과 journey card 순서가 동일하다.
  - unknown character UID는 `CharacterNotFound` → `404 CHARACTER_NOT_FOUND`다.
  - 존재하는 캐릭터에 속하지 않는 chapter UID는 `BadRequest` → `400 CHAPTER_NOT_IN_CHARACTER`다.
  - carryover의 character/chapter 소유권과 predecessor chain은 UID로 비교한다.
  - session idempotency material은 UUID를 포함하므로 같은 UID 요청은 같은 run ID, 다른 UID 요청은 다른 run ID다.
  - journey 응답은 UID와 slug를 함께 반환하고 `characterId`·`chapterId`는 없다.

- [ ] **Step 2: application 테스트의 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_application_services.py tests/test_poc_journey.py tests/test_poc_carryover_lineage.py tests/test_cross_chapter_carryover.py tests/test_poc_identity_idempotency.py tests/test_run_content_pins_v2.py tests/test_pass_archive_projection.py tests/test_poc_quest_wiring.py tests/test_poc_character_catalog.py
  ```

  Expected: application method keyword와 응답 field가 아직 ID 기반이어서 실패한다.

- [ ] **Step 3: RunHandle과 pipeline key를 UID 기준으로 바꾼다.**

  `quest_with_release`는 `pointer("quest", str(character_uid))`만 호출한다. `binding`은 chapter UID를 받고 `QuestChapterBinding`을 반환한다. pipeline 생성에는 `character_uid`, `chapter_uid`, definition의 `chapter_key`, content revisions를 전달하고 cache tuple 첫 두 원소는 UUID로 둔다. `character_slug`와 `chapter_slug`는 pipeline factory와 prompt compiler에 전달하지 않는다.

- [ ] **Step 4: JourneyService를 UID 기준으로 바꾼다.**

  `NewRun`과 `RunRecord`에는 UUID를 저장한다. API metadata에는 nullable `binding.chapter_slug`, authored module 선택에는 resolved definition의 `chapter_key`를 사용한다. journey card는 다음 shape를 반환한다.

  ```python
  {
      "characterUid": str(quest.character_uid),
      "characterSlug": quest.character_slug,
      "playthroughId": selected.playthrough_id if selected is not None else None,
      "journeyStatus": journey_status,
      "chapters": [
          {
              "chapterUid": str(binding.chapter_uid),
              "chapterSlug": binding.chapter_slug,
              "status": status,
              "activeRunId": active_run_id,
              "latestOutcome": latest_outcome,
              "lastActivityAt": last_activity_at,
          }
      ],
      "capabilities": capabilities,
  }
  ```

  이 코드는 실제 loop에서 계산한 `active_run_id`, `latest_outcome`, ISO timestamp, capabilities 변수를 넣으며 정체성 field 이름만 위 shape로 고정한다.

- [ ] **Step 5: run DTO와 settlement projection을 UID로 바꾼다.**

  run 조회 응답의 정체성 field는 `characterUid`, `characterSlug`, `chapterUid`, `chapterSlug`로 바꾼다. `nextChapterId`, `unlockedChapterId`, `priorChapterIds`는 각각 `nextChapterUid`, `unlockedChapterUid`, `priorChapterUids`로 바꾼다. 기존 `contractChapterId` debug field가 필요하면 identity처럼 보이지 않도록 `contractChapterKey`로 바꾸고, 외부 소비자가 없으면 제거한다.

- [ ] **Step 6: application 테스트를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_application_services.py tests/test_poc_journey.py tests/test_poc_carryover_lineage.py tests/test_cross_chapter_carryover.py tests/test_poc_identity_idempotency.py tests/test_run_content_pins_v2.py tests/test_pass_archive_projection.py tests/test_poc_quest_wiring.py tests/test_poc_character_catalog.py
  uv run ruff check src/relationship_quest_chat/application
  ```

  Expected: 두 명령 모두 exit 0.

- [ ] **Step 7: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add src/relationship_quest_chat/application/catalog.py src/relationship_quest_chat/application/journey.py src/relationship_quest_chat/application/run_handle.py src/relationship_quest_chat/application/run_query.py src/relationship_quest_chat/application/chapter_progression.py src/relationship_quest_chat/application/chapter_close.py src/relationship_quest_chat/application/chapter_generation.py src/relationship_quest_chat/application/assessment_input.py src/relationship_quest_chat/application/pipeline.py src/relationship_quest_chat/application/turn_intake.py src/relationship_quest_chat/application/errors.py tests/test_application_services.py tests/test_poc_journey.py tests/test_poc_carryover_lineage.py tests/test_cross_chapter_carryover.py tests/test_poc_identity_idempotency.py tests/test_run_content_pins_v2.py tests/test_pass_archive_projection.py tests/test_poc_quest_wiring.py tests/test_poc_character_catalog.py
  git commit -m "refactor: key chat journeys and runs by uid"
  ```

---

### Task 6: chat-svc HTTP와 TTS 경계를 UID 전용으로 전환

**Lane:** Chat Boundary · **Wave:** 4 · **Depends on:** Task 5

**Files:**

- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/http/app.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/http/service.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/ports/turn_output.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/outbound/tts.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/adapters/outbound/catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/presentation_worker/loop.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/assessment_worker/loop.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/operations/canary.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/src/relationship_quest_chat/operations/worker_check.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/README.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/agent-character-onboarding.md`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_api_app.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_api_service.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_api_internal_auth.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_poc_chapter_catalog.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_async_turn_output_api.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_outbound_internal_tts.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_presentation_worker.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_canaries.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_svc_observability.py`
- Modify: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_chat_svc_contract_docs.py`

**Interfaces:**

```text
GET  /v1/characters/{characterUid}
GET  /v1/me/characters/{characterUid}/journey
POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session
GET  /v1/carryover-options?characterUid={uuid}&chapterUid={uuid}
POST /v1/runs
     {"characterUid":"uuid","chapterUid":"uuid","meetingContext":null,"carryoverFromRunId":null,"voiceSet":null}
```

- `VoiceChannel.character_uid: UUID`
- TTS trace JSON은 `character_uid: str(channel.character_uid)`를 보내며 음성 선택은 계속 `set`을 사용한다.

- [ ] **Step 1: HTTP contract 실패 테스트를 작성한다.**

  다음을 검증한다.

  - 정상 UUID path/query/body는 service에 `UUID` 객체로 전달된다.
  - malformed UUID는 FastAPI `422`다.
  - slug를 path/query/body 정체성 위치에 보내면 `422`다.
  - unknown UUID는 `404 CHARACTER_NOT_FOUND`다.
  - 다른 캐릭터의 chapter UID는 `400 CHAPTER_NOT_IN_CHARACTER`다.
  - catalog·journey·session·run 응답에는 UID와 nullable slug metadata가 있고 정체성 `characterId`·`chapterId`가 없다.
  - Quest에서 slug를 생략하면 응답의 `characterSlug`와 `chapterSlug`가 `null`이다.
  - catalog chapter에는 `chapterRevision`이 포함되어 api-svc가 synchronized metadata를 기록할 수 있다.
  - slug가 누락·중복·변경되어도 catalog 정렬, journey 상태, session run ID와 prompt payload가 동일하다.
  - `X-User-Id`가 없거나 위조된 내부 인증 경로의 기존 거부 동작은 그대로다.

- [ ] **Step 2: TTS contract 실패 테스트를 작성한다.**

  outbound body가 다음 trace shape를 갖는지 검증한다.

  ```python
  assert request_json["trace"] == {
      "client_id": "client-1",
      "character_uid": "11111111-1111-4111-8111-111111111111",
      "user_id": "user-1",
      "run_id": "run-1",
      "turn_ref": "turn-1",
      "seq": 0,
  }
  assert request_json["set"] == "1-ai"
  assert "character_id" not in request_json["trace"]
  ```

- [ ] **Step 3: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_poc_api_app.py tests/test_poc_api_service.py tests/test_poc_api_internal_auth.py tests/test_poc_chapter_catalog.py tests/test_async_turn_output_api.py tests/test_outbound_internal_tts.py tests/test_chat_worker.py tests/test_presentation_worker.py tests/test_chat_canaries.py tests/test_chat_svc_observability.py
  ```

  Expected: 기존 string ID body/path와 `character_id` trace 때문에 실패한다.

- [ ] **Step 4: FastAPI request model과 route를 UUID로 바꾼다.**

  `CreateRunBody`는 Pydantic alias를 명시한다.

  ```python
  class CreateRunBody(BaseModel):
      character_uid: UUID = Field(alias="characterUid")
      chapter_uid: UUID = Field(alias="chapterUid")
      meeting_context: str | None = Field(default=None, alias="meetingContext")
      carryover_from_run_id: str | None = Field(default=None, alias="carryoverFromRunId")
      voice_set: str | None = Field(default=None, alias="voiceSet")

      model_config = ConfigDict(populate_by_name=True)
  ```

  route path parameter type와 query parameter type도 `UUID`로 지정한다. 구 field를 함께 받는 validator나 별도 slug route는 추가하지 않는다.

- [ ] **Step 5: worker와 TTS channel을 UUID로 바꾼다.**

  worker는 loaded run의 `character_uid`를 그대로 `VoiceChannel`에 전달한다. `TtsClient`는 trace field 이름만 `character_uid`로 바꾸고 `set`, idempotency key, caption fallback 동작은 유지한다.

- [ ] **Step 6: README와 chat-svc 온보딩 문서를 새 계약으로 바꾼다.**

  active endpoint, Quest v4 예제, UID pointer, nullable `characterSlug`·`chapterSlug` 메타데이터 규칙, `X-User-Id`가 토큰이 아니라 api-svc가 검증 후 넣는 사용자 신뢰 헤더라는 설명을 반영한다. slug가 정렬·검색·prompt·gate에 쓰이지 않는다고 명시한다. 과거 계획·spec·이력용 JSON은 수정하지 않는다.

- [ ] **Step 7: 경계 테스트를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_poc_api_app.py tests/test_poc_api_service.py tests/test_poc_api_internal_auth.py tests/test_poc_chapter_catalog.py tests/test_async_turn_output_api.py tests/test_outbound_internal_tts.py tests/test_chat_worker.py tests/test_presentation_worker.py tests/test_chat_canaries.py tests/test_chat_svc_observability.py tests/test_chat_svc_contract_docs.py
  uv run ruff check src/relationship_quest_chat/adapters/http src/relationship_quest_chat/adapters/outbound src/relationship_quest_chat/ports/turn_output.py src/relationship_quest_chat/chat_generation_worker src/relationship_quest_chat/presentation_worker src/relationship_quest_chat/assessment_worker src/relationship_quest_chat/operations
  ```

  Expected: 두 명령 모두 exit 0.

- [ ] **Step 8: active source identity scan을 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  rg -n "characterId|chapterId|character_id|chapter_id" src/relationship_quest_chat/adapters/http src/relationship_quest_chat/application src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/ports/turn_output.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/postgres
  ```

  Expected: exit 1. legacy parser와 immutable authored JSON은 이 scan 경로 밖에 둔다.

- [ ] **Step 9: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add src/relationship_quest_chat/adapters/http/app.py src/relationship_quest_chat/adapters/http/service.py src/relationship_quest_chat/ports/turn_output.py src/relationship_quest_chat/adapters/outbound/tts.py src/relationship_quest_chat/adapters/outbound/catalog.py src/relationship_quest_chat/chat_generation_worker/dialogue.py src/relationship_quest_chat/chat_generation_worker/loop.py src/relationship_quest_chat/presentation_worker/loop.py src/relationship_quest_chat/assessment_worker/loop.py src/relationship_quest_chat/operations/canary.py src/relationship_quest_chat/operations/worker_check.py README.md docs/runbooks/agent-character-onboarding.md tests/test_poc_api_app.py tests/test_poc_api_service.py tests/test_poc_api_internal_auth.py tests/test_poc_chapter_catalog.py tests/test_async_turn_output_api.py tests/test_outbound_internal_tts.py tests/test_chat_worker.py tests/test_presentation_worker.py tests/test_chat_canaries.py tests/test_chat_svc_observability.py tests/test_chat_svc_contract_docs.py
  git commit -m "feat: expose uid only chat service boundaries"
  ```

---

### Task 7: api-svc 원장 schema·Admin DTO·seed에서 chat slug 연결 키 제거

**Lane:** API Ledger · **Wave:** 1 · **Depends on:** 확정된 design spec

**Files:**

- Create: `/Users/johnhuh619/projects/backend-deprecated/alembic/versions/040_character_uid_runtime.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/models/character/character.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/models/character/character_chapter.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/api/schemas/admin.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/api/schemas/chapter.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/data/seed/content.json`
- Create: `/Users/johnhuh619/projects/backend-deprecated/tests/migrations/test_uid_runtime_migration.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/migrations/test_seed_roundtrip.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_character_chapter_model.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_seed_bundle_contract.py`

**Interfaces:**

- `character.character_uid uuid NOT NULL UNIQUE` 유지.
- `character.chat_character_id`와 `uq_character_chat_character_id` 제거.
- `character_chapter.chat_chapter_id`를 nullable `chapter_slug text`로 rename하고 기존 값을 보존한다.
- `chapter_slug`에는 unique constraint와 index를 만들지 않는다.
- Admin create/update/response에서 `chatCharacterId` 제거.
- chapter response는 `chapterSlug`; sync response는 `characterUid`와 chapter UID/slug를 제공한다.

- [ ] **Step 1: migration과 model 실패 테스트를 작성한다.**

  040 upgrade 후 다음을 확인한다.

  - character column 목록에 `chat_character_id`가 없다.
  - `character_uid`와 모든 다른 character column은 보존된다.
  - character_chapter에는 `chapter_slug`가 있고 `chat_chapter_id`가 없다.
  - 기존 `chat_chapter_id` 값은 rename 후 `chapter_slug` 값으로 보존된다.
  - 같은 character 안의 null slug, 빈 slug, 중복 slug와 1,000자 slug가 모두 저장된다.
  - downgrade는 200자를 넘는 chapter slug를 null로 만들고, 중복 slug 중 가장 작은 row ID 하나만 유지한 뒤 나머지를 null로 만든다. 그다음 legacy varchar column 이름과 unique constraint를 복원하며 character의 legacy slug column은 nullable null 값으로 다시 생긴다.

- [ ] **Step 2: DTO와 seed 실패 테스트를 작성한다.**

  - Admin schema JSON schema와 실제 응답에 `chatCharacterId`가 없다.
  - chapter sync/catalog DTO에는 `chapterSlug`가 있고 `chatChapterId`가 없다.
  - seed bundle character column에서 `chat_character_id`를 제거한다.
  - seed bundle character_chapter column을 `chapter_slug`로 바꾸고 기존 null 값을 유지한다.
  - seed bundle revision은 `040_character_uid_runtime`이다.

- [ ] **Step 3: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  uv run pytest -q tests/migrations/test_uid_runtime_migration.py tests/migrations/test_seed_roundtrip.py tests/test_character_chapter_model.py tests/test_seed_bundle_contract.py
  ```

  Expected: 040 migration과 새 DTO field 부재로 실패한다.

- [ ] **Step 4: 040 migration과 ORM을 구현한다.**

  migration revision chain은 다음으로 고정한다.

  ```python
  revision = "040_character_uid_runtime"
  down_revision = "039_voice_set"
  branch_labels = None
  depends_on = None
  ```

  upgrade는 `uq_character_chat_character_id`를 drop한 뒤 `character.chat_character_id`를 drop하고, `uq_character_chapter_chat_id`를 drop한 뒤 column을 `chapter_slug`로 rename하고 PostgreSQL `text`로 바꾼다. 새 slug constraint나 index는 만들지 않는다. 다른 table을 truncate하거나 character row를 삭제하지 않는다.

  downgrade에서 legacy varchar와 unique constraint를 복원하기 전에 다음 SQL로 호환되지 않는 metadata만 정리한다.

  ```sql
  UPDATE character_chapter
  SET chapter_slug = NULL
  WHERE char_length(chapter_slug) > 200;

  WITH ranked AS (
      SELECT id,
             row_number() OVER (
                 PARTITION BY character_id, chapter_slug ORDER BY id
             ) AS duplicate_rank
      FROM character_chapter
      WHERE chapter_slug IS NOT NULL
  )
  UPDATE character_chapter AS chapter
  SET chapter_slug = NULL
  FROM ranked
  WHERE chapter.id = ranked.id AND ranked.duplicate_rank > 1
  ```

- [ ] **Step 5: DTO와 seed를 새 이름으로 바꾼다.**

  `CharacterChapter` ORM은 길이 제한 없는 `Text` column의 `chapter_slug: Mapped[Optional[str]]`를 갖는다. Pydantic은 `serialization_alias="chapterSlug"` 또는 camel alias generator를 사용하며 slug에 min/max length를 두지 않는다. Admin character DTO에서 `chat_character_id` field와 alias를 완전히 제거한다.

- [ ] **Step 6: migration·model·seed 테스트를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  uv run pytest -q tests/migrations/test_uid_runtime_migration.py tests/migrations/test_seed_roundtrip.py tests/test_character_chapter_model.py tests/test_seed_bundle_contract.py
  uv run alembic heads
  ```

  Expected: pytest exit 0, Alembic head는 `040_character_uid_runtime` 하나다.

- [ ] **Step 7: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  git add alembic/versions/040_character_uid_runtime.py app/models/character/character.py app/models/character/character_chapter.py app/api/schemas/admin.py app/api/schemas/chapter.py data/seed/content.json tests/migrations/test_uid_runtime_migration.py tests/migrations/test_seed_roundtrip.py tests/test_character_chapter_model.py tests/test_seed_bundle_contract.py
  git commit -m "feat: remove chat slug ledger identity"
  ```

---

### Task 8: api-svc catalog sync·activation·chat-ready를 UID 기준으로 전환

**Lane:** API Ledger · **Wave:** 2 · **Depends on:** Task 7

**Files:**

- Create: `/Users/johnhuh619/projects/backend-deprecated/app/services/character/availability.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/character/ledger.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/character/chapter_sync.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/api/routes/admin.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_character_chapter_api.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_character_ledger.py`
- Create: `/Users/johnhuh619/projects/backend-deprecated/tests/test_character_availability.py`

**Interfaces:**

- `fetch_catalog(character_uid: UUID) -> dict`
- `sync_character_chapters(db, character: Character, catalog: dict) -> list[CharacterChapter]`
- `is_chat_ready(chapters: Sequence[CharacterChapter]) -> bool`
- Admin sync와 activation은 `GET /v1/characters/{characterUid}`를 호출한다.
- `chatReady`는 응답용 파생 bool이며 DB column을 추가하지 않는다.

- [ ] **Step 1: UID catalog fetch 실패 테스트를 작성한다.**

  Mock transport에서 request URL이 다음과 정확히 같은지 확인한다.

  ```python
  assert request.url.path == (
      "/v1/characters/11111111-1111-4111-8111-111111111111"
  )
  assert request.headers["X-User-Id"] == "admin-catalog-check"
  assert request.headers["X-RQC-Internal-Token"] == "test-token"
  ```

  catalog 404는 Admin `422 uid_mismatch`, timeout·5xx·설정 누락은 `503`, 성공은 parsed catalog를 반환한다. slug 재시도 요청이 한 건도 생기지 않는지 transport call count로 검증한다.

- [ ] **Step 2: atomic sync와 chat-ready 실패 테스트를 작성한다.**

  catalog fixture는 다음 shape를 사용한다.

  ```python
  {
      "characterUid": CHARACTER_UID,
      "characterSlug": "draft-character",
      "chapters": [
          {
              "chapterUid": CHAPTER_UIDS[number - 1],
              "chapterSlug": f"draft-character-chapter-{number}",
              "number": number,
              "title": f"{number}장",
              "goal": f"{number}장의 목표",
              "turnLimit": 15,
              "entryStage": stages[number],
              "chapterRevision": f"draft-character-chapter-{number}-v1",
          }
          for number in (1, 2, 3)
      ],
  }
  ```

  다음을 검증한다.

  - character UID mismatch, chapter UID mismatch, 중복 UID, 누락 slot, number mismatch는 422이고 기존 세 row가 바뀌지 않는다.
  - 성공 시 row를 chapter UID로 매칭해 nullable `chapter_slug`, title, goal, turn_limit, revision, synced_at을 한 transaction에서 갱신한다.
  - 정확히 세 row가 있고 각 row의 title, goal, turn_limit, revision, synced_at이 non-null일 때만 `is_chat_ready`가 true다.
  - slug가 누락되거나 세 chapter에서 중복되어도 sync와 activation이 성공한다.
  - alias slug가 변경된 catalog를 다시 sync하면 같은 chapter UID row의 metadata만 바뀌고 row ID, UID, `chatReady`는 유지된다.

- [ ] **Step 3: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  uv run pytest -q tests/test_character_ledger.py tests/test_character_chapter_api.py tests/test_character_availability.py
  ```

  Expected: slug 기반 fetch와 `chat_character_id` gate 때문에 실패한다.

- [ ] **Step 4: fetch와 parser를 UID 기준으로 구현한다.**

  `ledger._MUTABLE_FIELDS`에서 `chat_character_id`를 제거하고 `verify_chat_slug`를 삭제한다. `fetch_catalog`는 UUID path 한 번만 호출한다. `ParsedChapter`는 `chapter_uid: UUID`, `chapter_slug: str | None`을 가지며 response의 optional `chapterSlug` 문자열을 길이·형식 검증 없이 읽는다.

- [ ] **Step 5: chat-ready helper와 Admin route를 구현한다.**

  helper는 다음 조건을 코드로 표현한다.

  ```python
  def is_chat_ready(chapters: Sequence[CharacterChapter]) -> bool:
      ordered = sorted(chapters, key=lambda row: row.number)
      return (
          [row.number for row in ordered] == [1, 2, 3]
          and all(
              row.title is not None
              and row.goal is not None
              and row.turn_limit is not None
              and row.chat_chapter_revision is not None
              and row.synced_at is not None
              for row in ordered
          )
      )
  ```

  Admin explicit sync와 activation은 `character.character_uid`로 catalog를 fetch하고 UID 검증·slot update·activation을 같은 DB transaction에서 처리한다. `chatCharacterId` 요청 branch는 삭제한다. 응답 serializer는 계산한 `chatReady`를 제공한다.

- [ ] **Step 6: Admin tests를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  uv run pytest -q tests/test_character_ledger.py tests/test_character_chapter_api.py tests/test_character_availability.py
  ```

  Expected: exit 0.

- [ ] **Step 7: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  git add app/services/character/availability.py app/services/character/ledger.py app/services/character/chapter_sync.py app/api/routes/admin.py tests/test_character_ledger.py tests/test_character_chapter_api.py tests/test_character_availability.py
  git commit -m "feat: sync chat catalog and readiness by uid"
  ```

---

### Task 9: api-svc 대화·통화·SSE 위임을 character UID로 전환

**Lane:** API Runtime · **Wave:** 3 · **Depends on:** Task 8과 확정된 chat-svc HTTP spec

**Files:**

- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/character/chat_svc.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/character/relationship.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/character_chat/service.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/conversation/service.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/services/chat_stream/context.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/app/api/routes/conversation_stream.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/services/character_chat/test_send_message.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_chat_stream_ledger.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_conversation_stream_api.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_conversation_stream_concurrency.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_conversation_stream_integration.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/test_opening_stream.py`
- Modify: `/Users/johnhuh619/projects/backend-deprecated/tests/routes/test_conversations_api.py`

**Interfaces:**

- `journey_stage(member_id: int, character_uid: UUID)`
- `active_run(member_id: int, character_uid: UUID)`
- `reset_for_new_call(member_id: int, ledger_character_id: int, character_uid: UUID)`
- `ensure_run(member_id: int, ledger_character_id: int, character_uid: UUID)`
- `ensure_run_for_stream(member_id: int, ledger_character_id: int, character_uid: UUID)`
- `StreamContext.character_uid: UUID`; `chat_character_id` 제거.
- api-svc는 chat-svc에 `X-User-Id: str(member_id)`와 내부 토큰을 계속 보낸다.

- [ ] **Step 1: outbound URL·body 실패 테스트를 작성한다.**

  journey와 session request를 캡처해 다음을 확인한다.

  ```python
  assert journey_request.url.path == (
      "/v1/me/characters/11111111-1111-4111-8111-111111111111/journey"
  )
  assert session_request.url.path == (
      "/v1/me/characters/11111111-1111-4111-8111-111111111111/chapters/"
      "21111111-1111-4111-8111-111111111111/session"
  )
  assert journey_request.headers["X-User-Id"] == str(member_id)
  assert "draft-character" not in str(journey_request.url)
  ```

  chapter UID는 journey 응답의 `chapters[].chapterUid`에서 고르고, `chapterSlug`는 로그·표시 외에 session URL에 사용하지 않는다.

- [ ] **Step 2: readiness와 오류 실패 테스트를 작성한다.**

  - 세 slot이 동기화되지 않은 캐릭터는 기존 로컬 LLM 경로를 사용한다.
  - chat-ready 캐릭터는 일반 대화·통화 reset·SSE opening에서 UUID path를 사용한다.
  - character·chapter slug가 null, 중복 또는 변경된 경우에도 같은 UUID request와 같은 run 선택 결과가 나온다.
  - chat-ready 신규 session 생성의 timeout·5xx는 재시도 가능한 `502`다.
  - chat-svc 404/400에서 slug fallback request를 보내지 않는다.
  - 관계 단계 mirror는 로컬 숫자 character FK를 계속 쓰지만 chat-svc 요청에는 그 숫자를 보내지 않는다.

- [ ] **Step 3: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  uv run pytest -q tests/services/character_chat/test_send_message.py tests/test_chat_stream_ledger.py tests/test_conversation_stream_api.py tests/test_conversation_stream_concurrency.py tests/test_conversation_stream_integration.py tests/test_opening_stream.py tests/routes/test_conversations_api.py
  ```

  Expected: `chat_character_id` gate와 slug URL assertion 때문에 실패한다.

- [ ] **Step 4: chat_svc client를 UUID로 바꾼다.**

  `_open_run`은 journey에서 `AVAILABLE`, `FAILED`, `IN_PROGRESS` chapter를 UID로 고른다. session URL은 `character_uid`와 선택한 `chapter_uid`를 사용한다. `_resets` key는 `(member_id, character_uid)`로 바꾼다. 로컬 affinity 누적에 필요한 `ledger_character_id`는 `_accumulate`에만 전달한다.

- [ ] **Step 5: stream context와 caller를 바꾼다.**

  `resolve_stream_context`는 Character와 chapter relationship을 load하고 `is_chat_ready`를 사용한다. 반환 타입은 다음 shape로 고정한다.

  ```python
  @dataclass(frozen=True, slots=True)
  class StreamContext:
      character_id: int
      character_uid: UUID
      character_handle: str
      chatting_room_id: int
  ```

  `character_id`는 api-svc 로컬 DB FK용이고 `character_uid`만 chat-svc 호출에 전달한다. conversation, character chat, relationship, call reset, SSE route의 call site를 이 규칙으로 바꾼다.

- [ ] **Step 6: 위임 focused test를 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  uv run pytest -q tests/services/character_chat/test_send_message.py tests/test_chat_stream_ledger.py tests/test_conversation_stream_api.py tests/test_conversation_stream_concurrency.py tests/test_conversation_stream_integration.py tests/test_opening_stream.py tests/routes/test_conversations_api.py
  ```

  Expected: exit 0. 전체 api-svc suite는 Task 10 문서 커밋까지 통합한 뒤 Task 13에서 한 번 실행한다.

- [ ] **Step 7: active api-svc source scan을 통과시킨다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  rg -n "chat_character_id|chatCharacterId|chat_chapter_id|chatChapterId" app data/seed/content.json
  ```

  Expected: exit 1. Alembic downgrade와 migration test에서 복원·검증하는 legacy column 문자열은 active source scan 밖에 둔다.

- [ ] **Step 8: task 변경만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  git add app/services/character/chat_svc.py app/services/character/relationship.py app/services/character_chat/service.py app/services/conversation/service.py app/services/chat_stream/context.py app/api/routes/conversation_stream.py tests/services/character_chat/test_send_message.py tests/test_chat_stream_ledger.py tests/test_conversation_stream_api.py tests/test_conversation_stream_concurrency.py tests/test_conversation_stream_integration.py tests/test_opening_stream.py tests/routes/test_conversations_api.py
  git commit -m "feat: delegate chat runtime calls by character uid"
  ```

---

### Task 10: api-svc 온보딩 문서를 UID 위임 흐름으로 갱신

**Lane:** API Docs · **Wave:** 3 · **Depends on:** Task 8

**Files:**

- Modify: `/Users/johnhuh619/projects/backend-deprecated/docs/character-onboarding.md`

**Interfaces:**

- 원장 생성 → 발급 UID 기록 → Quest v4 저작·발행 → UID catalog sync → `chatReady` 확인 → activation 순서.
- `chatCharacterId` patch 단계와 slug 실존 검증 설명 제거.
- api-svc 공개 숫자 `characterId`와 chat-svc `characterUid`의 역할을 분리한다.
- `X-User-Id`는 앱 JWT에서 검증한 member ID를 api-svc가 넣는 사용자 신뢰 헤더이며 토큰 자체가 아니다.

- [ ] **Step 1: api-svc 문서의 구 계약 위치를 확인한다.**

  ```bash
  rg -n "chatCharacterId|chat_character_id|chatChapterId|chat_chapter_id|character-quest-v3|슬러그.*연결|characters/\{slug\}" /Users/johnhuh619/projects/backend-deprecated/docs/character-onboarding.md
  ```

  Expected: 구 계약 문구가 출력된다.

- [ ] **Step 2: api-svc 온보딩 문서를 수정한다.**

  `chat_character_id`를 위임 gate로 설명한 부분을 세 chapter slot 기반 `chat-ready`로 바꾼다. catalog sync가 character UID path를 사용하고 chapter UID 집합을 검증한다는 점을 기록한다. `characterSlug`·`chapterSlug`는 nullable metadata이며 발행, 동기화, readiness, 활성화, 정렬과 검색을 결정하지 않는다고 명시한다.

- [ ] **Step 3: 문서 contract scan을 통과시킨다.**

  ```bash
  rg -n "chatCharacterId|chat_character_id|chatChapterId|chat_chapter_id|character-quest-v3|characters/\{slug\}" /Users/johnhuh619/projects/backend-deprecated/docs/character-onboarding.md
  ```

  Expected: exit 1.

- [ ] **Step 4: api-svc 문서만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/backend-deprecated
  git add docs/character-onboarding.md
  git commit -m "docs: describe uid based chat delegation"
  ```

---

### Task 11: backoffice 계약과 온보딩 절차를 UID 흐름으로 갱신

**Lane:** Backoffice Docs · **Wave:** 1 · **Depends on:** 확정된 design spec

**Files:**

- Modify: `/Users/johnhuh619/projects/backoffice/docs/contracts/character-apis.md`
- Modify: `/Users/johnhuh619/projects/backoffice/docs/runbooks/character-onboarding.md`

**Interfaces:**

- Admin sync는 character UID path로 catalog를 읽고 chapter UID 집합을 검증한다.
- Admin 응답의 `chatReady`는 세 chapter slot의 동기화 상태로 계산한다.
- `characterSlug`·`chapterSlug`는 optional nullable metadata이며 발행, 동기화, `chatReady`, 활성화, 정렬과 검색을 결정하지 않는다.

- [ ] **Step 1: backoffice 문서의 구 계약 위치를 확인한다.**

  ```bash
  rg -n "chatCharacterId|chat_character_id|chatChapterId|chat_chapter_id|character-quest-v3|슬러그.*연결|characters/\{slug\}" /Users/johnhuh619/projects/backoffice/docs/contracts/character-apis.md /Users/johnhuh619/projects/backoffice/docs/runbooks/character-onboarding.md
  ```

  Expected: 구 계약 문구가 출력된다.

- [ ] **Step 2: backoffice API 계약을 수정한다.**

  Admin request/response 표와 JSON 예제에서 `chatCharacterId`를 삭제하고 `chatReady`를 추가한다. chapter의 optional metadata field는 nullable `chapterSlug`로 표기하고 duplicate가 허용된다고 설명한다. catalog 검증 endpoint는 `GET /v1/characters/{characterUid}`로 바꾼다. 422 UID mismatch, 503 catalog unavailable, transaction rollback 규칙을 명시한다.

- [ ] **Step 3: backoffice runbook을 수정한다.**

  Quest 예제를 `character-quest-v4`로 바꾸고 `characterSlug`·`chapterSlug`를 생략 가능한 metadata로 표시한다. slug 연결 PATCH를 삭제하고, sync → `synced == 3`와 `chatReady == true` 확인 → activation 순서로 바꾼다. slug 누락·중복을 고치기 위해 activation을 중단하지 않는다고 명시한다.

- [ ] **Step 4: 문서 contract scan을 통과시킨다.**

  ```bash
  rg -n "chatCharacterId|chat_character_id|chatChapterId|chat_chapter_id|character-quest-v3|characters/\{slug\}" /Users/johnhuh619/projects/backoffice/docs/contracts/character-apis.md /Users/johnhuh619/projects/backoffice/docs/runbooks/character-onboarding.md
  ```

  Expected: exit 1.

- [ ] **Step 5: backoffice 문서만 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/backoffice
  git add docs/contracts/character-apis.md docs/runbooks/character-onboarding.md
  git commit -m "docs: switch character onboarding to uid sync"
  ```

---

### Task 12: 교차 저장소 UID 정합성 gate와 콜드 전환 runbook 완성

**Lane:** Cross-repo Verification · **Wave:** 2 · **Depends on:** Tasks 2, 7

**Files:**

- Create: `/Users/johnhuh619/projects/relationship-quest-chat/scripts/verify_platform_uid_alignment.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/tests/test_platform_uid_alignment.py`
- Create: `/Users/johnhuh619/projects/relationship-quest-chat/docs/runbooks/character-chapter-uid-cutover.md`

**Interfaces:**

- 정합성 script 입력: chat pointer manifest, Quest directory, api-svc seed bundle.
- 검증 대상: 활성 Quest 다섯 개 각각의 character UID가 원장 seed에 존재하고 해당 원장 character의 chapter UID 세 개가 Quest 순서와 정확히 일치한다.
- 원장에만 있고 active Quest가 없는 캐릭터는 허용하지만 chat-ready 대상으로 분류하지 않는다.
- script 실패는 누락 character UID, 누락/추가/순서 불일치 chapter UID, v4가 아닌 active Quest, slug-key active pointer를 각각 구분한다.

- [ ] **Step 1: alignment script 실패 테스트를 작성한다.**

  temporary fixture로 다음 경우를 검증한다.

  - 정상 다섯 Quest와 원장 seed가 exit code 0이다.
  - character UID 하나가 seed에 없으면 non-zero다.
  - chapter UID 하나가 다르거나 순서가 바뀌면 non-zero다.
  - active pointer key가 slug면 non-zero다.
  - active Quest가 v3면 non-zero다.
  - 원장에 extra non-chat character가 있어도 성공한다.

- [ ] **Step 2: 실패를 확인한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  uv run pytest -q tests/test_platform_uid_alignment.py
  ```

  Expected: verifier module 부재로 실패한다.

- [ ] **Step 3: read-only alignment script를 구현한다.**

  script는 세 JSON 입력만 읽고 파일이나 DB를 수정하지 않는다. chat active pointer를 따라 Quest JSON을 읽고 UUID를 `UUID`로 파싱한다. api-svc seed의 `character`와 `character_chapter` row를 `columns`와 `rows`로 결합해 character UID별 ordered chapter UID tuple을 만든다. 결과가 맞으면 다섯 character UID와 각 세 chapter UID를 출력하고 0을 반환한다.

- [ ] **Step 4: 실제 형제 저장소 데이터로 정합성을 검증한다.**

  Run:

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  test "$(git -C "$BACKEND_UID_WORKTREE" branch --show-current)" = "codex/uid-api-ledger"
  uv run python scripts/verify_platform_uid_alignment.py --pointer-manifest data/pointers/content-pointers-v1.json --quest-dir data/quests --platform-seed "$BACKEND_UID_WORKTREE/data/seed/content.json"
  ```

  Expected: `BACKEND_UID_WORKTREE`는 Task 7 커밋이 적용된 절대 경로이고, 다섯 character와 열다섯 chapter UID가 일치한다는 summary와 exit 0이 출력된다.

- [ ] **Step 5: cutover runbook의 필수 사전 gate로 alignment 검사를 기록한다.**

  두 저장소를 함께 checkout한 release 작업공간에서만 Step 4 명령을 실행하도록 runbook에 기록한다. chat-svc 단독 CI와 `scripts/gate_serving.sh`에는 형제 저장소 의존성을 추가하지 않는다.

- [ ] **Step 6: 콜드 전환 runbook을 작성한다.**

  runbook에 다음 순서를 명령과 검증 결과 칸으로 기록한다.

  1. 신규 session·대화와 콘텐츠 promotion 중단.
  2. chat-svc DB 백업 지점과 api-svc DB 백업 지점 기록.
  3. chat-svc 0019 migration 적용으로 runtime 전체 비우기.
  4. Quest v4 및 UID pointer release 발행.
  5. api-svc 040 migration과 코드 배포.
  6. 활성 다섯 캐릭터 chapter sync 실행 후 character UID·chapter UID·`chatReady` 대조.
  7. 실제 `X-User-Id`로 journey 재조회 안정성, 첫 chapter session, message, opening, terminal SSE, finalize, 다음 chapter unlock, 최종 관계 완료 확인.
  8. TTS 요청의 `character_uid` trace와 pin된 `set` 확인.
  9. 검증 통과 뒤 트래픽 재개.

  rollback은 chat runtime 데이터를 복구하지 않고 이전 코드·스키마를 빈 runtime 위에 재구성하거나 수정된 UID 버전을 재배포한다고 명시한다. slug 호환 계층은 rollback 수단으로도 만들지 않는다.

- [ ] **Step 7: alignment gate와 runbook을 커밋한다.**

  ```bash
  cd /Users/johnhuh619/projects/relationship-quest-chat
  git add scripts/verify_platform_uid_alignment.py tests/test_platform_uid_alignment.py docs/runbooks/character-chapter-uid-cutover.md
  git commit -m "ops: gate canonical uid cutover"
  ```

---

### Task 13: 병렬 결과를 통합하고 세 저장소 최종 gate를 통과

**Lane:** Coordinator · **Wave:** 5 · **Depends on:** Tasks 1~12

**Files:**

- No file changes expected. 이 task는 검토된 task 커밋을 통합하고 전체 회귀를 검증하는 barrier다.

**Interfaces:**

- 전체 suite가 Quest v4, UID runtime schema, UID HTTP 계약, api-svc 원장·위임 계약과 문서 계약을 함께 검증한다.
- message, opening, event replay, assessment, finalize, generated opening, voice dispatch 동작은 identity field 외에 변하지 않는다.
- 통합 실패는 coordinator가 임의의 교차 lane 수정으로 덮지 않고 파일을 소유한 task로 돌려보낸다.
- coordinator는 세 integration worktree의 절대 경로를 각각 `RQC_INTEGRATION_WORKTREE`, `API_INTEGRATION_WORKTREE`, `BACKOFFICE_INTEGRATION_WORKTREE`로 설정하고 아래 모든 gate에서 기본 checkout 대신 이 경로를 사용한다.

- [ ] **Step 1: 각 task 산출물과 파일 소유권을 검토한다.**

  coordinator는 Tasks 1~12마다 전달받은 커밋 hash에 `git show --stat`과 base 대비 `git diff --name-only`를 실행하고, 결과를 해당 task의 `Files` 목록과 대조한다. 범위 밖 변경이나 같은 파일을 수정한 두 커밋은 integration branch에 반영하지 않는다.

- [ ] **Step 2: dependency 순서대로 검토 완료 커밋을 통합한다.**

  relationship-quest-chat은 Tasks 1 → 2·3 → 4 → 5 → 6·12, backend-deprecated는 Tasks 7 → 8 → 9·10 순서로 반영한다. backoffice는 Task 11만 반영한다. 같은 barrier 안의 커밋 순서는 파일 소유권이 배타적이므로 의미가 없어야 하며, conflict가 나면 소유권 검토 실패로 처리한다.

- [ ] **Step 3: chat-svc 전체 회귀와 실제 PostgreSQL gate를 실행한다.**

  ```bash
  cd "$RQC_INTEGRATION_WORKTREE"
  uv run pytest -q
  RQC_DATABASE_URL="$RQC_DATABASE_URL" uv run pytest -q -m pg
  uv run alembic heads
  uv run ruff check .
  bash scripts/gate_serving.sh
  ```

  Expected: test·Ruff·serving gate는 exit 0이고 Alembic head는 `0020_uid_runtime_identity` 하나다.

- [ ] **Step 4: chat-svc 활성 source identity scan을 통과시킨다.**

  ```bash
  cd "$RQC_INTEGRATION_WORKTREE"
  rg -n "characterId|chapterId|character_id|chapter_id" src/relationship_quest_chat/adapters/http src/relationship_quest_chat/application src/relationship_quest_chat/ports/chapter_run_repository.py src/relationship_quest_chat/ports/turn_output.py src/relationship_quest_chat/adapters/storage/in_memory.py src/relationship_quest_chat/adapters/storage/postgres
  ```

  Expected: exit 1. legacy parser와 immutable authored JSON은 이 scan 경로 밖에 있다.

- [ ] **Step 5: api-svc 전체 회귀와 migration gate를 실행한다.**

  ```bash
  cd "$API_INTEGRATION_WORKTREE"
  uv run pytest -q
  uv run alembic heads
  rg -n "chat_character_id|chatCharacterId|chat_chapter_id|chatChapterId" app data/seed/content.json docs/character-onboarding.md
  ```

  Expected: pytest exit 0, Alembic head는 `040_character_uid_runtime` 하나이고 active source·문서 scan은 exit 1이다.

- [ ] **Step 6: backoffice 문서 계약과 UID alignment gate를 실행한다.**

  ```bash
  cd "$BACKOFFICE_INTEGRATION_WORKTREE"
  rg -n "chatCharacterId|chat_character_id|chatChapterId|chat_chapter_id|character-quest-v3|characters/\{slug\}" docs/contracts/character-apis.md docs/runbooks/character-onboarding.md

  cd "$RQC_INTEGRATION_WORKTREE"
  uv run python scripts/verify_platform_uid_alignment.py --pointer-manifest data/pointers/content-pointers-v1.json --quest-dir data/quests --platform-seed "$API_INTEGRATION_WORKTREE/data/seed/content.json"
  ```

  Expected: backoffice scan은 exit 1이고 alignment script는 다섯 character와 열다섯 chapter UID 일치를 출력하며 exit 0이다.

- [ ] **Step 7: 최종 diff와 사용자 소유 변경 보존을 확인한다.**

  ```bash
  git -C "$RQC_INTEGRATION_WORKTREE" diff --check
  git -C "$API_INTEGRATION_WORKTREE" diff --check
  git -C "$BACKOFFICE_INTEGRATION_WORKTREE" diff --check
  git -C "$RQC_INTEGRATION_WORKTREE" status --short
  git -C "$API_INTEGRATION_WORKTREE" status --short
  git -C "$BACKOFFICE_INTEGRATION_WORKTREE" status --short
  ```

  Expected: 새 whitespace 오류나 미커밋 integration 수정이 없고, 실행 전부터 있던 사용자 소유 변경은 그대로 보존되며 stage되지 않았다. 실패 수정이 필요하면 파일 소유 task의 focused test부터 다시 실행해 새 검토 커밋을 만든 뒤 해당 저장소의 전체 gate를 반복한다.

---

## Completion Checklist

- [ ] Quest v4 active pointer 다섯 개가 character UID key를 사용한다.
- [ ] chat-svc runtime DB, repository, cache, journey, session, carryover, run DTO가 UUID를 사용한다.
- [ ] active chat-svc API가 slug 또는 정체성 의미의 `characterId`·`chapterId`를 받거나 반환하지 않는다.
- [ ] 같은 UID의 slug 누락·중복·변경 테스트가 발행 가능 여부, catalog 순서, prompt, 기존 사용자 journey와 관계 상태를 보존한다.
- [ ] api-svc active code와 Admin DTO에서 `chat_character_id`·`chatCharacterId`가 제거됐다.
- [ ] Quest parser, pack validator, api-svc DB와 `chatReady` 계산에 slug 필수·유일성 조건이 없다.
- [ ] api-svc가 character UID로 catalog·journey·session을 호출하고 세 synchronized slot으로 `chatReady`를 계산한다.
- [ ] Admin UID mismatch는 422와 transaction rollback, catalog unavailable은 503, 신규 session upstream failure는 retryable 502다.
- [ ] `X-User-Id`는 앱 token에서 검증된 member ID를 전달하는 헤더로 유지되며 token 자체로 취급되지 않는다.
- [ ] TTS는 `character_uid` trace와 기존 `set` voice 선택을 함께 보낸다.
- [ ] chat-svc 전체·PostgreSQL suite, api-svc 전체·migration suite, UID alignment gate가 통과한다.
- [ ] 실제 원격 truncate·발행·배포 전 별도 사용자 승인을 받는다.
