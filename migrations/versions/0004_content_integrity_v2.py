"""content release history and normalized run pins

Revision ID: 0004_content_integrity_v2
Revises: 0003_status_abandoned
Create Date: 2026-08-13

This historical transition is deliberately additive. Existing runs remain pin-contract
v1; the then-current application dual-wrote legacy JSONB and normalized v2 tables. A
bootstrap release captures the exact definitions and pointers present at migration time.

0001 is a frozen historical snapshot. This revision still uses defensive inspection so
databases created by the former dynamic-0001 implementation can converge safely. Revisions
0005 and 0006 later make normalized pins authoritative and remove the legacy columns.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable

import sqlalchemy as sa
from alembic import op

revision = "0004_content_integrity_v2"
down_revision = "0003_status_abandoned"
branch_labels = None
depends_on = None


CONTENT_KINDS = (
    ("persona", "versioned character persona"),
    ("relationship_profile", "chapter relationship profile"),
    ("quest", "character quest and chapter sequence"),
    ("chapter_definition", "authored chapter runtime definition"),
    ("chapter_asset", "chapter prompt assets"),
    ("activity", "authored activity lexicon"),
    ("split_prompt_bundle", "split prompt role bundle"),
    ("model_config", "provider model configuration"),
)
POINTER_KINDS = ("quest", "chapter_asset")
PIN_SLOTS = (
    ("quest", "quest"),
    ("persona", "persona"),
    ("relationship_profile", "relationship_profile"),
    ("chapter_definition", "chapter_definition"),
    ("chapter_asset", "chapter_asset"),
    ("scene_activity", "activity"),
    ("terminal_activity", "activity"),
    ("prerequisite_activity", "activity"),
    ("split_prompt_bundle", "split_prompt_bundle"),
    ("dialogue_model_config", "model_config"),
    ("assessor_model_config", "model_config"),
    ("final_model_config", "model_config"),
)


def _tables(bind: sa.Connection) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _columns(bind: sa.Connection, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def _constraints(bind: sa.Connection, table: str) -> set[str]:
    inspector = sa.inspect(bind)
    result = {
        item["name"]
        for item in inspector.get_foreign_keys(table) + inspector.get_check_constraints(table)
        if item.get("name")
    }
    result.update(
        item["name"] for item in inspector.get_unique_constraints(table) if item.get("name")
    )
    return result


def _indexes(bind: sa.Connection, table: str) -> set[str]:
    return {item["name"] for item in sa.inspect(bind).get_indexes(table) if item.get("name")}


def _manifest_hash(
    definitions: Iterable[tuple[str, str, str]],
    pointers: Iterable[tuple[str, str, str, str | None]],
) -> str:
    payload = {
        "definitions": [list(item) for item in sorted(definitions)],
        "pointers": [list(item) for item in sorted(pointers)],
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _create_content_registry(bind: sa.Connection) -> None:
    tables = _tables(bind)
    if "content_kinds" not in tables:
        op.create_table(
            "content_kinds",
            sa.Column("kind", sa.Text, primary_key=True),
            sa.Column("description", sa.Text, nullable=False),
            sa.Column(
                "created_at",
                sa.TIMESTAMP(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
        )
    if "content_pointer_kinds" not in tables:
        op.create_table(
            "content_pointer_kinds",
            sa.Column("kind", sa.Text, primary_key=True),
            sa.ForeignKeyConstraint(
                ["kind"], ["content_kinds.kind"], ondelete="RESTRICT"
            ),
        )
    kind_table = sa.table(
        "content_kinds", sa.column("kind", sa.Text), sa.column("description", sa.Text)
    )
    op.bulk_insert(
        kind_table,
        [{"kind": kind, "description": description} for kind, description in CONTENT_KINDS],
    )
    pointer_kind_table = sa.table("content_pointer_kinds", sa.column("kind", sa.Text))
    op.bulk_insert(pointer_kind_table, [{"kind": kind} for kind in POINTER_KINDS])

    constraints = _constraints(bind, "content_definitions")
    if "fk_content_definitions_kind" not in constraints:
        op.create_foreign_key(
            "fk_content_definitions_kind",
            "content_definitions",
            "content_kinds",
            ["kind"],
            ["kind"],
            ondelete="RESTRICT",
        )
    if "ck_content_definitions_hash" not in constraints:
        op.create_check_constraint(
            "ck_content_definitions_hash",
            "content_definitions",
            "content_hash ~ '^[0-9a-f]{64}$'",
        )


def _create_release_tables(bind: sa.Connection) -> None:
    tables = _tables(bind)
    if "content_releases" not in tables:
        op.create_table(
            "content_releases",
            sa.Column("id", sa.Text, primary_key=True),
            sa.Column("previous_release_id", sa.Text),
            sa.Column("source_commit", sa.Text),
            sa.Column("manifest_hash", sa.Text, nullable=False),
            sa.Column("published_by", sa.Text),
            sa.Column(
                "published_at",
                sa.TIMESTAMP(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.ForeignKeyConstraint(
                ["previous_release_id"],
                ["content_releases.id"],
                name="fk_content_releases_previous",
                ondelete="RESTRICT",
            ),
            sa.CheckConstraint(
                "manifest_hash ~ '^[0-9a-f]{64}$'",
                name="ck_content_releases_manifest_hash",
            ),
        )
    if "content_release_head" not in tables:
        op.create_table(
            "content_release_head",
            sa.Column("singleton", sa.SmallInteger, primary_key=True),
            sa.Column("release_id", sa.Text, nullable=False),
            sa.ForeignKeyConstraint(
                ["release_id"], ["content_releases.id"], ondelete="RESTRICT"
            ),
            sa.CheckConstraint("singleton = 1", name="ck_content_release_head_singleton"),
        )
    if "content_release_definitions" not in tables:
        op.create_table(
            "content_release_definitions",
            sa.Column("release_id", sa.Text, primary_key=True),
            sa.Column("kind", sa.Text, primary_key=True),
            sa.Column("revision", sa.Text, primary_key=True),
            sa.ForeignKeyConstraint(
                ["release_id"], ["content_releases.id"], ondelete="RESTRICT"
            ),
            sa.ForeignKeyConstraint(
                ["kind", "revision"],
                ["content_definitions.kind", "content_definitions.revision"],
                name="fk_content_release_definitions_definition",
                ondelete="RESTRICT",
            ),
        )
    if "content_release_pointers" not in tables:
        op.create_table(
            "content_release_pointers",
            sa.Column("release_id", sa.Text, primary_key=True),
            sa.Column("kind", sa.Text, primary_key=True),
            sa.Column("key", sa.Text, primary_key=True),
            sa.Column("state", sa.Text, nullable=False),
            sa.Column("revision", sa.Text),
            sa.ForeignKeyConstraint(
                ["release_id"], ["content_releases.id"], ondelete="RESTRICT"
            ),
            sa.ForeignKeyConstraint(
                ["kind"], ["content_pointer_kinds.kind"], ondelete="RESTRICT"
            ),
            sa.ForeignKeyConstraint(
                ["kind", "revision"],
                ["content_definitions.kind", "content_definitions.revision"],
                name="fk_content_release_pointers_definition",
                ondelete="RESTRICT",
            ),
            sa.CheckConstraint(
                "(state = 'ACTIVE' AND revision IS NOT NULL) OR "
                "(state = 'RETIRED' AND revision IS NULL)",
                name="ck_content_release_pointer_state",
            ),
        )


def _bootstrap_release(bind: sa.Connection) -> str:
    definitions = [
        tuple(row)
        for row in bind.execute(
            sa.text(
                "SELECT kind, revision, content_hash FROM content_definitions "
                "ORDER BY kind, revision"
            )
        )
    ]
    pointers = [
        (row.kind, row.key, "ACTIVE", row.revision)
        for row in bind.execute(
            sa.text(
                'SELECT kind, "key", revision FROM content_pointers ORDER BY kind, "key"'
            )
        )
    ]
    digest = _manifest_hash(definitions, pointers)
    release_id = f"bootstrap-0004-{digest[:16]}"
    bind.execute(
        sa.text(
            "INSERT INTO content_releases "
            "(id, previous_release_id, source_commit, manifest_hash, published_by) "
            "VALUES (:id, NULL, NULL, :digest, 'alembic-0004')"
        ),
        {"id": release_id, "digest": digest},
    )
    if definitions:
        bind.execute(
            sa.text(
                "INSERT INTO content_release_definitions (release_id, kind, revision) "
                "VALUES (:release_id, :kind, :revision)"
            ),
            [
                {"release_id": release_id, "kind": kind, "revision": revision_}
                for kind, revision_, _ in definitions
            ],
        )
    if pointers:
        bind.execute(
            sa.text(
                'INSERT INTO content_release_pointers '
                '(release_id, kind, "key", state, revision) '
                "VALUES (:release_id, :kind, :key, :state, :revision)"
            ),
            [
                {
                    "release_id": release_id,
                    "kind": kind,
                    "key": key,
                    "state": state,
                    "revision": revision_,
                }
                for kind, key, state, revision_ in pointers
            ],
        )
    bind.execute(
        sa.text("INSERT INTO content_release_head (singleton, release_id) VALUES (1, :id)"),
        {"id": release_id},
    )
    return release_id


def _upgrade_pointers(bind: sa.Connection, release_id: str) -> None:
    columns = _columns(bind, "content_pointers")
    if "state" not in columns:
        op.add_column(
            "content_pointers",
            sa.Column("state", sa.Text, nullable=False, server_default=sa.text("'ACTIVE'")),
        )
    if "updated_by_release_id" not in columns:
        op.add_column(
            "content_pointers", sa.Column("updated_by_release_id", sa.Text, nullable=True)
        )
    bind.execute(
        sa.text(
            "UPDATE content_pointers SET state = 'ACTIVE', "
            "updated_by_release_id = :release_id"
        ),
        {"release_id": release_id},
    )
    op.alter_column("content_pointers", "revision", existing_type=sa.Text(), nullable=True)
    op.alter_column(
        "content_pointers",
        "updated_by_release_id",
        existing_type=sa.Text(),
        nullable=False,
    )
    constraints = _constraints(bind, "content_pointers")
    if "fk_content_pointers_kind" not in constraints:
        op.create_foreign_key(
            "fk_content_pointers_kind",
            "content_pointers",
            "content_pointer_kinds",
            ["kind"],
            ["kind"],
            ondelete="RESTRICT",
        )
    if "fk_content_pointers_release" not in constraints:
        op.create_foreign_key(
            "fk_content_pointers_release",
            "content_pointers",
            "content_releases",
            ["updated_by_release_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    if "ck_content_pointer_state" not in constraints:
        op.create_check_constraint(
            "ck_content_pointer_state",
            "content_pointers",
            "(state = 'ACTIVE' AND revision IS NOT NULL) OR "
            "(state = 'RETIRED' AND revision IS NULL)",
        )


def _create_pin_schema(bind: sa.Connection) -> None:
    tables = _tables(bind)
    if "content_pin_slots" not in tables:
        op.create_table(
            "content_pin_slots",
            sa.Column("slot", sa.Text, primary_key=True),
            sa.Column("kind", sa.Text, nullable=False),
            sa.ForeignKeyConstraint(
                ["kind"], ["content_kinds.kind"], ondelete="RESTRICT"
            ),
            sa.UniqueConstraint("slot", "kind", name="uq_content_pin_slots_slot_kind"),
        )
    slot_table = sa.table(
        "content_pin_slots", sa.column("slot", sa.Text), sa.column("kind", sa.Text)
    )
    op.bulk_insert(slot_table, [{"slot": slot, "kind": kind} for slot, kind in PIN_SLOTS])

    if "content_pin_version" not in _columns(bind, "chapter_runs"):
        op.add_column(
            "chapter_runs",
            sa.Column(
                "content_pin_version",
                sa.SmallInteger,
                nullable=False,
                server_default=sa.text("1"),
            ),
        )
    if "content_release_id" not in _columns(bind, "chapter_runs"):
        op.add_column("chapter_runs", sa.Column("content_release_id", sa.Text))
    run_constraints = _constraints(bind, "chapter_runs")
    if "ck_chapter_runs_content_pin_version" not in run_constraints:
        op.create_check_constraint(
            "ck_chapter_runs_content_pin_version",
            "chapter_runs",
            "content_pin_version IN (1, 2)",
        )
    if "ck_chapter_runs_v2_release" not in run_constraints:
        op.create_check_constraint(
            "ck_chapter_runs_v2_release",
            "chapter_runs",
            "content_pin_version = 1 OR content_release_id IS NOT NULL",
        )
    if "fk_chapter_runs_content_release" not in run_constraints:
        op.create_foreign_key(
            "fk_chapter_runs_content_release",
            "chapter_runs",
            "content_releases",
            ["content_release_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    if "run_content_pins" not in tables:
        op.create_table(
            "run_content_pins",
            sa.Column("run_id", sa.Text, primary_key=True),
            sa.Column("slot", sa.Text, primary_key=True),
            sa.Column("kind", sa.Text, nullable=False),
            sa.Column("revision", sa.Text, nullable=False),
            sa.ForeignKeyConstraint(
                ["run_id"], ["chapter_runs.id"], ondelete="CASCADE"
            ),
        )
    pin_constraints = _constraints(bind, "run_content_pins")
    if "fk_run_content_pins_slot" not in pin_constraints:
        op.create_foreign_key(
            "fk_run_content_pins_slot",
            "run_content_pins",
            "content_pin_slots",
            ["slot", "kind"],
            ["slot", "kind"],
            ondelete="RESTRICT",
        )
    if "fk_run_content_pins_definition" not in pin_constraints:
        op.create_foreign_key(
            "fk_run_content_pins_definition",
            "run_content_pins",
            "content_definitions",
            ["kind", "revision"],
            ["kind", "revision"],
            ondelete="RESTRICT",
        )
    if "idx_run_content_pins_definition" not in _indexes(bind, "run_content_pins"):
        op.create_index(
            "idx_run_content_pins_definition",
            "run_content_pins",
            ["kind", "revision"],
        )

    if "run_generation_pins" not in tables:
        op.create_table(
            "run_generation_pins",
            sa.Column("run_id", sa.Text, primary_key=True),
            sa.Column("role", sa.Text, primary_key=True),
            sa.Column("prompt_version", sa.Text, nullable=False),
            sa.Column("response_schema_version", sa.Text, nullable=False),
            sa.Column("validator_rule_set_version", sa.Text),
            sa.Column("model_config_slot", sa.Text, nullable=False),
            sa.ForeignKeyConstraint(
                ["run_id"], ["chapter_runs.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(
                ["run_id", "model_config_slot"],
                ["run_content_pins.run_id", "run_content_pins.slot"],
                name="fk_run_generation_pins_model_slot",
                ondelete="CASCADE",
            ),
            sa.CheckConstraint(
                "role IN ('dialogue','assessor','final')",
                name="ck_run_generation_pins_role",
            ),
            sa.CheckConstraint(
                "(role = 'dialogue' AND model_config_slot = 'dialogue_model_config') OR "
                "(role = 'assessor' AND model_config_slot = 'assessor_model_config') OR "
                "(role = 'final' AND model_config_slot = 'final_model_config')",
                name="ck_run_generation_pins_model_slot",
            ),
            sa.CheckConstraint(
                "(role = 'assessor' AND validator_rule_set_version IS NOT NULL) OR "
                "(role <> 'assessor' AND validator_rule_set_version IS NULL)",
                name="ck_run_generation_pins_rule_set",
            ),
        )


def upgrade() -> None:
    bind = op.get_bind()
    _create_content_registry(bind)
    _create_release_tables(bind)
    release_id = _bootstrap_release(bind)
    _upgrade_pointers(bind, release_id)
    _create_pin_schema(bind)


def downgrade() -> None:
    bind = op.get_bind()
    # Dual-written legacy columns are sufficient to read every v2 run after downgrade.
    if "content_pin_version" in _columns(bind, "chapter_runs"):
        bind.execute(
            sa.text(
                "UPDATE chapter_runs SET content_pin_version = 1, content_release_id = NULL"
            )
        )
    for table in ("run_generation_pins", "run_content_pins"):
        if table in _tables(bind):
            op.drop_table(table)
    constraints = _constraints(bind, "chapter_runs")
    for name, kind in (
        ("fk_chapter_runs_content_release", "foreignkey"),
        ("ck_chapter_runs_v2_release", "check"),
        ("ck_chapter_runs_content_pin_version", "check"),
    ):
        if name in constraints:
            op.drop_constraint(name, "chapter_runs", type_=kind)
    columns = _columns(bind, "chapter_runs")
    if "content_release_id" in columns:
        op.drop_column("chapter_runs", "content_release_id")
    if "content_pin_version" in columns:
        op.drop_column("chapter_runs", "content_pin_version")

    if "content_pin_slots" in _tables(bind):
        op.drop_table("content_pin_slots")

    bind.execute(sa.text("DELETE FROM content_pointers WHERE state = 'RETIRED'"))
    pointer_constraints = _constraints(bind, "content_pointers")
    for name, kind in (
        ("ck_content_pointer_state", "check"),
        ("fk_content_pointers_release", "foreignkey"),
        ("fk_content_pointers_kind", "foreignkey"),
    ):
        if name in pointer_constraints:
            op.drop_constraint(name, "content_pointers", type_=kind)
    op.alter_column("content_pointers", "revision", existing_type=sa.Text(), nullable=False)
    for column in ("updated_by_release_id", "state"):
        if column in _columns(bind, "content_pointers"):
            op.drop_column("content_pointers", column)

    for table in (
        "content_release_pointers",
        "content_release_definitions",
        "content_release_head",
        "content_releases",
    ):
        if table in _tables(bind):
            op.drop_table(table)

    definition_constraints = _constraints(bind, "content_definitions")
    for name, kind in (
        ("ck_content_definitions_hash", "check"),
        ("fk_content_definitions_kind", "foreignkey"),
    ):
        if name in definition_constraints:
            op.drop_constraint(name, "content_definitions", type_=kind)
    for table in ("content_pointer_kinds", "content_kinds"):
        if table in _tables(bind):
            op.drop_table(table)
