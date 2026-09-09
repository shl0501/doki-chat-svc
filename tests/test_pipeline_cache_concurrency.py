"""An eviction cannot invalidate a concurrent hit before its recency update."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event

from relationship_quest_chat.application.pipeline_cache import LruCache


def test_concurrent_hit_and_eviction_return_the_observed_pipeline() -> None:
    read_started = Event()
    release_read = Event()
    writer_started = Event()

    class PausedRead(OrderedDict):
        def get(self, key, default=None):
            result = super().get(key, default)
            if key == "old":
                read_started.set()
                assert release_read.wait(2)
            return result

    cache: LruCache[str, object] = LruCache(max_entries=1)
    old, new = object(), object()
    cache._items = PausedRead()
    cache["old"] = old

    def replace():
        writer_started.set()
        cache["new"] = new

    with ThreadPoolExecutor(max_workers=2) as executor:
        reader = executor.submit(cache.get, "old")
        try:
            assert read_started.wait(2)
            writer = executor.submit(replace)
            assert writer_started.wait(2)
            try:
                writer.result(timeout=0.1)
            except TimeoutError:
                # A synchronized cache keeps the writer behind the active hit.
                pass
        finally:
            release_read.set()
        assert reader.result(timeout=2) is old
        writer.result(timeout=2)

    assert len(cache) == 1
    assert "old" not in cache
    assert cache.get("new") is new
