"""Deterministic wall-clock double for lease and backoff tests."""

from __future__ import annotations


class FakeClock:
    """A clock the test advances by hand; `now` is public so tests can also set it."""

    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds
