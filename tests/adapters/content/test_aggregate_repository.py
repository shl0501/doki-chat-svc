from __future__ import annotations

import base64
import json
import pickle
from dataclasses import dataclass, replace
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.aggregate_repository import (
    CHARACTER_DETAIL_QUERY,
    LIST_CHARACTERS_QUERY,
    RUN_MEMBERSHIP_QUERY,
    PostgresContentRepository,
)
from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
    _encode_cursor,
)
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    character_versions,
    release_characters,
)
from relationship_quest_chat.application.errors import (
    ChapterNotFound,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    InvalidPagination,
    LocaleNotAvailable,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content.aggregates import (
    AggregateVersionRef,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
)
from relationship_quest_chat.ports.content_repository import ContentRepository
from tests.support.active_content import active_chapter_revisions
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.content_tree import (
    LOCALE_FIXTURE_PERSONA_REVISION,
    build_multi_locale_tree,
)
from tests.support.paths import DATA_DIR
from tests.support.pointer_manifest import load_ko_tree

DATA = DATA_DIR
FIRST_CHARACTER_UID = ACTIVE_CHARACTER_UID
FIRST_CHAPTER_UID = ACTIVE_CH1_UID


@pytest.fixture(scope="module")
def compiled() -> CompiledRelease:
    return AggregateCompiler(DATA).compile(
        load_ko_tree(DATA), GenerationModelConfigSelection.defaults()
    )


@dataclass(frozen=True, slots=True)
class AdapterContract:
    repository: ContentRepository
    release_id: str
    character_uid: UUID
    chapter_uid: UUID
    other_character_uid: UUID
    other_chapter_uid: UUID


@pytest.fixture(
    params=[
        pytest.param("compiled", id="compiled"),
        pytest.param("postgres", marks=pytest.mark.pg, id="postgres"),
    ]
)
def adapter_contract(request, compiled: CompiledRelease) -> AdapterContract:
    if request.param == "compiled":
        release_id = "release-contract"
        repository: ContentRepository = CompiledContentRepository(compiled, release_id=release_id)
    else:
        engine = request.getfixturevalue("pg_content_clean")
        release_id = publish(data_dir=DATA, engine=engine).release_id
        repository = PostgresContentRepository(engine)
    page = repository.list_characters(limit=100, cursor=None)
    first, second = page.items[:2]
    first_detail = repository.character_detail(first.character_uid, release_id=release_id)
    second_detail = repository.character_detail(second.character_uid, release_id=release_id)
    return AdapterContract(
        repository=repository,
        release_id=release_id,
        character_uid=first.character_uid,
        chapter_uid=first_detail.chapters[0].chapter_uid,
        other_character_uid=second.character_uid,
        other_chapter_uid=second_detail.chapters[0].chapter_uid,
    )


def test_repository_contract_orders_and_paginates_catalog(
    adapter_contract: AdapterContract,
) -> None:
    repository = adapter_contract.repository
    first = repository.list_characters(limit=2, cursor=None)
    second = repository.list_characters(limit=2, cursor=first.next_cursor)
    final = repository.list_characters(limit=2, cursor=second.next_cursor)

    items = (*first.items, *second.items, *final.items)
    assert [(item.display_order, str(item.character_uid)) for item in items] == sorted(
        (item.display_order, str(item.character_uid)) for item in items
    )
    assert len(items) == 5
    assert final.next_cursor is None


def test_repository_contract_honors_explicit_release_for_detail_and_run(
    adapter_contract: AdapterContract,
) -> None:
    detail = adapter_contract.repository.character_detail(
        adapter_contract.character_uid, release_id=adapter_contract.release_id
    )
    runtime = adapter_contract.repository.run_content(
        character_uid=adapter_contract.character_uid,
        chapter_uid=adapter_contract.chapter_uid,
        release_id=adapter_contract.release_id,
        locale="ko",
    )

    assert detail.character_uid == adapter_contract.character_uid
    assert runtime.character.character_uid == adapter_contract.character_uid
    assert runtime.chapter.chapter_uid == adapter_contract.chapter_uid
    assert adapter_contract.repository.pinned_run_content(runtime.ref) == runtime


def test_repository_contract_run_content_survives_a_pickle_round_trip(
    adapter_contract: AdapterContract,
) -> None:
    """핀 캐시는 번들을 `pickle`로 재고 되살린다(`PostgresContentRepository`).

    그래서 직렬화할 수 없는 값이 애그리거트에 실리면 핀 조회 전체가 TypeError로 죽는다.
    공략도 게이트의 읽기 전용 가중치 뷰가 실제로 그랬고, 캐시를 쓰지 않는 compiled
    어댑터만 도는 기본 레인은 그것을 못 봤다. 왕복을 두 어댑터 공용 계약으로 고정해
    다음 번에는 기본 레인에서 잡는다.
    """

    runtime = adapter_contract.repository.run_content(
        character_uid=adapter_contract.character_uid,
        chapter_uid=adapter_contract.chapter_uid,
        release_id=adapter_contract.release_id,
        locale="ko",
    )

    # 왕복이 공략도 게이트를 실제로 지나간다는 것까지 확인한다 — 활성 이야기 챕터는
    # 전부 `runtime.gate.affinity`를 저작한다(SDD 09 §5).
    assert runtime.chapter.contract.gate_table is not None
    assert runtime.chapter.contract.gate_table.affinity is not None
    assert pickle.loads(pickle.dumps(runtime, protocol=pickle.HIGHEST_PROTOCOL)) == runtime


def test_repository_contract_maps_missing_release_by_operation(
    adapter_contract: AdapterContract,
) -> None:
    repository = adapter_contract.repository
    missing_release = "release-contract-missing"
    cursor = _encode_cursor(
        release_id=missing_release,
        display_order=1,
        character_uid=adapter_contract.character_uid,
    )
    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=20, cursor=cursor)
    with pytest.raises(CharacterNotFound):
        repository.character_detail(adapter_contract.character_uid, release_id=missing_release)
    with pytest.raises(CharacterNotFound):
        repository.run_content(
            character_uid=adapter_contract.character_uid,
            chapter_uid=adapter_contract.chapter_uid,
            release_id=missing_release,
            locale="ko",
        )
    valid = repository.run_content(
        character_uid=adapter_contract.character_uid,
        chapter_uid=adapter_contract.chapter_uid,
        release_id=adapter_contract.release_id,
        locale="ko",
    )
    with pytest.raises(ContentReleaseInvalid):
        repository.pinned_run_content(replace(valid.ref, release_id=missing_release))


def test_repository_contract_distinguishes_character_and_chapter_membership(
    adapter_contract: AdapterContract,
) -> None:
    repository = adapter_contract.repository
    with pytest.raises(CharacterNotFound):
        repository.run_content(
            character_uid=UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"),
            chapter_uid=adapter_contract.chapter_uid,
            release_id=adapter_contract.release_id,
            locale="ko",
        )
    with pytest.raises(ChapterNotFound):
        repository.run_content(
            character_uid=adapter_contract.character_uid,
            chapter_uid=adapter_contract.other_chapter_uid,
            release_id=adapter_contract.release_id,
            locale="ko",
        )


def test_repository_contract_rejects_mixed_pinned_membership(
    adapter_contract: AdapterContract,
) -> None:
    repository = adapter_contract.repository
    first = repository.run_content(
        character_uid=adapter_contract.character_uid,
        chapter_uid=adapter_contract.chapter_uid,
        release_id=adapter_contract.release_id,
        locale="ko",
    )
    second = repository.run_content(
        character_uid=adapter_contract.other_character_uid,
        chapter_uid=adapter_contract.other_chapter_uid,
        release_id=adapter_contract.release_id,
        locale="ko",
    )
    mixed = AggregateVersionRef(
        release_id=adapter_contract.release_id,
        character_version_id=first.ref.character_version_id,
        chapter_version_id=second.ref.chapter_version_id,
        generation_profile_version_id=second.ref.generation_profile_version_id,
    )

    with pytest.raises(ContentReleaseInvalid):
        repository.pinned_run_content(mixed)
    with pytest.raises(ContentReleaseInvalid):
        repository.pinned_run_content(replace(first.ref, chapter_version_id=2**62))


def test_compiled_catalog_pages_by_display_order_then_uid(compiled: CompiledRelease) -> None:
    repository = CompiledContentRepository(compiled, release_id="release-old")

    first = repository.list_characters(limit=2, cursor=None)
    second = repository.list_characters(limit=2, cursor=first.next_cursor)
    final = repository.list_characters(limit=2, cursor=second.next_cursor)

    ordered = [*first.items, *second.items, *final.items]
    assert [(item.display_order, str(item.character_uid)) for item in ordered] == sorted(
        (item.display_order, str(item.character_uid)) for item in ordered
    )
    assert len(ordered) == 5
    assert first.next_cursor is not None
    assert second.next_cursor is not None
    assert final.next_cursor is None


def test_catalog_default_and_maximum_limits_are_accepted(compiled: CompiledRelease) -> None:
    repository = CompiledContentRepository(compiled)

    default_page = repository.list_characters()
    maximum_page = repository.list_characters(limit=100, cursor=None)

    assert len(default_page.items) == 5
    assert default_page.next_cursor is None
    assert maximum_page == default_page


def test_cursor_pins_the_release_when_head_changes(compiled: CompiledRelease) -> None:
    changed = replace(
        compiled,
        characters=compiled.characters[1:],
        memberships=tuple(
            item
            for item in compiled.memberships
            if getattr(item, "character_uid", None) != compiled.characters[0].character_uid
        ),
    )
    old_head = CompiledContentRepository(
        {"release-old": compiled, "release-new": changed}, head_release_id="release-old"
    )
    new_head = CompiledContentRepository(
        {"release-old": compiled, "release-new": changed}, head_release_id="release-new"
    )
    first = old_head.list_characters(limit=2, cursor=None)

    second = new_head.list_characters(limit=100, cursor=first.next_cursor)

    assert len(first.items) + len(second.items) == 5


@pytest.mark.parametrize("limit", [0, -1, 101])
def test_catalog_rejects_out_of_range_limits(compiled: CompiledRelease, limit: int) -> None:
    repository = CompiledContentRepository(compiled)

    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=limit, cursor=None)


@pytest.mark.parametrize(
    "cursor",
    [
        "not-base64!",
        base64.urlsafe_b64encode(b'{"v":2}').decode().rstrip("="),
        base64.urlsafe_b64encode(
            json.dumps(
                {
                    "v": 1,
                    "releaseId": "release-missing",
                    "displayOrder": 1,
                    "characterUid": str(FIRST_CHARACTER_UID),
                },
                separators=(",", ":"),
            ).encode()
        )
        .decode()
        .rstrip("="),
    ],
)
def test_catalog_rejects_malformed_versioned_or_missing_release_cursor(
    compiled: CompiledRelease, cursor: str
) -> None:
    repository = CompiledContentRepository(compiled)

    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=20, cursor=cursor)


def test_catalog_rejects_a_tampered_cursor(compiled: CompiledRelease) -> None:
    repository = CompiledContentRepository(compiled)
    cursor = repository.list_characters(limit=1, cursor=None).next_cursor
    assert cursor is not None
    tampered = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")

    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=20, cursor=tampered)


def test_character_detail_contains_only_projection_and_sorted_chapter_metadata(
    compiled: CompiledRelease,
) -> None:
    detail = CompiledContentRepository(compiled).character_detail(FIRST_CHARACTER_UID)

    assert detail.character_uid == FIRST_CHARACTER_UID
    assert [chapter.number for chapter in detail.chapters] == [1, 2, 3, 4]
    assert not hasattr(detail, "persona")
    assert all(not hasattr(chapter, "payload") for chapter in detail.chapters)


def test_run_content_materializes_typed_aggregates_and_can_rehydrate_its_pin(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled)

    content = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID,
        locale="ko"
    )
    pinned = repository.pinned_run_content(content.ref)

    assert content.character.character_uid == FIRST_CHARACTER_UID
    assert content.chapter.chapter_uid == FIRST_CHAPTER_UID
    assert (
        content.chapter.definition.chapter_revision
        == (active_chapter_revisions(FIRST_CHARACTER_UID)[0])
    )
    assert content.generation.prompt_frame.revision
    assert set(content.generation.model_configs) == {
        "dialogue",
        "assessor",
        "final",
        "user_final",
        "reply_suggester",
    }
    assert pinned == content


def test_run_content_distinguishes_missing_chapter_membership(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled)

    with pytest.raises(ChapterNotFound):
        repository.run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"),
            locale="ko",
        )


def test_repository_distinguishes_unpublished_and_missing_character(
    compiled: CompiledRelease,
) -> None:
    with pytest.raises(ContentNotPublished):
        CompiledContentRepository({}, head_release_id=None).list_characters()

    with pytest.raises(CharacterNotFound):
        CompiledContentRepository(compiled).run_content(
            character_uid=UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"),
            chapter_uid=FIRST_CHAPTER_UID,
            locale="ko",
        )


def test_run_content_rejects_a_locale_the_character_does_not_carry(
    compiled: CompiledRelease,
) -> None:
    """번역되지 않은 캐릭터에 en을 물으면 404가 아니라 언어 부재(409)다."""

    with pytest.raises(LocaleNotAvailable):
        CompiledContentRepository(compiled).run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=FIRST_CHAPTER_UID,
            locale="en",
        )


def test_fk_guaranteed_payload_parse_failure_is_content_release_invalid(
    compiled: CompiledRelease,
) -> None:
    corrupt_character = replace(compiled.characters[0], persona={})
    corrupt = replace(
        compiled,
        characters=(corrupt_character, *compiled.characters[1:]),
    )

    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupt).run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=FIRST_CHAPTER_UID,
            locale="ko",
        )


def test_compiled_pinned_content_rejects_mixed_membership_ref(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled)
    first = repository.run_content(
        character_uid=compiled.characters[0].character_uid,
        chapter_uid=next(
            chapter.chapter_uid
            for chapter in compiled.chapters
            if chapter.character_uid == compiled.characters[0].character_uid
        ),
        locale="ko",
    )
    second = repository.run_content(
        character_uid=compiled.characters[1].character_uid,
        chapter_uid=next(
            chapter.chapter_uid
            for chapter in compiled.chapters
            if chapter.character_uid == compiled.characters[1].character_uid
        ),
        locale="ko",
    )
    mixed = replace(
        first.ref,
        chapter_version_id=second.ref.chapter_version_id,
        generation_profile_version_id=second.ref.generation_profile_version_id,
    )

    with pytest.raises(ContentReleaseInvalid):
        repository.pinned_run_content(mixed)


def test_compiled_pinned_content_rejects_chapter_row_owner_drift(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled)
    valid = repository.run_content(
        character_uid=compiled.characters[0].character_uid,
        chapter_uid=next(
            chapter.chapter_uid
            for chapter in compiled.chapters
            if chapter.character_uid == compiled.characters[0].character_uid
        ),
        locale="ko",
    )
    target_index = valid.ref.chapter_version_id - 1
    corrupted_chapter = replace(
        compiled.chapters[target_index],
        character_uid=compiled.characters[1].character_uid,
    )
    corrupted = replace(
        compiled,
        chapters=(
            *compiled.chapters[:target_index],
            corrupted_chapter,
            *compiled.chapters[target_index + 1 :],
        ),
    )

    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupted).pinned_run_content(valid.ref)


def test_compiled_missing_explicit_release_uses_operation_specific_errors(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled, release_id="release-present")

    with pytest.raises(CharacterNotFound):
        repository.character_detail(FIRST_CHARACTER_UID, release_id="release-missing")
    with pytest.raises(CharacterNotFound):
        repository.run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=FIRST_CHAPTER_UID,
            release_id="release-missing",
            locale="ko",
        )
    valid = repository.run_content(
        character_uid=FIRST_CHARACTER_UID,
        chapter_uid=FIRST_CHAPTER_UID,
        release_id="release-present",
        locale="ko",
    )
    with pytest.raises(ContentReleaseInvalid):
        repository.pinned_run_content(replace(valid.ref, release_id="release-missing"))


def test_compiled_list_fails_closed_when_membership_display_order_differs(
    compiled: CompiledRelease,
) -> None:
    membership = next(
        item
        for item in compiled.memberships
        if getattr(item, "character_uid", None) == compiled.characters[0].character_uid
        and hasattr(item, "character_revision")
    )
    corrupt = replace(
        compiled,
        memberships=tuple(
            replace(item, display_order=item.display_order + 1) if item is membership else item
            for item in compiled.memberships
        ),
    )

    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupt).list_characters()


def test_compiled_detail_survives_another_characters_broken_locales(
    compiled: CompiledRelease,
) -> None:
    """단일 팩 조회는 다른 캐릭터가 깨져도 산다 — 목록만 릴리스 전체를 본다."""

    other_uid = next(
        item.character_uid
        for item in compiled.characters
        if item.character_uid != FIRST_CHARACTER_UID
    )
    corrupt = replace(
        compiled,
        memberships=tuple(
            item
            for item in compiled.memberships
            if not (isinstance(item, CompiledReleaseChapter) and item.character_uid == other_uid)
        ),
    )
    repository = CompiledContentRepository(corrupt)

    assert repository.character_detail(FIRST_CHARACTER_UID).available_locales == ("ko",)
    with pytest.raises(ContentReleaseInvalid):
        repository.character_detail(other_uid)
    with pytest.raises(ContentReleaseInvalid):
        repository.list_characters()


def _compile_multi_locale(tmp_path) -> CompiledRelease:
    data_dir = build_multi_locale_tree(tmp_path, localized_prompt_chain=True)
    return AggregateCompiler(data_dir).compile(
        load_data_tree(data_dir), GenerationModelConfigSelection.defaults()
    )


def test_compiled_catalog_aggregates_available_locales_per_character(
    compiled: CompiledRelease, tmp_path
) -> None:
    """availableLocales는 그 캐릭터의 membership locale 집합이다(정렬, 최소 ko)."""

    ko_only = CompiledContentRepository(compiled)
    multi = CompiledContentRepository(_compile_multi_locale(tmp_path))

    assert {item.available_locales for item in ko_only.list_characters(limit=100).items} == {
        ("ko",)
    }
    assert ko_only.character_detail(FIRST_CHARACTER_UID).available_locales == ("ko",)
    page = multi.list_characters(limit=100)
    assert {item.character_uid: item.available_locales for item in page.items}[
        FIRST_CHARACTER_UID
    ] == ("en", "ko")
    assert all(
        item.available_locales == ("ko",)
        for item in page.items
        if item.character_uid != FIRST_CHARACTER_UID
    )
    assert multi.character_detail(FIRST_CHARACTER_UID).available_locales == ("en", "ko")


def test_compiled_catalog_fails_closed_when_chapter_locales_disagree(tmp_path) -> None:
    """캐릭터 membership이 나르는 언어를 챕터가 나르지 않으면 릴리스가 깨진 것이다."""

    multi = _compile_multi_locale(tmp_path)
    corrupt = replace(
        multi,
        memberships=tuple(
            item
            for item in multi.memberships
            if not (
                isinstance(item, CompiledReleaseChapter)
                and item.character_uid == FIRST_CHARACTER_UID
                and item.locale == "en"
            )
        ),
    )

    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupt).list_characters()
    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupt).character_detail(FIRST_CHARACTER_UID)


def test_compiled_list_validates_non_default_locale_memberships(tmp_path) -> None:
    """비-기본 언어 membership의 버전·display order도 검증한다."""

    multi = _compile_multi_locale(tmp_path)
    membership = next(
        item
        for item in multi.memberships
        if isinstance(item, CompiledReleaseCharacter) and item.locale == "en"
    )
    corrupt = replace(
        multi,
        memberships=tuple(
            replace(item, display_order=item.display_order + 1) if item is membership else item
            for item in multi.memberships
        ),
    )

    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupt).list_characters()


@pytest.mark.pg
def test_postgres_repository_reads_published_catalog_and_runtime_content(
    pg_content_clean,
    compiled: CompiledRelease,
) -> None:
    publish(data_dir=DATA, engine=pg_content_clean)
    repository = PostgresContentRepository(pg_content_clean)

    page = repository.list_characters(limit=2, cursor=None)
    detail = repository.character_detail(FIRST_CHARACTER_UID)
    runtime = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID,
        locale="ko"
    )

    assert len(page.items) == 2
    assert page.next_cursor is not None
    assert detail.character_uid == FIRST_CHARACTER_UID
    expected_numbers = [
        chapter.number
        for chapter in compiled.chapters
        if chapter.character_uid == FIRST_CHARACTER_UID
    ]
    assert [chapter.number for chapter in detail.chapters] == expected_numbers
    assert runtime.chapter.chapter_uid == FIRST_CHAPTER_UID
    assert repository.pinned_run_content(runtime.ref) == runtime


def _plan_indexes(node: dict) -> set[str]:
    indexes = {node["Index Name"]} if "Index Name" in node else set()
    for child in node.get("Plans", []):
        indexes.update(_plan_indexes(child))
    return indexes


@pytest.mark.pg
def test_postgres_catalog_queries_project_no_payloads_and_can_use_membership_indexes(
    pg_content_clean,
) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean)
    selected = {column.name for column in LIST_CHARACTERS_QUERY.selected_columns}
    detail_selected = {column.name for column in CHARACTER_DETAIL_QUERY.selected_columns}
    assert "persona" not in selected | detail_selected
    assert "payload" not in selected | detail_selected

    with pg_content_clean.connect() as connection:
        # Earlier fixtures truncate and republish different catalogs in this DB.
        # Refresh their row estimates before asserting this fixture's plan.
        for table in ("release_characters", "release_chapters", "character_versions"):
            connection.exec_driver_sql(f"ANALYZE content.{table}")
        connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        # This asserts index eligibility, not the cheapest plan for a tiny
        # catalog. Disfavor sorting so PostgreSQL considers the page index.
        connection.exec_driver_sql("SET LOCAL enable_sort = off")
        list_plan = connection.execute(
            sa.text(
                "EXPLAIN (FORMAT JSON) "
                + str(
                    LIST_CHARACTERS_QUERY.params(
                        release_id=report.release_id,
                        after_order=0,
                        after_uid=UUID("00000000-0000-0000-0000-000000000000"),
                    ).compile(
                        dialect=pg_content_clean.dialect,
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
        ).scalar_one()[0]["Plan"]
        membership_plan = connection.execute(
            sa.text(
                "EXPLAIN (FORMAT JSON) "
                + str(
                    RUN_MEMBERSHIP_QUERY.params(
                        release_id=report.release_id,
                        character_uid=FIRST_CHARACTER_UID,
                        chapter_uid=FIRST_CHAPTER_UID,
                        membership_locale="ko",
                    ).compile(
                        dialect=pg_content_clean.dialect,
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
        ).scalar_one()[0]["Plan"]

    assert "idx_release_characters_page" in _plan_indexes(list_plan)
    membership_indexes = _plan_indexes(membership_plan)
    # 캐릭터 조건도 release, character, locale을 고정한다(migration 0026). exact-identity
    # unique 두 개 중 어느 쪽이든 membership 테이블 안에 머무른다.
    assert membership_indexes & {
        "pk_content_release_characters",
        "uq_release_characters_locale_snapshot",
        "uq_release_characters_snapshot_target",
    }
    # 챕터 조건은 release, character, chapter, locale을 모두 고정한다(migration
    # 0025). PostgreSQL은 캐릭터 페이지 인덱스나 exact-identity unique 인덱스
    # 아무거나 고를 수 있다. 어느 쪽이든 발행된 membership 테이블 안에 머무르고
    # history/payload 스캔을 피한다.
    assert membership_indexes & {
        "idx_release_chapters_character",
        "pk_content_release_chapters",
        "uq_release_chapters_snapshot_target",
        "uq_release_chapters_locale_snapshot",
    }


@pytest.mark.pg
def test_pinned_content_cache_is_bounded_and_keeps_membership_validation(
    pg_content_clean, monkeypatch
):
    publish(data_dir=DATA, engine=pg_content_clean)
    repository = PostgresContentRepository(pg_content_clean)
    content = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID,
        locale="ko"
    )
    loads = []
    original = repository._load_ref

    def load(conn, ref):
        loads.append(ref)
        return original(conn, ref)

    monkeypatch.setattr(repository, "_load_ref", load)
    assert repository.pinned_run_content(content.ref) == content
    assert repository.pinned_run_content(content.ref) == content
    assert len(loads) == 1
    with pytest.raises(ContentReleaseInvalid):
        repository.pinned_run_content(replace(content.ref, release_id="missing-release"))
    # Force a payload larger than this instance's configured byte budget.
    repository._cache_max_bytes = 1
    repository._content_cache.clear()
    repository._cache_bytes = 0
    repository.pinned_run_content(content.ref)
    repository.pinned_run_content(content.ref)
    assert len(loads) == 3
    assert not repository._content_cache


@pytest.mark.pg
def test_content_cache_separates_valid_release_pins_and_evicts(pg_content_clean, monkeypatch):
    publish(data_dir=DATA, engine=pg_content_clean)
    repository = PostgresContentRepository(pg_content_clean)
    first = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID, locale="ko"
    )
    from relationship_quest_chat.adapters.storage.postgres.content_schema import (
        content_releases,
        release_chapters,
        release_characters,
    )

    with pg_content_clean.begin() as conn:
        release = dict(
            conn.execute(
                sa.select(content_releases).where(content_releases.c.id == first.ref.release_id)
            )
            .mappings()
            .one()
        )
        release["id"] = "cache-next-release"
        conn.execute(sa.insert(content_releases).values(**release))
        for table in (release_characters, release_chapters):
            rows = (
                conn.execute(sa.select(table).where(table.c.release_id == first.ref.release_id))
                .mappings()
                .all()
            )
            conn.execute(
                sa.insert(table), [dict(row, release_id="cache-next-release") for row in rows]
            )
    second = repository.run_content(
        character_uid=FIRST_CHARACTER_UID,
        chapter_uid=FIRST_CHAPTER_UID,
        release_id="cache-next-release",
        locale="ko",
    )
    assert first.ref.release_id != second.ref.release_id
    repository._cache_max_entries = 1
    calls = []
    original = repository._load_ref

    def load(conn, ref):
        calls.append(ref)
        return original(conn, ref)

    monkeypatch.setattr(repository, "_load_ref", load)
    assert repository.pinned_run_content(first.ref).ref == first.ref
    assert repository.pinned_run_content(second.ref).ref == second.ref
    assert repository.pinned_run_content(first.ref).ref == first.ref
    assert calls == [first.ref, second.ref, first.ref]
    assert len(repository._content_cache) == 1
    assert repository._cache_bytes <= repository._cache_max_bytes


@pytest.mark.pg
def test_published_character_membership_pins_one_version_per_locale(
    pg_content_clean, tmp_path
) -> None:
    """발행된 캐릭터 membership이 언어마다 자기 버전을 pin한다(migration 0026).

    persona가 캐릭터 버전 payload에 실리므로, en membership이 없으면 en run이 ko
    persona를 읽는다. 카탈로그는 여전히 캐릭터당 한 행이고 표시값은 ko다.
    """

    # 발행 게이트는 프롬프트 체인까지 저작된 트리만 통과시킨다(콘텐츠 존재 게이트).
    publish(
        data_dir=build_multi_locale_tree(tmp_path, localized_prompt_chain=True),
        engine=pg_content_clean,
    )
    repository = PostgresContentRepository(pg_content_clean)

    ko = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID, locale="ko"
    )
    en = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID, locale="en"
    )

    assert ko.ref.character_version_id != en.ref.character_version_id
    assert en.character.persona.revision == LOCALE_FIXTURE_PERSONA_REVISION
    assert ko.character.persona.revision != en.character.persona.revision
    assert repository.pinned_run_content(en.ref) == en

    with pg_content_clean.connect() as conn:
        locales = (
            conn.execute(
                sa.select(release_characters.c.locale)
                .where(
                    release_characters.c.release_id == en.ref.release_id,
                    release_characters.c.character_uid == FIRST_CHARACTER_UID,
                )
                .order_by(release_characters.c.locale)
            )
            .scalars()
            .all()
        )
    assert locales == ["en", "ko"]
    catalog = repository.list_characters(limit=100)
    assert [item.character_uid for item in catalog.items].count(FIRST_CHARACTER_UID) == 1
    assert repository.character_detail(FIRST_CHARACTER_UID).name == ko.character.name
    # 카탈로그는 캐릭터당 한 행이지만 그 행이 나르는 언어를 알린다(Task 4).
    by_uid = {item.character_uid: item.available_locales for item in catalog.items}
    assert by_uid[FIRST_CHARACTER_UID] == ("en", "ko")
    assert all(locales == ("ko",) for uid, locales in by_uid.items() if uid != FIRST_CHARACTER_UID)
    assert repository.character_detail(FIRST_CHARACTER_UID).available_locales == (
        "en",
        "ko",
    )


@pytest.mark.pg
def test_postgres_ko_only_catalog_reports_the_default_locale_only(
    pg_content_clean, tmp_path
) -> None:
    from tests.support.legacy_release import copy_data_tree

    publish(data_dir=copy_data_tree(tmp_path), engine=pg_content_clean)
    repository = PostgresContentRepository(pg_content_clean)

    assert {item.available_locales for item in repository.list_characters(limit=100).items} == {
        ("ko",)
    }
    assert repository.character_detail(FIRST_CHARACTER_UID).available_locales == ("ko",)


@pytest.mark.pg
def test_postgres_catalog_fails_closed_when_seeded_locales_disagree(
    pg_content_clean, tmp_path
) -> None:
    """발행 게이트를 우회해 들어온 행도 카탈로그에서 닫는다.

    캐릭터 membership 만 en 을 나르면 카탈로그는 열리지 않는 언어를 광고하고 run 생성은
    409 를 돌려준다. 손으로 넣은 행(또는 중단된 발행)이 그 상태를 만들 수 있으므로
    서빙 경로도 compiled adapter 와 같은 판정을 한다.
    """

    from tests.support.legacy_release import copy_data_tree

    report = publish(data_dir=copy_data_tree(tmp_path), engine=pg_content_clean)
    repository = PostgresContentRepository(pg_content_clean)
    other_uid = next(
        item.character_uid
        for item in repository.list_characters(limit=100).items
        if item.character_uid != FIRST_CHARACTER_UID
    )
    with pg_content_clean.begin() as connection:
        ko_row = (
            connection.execute(
                sa.select(release_characters).where(
                    release_characters.c.release_id == report.release_id,
                    release_characters.c.character_uid == FIRST_CHARACTER_UID,
                )
            )
            .mappings()
            .one()
        )
        version = (
            connection.execute(
                sa.select(character_versions).where(
                    character_versions.c.id == ko_row["character_version_id"]
                )
            )
            .mappings()
            .one()
        )
        # 스키마가 두 언어의 같은 버전 pin 을 막으므로(uq_release_characters_snapshot_target)
        # en membership 이 가리킬 캐릭터 버전 행을 하나 심는다.
        seeded_version_id = connection.execute(
            sa.insert(character_versions)
            .values(
                **{key: value for key, value in version.items() if key not in {"id", "revision"}},
                revision=f"{version['revision']}-seeded-en",
            )
            .returning(character_versions.c.id)
        ).scalar_one()
        # 챕터 membership 없이 캐릭터 membership 만 en 을 나르는 행.
        connection.execute(
            sa.insert(release_characters).values(
                **{**ko_row, "locale": "en", "character_version_id": seeded_version_id}
            )
        )

    with pytest.raises(ContentReleaseInvalid):
        repository.list_characters(limit=100)
    with pytest.raises(ContentReleaseInvalid):
        repository.character_detail(FIRST_CHARACTER_UID)
    # 단일 팩 조회는 요청한 캐릭터만 본다 — 남의 깨진 팩이 이 요청을 죽이지 않는다.
    assert repository.character_detail(other_uid).available_locales == ("ko",)


@pytest.mark.pg
def test_postgres_content_failures_carry_the_content_they_came_from(
    pg_content_clean, monkeypatch
) -> None:
    """깨진 발행본이 HTTP 500으로 바뀌어도 어느 캐릭터·챕터·언어·릴리스였는지 남는다."""

    release_id = publish(data_dir=DATA, engine=pg_content_clean).release_id
    repository = PostgresContentRepository(pg_content_clean)
    valid = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID, locale="ko"
    )
    repository._content_cache.clear()

    def broken(connection, ref):
        raise ContentReleaseInvalid("recommendation role differs from chapter pin")

    monkeypatch.setattr(repository, "_load_ref", broken)

    with pytest.raises(ContentReleaseInvalid) as created:
        repository.run_content(
            character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID, locale="ko"
        )
    assert created.value.content_context == {
        "characterUid": str(FIRST_CHARACTER_UID),
        "chapterUid": str(FIRST_CHAPTER_UID),
        "locale": "ko",
        # 호출자가 릴리스를 고르지 않았어도 실제로 읽은 head 릴리스를 남긴다.
        "releaseId": release_id,
    }

    with pytest.raises(ContentReleaseInvalid) as pinned:
        repository.pinned_run_content(valid.ref)
    assert pinned.value.content_context == {"releaseId": release_id}

    # 콘텐츠 결함이 아닌 예외에는 맥락을 붙이지 않는다.
    with pytest.raises(ChapterNotFound) as missing:
        repository.run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=UUID("00000000-0000-0000-0000-000000000001"),
            locale="ko",
        )
    assert getattr(missing.value, "content_context", None) is None

