"""Versioned content, release, pointer, and run-pin PostgreSQL tables.

This metadata stays separate from the chat metadata because migration 0001 creates the
chat schema with ``create_all`` while migration 0002 owns the original content tables.
Migration 0004 upgrades those tables and creates the remaining tables explicitly.

Content bodies remain TEXT, not JSONB: the byte-level source digest is part of the
prompt/evaluation provenance contract and JSONB would discard formatting and key order.
"""

from __future__ import annotations

import sqlalchemy as sa

CONTENT_SCHEMA = "content"
content_metadata = sa.MetaData(schema=CONTENT_SCHEMA)


content_kinds = sa.Table(
    "content_kinds",
    content_metadata,
    sa.Column("kind", sa.Text, primary_key=True),
    sa.Column("description", sa.Text, nullable=False),
    sa.Column(
        "created_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
)

content_pointer_kinds = sa.Table(
    "content_pointer_kinds",
    content_metadata,
    sa.Column(
        "kind",
        sa.Text,
        sa.ForeignKey("content_kinds.kind", ondelete="RESTRICT"),
        primary_key=True,
    ),
)

content_definitions = sa.Table(
    "content_definitions",
    content_metadata,
    sa.Column(
        "kind",
        sa.Text,
        sa.ForeignKey("content_kinds.kind", ondelete="RESTRICT"),
        primary_key=True,
    ),
    sa.Column("revision", sa.Text, primary_key=True),
    sa.Column("content", sa.Text, nullable=False),
    sa.Column("content_hash", sa.Text, nullable=False),
    sa.Column(
        "published_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.CheckConstraint(
        "content_hash ~ '^[0-9a-f]{64}$'", name="ck_content_definitions_hash"
    ),
)

content_releases = sa.Table(
    "content_releases",
    content_metadata,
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
        "manifest_hash ~ '^[0-9a-f]{64}$'", name="ck_content_releases_manifest_hash"
    ),
)

content_release_head = sa.Table(
    "content_release_head",
    content_metadata,
    sa.Column("singleton", sa.SmallInteger, primary_key=True, server_default=sa.text("1")),
    sa.Column(
        "release_id",
        sa.Text,
        sa.ForeignKey("content_releases.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.CheckConstraint("singleton = 1", name="ck_content_release_head_singleton"),
)

content_release_definitions = sa.Table(
    "content_release_definitions",
    content_metadata,
    sa.Column(
        "release_id",
        sa.Text,
        sa.ForeignKey("content_releases.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    sa.Column("kind", sa.Text, primary_key=True),
    sa.Column("revision", sa.Text, primary_key=True),
    sa.ForeignKeyConstraint(
        ["kind", "revision"],
        ["content_definitions.kind", "content_definitions.revision"],
        name="fk_content_release_definitions_definition",
        ondelete="RESTRICT",
    ),
)

content_release_pointers = sa.Table(
    "content_release_pointers",
    content_metadata,
    sa.Column(
        "release_id",
        sa.Text,
        sa.ForeignKey("content_releases.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    sa.Column(
        "kind",
        sa.Text,
        sa.ForeignKey("content_pointer_kinds.kind", ondelete="RESTRICT"),
        primary_key=True,
    ),
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("revision", sa.Text),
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

content_pointers = sa.Table(
    "content_pointers",
    content_metadata,
    sa.Column(
        "kind",
        sa.Text,
        sa.ForeignKey("content_pointer_kinds.kind", ondelete="RESTRICT"),
        primary_key=True,
    ),
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("state", sa.Text, nullable=False, server_default=sa.text("'ACTIVE'")),
    sa.Column("revision", sa.Text),
    sa.Column(
        "updated_by_release_id",
        sa.Text,
        sa.ForeignKey("content_releases.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.ForeignKeyConstraint(
        ["kind", "revision"],
        ["content_definitions.kind", "content_definitions.revision"],
        name="fk_content_pointers_definition",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint(
        "(state = 'ACTIVE' AND revision IS NOT NULL) OR "
        "(state = 'RETIRED' AND revision IS NULL)",
        name="ck_content_pointer_state",
    ),
)

content_pin_slots = sa.Table(
    "content_pin_slots",
    content_metadata,
    sa.Column("slot", sa.Text, primary_key=True),
    sa.Column(
        "kind",
        sa.Text,
        sa.ForeignKey("content_kinds.kind", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.UniqueConstraint("slot", "kind", name="uq_content_pin_slots_slot_kind"),
)


__all__ = [
    "CONTENT_SCHEMA",
    "content_definitions",
    "content_kinds",
    "content_metadata",
    "content_pin_slots",
    "content_pointer_kinds",
    "content_pointers",
    "content_release_definitions",
    "content_release_head",
    "content_release_pointers",
    "content_releases",
]
