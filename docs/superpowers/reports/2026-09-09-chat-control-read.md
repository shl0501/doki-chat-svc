# C2 local control-read verification

Implemented an owner-filtered scalar read in one SELECT. It joins only the run,
its pinned version references, the pinned chapter's scalar turn limit, and the
unique lifecycle command. It does not load transcript, assessment/event lists,
content payloads, or opening dialogue. FREE has no remaining-turn limit. This
internal interface is separate from the unchanged public lifecycle-status DTO.

The repository reuses content already loaded for a header. The public pinned
content loader retains membership validation on every call and maintains a
128-entry / 32 MiB accounted serialized-payload LRU, keyed by the full release,
character, chapter, and generation version reference. It returns independent
materializations. Oversized entries are not retained. Transaction-local content
loading is deliberately uncached: callers may see unpublished writes that must
not enter a process cache. This also means the cache is not claimed to eliminate
all content reads in the current generation path.

Evidence: tests were first observed failing for absent control read and duplicate
content loads (two instead of one), and later for the absent cache. The final
C2 target suite passes on an isolated PostgreSQL 17.6-alpine instance at port
55443 with gate-owned database rqc_test_control. Tests cover 10/100/1,000 transcript
rows, forbidden payload/history SELECTs, owner concealment, FREE, lifecycle
admission closure, release pins, cache membership validation, entry eviction,
byte bypass, and a transaction held open across scalar reads.

Limits: stateVersion remains the existing run CAS version. Existing projector
writes do not increment it, so this value must not be used as a monotonic token
for all control-state/event changes until the writer migration is complete.
The held-transaction test verifies snapshot visibility, not a full concurrent
projector shadow comparison. Session-head selection and incremental execution
state/projector changes (C3/C4) remain separate. The HTTP v2 integration is owned
by the parent task. Full history and prompt assembly are unchanged. No scale,
backpressure, or release gate is claimed by these tests.
