"""One-cycle alias module (hex alignment B) — re-exports `adapters.outbound.tts`."""

from relationship_quest_chat.adapters.outbound.tts import (
    HttpTtsClient,
    LocalTtsClient,
    TtsHttpError,
    tts_client_for,
)

__all__ = ["HttpTtsClient", "LocalTtsClient", "TtsHttpError", "tts_client_for"]
