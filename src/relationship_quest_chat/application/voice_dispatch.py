"""Best-effort dispatch of the chapter's final line to the app's voice channel.

Ordinary turns are spoken by the generation worker as sentences stream in
(`chat_generation_worker.loop`). `/finalize` is synchronous and has no job, so
the committed final line is sent here, sentence by sentence, right after
`record_completion`. Failures are logged and never change the finalize result —
the text is the truth; audio is a courtesy.
"""

from __future__ import annotations

import logging

from relationship_quest_chat.domain.turn_output import segment_dialogue
from relationship_quest_chat.ports.turn_output import TtsClient, TtsUtterance, VoiceChannel

LOGGER = logging.getLogger("relationship_quest_chat.application.voice_dispatch")

FINAL_TURN_REF = "final"


def speak_final_dialogue(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    dialogue: str,
) -> int:
    """Send `dialogue` sentence by sentence; return how many were accepted.

    One attempt per sentence, sequential (channel order = arrival order). Never
    raises. No client or no channel → 0 without calling anything.
    """

    if tts is None or channel is None:
        return 0
    accepted = 0
    for seq, text in enumerate(segment_dialogue(dialogue)):
        utterance = TtsUtterance.build(
            channel=channel,
            run_id=run_id,
            turn_ref=FINAL_TURN_REF,
            seq=seq,
            segment_id=f"final-{seq}",
            text=text,
        )
        try:
            tts.speak(utterance)
        except Exception:
            LOGGER.exception("final dialogue TTS dispatch failed for %s seq %d", run_id, seq)
            continue
        accepted += 1
    return accepted
