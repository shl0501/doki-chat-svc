"""Combined-turn (dialogue + assessment + objective offer) Core runtime, kept for the
historical evaluation runners (`evaluation/live.py`, `evaluation/chapter_live.py`) and
Golden v1~v4 regression material. Serving packages (`application`, `adapters/http`,
`assessment_worker`, `chat_generation_worker`) must not import this package —
`tests/test_hexagonal_boundaries.py` locks that."""
