# Content Locale Redesign Implementation Plan

> **For agentic workers:** 이 계획은 `superpowers:executing-plans`로 순서대로 구현하는 방식을 권장한다. 독립 작업(Task 6·7)을 위임할 때는 `superpowers:subagent-driven-development`를 적용한다. 체크박스는 실행·검증 완료 시에만 변경한다.

**Goal:** 유저가 고른 콘텐츠 언어(`ko`·`en`·`ja`)에 따라 같은 `chapterUid`의 언어별 프롬프트 트리를 한 릴리스 안에서 발행·로드하고, ko 서빙 wire는 바꾸지 않는다.

**Architecture:** pointer manifest를 `(kind, key, locale)` v2로 확장하고 compiler가 manifest에 있는 locale마다 quest→chapter→persona→profile→bundle→frame 트리를 따로 해석해 챕터×locale membership을 만든다. publish에 구조 동일성 게이트를 더해 locale 변형 간 `runtime`·speech level·rule set이 같음을 강제한다. 캐릭터 membership은 0026으로 확장하며 run 생성·HTTP·DB(0025)는 09-19 M1 배선을 그대로 쓰고, 카탈로그가 캐릭터별 `availableLocales`를 노출한다. speech level enum 중립화는 독립 릴리스다.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy / PostgreSQL(disposable `rqc_test_*`), pytest, `uv`, `scripts/gate_all.sh`·`scripts/gate_postgres.sh`, `scripts/freeze_served_wire.py`.

**Spec:** [콘텐츠 언어 재설계](../specs/2026-09-21-content-locale-redesign-design.md). 선행 배선은 [2026-09-19 locale 배선](../specs/2026-09-19-content-locale-wiring-design.md) §3.

상태: 2026-09-22 chat-svc Task 1~7·2b 구현·검토 완료. 실행 결과는 아래 표가 정본이며, 본문의 Step 목록은 최초 실행 절차 기록이다. 스펙 §7의 미결 (2) 추천 답변 locale 편입은 이 계획에 넣지 않는다. 미결 (3)은 enum 중립화를 **독립 Task 6**으로 두어 어느 순서로도 실행할 수 있게 했다.

## 실행 결과

| 작업 | 결과 |
|---|---|
| Task 1·2 | v1 호환·v2 pointer·언어별 컴파일을 구현했다. |
| Task 2b·3 | migration 0026과 캐릭터·챕터 locale 완전성·구조 동일성·별도 자산 검사를 구현했다. |
| Task 4 | `availableLocales`를 제공하고 언어별 persona·chapter 조회를 수정했다. |
| Task 5 | 이서연 4챕터 영어 팩을 등록했고 실제 DB 발행·검증·HTTP 생성·재수화를 검증했다. |
| Task 6 | ko·en 말투 식별자를 신규 revision으로 중립화했다. 과거 20챕터 wire와 현재 ko assessor 입력은 보존했다. |
| Task 7 | `ja` 토큰을 허용하며 미제공 콘텐츠는 409로 거절한다. 일본어 자산은 후속이다. |

최종 검증: `scripts/gate_all.sh`는 ruff·canary 43개·일반 3,657개 통과(선택 실행 3개 skip),
PostgreSQL 게이트는 608개 통과·skip 0개이며 disposable DB 삭제까지 확인했다.
최종 리뷰에서 발견한 누락 revision·빈 locale 재발급 오류도 회귀 테스트로 닫았다.

앱 설정 UI·api-svc 사용자 설정 저장은 이 저장소의 구현 범위 밖이다. 운영 발행과 추가 commit/push는 수행하지 않았다.

## Global Constraints

- `SUPPORTED_CONTENT_LOCALES`는 `("ko", "en", "ja")`, `DEFAULT_CONTENT_LOCALE`은 `"ko"`. 토큰 문법 `^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$`. migration은 Task 2b의 `0027_release_character_locale` 하나뿐(2026-09-22 ruling으로 추가).
- ko 서빙 wire 불변: Task 6 외 모든 Task에서 `uv run python scripts/freeze_served_wire.py` 재생성 diff가 없어야 한다. Task 6만 fingerprint 변경을 기록한다.
- versioned asset(quest·chapter·persona·profile·bundle·frame·model config·rule set) 제자리 수정 금지. 새 revision + `uv run python -m scripts.db_ops.content_release bump`.
- revision 이름 규약: `ko`는 무접미(기존 그대로), 다른 언어는 `<base>-<locale>-v<N>`/`-r<N>`(예 `lee-seoyeon-quest-en-v1`, `split-frame-r5-ja-v1`). 언어 종속 자산 payload에 `"locale"` 필드를 넣고 payload hash에 포함한다. ko 자산에는 `locale` 필드를 **추가하지 않는다**(hash 불변). 부재 = `ko`.
- 폴백 없음: 요청 locale 콘텐츠가 없으면 `409 LOCALE_NOT_AVAILABLE`. 조용히 `ko`로 떨어지지 않는다.
- assessor `assessment` 블록은 손대지 않는다. locale frame은 이 블록을 byte-identical하게 복사한다.
- 관계 원장·carryover·챕터 진행도 키에 locale을 넣지 않는다.
- PostgreSQL 테스트는 게이트가 만드는 disposable DB에서만. commit·push는 이 계획에 포함하지 않는다. 기존 미커밋 M1 변경을 보존한다.
- 문서는 한국어 산문 + English identifier.

## Review Focus

1. **v1 manifest를 읽는 기존 경로.** `content-pointers-v1.json`이 그대로 있을 때 loader·`FileContentSource`·compiler가 이전과 같은 membership(전부 `ko`)과 같은 hash를 내는지 — Task 1·2가 served-wire fixture로 고정한다.
2. **한 캐릭터만 `ja`를 가진 릴리스.** 다른 캐릭터가 `ko`만 있어도 publish가 통과하고, `ja` run 생성은 그 캐릭터에만 성공하는지 — Task 3·4.
3. **locale 변형의 `runtime` 불일치.** `ja` chapter definition의 `targetStage`나 affinity 목표가 `ko`와 다르면 publish가 거절하는지 — Task 3.
4. **`ko` revision을 `ja`로 가리키는 manifest.** `ja` 항목이 ko 자산 revision을 그대로 가리키면(콘텐츠 없이 스탬프) 거절하는지 — Task 3.
5. **legacy speech level 토큰.** 은퇴한 옛 revision 파일(`POLITE_KOREAN`)이 `data/`에 남아 있어도 loader가 깨지지 않고, 새 revision은 중립 토큰만 쓰는지 — Task 6.

## 작업 경계와 실행 순서

경로는 저장소 루트 기준. 각 Task는 실패하는 테스트 → 최소 구현 → 통과 → `scripts/gate_all.sh` 순서다.

```text
1. pointer manifest v2 로더·소스
   → 2. compiler: locale별 트리 해석 (ko wire 불변 증명)
   → 3. publish 게이트: 구조 동일성·콘텐츠 존재·CLI
   → 4. 카탈로그 availableLocales + 내부 API 문서
   → 5. en 자산 revision화·발행 dry-run (배선 실전 검증)
   → 7. ja 토큰·문서 마감
6. speech level enum 중립화 — 독립. 1~5 전후 어디서나 가능, 단독 릴리스 권장
```

---

## Task 1: pointer manifest v2 — `(kind, key, locale)` 로더와 콘텐츠 소스

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/loader.py` (`LoadedTree.pointers`, `_load_pointer_manifest`, `LoadedTreeContentSource.list_pointers`)
- Modify: `src/relationship_quest_chat/adapters/content/file_source.py:82-105` (`list_pointers`)
- Modify: `src/relationship_quest_chat/ports/content_registry.py:51` (`list_pointers(kind, *, locale)` 프로토콜 시그니처)
- Modify: `src/relationship_quest_chat/domain/content/resolvers.py:225`, `character_pack.py:223,258` (호출부에 `locale` 전달)
- Modify: `src/relationship_quest_chat/content_cli/bump.py:75-91` (`_active_quest_pointers`가 v1·v2 모두 읽고 `ko`만 고름)
- Test: `tests/content_cli/test_loader.py` (기존 파일이 있으면 거기에), `tests/adapters/content/test_file_source.py`

**Interfaces:**
- Produces: `LoadedTree.pointers: tuple[tuple[str, str, str, str], ...]` = `(kind, key, locale, revision)`. `LoadedTree.locales -> tuple[str, ...]` (manifest에 등장하는 locale 정렬 집합). `ContentSource.list_pointers(kind: str, *, locale: str = DEFAULT_CONTENT_LOCALE) -> tuple[tuple[str, str], ...]`.
- manifest v2 스키마: `{"schemaVersion": "content-pointer-manifest-v2", "pointers": [{"kind", "key", "locale", "state", "revision"}]}`. `locale`은 pointer kind 항목에 필수. v1 파일은 모든 항목을 `locale="ko"`로 읽는다. 중복 판정 키는 `(kind, key, locale)`.

- **Step 1: 실패 테스트 — v1 manifest는 전부 ko로 읽힌다**

```python
def test_v1_manifest_reads_as_ko(tmp_data_dir_with_v1_manifest):
    tree = load_data_tree(tmp_data_dir_with_v1_manifest)
    assert tree.locales == ("ko",)
    assert all(locale == "ko" for _, _, locale, _ in tree.pointers)
```

- **Step 2: 실패 테스트 — v2 manifest는 같은 key를 locale별로 허용하고 locale 누락·중복은 거절**

```python
def test_v2_manifest_same_key_two_locales(tmp_data_dir):
    write_manifest_v2(tmp_data_dir, [
        {"kind": "quest", "key": CHAR_UID, "locale": "ko", "state": "ACTIVE", "revision": "x-quest-v9"},
        {"kind": "quest", "key": CHAR_UID, "locale": "ja", "state": "ACTIVE", "revision": "x-quest-ja-v1"},
    ])
    tree = load_data_tree(tmp_data_dir)
    assert tree.locales == ("ja", "ko")

def test_v2_manifest_rejects_missing_locale(tmp_data_dir): ...  # ContentLoadError
def test_v2_manifest_rejects_duplicate_kind_key_locale(tmp_data_dir): ...  # ContentLoadError
def test_v2_manifest_rejects_unsupported_locale_token(tmp_data_dir): ...  # "xx-INVALID!" → ContentLoadError
```

- **Step 3: 실패 테스트 — `FileContentSource.list_pointers(kind, locale=)`가 locale로 거른다**
- **Step 4: 실행해 실패 확인**: `uv run pytest tests/content_cli/test_loader.py tests/adapters/content/test_file_source.py -v`
- **Step 5: 구현** — `_load_pointer_manifest`가 `schemaVersion`에 따라 v1/v2 분기, v1은 `locale="ko"` 보충. 항목 필드 집합 검사(v2는 `{"kind","key","locale","state","revision"}`). locale 토큰은 `aggregates.py`의 문법 정규식으로 검사(상수를 `LOCALE_TOKEN_PATTERN`으로 노출). `LoadedTreeContentSource.list_pointers`·`FileContentSource.list_pointers`에 `locale` 키워드 추가, 기본 `ko`. manifest 없는 디렉터리 스캔 경로는 `ko`로 스탬프.
- **Step 6: 호출부 갱신** — `resolvers.py`·`character_pack.py`·`bump.py`는 이번 Task에서 `locale="ko"` 명시 전달만 한다(동작 불변).
- **Step 7: 통과 확인 + `scripts/gate_all.sh`** — served-wire diff 없음 확인.

---

## Task 2: compiler — manifest의 locale마다 트리를 해석한다

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/compiler.py:44-200` (`AggregateCompiler.compile`, `_compile_validated`)
- Modify: `src/relationship_quest_chat/content_cli/publish.py:76-81,155-157,341-343` (`_compile` 호출)
- Modify: `src/relationship_quest_chat/domain/content/aggregates.py:31` (`SUPPORTED_CONTENT_LOCALES`에 `"ja"` 추가는 Task 7에서; 여기서는 `LOCALE_TOKEN_PATTERN` 노출만)
- Test: `tests/content_cli/test_compiler.py`, `tests/support/served_wire.py` 기반 기존 fingerprint 테스트

**Interfaces:**
- Consumes: Task 1의 `LoadedTree.locales`, `list_pointers(kind, locale=)`.
- Produces: `AggregateCompiler.compile(tree, model_configs) -> CompiledRelease` — `locale` 인자 **제거**. 결과 `memberships`에 챕터×locale `CompiledReleaseChapter(locale=...)`가 manifest의 모든 locale만큼 들어간다. 캐릭터 membership(`CompiledReleaseCharacter`)도 Task 2b에서 locale별로 생성한다. `CompiledRelease.locales_by_character() -> dict[UUID, tuple[str, ...]]` 헬퍼.
- 언어 중립 자산(model config·rule set)은 locale 루프 밖에서 한 번 해석한다. `generation_by_revision`은 locale이 달라도 같은 frame·bundle·model config revision이면 같은 profile을 공유한다.

- **Step 1: 실패 테스트 — ko-only 트리의 compile 결과 hash가 이전과 같다**

기존 served-wire fixture(`tests/fixtures/prompt_hashes/served-wire.json`)를 그대로 쓰는 테스트가 있으면 재사용. 없으면:

```python
def test_ko_only_compile_matches_frozen_wire(data_dir):
    release = AggregateCompiler(data_dir).compile(load_data_tree(data_dir), DEFAULT_MODEL_CONFIGS)
    assert {m.locale for m in release.memberships if isinstance(m, CompiledReleaseChapter)} == {"ko"}
    assert release.fingerprint == FROZEN_FINGERPRINT  # 현행 pin 0a727224…a031
```

- **Step 2: 실패 테스트 — 두 locale quest pointer가 있으면 챕터당 membership이 두 개, chapterUid는 공유**

```python
def test_two_locales_share_chapter_uid_and_diverge_revisions(fixture_tree_ko_ja):
    release = compiler.compile(fixture_tree_ko_ja, configs)
    by_chapter = group_by_chapter_uid(release.memberships)
    for chapter_uid, items in by_chapter.items():
        assert sorted(i.locale for i in items) == ["ja", "ko"]
        ko, ja = ...
        assert ko.chapter_revision != ja.chapter_revision
        assert ko.number == ja.number
```

- **Step 3: 실패 테스트 — 챕터 소유자 검사(`chapter owner changed`)는 locale 간에도 적용된다**
- **Step 4: 실행해 실패 확인**: `uv run pytest tests/content_cli/test_compiler.py -v`
- **Step 5: 구현** — `_compile_validated`를 `for locale in tree.locales:` 루프로 감싸고 `source.list_pointers("quest", locale=locale)`로 quest를 고른다. `seen_chapters` 소유자 맵은 루프 바깥에 두어 locale 간 소유자 일치를 강제. `_generation_profile`은 revision 키로 dedupe(기존 `setdefault`). `publish.py`의 `_compile(data_dir, model_configs, locale)`에서 locale 인자를 빼고 호출부 정리.
- **Step 6: 캐시 키 점검** — `application/pipeline_cache.py`·`compiled_repository.py`의 키가 chapter revision·generation profile revision으로 이미 locale마다 달라지는지 확인하고, run의 `locale`이 키에 직접 들어야 하는 경로(`run_content` 결과 캐시 등)가 있으면 `(release_id, character_uid, chapter_uid, locale)`로 바꾼다. 테스트: 같은 chapter_uid의 ko·ja `run_content`가 서로 다른 bundle을 돌려준다.
- **Step 7: 통과 확인 + `scripts/gate_all.sh` + `uv run python scripts/freeze_served_wire.py` diff 없음.**

---

## Task 2b (추가, 2026-09-22 ruling): 캐릭터 membership에 locale 축 — migration `0027_release_character_locale`

배경: Task 2 실측에서 persona·name·tagline이 `character_versions` payload에 있고 `release_characters`에 locale 축이 없어, `en` run이 ko persona를 읽는 것이 드러났다. persona를 챕터/generation profile payload로 옮기면 ko hash가 바뀌어 불변 조건을 깨므로, 0025가 챕터에 한 것과 동형으로 캐릭터 membership에 locale을 준다. 스펙 §4.2-6 "새 migration 없음"은 이 Task로 뒤집는다(ledger ruling).

**Files:**
- Create: `migrations/versions/0027_release_character_locale.py` (down_revision `0025_release_chapter_locale`)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/content_schema.py:159-200` (`release_characters`: `locale` 컬럼 + check, PK → `(release_id, character_uid, locale)`, 새 unique `uq_release_characters_locale_snapshot (release_id, character_uid, locale, character_version_id)`; 기존 3컬럼 unique 유지)
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py:135-145` (`fk_run_content_snapshots_character_membership` → locale 포함 4컬럼, `use_alter`)
- Modify: `src/relationship_quest_chat/domain/content/aggregates.py` (`CompiledReleaseCharacter.locale`, `material()`에 포함 여부는 **manifest_hash 불변**을 위해 ko는 기존과 같은 material을 내야 함 — locale이 `ko`일 때 material 불변, 아닐 때만 추가하는 방식은 금지; 대신 manifest_material 계산에서 locale을 membership 정렬 키로만 쓰고 material 리스트는 바꾸지 않는다. 구현자가 fingerprint 불변을 테스트로 증명한다)
- Modify: `src/relationship_quest_chat/content_cli/compiler.py` (캐릭터 버전·membership을 locale마다 생성; `release.characters` 키 `(character_uid, locale)`; `locales_by_character()`는 캐릭터 membership 기준으로)
- Modify: `src/relationship_quest_chat/content_cli/publish.py` (release_characters insert/verify에 locale)
- Modify: `src/relationship_quest_chat/adapters/content/aggregate_repository.py`, `compiled_repository.py`, `adapters/storage/in_memory.py`, `application/run_support.py`·`run_handle.py`·`journey.py` (run 생성 시 캐릭터 membership 조회에 locale; 스냅샷에 locale 포함)
- Modify: `tests/support/postgres.py::bridge_locale_axis` (0026 DDL도 브리지 쌍에 추가), `scripts/db_ops/canary_reset.py:38` (`EXPECTED_MIGRATION_REVISION`), 문서의 head 언급(`AGENTS.md`·`CLAUDE.md`·`docs/agents/current-state.md`·runbook 2종)
- Test: `tests/content_cli/test_content_locale.py`, PG 마커 테스트(`tests/integration/…`)

**Interfaces:**
- Produces: `CompiledReleaseCharacter(character_uid, character_revision, display_order, locale)`; `release_characters.locale`; run 스냅샷이 `(release_id, character_uid, locale, character_version_id)`를 pin. 카탈로그 list는 locale당 한 행이 아니라 캐릭터당 한 행(Task 4에서 ko 행을 기본 표시로, `availableLocales` 집계).

- **Step 1: 실패 테스트 — ko+en 트리 compile 시 캐릭터 membership이 locale마다 하나, persona revision이 다름**
- **Step 2: 실패 테스트 — ko-only compile의 fingerprint·manifest_hash가 pin과 같다**
- **Step 3: 실패 테스트(PG) — `POST /v1/runs {locale:"en"}` 후 run_content의 persona가 en revision**
- **Step 4: migration 작성** — 0025와 같은 형식(문서 docstring, server_default 'ko', check, PK 재건, FK drop→add 순서, downgrade는 ko-only 가정 명시).
- **Step 5: 구현 + 브리지 + canary head 갱신** → **Step 6: `scripts/gate_all.sh` + `scripts/gate_postgres.sh` GREEN, `freeze_served_wire.py` diff 없음.**

---

## Task 3: publish 게이트 — 구조 동일성·콘텐츠 존재·CLI

**Files:**
- Modify: `src/relationship_quest_chat/content_cli/publish.py:109-175` (`locale_incomplete_characters` 유지, `_locale_content_signature` 교체, 새 `structural_mismatch_chapters`)
- Modify: `scripts/db_ops/content_release.py:55-70,280-320` (`publish`는 manifest의 모든 locale을 한 릴리스로; `--locale`은 `verify` 필터로만)
- Test: `tests/content_cli/test_publish_gates.py`

**Interfaces:**
- Produces: `structural_mismatch_chapters(release: CompiledRelease, definitions) -> list[StructuralMismatch]` — `(character_uid, chapter_uid, field, locales)`. 비교 대상(스펙 §4.2-3): chapter payload `runtime` 블록 전체(canonical JSON 동등), quest의 챕터 순서·`chapterId` 집합, profile의 `speechLevel`·`enabledLoopRefs`·`appliesToStage`, generation profile이 참조하는 model config·rule set revision, frame의 `assessment` 블록(byte-identical).
- 콘텐츠 존재 게이트 재정의: 비-ko locale의 각 챕터 membership에 대해 `chapter_revision`·persona·profile·bundle·frame revision 중 하나라도 ko membership과 **같으면** 거절("ko revision을 ${locale}로 스탬프"). 기존 signature 비교(`_locale_content_signature`)는 삭제.
- CLI: `content_release publish`는 `--locale` 없이 manifest 전체를 발행. `content_release verify --locale ja`는 해당 locale membership만 대조. `bump`는 v2 manifest의 다른 locale 항목을 보존해야 한다. 언어별 새 체인도 AGENTS.md의 재발급 규칙을 따른다.

- **Step 1: 실패 테스트 — `runtime` 블록이 다르면 거절**

```python
def test_publish_rejects_runtime_mismatch(tree_ko_ja_with_ja_target_stage_changed):
    with pytest.raises(ContentPublishError, match="structural mismatch .* runtime"):
        publish_release(data_dir, engine, model_configs)
```

- **Step 2: 실패 테스트 — `ja` 항목이 ko revision을 그대로 가리키면 거절**
- **Step 3: 실패 테스트 — 한 캐릭터만 `ja`를 가진 트리는 통과하고 `release_chapters`에 그 캐릭터만 `ja` 행이 생긴다** (PG 마커 `@pytest.mark.pg`)
- **Step 4: 실패 테스트 — 완전성 게이트: 한 캐릭터의 FREE_CHAT만 `ja`가 없으면 거절** (기존 `locale_incomplete_characters` 테스트가 있으면 v2 트리 fixture로 확장)
- **Step 5: 실행해 실패 확인**
- **Step 6: 구현** — 게이트 3종을 `publish_release` 앞단에서 순서대로(완전성 → 존재 → 구조) 실행. 오류 메시지는 캐릭터 slug·chapter slug·필드명을 포함.
- **Step 7: CLI 갱신 + `scripts/gate_postgres.sh`** — disposable DB에서 publish/verify 레인 GREEN.

---

## Task 4: 카탈로그 `availableLocales`와 내부 API 문서

**Files:**
- Modify: `src/relationship_quest_chat/ports/content_repository.py` (`CatalogCharacter`·`CharacterDetail`에 `available_locales: tuple[str, ...]`)
- Modify: `src/relationship_quest_chat/adapters/content/compiled_repository.py:142`, `aggregate_repository.py:187`, `adapters/storage/in_memory.py` (membership에서 집계)
- Modify: `src/relationship_quest_chat/application/catalog.py:13-60` (`availableLocales` 직렬화)
- Modify: `docs/deployment/chat-svc-internal-api.md` (카탈로그 응답 예시·`locale` 절에 `ja` 추가)
- Test: `tests/application/test_catalog.py`, `tests/adapters/http/test_catalog_routes.py`

**Interfaces:**
- Produces: `GET /v1/characters` `items[].availableLocales`, `GET /v1/characters/{characterUid}` `availableLocales` — 정렬된 문자열 배열, 최소 `["ko"]`. 집계 규칙: 그 캐릭터의 챕터 membership locale 집합(완전성 게이트로 챕터 간 동일하므로 아무 챕터의 집합과 같다).

- **Step 1: 실패 테스트 — ko-only 릴리스는 `["ko"]`, ko+ja 캐릭터는 `["ja","ko"]`, 다른 캐릭터는 `["ko"]`**
- **Step 2: 실패 테스트 — HTTP 카탈로그 응답에 필드가 있고 ko-only 응답의 다른 필드는 불변**
- **Step 3: 실행해 실패 확인** → **Step 4: 구현(세 repository 모두)** → **Step 5: 통과 + `scripts/gate_all.sh`**
- **Step 6: 문서** — `chat-svc-internal-api.md`의 카탈로그 절과 `locale` 계약 절 갱신(`ko | en | ja`, `availableLocales`, 폴백 없음 재확인).

---

## Task 5: `en` 자산 revision화와 발행 dry-run

**Files:**
- Create: `data/quests/<char>-quest-en-v1.json`, `data/chapter_definitions/<char>-<chapter>-en-v1.json`, `data/personas/<char>-en-r1.json`, `data/relationship_profiles/<char>-<chapter>-en-r1.json`, `data/split_prompt_bundles/<char>-<chapter>-en-r1.json`, `data/prompt_frames/split-frame-r5-en-v2.json` — 출처는 `_workspace/en-live`(미추적)와 기존 `split-frame-r5-en-v1.json`
- Modify: `data/pointers/content-pointers-v1.json` → **새 파일** `data/pointers/content-pointers-v2.json`로 교체(v1은 삭제; loader가 v2를 읽음). 한 캐릭터(EN 실험이 끝난 캐릭터, `_workspace/en-live/live-gate-results.json` 기준)만 `en` 항목 추가.
- Modify: `docs/content/prompt-authoring-guide.md` (언어별 revision 규약, `locale` 필드, `assessment` 복사 규칙, 구조 동일성 체크리스트)
- Test: `tests/domain/content/test_en_character_pack.py` (구조 동일성·완전성 게이트가 실제 데이터로 통과)

**Interfaces:**
- Consumes: Task 1~4 전부.
- 자산 규약: 언어 종속 payload에 `"locale": "en"`; frame의 `assessment`는 활성 ko frame(현재 v31; 실제 pointer 체인으로 확인)의 블록을 그대로 복사; `speechLevelBlocks` 키는 Task 6 이전이면 `POLITE_KOREAN`/`CASUAL_KOREAN`/`FLEXIBLE` 그대로(슬롯 이름), 이후면 중립 토큰; 각 언어 frame `writer`에 "상대가 다른 언어로 말해도 이 언어로 답한다" 한 줄.

- **Step 1: 실패 테스트 — `data/` 실제 트리 compile 시 해당 캐릭터의 챕터마다 `en` membership이 있고 나머지 캐릭터는 ko-only**
- **Step 2: 자산 저작·배치** — 위 규약대로. `chapterUid`·`characterUid`는 ko와 동일 값.
- **Step 3: 통과 확인** + `scripts/gate_all.sh` + `freeze_served_wire.py` diff 없음(ko 자산은 손대지 않았으므로).
- **Step 4: `scripts/gate_postgres.sh`** — disposable DB에서 publish → `verify --locale en` → `POST /v1/runs {locale: "en"}` 성공, 다른 캐릭터로 `en` 요청은 `409 LOCALE_NOT_AVAILABLE` (기존 HTTP 테스트에 케이스 추가).
- **Step 5: 문서** — 저작 가이드 갱신.

---

## Task 6 (독립): speech level enum 중립화

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/models.py:40-43` (`SpeechLevel.POLITE`·`CASUAL`·`FLEXIBLE` + legacy alias 파싱)
- Modify: `src/relationship_quest_chat/domain/prompting/frame.py:76` (`SPEECH_LEVEL_BLOCK_KEYS`), `:318-330` (`speech_level_block` 조회가 legacy 키를 canonical로 정규화)
- Modify: `src/relationship_quest_chat/domain/prompting/relationship_profiles.py:131` (파싱은 alias 허용)
- Modify: `src/relationship_quest_chat/content_cli/bump.py` (bump가 새 profile·frame revision을 쓸 때 canonical 토큰으로 emit)
- Modify: `scripts/capacity/fake_provider.py`, `tests/support/served_wire.py`, 관련 테스트 6개 파일(위 `rg` 결과)
- Data: 활성 profile·frame 새 revision(`content_release bump`) — 은퇴 revision 파일 97개는 **손대지 않는다**
- Test: `tests/domain/prompting/test_models.py`, `tests/domain/prompting/test_frame.py`, `tests/domain/relationship/test_profiles.py`

**Interfaces:**
- Produces: `SpeechLevel.POLITE = "POLITE"`, `SpeechLevel.CASUAL = "CASUAL"`, `SpeechLevel.FLEXIBLE`. `SpeechLevel("POLITE_KOREAN")`은 legacy spelling을 유지한다(과거 snapshot의 프롬프트 보존). 새 revision만 canonical 값으로 직렬화한다. 의미 비교에는 별도 canonical 변환을 사용한다. frame `speechLevelBlocks`는 canonical 키 집합 **또는** legacy 키 집합 중 하나를 온전히 가져야 하며 섞이면 거절.
- 프롬프트 텍스트 영향: frame `normalTurnBlock` 등 본문에 `CASUAL_KOREAN`·`POLITE_KOREAN` 문자열이 박혀 있다(v9 예시). 새 ko frame revision에서 이 문구를 중립 토큰으로 바꾸므로 **ko 서빙 wire가 바뀐다**. 이것이 이 Task를 단독 릴리스로 두는 이유다.

- **Step 1: 실패 테스트 — legacy 토큰은 원래 `.value`를 보존하고 새 토큰은 canonical로 읽는다**
- **Step 2: 실패 테스트 — frame 블록 키 legacy/canonical 혼합 거절, 각각 단독은 허용**
- **Step 3: 실패 테스트 — 은퇴 revision(legacy 토큰)이 있는 `data/` 전체 로드가 성공하고, 기존 pinned revision의 실제 렌더링 hash가 변경 전과 같다**
- **Step 4: 실행해 실패 확인** → **Step 5: 구현**
- **Step 6: 활성 profile·frame 재발급** — `uv run python -m scripts.db_ops.content_release bump`로 실제 활성 revision 다음 번호를 발급한다. 새 파일은 canonical 토큰만. 본문 문구(`normalTurnBlock` 등)의 토큰 언급도 교체.
- **Step 7: `uv run python scripts/freeze_served_wire.py` 재생성** — diff를 이 Task 산출물로 기록. `docs/agents/current-state.md`의 fingerprint pin 갱신.
- **Step 8: `scripts/gate_all.sh` + `scripts/gate_postgres.sh` GREEN.** eval-svc에서 ko 골든 회귀 없음 확인은 발행 전 권장(스펙 §7-1의 후속 검증과 별개로, 문구 교체가 writer 출력에 주는 영향 확인).

---

## Task 7: `ja` 토큰과 문서 마감

**Files:**
- Modify: `src/relationship_quest_chat/domain/content/aggregates.py:31` (`("ko", "en", "ja")`)
- Modify: `docs/agents/current-state.md` (locale 절: manifest v2, 게이트 3종, availableLocales, 발행 절차)
- Modify: `docs/deployment/chat-svc-internal-api.md` (`locale` 허용 집합)
- Modify: `docs/superpowers/specs/README.md` (09-21 항목 `held` → `implemented`)
- Modify: `CLAUDE.md`·`AGENTS.md` "지키는 규칙"에 언어별 revision 규약 한 줄
- Test: 기존 `_resolve_locale` HTTP 테스트에 `ja` 허용·`409` 케이스 추가

- **Step 1: 실패 테스트 — `POST /v1/runs {locale: "ja"}`가 `400`이 아니라 `409 LOCALE_NOT_AVAILABLE`**
- **Step 2: 구현(상수 한 줄)** → **Step 3: 통과 + `scripts/gate_all.sh`**
- **Step 4: 문서 4종 갱신.** `current-state.md`에 함정 추가: "manifest v1을 되살리면 로더가 ko로만 읽는다", "ko 자산에 `locale` 필드를 넣으면 hash가 바뀐다".

---

## 완료 기준

- Task 1~5·7: `scripts/gate_all.sh`·`scripts/gate_postgres.sh` GREEN, `freeze_served_wire.py` diff 없음.
- Task 6: 두 게이트 GREEN, fingerprint 변경이 `current-state.md`와 served-wire fixture에 기록됨.
- disposable DB에서 `en` run 생성 성공, 비발행 캐릭터 `en`·모든 캐릭터 `ja` 요청은 `409`.
- 스펙 README의 09-21 항목이 `implemented`로 바뀌고 미결 (2)만 open으로 남는다.

## Main Integration — 2026-09-22

main의 추천 답변 역할과 세 번째 코믹 답변 정책을 보존했다. main에 발행된 동명 revision은 원문을 유지하고 bump으로 한국어 frame v34 및 영어 frame en-v6 체인을 새 발행했다. 영어에도 같은 모델·응답 계약의 영어 추천 답변 지시문을 저작했다. locale character migration은 기존 0026_reply_suggestions 다음 0027_release_character_locale로 옮겼다.
