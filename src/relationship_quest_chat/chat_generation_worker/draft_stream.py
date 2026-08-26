"""Emit ephemeral generated-draft events without coupling to a transport."""

from __future__ import annotations

import time
from collections.abc import Callable
from uuid import uuid4

from relationship_quest_chat.domain.draft_stream import (
    MAX_DRAFT_NOTIFY_PAYLOAD_BYTES,
    DraftDelta,
    DraftEvent,
    DraftReset,
    DraftResetReason,
    encode_draft_event,
)
from relationship_quest_chat.domain.turn_output import GenerationJob
from relationship_quest_chat.ports.draft_events import DraftEventPublisher


class DraftDeltaEmitter:
    def __init__(
        self,
        job: GenerationJob,
        publisher: DraftEventPublisher,
        *,
        max_payload_bytes: int = MAX_DRAFT_NOTIFY_PAYLOAD_BYTES,
        draft_id_factory: Callable[[], str] = lambda: f"draft_{uuid4().hex}",
        clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        on_publish_failure: Callable[[Exception], None] | None = None,
    ) -> None:
        self._validate_payload_limit(max_payload_bytes)
        self.draft_id = draft_id_factory()
        self.enabled = True
        self._job = job
        self._publisher = publisher
        self._max_payload_bytes = max_payload_bytes
        self._clock_ms = clock_ms
        self._on_publish_failure = on_publish_failure
        self._next_seq = 0
        self._published = False

    @staticmethod
    def _validate_payload_limit(max_payload_bytes: int) -> None:
        if isinstance(max_payload_bytes, bool) or not isinstance(max_payload_bytes, int):
            raise ValueError("draft payload limit must be an integer")
        if max_payload_bytes > MAX_DRAFT_NOTIFY_PAYLOAD_BYTES:
            raise ValueError("draft payload limit exceeds maximum")
        minimum_delta = DraftDelta(
            generation_job_id="a",
            run_id="a",
            turn_no=1,
            draft_id="a",
            seq=0,
            text="a",
            published_at_unix_ms=0,
        )
        minimum_bytes = len(encode_draft_event(minimum_delta).encode("utf-8"))
        if max_payload_bytes < minimum_bytes:
            raise ValueError("draft payload limit is too small")

    @property
    def has_published(self) -> bool:
        return self._published

    def emit(self, text: str) -> None:
        remaining = text
        while self.enabled and remaining:
            published_at_unix_ms = self._clock_ms()
            prefix = self._largest_fitting_prefix(remaining, published_at_unix_ms)
            if not prefix:
                self._disable(ValueError("draft payload limit is too small"))
                return
            event = self._delta(prefix, published_at_unix_ms=published_at_unix_ms)
            if not self._publish(event):
                return
            self._published = True
            self._next_seq += 1
            remaining = remaining[len(prefix) :]

    def reset(self, reason: DraftResetReason) -> None:
        if not self.enabled or not self._published:
            return
        self._publish(
            DraftReset(
                generation_job_id=self._job.job_id,
                run_id=self._job.run_id,
                turn_no=self._job.turn_no,
                discarded_draft_id=self.draft_id,
                reason_code=reason,
                published_at_unix_ms=self._clock_ms(),
            )
        )

    def _delta(self, text: str, *, published_at_unix_ms: int | None = None) -> DraftDelta:
        return DraftDelta(
            generation_job_id=self._job.job_id,
            run_id=self._job.run_id,
            turn_no=self._job.turn_no,
            draft_id=self.draft_id,
            seq=self._next_seq,
            text=text,
            published_at_unix_ms=(
                self._clock_ms() if published_at_unix_ms is None else published_at_unix_ms
            ),
        )

    def _largest_fitting_prefix(self, text: str, published_at_unix_ms: int) -> str:
        low = 1
        high = len(text)
        best = ""
        while low <= high:
            middle = (low + high) // 2
            candidate = text[:middle]
            event = self._delta(candidate, published_at_unix_ms=published_at_unix_ms)
            if len(encode_draft_event(event).encode("utf-8")) <= self._max_payload_bytes:
                best = candidate
                low = middle + 1
            else:
                high = middle - 1
        return best

    def _publish(self, event: DraftEvent) -> bool:
        try:
            encoded = encode_draft_event(event)
            payload_bytes = len(encoded.encode("utf-8"))
            if (
                payload_bytes > self._max_payload_bytes
                or payload_bytes > MAX_DRAFT_NOTIFY_PAYLOAD_BYTES
            ):
                self._disable(ValueError("draft event payload exceeds configured limit"))
                return False
            self._publisher.publish(event)
        except Exception as failure:
            self._disable(failure)
            return False
        return True

    def _disable(self, failure: Exception) -> None:
        if not self.enabled:
            return
        self.enabled = False
        if self._on_publish_failure is not None:
            try:
                self._on_publish_failure(failure)
            except Exception:
                pass
