"""One-cycle alias module (hex alignment B) — re-exports `adapters.outbound.catalog`."""

from relationship_quest_chat.adapters.outbound.catalog import (
    OUTBOUND_INTERNAL_APIS,
    TTS_SYNTHESIZE,
    VOD_RENDER,
    OutboundInternalApi,
)

__all__ = ["OUTBOUND_INTERNAL_APIS", "TTS_SYNTHESIZE", "VOD_RENDER", "OutboundInternalApi"]
