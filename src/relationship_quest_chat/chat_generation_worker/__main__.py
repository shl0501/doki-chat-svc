"""Executable entry point for the asynchronous generation-job worker."""

from __future__ import annotations

import argparse
import time

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import PostgresSplitRunRepository
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment
from relationship_quest_chat.ports.turn_output import AudioResult, VideoResult


class _LocalText:
    def generate(self, job: GenerationJob) -> tuple[TextSegment, ...]:
        return (TextSegment("character-0", job.user_text),)


class _LocalTts:
    def synthesize(self, segment_id: str, text: str) -> AudioResult:
        return AudioResult(f"local-audio://{segment_id}")


class _LocalMedia:
    def render_turn(
        self, run_id: str, turn_no: int, preset_id: str, audio_refs: tuple[str, ...]
    ) -> VideoResult:
        return VideoResult(f"local-video://{run_id}/{turn_no}")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="relationship-quest-generation-worker")
    parser.add_argument("--once", action="store_true", help="drain one claimed batch and exit")
    parser.add_argument("--poll-seconds", type=float, default=0.5)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    settings = RuntimeSettings.from_env()
    engine = build_postgres_engine(settings, role="runtime")
    content_source = PostgresContentSource(engine)
    worker = GenerationWorker(
        PostgresSplitRunRepository(engine, content_source=content_source),
        text=_LocalText(),
        tts=_LocalTts(),
        media=_LocalMedia(),
    )
    if args.once:
        worker.run_once()
        return 0
    while True:
        if worker.run_once() == 0:
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
