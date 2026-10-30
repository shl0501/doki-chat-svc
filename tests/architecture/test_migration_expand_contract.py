"""파괴적 마이그레이션은 선언 없이 들어오지 않는다 — expand/contract 가드.

배포는 migrate 잡이 먼저 돌고 그 뒤 API 가 롤링으로 교체된다. 그 사이 구이미지가 새 스키마 위에서
돈다. 컬럼·테이블 drop, rename, 기본값 없는 NOT NULL 추가는 그 창에서 구이미지의 쿼리를 깨뜨린다.
runbook(docs/runbooks/chat-svc-deploy-rollback.md "destructive contract migration 은 별도
release")의 규칙을 기계적으로 세운다(dev 무중단 점검 7단계) — "구이미지가 더는 읽지 않는다"는
확인을 파일 안에 `contract-step:` 한 줄로 남겨야 들어온다.

    # contract-step: presentation_jobs 는 inline generation 전환(0018) 뒤 어떤 릴리스도 읽지 않는다

이 리비전 이전 파일은 기준선으로 두고 보지 않는다(이미 적용됐고 되돌릴 일도 아니다).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
# 이 번호까지는 기준선 — 가드 도입(2026-10-31) 이전에 이미 적용된 리비전.
BASELINE_REVISION = 29
MARKER = re.compile(r"contract-step:\s*\S")

OP_CALL = re.compile(r"^\s*op\.", re.M)
DOCSTRING_OR_COMMENT = re.compile(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|#[^\n]*')
# 원문 SQL(op.execute·bind.execute) — 구이미지가 새 스키마 위에서 깨지는 모양
RAW_SQL = [
    (re.compile(r"\bDROP\s+(TABLE|COLUMN)\b", re.I), "raw DROP"),
    (re.compile(r"\bRENAME\s+(COLUMN|TO)\b", re.I), "raw RENAME"),
    (
        re.compile(r"\bALTER\s+COLUMN\b[^;]*\b(SET\s+NOT\s+NULL|TYPE|DROP\s+DEFAULT)\b", re.I),
        "raw ALTER COLUMN",
    ),
]


def _op_chunks(source: str) -> list[str]:
    """`op.` 호출 단위로 자른다 — 괄호 중첩(sa.Column(...))을 정규식으로 넘지 않기 위해."""
    starts = [m.start() for m in OP_CALL.finditer(source)]
    return [source[a:b] for a, b in zip(starts, starts[1:] + [len(source)], strict=True)]


def destructive_hits(source: str) -> list[str]:
    hits: list[str] = []
    for chunk in _op_chunks(source):
        head = chunk.lstrip()
        if head.startswith("op.drop_column("):
            hits.append("drop_column")
        elif head.startswith("op.drop_table("):
            hits.append("drop_table")
        elif head.startswith("op.rename_table("):
            hits.append("rename_table")
        elif head.startswith("op.alter_column("):
            if "new_column_name" in chunk:
                hits.append("rename column")
            if re.search(r"\bnullable\s*=\s*False", chunk):
                hits.append("alter_column nullable=False")
            if re.search(r"\btype_\s*=", chunk):
                hits.append("alter_column type_")
        elif head.startswith("op.add_column("):
            if re.search(r"\bnullable\s*=\s*False", chunk) and "server_default" not in chunk:
                hits.append("add_column nullable=False without server_default")
    code = DOCSTRING_OR_COMMENT.sub("", source)  # 설명문의 "drop" 은 보지 않는다
    hits.extend(label for pattern, label in RAW_SQL if pattern.search(code))
    return list(dict.fromkeys(hits))


def _revision_number(path: Path) -> int | None:
    head = path.name.split("_", 1)[0]
    return int(head) if head.isdigit() else None


def _guarded_files() -> list[Path]:
    return sorted(
        p
        for p in VERSIONS.glob("*.py")
        if (n := _revision_number(p)) is not None and n > BASELINE_REVISION
    )


@pytest.mark.parametrize("path", _guarded_files(), ids=lambda p: p.name)
def test_destructive_migration_declares_contract_step(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    hits = destructive_hits(source)
    if not hits:
        return
    assert MARKER.search(source), (
        f"{path.name}: 구이미지를 깨는 변경({', '.join(hits)})인데 'contract-step:' 선언이 없다. "
        "롤링 창에서 구이미지가 그 컬럼·테이블을 더는 읽지 않는다는 근거를 파일에 한 줄로 적거나, "
        "expand(추가·nullable·server_default) 단계로 나눠 이번 릴리스에서는 빼라."
    )


def test_guard_sees_new_revisions() -> None:
    numbers = [n for p in VERSIONS.glob("*.py") if (n := _revision_number(p)) is not None]
    assert max(numbers) >= BASELINE_REVISION


def test_patterns_catch_the_known_shapes() -> None:
    assert destructive_hits('op.drop_table("presentation_jobs")') == ["drop_table"]
    assert destructive_hits('op.add_column("t", sa.Column("x", sa.Text(), nullable=False))') == [
        "add_column nullable=False without server_default"
    ]
    assert (
        destructive_hits(
            'op.add_column("t", sa.Column("x", sa.Text(), nullable=False, server_default="ko"))'
        )
        == []
    )
    create = 'op.create_table("t", sa.Column("id", sa.Integer(), nullable=False))'
    assert destructive_hits(create) == []
    assert destructive_hits('op.execute("ALTER TABLE t ALTER COLUMN c SET NOT NULL")') == [
        "raw ALTER COLUMN"
    ]
