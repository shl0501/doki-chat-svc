"""One-cycle alias module (hex alignment B) — re-exports `adapters.outbound.vod`."""

from relationship_quest_chat.adapters.outbound.vod import (
    HttpVodClient,
    LocalVodClient,
    VodHttpError,
    vod_client_for,
)

__all__ = ["HttpVodClient", "LocalVodClient", "VodHttpError", "vod_client_for"]
