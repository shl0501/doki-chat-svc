from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content import admin_publication
from relationship_quest_chat.adapters.content.admin_publication import (
    PostgresContentPublicationGateway,
)
from relationship_quest_chat.adapters.storage.postgres.content_schema import content_definitions
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import (
    ContentReleaseHeadConflict,
    DriftFinding,
    PublishReport,
    publish,
)
from relationship_quest_chat.ports.content_publication import PublicationHeadConflict
from tests.support.character_pack_template import (
    DATA,
    TemplateCharacterIds,
    materialize_character_pack_template,
)
from tests.test_content_publish_expected_head import content_state

RELEASE_OLD = f"release-{'1' * 32}"
RELEASE_NEW = f"release-{'2' * 32}"

THIRD_CHARACTER = TemplateCharacterIds(
    character_id="fixture-task6-third-character",
    persona_revision="fixture-task6-third-persona-r1",
    quest_revision="fixture-task6-third-quest-r1",
    chapter_ids=(
        "FIXTURE_TASK6_THIRD_FIRST_MEETING",
        "FIXTURE_TASK6_THIRD_FIRST_DATE",
        "FIXTURE_TASK6_THIRD_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-task6-third-first-meeting-profile-r1",
        "fixture-task6-third-first-date-profile-r1",
        "fixture-task6-third-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-task6-third-first-meeting-definition-r1",
        "fixture-task6-third-first-date-definition-r1",
        "fixture-task6-third-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-task6-third-first-meeting-asset-r1",
        "fixture-task6-third-first-date-asset-r1",
        "fixture-task6-third-some-date-asset-r1",
    ),
    character_uid=UUID("70000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("70000000-0000-4000-8000-000000000101"),
        UUID("70000000-0000-4000-8000-000000000102"),
        UUID("70000000-0000-4000-8000-000000000103"),
    ),
)

FOURTH_CHARACTER = TemplateCharacterIds(
    character_id="fixture-task6-fourth-character",
    persona_revision="fixture-task6-fourth-persona-r1",
    quest_revision="fixture-task6-fourth-quest-r1",
    chapter_ids=(
        "FIXTURE_TASK6_FOURTH_FIRST_MEETING",
        "FIXTURE_TASK6_FOURTH_FIRST_DATE",
        "FIXTURE_TASK6_FOURTH_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-task6-fourth-first-meeting-profile-r1",
        "fixture-task6-fourth-first-date-profile-r1",
        "fixture-task6-fourth-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-task6-fourth-first-meeting-definition-r1",
        "fixture-task6-fourth-first-date-definition-r1",
        "fixture-task6-fourth-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-task6-fourth-first-meeting-asset-r1",
        "fixture-task6-fourth-first-date-asset-r1",
        "fixture-task6-fourth-some-date-asset-r1",
    ),
    character_uid=UUID("80000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("80000000-0000-4000-8000-000000000101"),
        UUID("80000000-0000-4000-8000-000000000102"),
        UUID("80000000-0000-4000-8000-000000000103"),
    ),
)


def retire_quest_pointer(data_dir: Path, pointer_key: str) -> None:
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pointers"].append(
        {
            "kind": "quest",
            "key": pointer_key,
            "state": "RETIRED",
            "revision": None,
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def test_publish_delegates_with_the_exact_expected_release_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = object()
    expected_release_id = "".join(("release-", "1" * 32))
    observed: dict[str, object] = {}

    def fake_publish(*, data_dir: Path, engine: object, expected_release_id: str) -> PublishReport:
        observed.update(
            data_dir=data_dir,
            engine=engine,
            expected_release_id=expected_release_id,
        )
        return PublishReport(created=1, unchanged=2, pointers_updated=3, release_id=RELEASE_NEW)

    monkeypatch.setattr(admin_publication, "_publish_content", fake_publish)
    gateway = PostgresContentPublicationGateway(engine)  # type: ignore[arg-type]
    data_dir = Path("/tmp/task6/data")

    result = gateway.publish(data_dir=data_dir, expected_release_id=expected_release_id)

    assert result.release_id == RELEASE_NEW
    assert observed == {
        "data_dir": data_dir,
        "engine": engine,
        "expected_release_id": expected_release_id,
    }
    assert observed["expected_release_id"] is expected_release_id


def test_publish_translates_the_p0_expected_head_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_publish(**_: object) -> PublishReport:
        raise ContentReleaseHeadConflict(
            expected_release_id=RELEASE_OLD,
            current_release_id=RELEASE_NEW,
        )

    monkeypatch.setattr(admin_publication, "_publish_content", fake_publish)
    gateway = PostgresContentPublicationGateway(object())  # type: ignore[arg-type]

    with pytest.raises(PublicationHeadConflict) as raised:
        gateway.publish(data_dir=Path("/tmp/task6/data"), expected_release_id=RELEASE_OLD)

    assert raised.value.expected_release_id == RELEASE_OLD
    assert raised.value.current_release_id == RELEASE_NEW
    assert str(raised.value) == "content release head conflict"


@pytest.mark.parametrize(
    "reason",
    (
        "hash_mismatch",
        "missing_in_db",
        "pointer_mismatch",
        "undeclared_active_pointer",
    ),
)
def test_verify_preserves_every_p0_reason_exactly(
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    finding = DriftFinding(kind="quest", key="fixture-character", reason=reason)

    def fake_verify(*, data_dir: Path, engine: object) -> tuple[DriftFinding, ...]:
        assert data_dir == Path("/tmp/task6/data")
        return (finding,)

    monkeypatch.setattr(admin_publication, "_verify_content", fake_verify)
    gateway = PostgresContentPublicationGateway(object())  # type: ignore[arg-type]

    result = gateway.verify(data_dir=Path("/tmp/task6/data"))

    assert [(item.kind, item.key, item.reason) for item in result] == [
        ("quest", "fixture-character", reason)
    ]


class FakeReadResult:
    def __init__(self, rows: tuple[object, ...]) -> None:
        self.rows = rows

    def scalars(self):
        return iter(self.rows)

    def __iter__(self):
        return iter(self.rows)

    def scalar_one_or_none(self):
        if not self.rows:
            return None
        assert len(self.rows) == 1
        return self.rows[0]


class FakeReadConnection:
    def __init__(self) -> None:
        self.execute_count = 0

    def exec_driver_sql(self, statement: str) -> None:
        assert statement == "SET TRANSACTION READ ONLY"

    def execute(self, statement: object) -> FakeReadResult:
        self.execute_count += 1
        if self.execute_count == 1:
            return FakeReadResult((RELEASE_NEW,))
        if self.execute_count == 2:
            selected_columns = len(statement.selected_columns)  # type: ignore[attr-defined]
            row = (
                ("quest", "fixture-quest-r1", "b" * 64)
                if selected_columns == 3
                else ("quest", "fixture-quest-r1")
            )
            return FakeReadResult((row,))
        if self.execute_count == 3:
            return FakeReadResult((("quest", "fixture-character", "ACTIVE", "fixture-quest-r1"),))
        if self.execute_count == 4:
            return FakeReadResult((RELEASE_NEW,))
        raise AssertionError("unexpected reconciliation query")


class FakeReadEngine:
    def __init__(self) -> None:
        self.connection = FakeReadConnection()

    def connect(self):
        return nullcontext(self.connection)


def test_reconcile_successor_rejects_same_revisions_with_a_different_content_hash() -> None:
    loaded_tree = SimpleNamespace(
        definitions=(
            SimpleNamespace(
                kind="quest",
                revision="fixture-quest-r1",
                content_hash="a" * 64,
            ),
        ),
        pointers=(("quest", "fixture-character", "fixture-quest-r1"),),
        retired_pointers=(),
    )
    gateway = PostgresContentPublicationGateway(FakeReadEngine())  # type: ignore[arg-type]

    result = gateway.reconcile_successor(
        loaded_tree=loaded_tree,
        expected_release_id=RELEASE_OLD,
    )

    assert result is None


@pytest.mark.pg
def test_reconcile_successor_matches_the_validated_tree_without_writes(
    pg_content_clean,
    tmp_path: Path,
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER)
    second = publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )
    before = content_state(pg_content_clean)

    result = PostgresContentPublicationGateway(pg_content_clean).reconcile_successor(
        loaded_tree=load_data_tree(expanded),
        expected_release_id=first.release_id,
    )

    assert result is not None
    assert result.release_id == second.release_id
    assert result.is_current is True
    assert content_state(pg_content_clean) == before


@pytest.mark.pg
def test_reconcile_successor_identifies_an_exact_but_superseded_release(
    pg_content_clean,
    tmp_path: Path,
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path / "third", ids=THIRD_CHARACTER)
    second = publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )
    later_tree = materialize_character_pack_template(tmp_path / "fourth", ids=FOURTH_CHARACTER)
    retire_quest_pointer(later_tree, str(THIRD_CHARACTER.character_uid))
    publish(
        data_dir=later_tree,
        engine=pg_content_clean,
        expected_release_id=second.release_id,
    )

    result = PostgresContentPublicationGateway(pg_content_clean).reconcile_successor(
        loaded_tree=load_data_tree(expanded),
        expected_release_id=first.release_id,
    )

    assert result is not None
    assert result.release_id == second.release_id
    assert result.is_current is False


@pytest.mark.pg
def test_reconcile_successor_rejects_a_different_snapshot(
    pg_content_clean,
    tmp_path: Path,
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path / "third", ids=THIRD_CHARACTER)
    publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )
    different = materialize_character_pack_template(tmp_path / "fourth", ids=FOURTH_CHARACTER)

    result = PostgresContentPublicationGateway(pg_content_clean).reconcile_successor(
        loaded_tree=load_data_tree(different),
        expected_release_id=first.release_id,
    )

    assert result is None


@pytest.mark.pg
def test_reconcile_successor_rejects_a_tampered_declared_content_hash(
    pg_content_clean,
    tmp_path: Path,
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER)
    publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )
    definition = load_data_tree(expanded).definitions[0]
    with pg_content_clean.begin() as connection:
        connection.execute(
            sa.update(content_definitions)
            .where(
                content_definitions.c.kind == definition.kind,
                content_definitions.c.revision == definition.revision,
            )
            .values(content_hash="f" * 64)
        )

    result = PostgresContentPublicationGateway(pg_content_clean).reconcile_successor(
        loaded_tree=load_data_tree(expanded),
        expected_release_id=first.release_id,
    )

    assert result is None
