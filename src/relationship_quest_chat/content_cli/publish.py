"""`data/` → `content_definitions` 발행과 드리프트 검사 (설계 §7).

publish는 **단일 트랜잭션**이다. 이미 발행된 `(kind, revision)`의 내용이 달라졌으면 그 자리에서
전체를 롤백한다(§7.2-4a) — 이것이 "versioned 자산 제자리 수정 금지"를 기계적으로 강제하는
지점이고, 파일 로더의 in-process `ImmutableAssetChanged`가 프로세스 수명 동안만 하던 일을
영구화한 것이다.

보고에는 **본문을 절대 싣지 않는다**(§14-12). 건수와 식별자만 돌려준다.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
    content_release_definitions,
    content_release_head,
    content_release_pointers,
    content_releases,
)
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree


@dataclass(frozen=True, slots=True)
class PublishReport:
    created: int
    unchanged: int
    pointers_updated: int
    release_id: str | None = None


@dataclass(frozen=True, slots=True)
class DriftFinding:
    kind: str
    key: str  # revision 또는 pointer key
    reason: str  # "hash_mismatch" | "missing_in_db" | "pointer_mismatch"


class ContentPublishError(RuntimeError):
    """발행 경로의 실패."""


class ImmutableContentChanged(ContentPublishError):
    """이미 발행된 revision의 내용이 달라졌다 — 전체를 롤백한다."""


class ContentReleaseHeadConflict(ContentPublishError):
    def __init__(self, *, expected_release_id: str, current_release_id: str | None) -> None:
        self.expected_release_id = expected_release_id
        self.current_release_id = current_release_id
        super().__init__(
            "content release head conflict: "
            f"expected={expected_release_id!r}, current={current_release_id!r}"
        )


def publish(
    *,
    data_dir: Path,
    engine: sa.Engine,
    expected_release_id: str | None = None,
) -> PublishReport:
    tree = load_data_tree(data_dir)
    validate_tree(tree)
    created = 0
    unchanged = 0
    pointers_updated = 0
    manifest_hash = _manifest_hash(tree)
    release_id: str | None = None
    with engine.begin() as conn:
        # A row lock cannot serialize the very first publish because no head row exists
        # yet. One transaction-scoped advisory lock covers both empty and populated DBs.
        conn.execute(
            sa.text(
                "SELECT pg_advisory_xact_lock("
                "hashtext('relationship-quest-content-publish'))"
            )
        )
        head = conn.execute(
            sa.select(content_release_head.c.release_id, content_releases.c.manifest_hash)
            .select_from(
                content_release_head.join(
                    content_releases,
                    content_releases.c.id == content_release_head.c.release_id,
                )
            )
            .where(content_release_head.c.singleton == 1)
            .with_for_update()
        ).one_or_none()
        current_release_id = head.release_id if head is not None else None
        if expected_release_id is not None and current_release_id != expected_release_id:
            raise ContentReleaseHeadConflict(
                expected_release_id=expected_release_id,
                current_release_id=current_release_id,
            )
        for definition in tree.definitions:
            existing = conn.execute(
                sa.select(
                    content_definitions.c.content_hash,
                    content_definitions.c.content,
                ).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).one_or_none()
            if existing is not None:
                stored_hash, stored_content = existing
                if (
                    stored_hash != definition.content_hash
                    or hashlib.sha256(stored_content.encode("utf-8")).hexdigest()
                    != definition.content_hash
                ):
                    raise ImmutableContentChanged(
                        f"published {definition.kind} revision changed in place: "
                        f"{definition.revision} ({definition.path.name})"
                    )
                unchanged += 1
                continue
            conn.execute(
                sa.insert(content_definitions).values(
                    kind=definition.kind,
                    revision=definition.revision,
                    content=definition.content_text,
                    content_hash=definition.content_hash,
                )
            )
            stored = conn.execute(
                sa.select(content_definitions.c.content).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).scalar_one()
            # §5.2의 바이트 왕복 재확인 — TEXT 왕복이 원본 바이트를 보존하지 못하면 여기서 죽는다.
            if hashlib.sha256(stored.encode("utf-8")).hexdigest() != definition.content_hash:
                raise ContentPublishError(
                    f"stored bytes differ from the source file: "
                    f"{definition.kind}/{definition.revision}"
                )
            created += 1
        if (
            head is not None
            and head.manifest_hash == manifest_hash
            and _current_pointers_match(conn, tree)
        ):
            return PublishReport(
                created=created,
                unchanged=unchanged,
                pointers_updated=0,
                release_id=head.release_id,
            )
        release_id = f"release-{uuid.uuid4().hex}"
        conn.execute(
            sa.insert(content_releases).values(
                id=release_id,
                previous_release_id=(head.release_id if head is not None else None),
                source_commit=os.environ.get("RQC_CONTENT_SOURCE_COMMIT"),
                manifest_hash=manifest_hash,
                published_by=os.environ.get("RQC_CONTENT_PUBLISHED_BY"),
            )
        )
        if tree.definitions:
            conn.execute(
                sa.insert(content_release_definitions),
                [
                    {
                        "release_id": release_id,
                        "kind": definition.kind,
                        "revision": definition.revision,
                    }
                    for definition in tree.definitions
                ],
            )
        release_pointer_rows = [
            {
                "release_id": release_id,
                "kind": kind,
                "key": key,
                "state": "ACTIVE",
                "revision": revision,
            }
            for kind, key, revision in tree.pointers
        ] + [
            {
                "release_id": release_id,
                "kind": kind,
                "key": key,
                "state": "RETIRED",
                "revision": None,
            }
            for kind, key in tree.retired_pointers
        ]
        if release_pointer_rows:
            conn.execute(sa.insert(content_release_pointers), release_pointer_rows)

        declared = {(kind, key) for kind, key, _ in tree.pointers} | set(
            tree.retired_pointers
        )
        if tree.explicit_pointer_manifest:
            undeclared = set(
                conn.execute(
                    sa.select(content_pointers.c.kind, content_pointers.c["key"]).where(
                        content_pointers.c.state == "ACTIVE"
                    )
                )
            ) - declared
            if undeclared:
                names = ", ".join(f"{kind}/{key}" for kind, key in sorted(undeclared))
                raise ContentPublishError(
                    f"active DB pointers are absent from the manifest; retire explicitly: {names}"
                )
        for kind, key, revision in tree.pointers:
            current = conn.execute(
                sa.select(content_pointers.c.state, content_pointers.c.revision).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).one_or_none()
            conn.execute(
                pg_insert(content_pointers)
                .values(
                    kind=kind,
                    key=key,
                    state="ACTIVE",
                    revision=revision,
                    updated_by_release_id=release_id,
                )
                .on_conflict_do_update(
                    index_elements=["kind", "key"],
                    set_={
                        "state": "ACTIVE",
                        "revision": revision,
                        "updated_by_release_id": release_id,
                        "updated_at": sa.text("now()"),
                    },
                )
            )
            if current is None or tuple(current) != ("ACTIVE", revision):
                pointers_updated += 1
        for kind, key in tree.retired_pointers:
            current = conn.execute(
                sa.select(content_pointers.c.state).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).scalar_one_or_none()
            conn.execute(
                pg_insert(content_pointers)
                .values(
                    kind=kind,
                    key=key,
                    state="RETIRED",
                    revision=None,
                    updated_by_release_id=release_id,
                )
                .on_conflict_do_update(
                    index_elements=["kind", "key"],
                    set_={
                        "state": "RETIRED",
                        "revision": None,
                        "updated_by_release_id": release_id,
                        "updated_at": sa.text("now()"),
                    },
                )
            )
            if current != "RETIRED":
                pointers_updated += 1
        conn.execute(
            pg_insert(content_release_head)
            .values(singleton=1, release_id=release_id)
            .on_conflict_do_update(
                index_elements=["singleton"], set_={"release_id": release_id}
            )
        )
    return PublishReport(
        created=created,
        unchanged=unchanged,
        pointers_updated=pointers_updated,
        release_id=release_id,
    )


def _manifest_hash(tree) -> str:
    payload = {
        "definitions": sorted(
            (definition.kind, definition.revision, definition.content_hash)
            for definition in tree.definitions
        ),
        "pointers": sorted(
            [(kind, key, "ACTIVE", revision) for kind, key, revision in tree.pointers]
            + [(kind, key, "RETIRED", None) for kind, key in tree.retired_pointers]
        ),
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _current_pointers_match(conn: sa.Connection, tree) -> bool:
    expected = {
        (kind, key): ("ACTIVE", revision) for kind, key, revision in tree.pointers
    } | {(kind, key): ("RETIRED", None) for kind, key in tree.retired_pointers}
    actual = {
        (row.kind, row.key): (row.state, row.revision)
        for row in conn.execute(
            sa.select(
                content_pointers.c.kind,
                content_pointers.c["key"],
                content_pointers.c.state,
                content_pointers.c.revision,
            )
        )
    }
    if tree.explicit_pointer_manifest:
        return actual == expected
    return all(actual.get(identity) == target for identity, target in expected.items())


def verify(*, data_dir: Path, engine: sa.Engine) -> tuple[DriftFinding, ...]:
    """드리프트는 셋뿐이다 (§7.1). **DB에만 있고 파일에 없는 revision은 드리프트가 아니다** —
    append-only 이력과 테스트 픽스처 발행이 정상적으로 만드는 상태다.

    pointer가 가리키는 revision 자체가 아직 `missing_in_db`이면 pointer는 검사하지 않는다 —
    그 target이 없다는 사실은 이미 `missing_in_db`로 보고되고, 거기 더해 `pointer_mismatch`를
    얹으면 발행 전 트리 하나가 같은 원인으로 이중 보고된다(발행 전 실 데이터가 정확히 이
    상태다 — publish 안내 메시지는 `missing_in_db`만 약속한다).
    """

    tree = load_data_tree(data_dir)
    findings: list[DriftFinding] = []
    present: set[tuple[str, str]] = set()
    with engine.connect() as conn:
        for definition in tree.definitions:
            existing = conn.execute(
                sa.select(
                    content_definitions.c.content_hash,
                    content_definitions.c.content,
                ).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).one_or_none()
            if existing is None:
                findings.append(
                    DriftFinding(definition.kind, definition.revision, "missing_in_db")
                )
                continue
            present.add((definition.kind, definition.revision))
            stored_hash, stored_content = existing
            if (
                stored_hash != definition.content_hash
                or hashlib.sha256(stored_content.encode("utf-8")).hexdigest()
                != definition.content_hash
            ):
                findings.append(
                    DriftFinding(definition.kind, definition.revision, "hash_mismatch")
                )
        for kind, key, revision in tree.pointers:
            if (kind, revision) not in present:
                continue
            current = conn.execute(
                sa.select(content_pointers.c.revision).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).scalar_one_or_none()
            if current != revision:
                findings.append(DriftFinding(kind, key, "pointer_mismatch"))
        for kind, key in tree.retired_pointers:
            current = conn.execute(
                sa.select(content_pointers.c.state, content_pointers.c.revision).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).one_or_none()
            if current is None or tuple(current) != ("RETIRED", None):
                findings.append(DriftFinding(kind, key, "pointer_mismatch"))
        if tree.explicit_pointer_manifest:
            declared = {(kind, key) for kind, key, _ in tree.pointers} | set(
                tree.retired_pointers
            )
            active = set(
                conn.execute(
                    sa.select(content_pointers.c.kind, content_pointers.c["key"]).where(
                        content_pointers.c.state == "ACTIVE"
                    )
                )
            )
            for kind, key in sorted(active - declared):
                findings.append(DriftFinding(kind, key, "undeclared_active_pointer"))
    return tuple(findings)


__all__ = [
    "ContentPublishError",
    "ContentReleaseHeadConflict",
    "DriftFinding",
    "ImmutableContentChanged",
    "PublishReport",
    "publish",
    "verify",
]
