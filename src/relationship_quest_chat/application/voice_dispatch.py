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
from collections.abc import Sequence

from relationship_quest_chat.domain.turn_output import (
    TextSegment,
    TtsDispatchMode,
    segment_dialogue,
)
from relationship_quest_chat.ports.turn_output import TtsClient, TtsUtterance, VoiceChannel

LOGGER = logging.getLogger("relationship_quest_chat.application.voice_dispatch")

FINAL_TURN_REF = "final"
UTTERANCE_SEGMENT_ID = "utterance"


def speak_committed_segments(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    turn_ref: str,
    segments: Sequence[TextSegment],
    mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
) -> int:
    """커밋된 segments를 채널에 보낸다. 수락된 요청 수를 돌려주고 절대 raise하지 않는다.

    SENTENCE는 문장마다 한 요청을 순서대로 보내고, UTTERANCE는 전체 대사를 seq 0
    한 요청으로 보낸다. 클라이언트나 채널이 없거나 segments가 비면 아무것도
    호출하지 않고 0을 돌려준다. 각 요청은 한 번만 시도한다.
    """

    if tts is None or channel is None or not segments:
        return 0
    if TtsDispatchMode(mode) is TtsDispatchMode.UTTERANCE:
        whole = "\n".join(segment.text for segment in segments)
        pieces = [(UTTERANCE_SEGMENT_ID, whole)]
    else:
        pieces = [(segment.segment_id, segment.text) for segment in segments]
    accepted = 0
    for seq, (segment_id, text) in enumerate(pieces):
        utterance = TtsUtterance.build(
            channel=channel,
            run_id=run_id,
            turn_ref=turn_ref,
            seq=seq,
            segment_id=segment_id,
            text=text,
        )
        try:
            tts.speak(utterance)
        except Exception:
            LOGGER.exception(
                "committed dialogue TTS dispatch failed for %s turn %s seq %d",
                run_id,
                turn_ref,
                seq,
            )
            continue
        accepted += 1
    return accepted


def speak_final_dialogue(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    dialogue: str,
    mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
) -> int:
    segments = tuple(
        TextSegment(f"final-{seq}", text)
        for seq, text in enumerate(segment_dialogue(dialogue))
    )
    return speak_committed_segments(
        tts,
        channel=channel,
        run_id=run_id,
        turn_ref=FINAL_TURN_REF,
        segments=segments,
        mode=mode,
    )
