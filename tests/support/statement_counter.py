"""Count SQL statements one engine executes inside a block.

A finalize is CPU and round-trip bound, so the number of statements it issues
is the regression signal for this work. The counter listens on the engine and
is removed when the block ends; nothing here reaches the application.
"""

from __future__ import annotations

from collections import Counter as _Counter
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import event


@dataclass
class Counter:
    total: int = 0
    commits: int = 0
    by_verb: dict[str, int] = field(default_factory=_Counter)


@contextmanager
def count_statements(engine):
    counter = Counter()

    def before(conn, cursor, statement, parameters, context, executemany):
        counter.total += 1
        counter.by_verb[statement.lstrip().split(None, 1)[0].upper()] += 1

    def committed(conn):
        counter.commits += 1

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "commit", committed)
    try:
        yield counter
    finally:
        event.remove(engine, "before_cursor_execute", before)
        event.remove(engine, "commit", committed)
