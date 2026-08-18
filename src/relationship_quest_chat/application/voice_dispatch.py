"""Best-effort dispatch of the chapter's final line to the app's voice channel.

Ordinary turns are spoken by the generation worker (`chat_generation_worker.loop`) —
per sentence as they stream, or the whole line once after commit, by
`TtsDispatchMode`. `/finalize` is synchronous and has no job, so the committed
final line is sent here under the same mode, right after `record_completion`.
Failures are logged and never change the finalize result — the text is the truth;
audio is a courtesy.
"""

from __future__ import annotations

import logging

from relationship_quest_chat.domain.turn_output import TtsDispatchMode, segment_dialogue
from relationship_quest_chat.ports.turn_output import TtsClient, TtsUtterance, VoiceChannel

LOGGER = logging.getLogger("relationship_quest_chat.application.voice_dispatch")

FINAL_TURN_REF = "final"
FINAL_UTTERANCE_SEGMENT_ID = "final"


def speak_final_dialogue(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    dialogue: str,
    mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
) -> int:
    """Send `dialogue` to the channel; return how many requests were accepted.

    `SENTENCE`: one request per sentence, sequential (channel order = arrival
    order). `UTTERANCE`: one request carrying the whole line (seq 0). One attempt
    each, never raises. No client or no channel → 0 without calling anything.
    """

    if tts is None or channel is None:
        return 0
    if TtsDispatchMode(mode) is TtsDispatchMode.UTTERANCE:
        pieces = [(FINAL_UTTERANCE_SEGMENT_ID, dialogue)]
    else:
        pieces = [(f"final-{seq}", text) for seq, text in enumerate(segment_dialogue(dialogue))]
    accepted = 0
    for seq, (segment_id, text) in enumerate(pieces):
        utterance = TtsUtterance.build(
            channel=channel,
            run_id=run_id,
            turn_ref=FINAL_TURN_REF,
            seq=seq,
            segment_id=segment_id,
            text=text,
        )
        try:
            tts.speak(utterance)
        except Exception:
            LOGGER.exception("final dialogue TTS dispatch failed for %s seq %d", run_id, seq)
            continue
        accepted += 1
    return accepted
