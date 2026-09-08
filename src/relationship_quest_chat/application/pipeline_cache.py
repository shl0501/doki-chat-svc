"""Bounded reuse cache for compiled chapter pipelines.

A pipeline is keyed by the three content version ids, the lineage archive digests and
the pinned background. The archive digests are what make the key space unbounded: every
call a user finishes adds one more archive to the lineage, so the next call has a key no
earlier call had. An unbounded dict therefore grows for the life of the process and
never evicts — the cost is memory, not correctness, but it is monotone.

The access pattern is "the same handful of keys over and over, then never again", so a
small LRU keeps every hot key and drops exactly the cold ones.
"""

from __future__ import annotations

from collections import OrderedDict
from threading import RLock

PIPELINE_CACHE_MAX_ENTRIES = 64


class LruCache[K, V]:
    """`get`/`[]=`만 가진 최소 LRU — 호출부는 dict를 쓰듯 쓴다."""

    def __init__(self, max_entries: int = PIPELINE_CACHE_MAX_ENTRIES) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self._max_entries = max_entries
        self._items: OrderedDict[K, V] = OrderedDict()
        self._lock = RLock()

    def get(self, key: K) -> V | None:
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def __setitem__(self, key: K, value: V) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return key in self._items

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


__all__ = ["PIPELINE_CACHE_MAX_ENTRIES", "LruCache"]
