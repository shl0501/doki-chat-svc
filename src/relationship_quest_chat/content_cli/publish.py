"""`data/` → `content_definitions` 발행과 드리프트 검사 (설계 §7).

publish는 **단일 트랜잭션**이다. 이미 발행된 `(kind, revision)`의 내용이 달라졌으면 그 자리에서
전체를 롤백한다(§7.2-4a) — 이것이 "versioned 자산 제자리 수정 금지"를 기계적으로 강제하는
지점이고, 파일 로더의 in-process `ImmutableAssetChanged`가 프로세스 수명 동안만 하던 일을
영구화한 것이다.

보고에는 **본문을 절대 싣지 않는다**(§14-12). 건수와 식별자만 돌려준다.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
)
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree


@dataclass(frozen=True, slots=True)
class PublishReport:
    created: int
    unchanged: int
    pointers_updated: int


@dataclass(frozen=True, slots=True)
class DriftFinding:
    kind: str
    key: str  # revision 또는 pointer key
    reason: str  # "hash_mismatch" | "missing_in_db" | "pointer_mismatch"


class ContentPublishError(RuntimeError):
    """발행 경로의 실패."""


class ImmutableContentChanged(ContentPublishError):
    """이미 발행된 revision의 내용이 달라졌다 — 전체를 롤백한다."""


def publish(*, data_dir: Path, engine: sa.Engine) -> PublishReport:
    tree = load_data_tree(data_dir)
    validate_tree(tree)
    created = 0
    unchanged = 0
    pointers_updated = 0
    with engine.begin() as conn:
        for definition in tree.definitions:
            existing = conn.execute(
                sa.select(content_definitions.c.content_hash).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing != definition.content_hash:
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
        for kind, key, revision in tree.pointers:
            current = conn.execute(
                sa.select(content_pointers.c.revision).where(
                    content_pointers.c.kind == kind,
                    content_pointers.c["key"] == key,
                )
            ).scalar_one_or_none()
            if current == revision:
                continue
            conn.execute(
                pg_insert(content_pointers)
                .values(kind=kind, key=key, revision=revision)
                .on_conflict_do_update(
                    index_elements=["kind", "key"],
                    set_={"revision": revision, "updated_at": sa.text("now()")},
                )
            )
            pointers_updated += 1
    return PublishReport(
        created=created, unchanged=unchanged, pointers_updated=pointers_updated
    )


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
                sa.select(content_definitions.c.content_hash).where(
                    content_definitions.c.kind == definition.kind,
                    content_definitions.c.revision == definition.revision,
                )
            ).scalar_one_or_none()
            if existing is None:
                findings.append(
                    DriftFinding(definition.kind, definition.revision, "missing_in_db")
                )
                continue
            present.add((definition.kind, definition.revision))
            if existing != definition.content_hash:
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
    return tuple(findings)


__all__ = [
    "ContentPublishError",
    "DriftFinding",
    "ImmutableContentChanged",
    "PublishReport",
    "publish",
    "verify",
]
