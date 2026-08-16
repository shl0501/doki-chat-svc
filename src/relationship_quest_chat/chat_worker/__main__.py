"""One-cycle alias entrypoint (hex alignment B) — `python -m relationship_quest_chat.chat_worker`
runs the assessment worker."""

from relationship_quest_chat.assessment_worker.__main__ import main

if __name__ == "__main__":  # pragma: no cover - 콘솔 스크립트 경로
    raise SystemExit(main())
