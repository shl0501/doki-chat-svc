"""Deterministic wall-clock double for lease/backoff tests."""

from __future__ import annotations


class FakeClock:
    """저장소에 주입하는 벽시계 대역 — 잡 backoff와 lease 만료를 결정론적으로 만든다."""

    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self._now = now

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds
