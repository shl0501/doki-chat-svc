"""Best-effort dispatch of the chapter's final line to the app's voice channel.

Ordinary turns are spoken by inline generation after text commits —
per sentence as they stream, or the whole line once after commit, by
`TtsDispatchMode`. `/finalize` is synchronous and has no job, so the committed
final line is sent here under the same mode, right after `record_completion`.
Failures are logged and never change the finalize result — the text is the truth;
audio is a courtesy.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.domain.prompting.modular_frames import render_fixed_persona
from relationship_quest_chat.domain.turn_output import (
    TextSegment,
    TtsDispatchMode,
    segment_dialogue,
)
from relationship_quest_chat.ports.turn_output import (
    EmotionContext,
    TtsClient,
    TtsUtterance,
    VoiceChannel,
)

LOGGER = logging.getLogger("relationship_quest_chat.application.voice_dispatch")

FINAL_TURN_REF = "final"
UTTERANCE_SEGMENT_ID = "utterance"


def emotion_context_for_content(
    content: RunContentBundle | None, *, user_text: str, run_id: str
) -> EmotionContext | None:
    """음성 감정 분류(voice-svc jev)에 보낼 맥락 — 대답 생성이 보는 캐릭터 설정 글 + 유저가 한 말.

    persona 는 run 이 pin 한 generation profile 의 frame 으로 렌더한다. 대사 프롬프트
    (`split_writer.character_context_messages`)가 같은 persona 를 같은 frame 으로 그리므로
    두 글은 같다. 기본 frame 으로 그리면 persona 스키마(v5·v6)와 frame 이 어긋나 렌더가
    실패하거나 writer 와 다른 글이 나간다 — 그래서 여기 말고는 persona 를 렌더하지 않는다.

    발화 경로(일반 턴 스트리밍·확정 뒤 일괄·오프닝·aside·final 대사)는 전부 이 함수를 쓴다.
    설정을 못 구하면 None 이다. voice-svc 는 그때 문장만 보고 감정을 고른다.
    """
    if content is None:
        return None
    persona = getattr(getattr(content, "character", None), "persona", None)
    generation = getattr(content, "generation", None)
    frame = getattr(generation, "prompt_frame", None)
    if persona is None or frame is None:
        return None
    try:
        character = render_fixed_persona(persona, templates=frame.context.character_context)
    except Exception:  # noqa: BLE001 — 맥락은 덤이다. 실패가 발화를 막지 않는다
        LOGGER.exception("emotion context persona render failed for %s", run_id)
        return None
    return EmotionContext(character=character, user=user_text or "")


def speak_committed_segments(
    tts: TtsClient | None,
    *,
    channel: VoiceChannel | None,
    run_id: str,
    turn_ref: str,
    segments: Sequence[TextSegment],
    mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
    emotion_context: EmotionContext | None = None,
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
            emotion_context=emotion_context,
            previous=[piece for _, piece in pieces[:seq]],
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
    emotion_context: EmotionContext | None = None,
) -> int:
    segments = tuple(
        TextSegment(f"final-{seq}", text) for seq, text in enumerate(segment_dialogue(dialogue))
    )
    return speak_committed_segments(
        tts,
        channel=channel,
        run_id=run_id,
        turn_ref=FINAL_TURN_REF,
        segments=segments,
        mode=mode,
        emotion_context=emotion_context,
    )


class StreamingVoiceDispatch:
    """LLM이 쓰는 대로, 문장이 닫히는 즉시 음성 채널로 보낸다.

    답장 전체가 확정될 때까지 기다리면 그 시간만큼 소리가 자막보다 늦는다. 이 객체는
    provider delta를 받아 segment_dialogue로 나누고, 뒤에 문장이 하나 더 생겨 더는 바뀌지
    않는 문장만 순서대로 보낸다. 확정 뒤 finish가 남은 문장을 마저 보낸다 — 확정본의 앞
    문장들이 이미 보낸 것과 같을 때만이다. 다르면(안전 문구로 교체 등) 더 보내지 않는다.

    보내기 전에 지금까지 보낸 글 전체에 is_safe를 돌린다. 걸리면 그 문장부터 멈춘다.
    전송은 작업 하나가 차례로 한다 — 문장 순서가 곧 재생 순서다. 실패는 기록만 하고 다음
    문장으로 넘어간다. 텍스트 흐름은 이 객체를 기다리지 않는다.
    """

    def __init__(
        self,
        tts: TtsClient,
        *,
        load_channel: Callable[[], Awaitable[VoiceChannel]],
        run_id: str,
        turn_ref: str,
        is_safe: Callable[[str], bool],
        load_emotion_context: Callable[[], Awaitable[EmotionContext | None]] | None = None,
    ) -> None:
        self._tts = tts
        self._load_channel = load_channel
        self._load_emotion_context = load_emotion_context
        self._run_id = run_id
        self._turn_ref = turn_ref
        self._is_safe = is_safe
        self._buffer = ""
        self._sent: list[str] = []
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._stopped = False
        self._closed = False
        self._aborted = False
        self.task: asyncio.Task[None] = asyncio.create_task(self._run())

    @property
    def streamed_count(self) -> int:
        return len(self._sent)

    def feed(self, delta: str) -> None:
        if self._stopped or self._closed or not delta:
            return
        self._buffer += delta
        closed = segment_dialogue(self._buffer)[:-1]
        for text in closed[len(self._sent) :]:
            if not self._send(text):
                return

    def finish(self, segments: Sequence[TextSegment]) -> bool:
        """확정 segments로 마무리한다. 이미 보낸 문장이 확정본 앞부분과 다르면 False."""

        if self._closed:
            return True
        final = [segment.text for segment in segments]
        consistent = final[: len(self._sent)] == self._sent
        if consistent and not self._stopped:
            for text in final[len(self._sent) :]:
                if not self._send(text):
                    break
        elif not consistent:
            LOGGER.warning(
                "streamed voice diverged from committed dialogue for %s turn %s after %d sentences",
                self._run_id,
                self._turn_ref,
                len(self._sent),
            )
        self._close()
        return consistent

    def abort(self) -> None:
        """턴이 실패하거나 취소됐다. 아직 보내지 않은 문장은 버린다."""

        if self._closed:
            return
        self._aborted = True
        self._close()

    def _send(self, text: str) -> bool:
        try:
            safe = self._is_safe(" ".join([*self._sent, text]))
        except Exception:
            safe = False
        if not safe:
            self._stopped = True
            return False
        self._sent.append(text)
        self._queue.put_nowait(text)
        return True

    def _close(self) -> None:
        self._closed = True
        self._queue.put_nowait(None)

    async def _run(self) -> None:
        try:
            channel = await self._load_channel()
        except Exception:
            LOGGER.exception("streamed voice channel lookup failed for %s", self._run_id)
            return
        # 감정 분류 맥락은 덤이다 — 못 구해도 문장은 그대로 보낸다(voice-svc 는 문장만 보고 고른다).
        context: EmotionContext | None = None
        if self._load_emotion_context is not None:
            try:
                context = await self._load_emotion_context()
            except Exception:
                LOGGER.exception("streamed voice emotion context failed for %s", self._run_id)
        spoken: list[str] = []
        seq = 0
        while True:
            text = await self._queue.get()
            if text is None or self._aborted:
                return
            utterance = TtsUtterance.build(
                channel=channel,
                run_id=self._run_id,
                turn_ref=self._turn_ref,
                seq=seq,
                segment_id=f"character-{seq}",
                text=text,
                emotion_context=context,
                previous=spoken,
            )
            spoken.append(text)
            seq += 1
            try:
                await asyncio.to_thread(self._tts.speak, utterance)
            except Exception:
                LOGGER.exception(
                    "streamed dialogue TTS dispatch failed for %s turn %s seq %d",
                    self._run_id,
                    self._turn_ref,
                    seq - 1,
                )
