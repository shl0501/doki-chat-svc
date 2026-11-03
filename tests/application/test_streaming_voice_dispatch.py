import asyncio

from relationship_quest_chat.application.voice_dispatch import StreamingVoiceDispatch
from relationship_quest_chat.domain.turn_output import character_text_segments
from relationship_quest_chat.ports.turn_output import AudioResult, VoiceChannel

CHANNEL = VoiceChannel(client_id="call-1", character_uid="char", user_id="u1", voice_id="v1")


class RecordingTts:
    def __init__(self):
        self.spoken = []

    def speak(self, utterance):
        self.spoken.append((utterance.seq, utterance.text, utterance.turn_ref))
        return AudioResult(f"tts:{utterance.idempotency_key}")


async def _channel():
    return CHANNEL


def _voice(tts, *, is_safe=lambda text: True):
    return StreamingVoiceDispatch(
        tts, load_channel=_channel, run_id="run_1", turn_ref="3", is_safe=is_safe
    )


def test_closed_sentences_are_sent_while_streaming_and_the_rest_on_finish():
    async def scenario():
        tts = RecordingTts()
        voice = _voice(tts)
        deltas = [
            "저는 오전에 잠깐 ",
            "걸었어요. 날이 ",
            "흐려서 하늘이 ",
            "괜찮더라고요. 사진도 찍",
        ]
        for delta in deltas:
            voice.feed(delta)
        await asyncio.sleep(0.05)
        streamed = list(tts.spoken)
        final = "저는 오전에 잠깐 걸었어요. 날이 흐려서 하늘이 괜찮더라고요. 사진도 찍었어요."
        assert voice.finish(character_text_segments(final)) is True
        await voice.task
        return streamed, tts.spoken

    streamed, spoken = asyncio.run(scenario())
    # 뒤 문장이 시작된 문장만 확정 전에 나간다 — 마지막 조각은 아직 자랄 수 있다.
    # (네 글자 미만 꼬리는 앞 문장에 붙으므로 그때는 앞 문장도 기다린다 — segment_dialogue 규칙.)
    assert streamed == [
        (0, "저는 오전에 잠깐 걸었어요.", "3"),
        (1, "날이 흐려서 하늘이 괜찮더라고요.", "3"),
    ]
    assert spoken == streamed + [(2, "사진도 찍었어요.", "3")]


def test_cantonese_sentences_without_spaces_are_sent_while_streaming():
    """Catch CJK replies reaching TTS only after the whole reply is committed."""

    async def scenario():
        tts = RecordingTts()
        voice = _voice(tts)
        for delta in ["你到咗未呀？", "我喺門口等緊你。", "快啲落嚟"]:
            voice.feed(delta)
        await asyncio.sleep(0.05)
        streamed = list(tts.spoken)
        final = "你到咗未呀？我喺門口等緊你。快啲落嚟啦！"
        assert voice.finish(character_text_segments(final)) is True
        await voice.task
        return streamed, tts.spoken

    streamed, spoken = asyncio.run(scenario())
    assert streamed == [(0, "你到咗未呀？", "3"), (1, "我喺門口等緊你。", "3")]
    assert spoken == streamed + [(2, "快啲落嚟啦！", "3")]


def test_nothing_streamed_sends_every_committed_sentence_in_order():
    async def scenario():
        tts = RecordingTts()
        voice = _voice(tts)
        voice.feed("네 좋아요")
        voice.finish(character_text_segments("네 좋아요. 다음에 또 봐요."))
        await voice.task
        return tts.spoken

    assert [text for _, text, _ in asyncio.run(scenario())] == ["네 좋아요.", "다음에 또 봐요."]


def test_a_committed_reply_that_differs_from_what_was_spoken_stops_the_voice():
    async def scenario():
        tts = RecordingTts()
        voice = _voice(tts)
        voice.feed("첫 문장이에요. 둘째 문장")
        consistent = voice.finish(character_text_segments("다른 문장이에요. 완전히 달라요."))
        await voice.task
        return consistent, tts.spoken

    consistent, spoken = asyncio.run(scenario())
    assert consistent is False
    assert [text for _, text, _ in spoken] == ["첫 문장이에요."]


def test_an_unsafe_prefix_stops_further_sentences():
    async def scenario():
        tts = RecordingTts()
        voice = _voice(tts, is_safe=lambda text: "계좌" not in text)
        voice.feed("안녕하세요 반가워요. 계좌로 보내 주세요. 다음 문장")
        voice.finish(character_text_segments("안녕하세요 반가워요. 계좌로 보내 주세요. 다음 문장."))
        await voice.task
        return tts.spoken

    assert [text for _, text, _ in asyncio.run(scenario())] == ["안녕하세요 반가워요."]


def test_abort_drops_sentences_not_yet_sent():
    async def scenario():
        tts = RecordingTts()

        async def slow_channel():
            await asyncio.sleep(0.05)
            return CHANNEL

        voice = StreamingVoiceDispatch(
            tts, load_channel=slow_channel, run_id="run_1", turn_ref="3", is_safe=lambda text: True
        )
        voice.feed("첫 문장이에요. 둘째 문장이에요. 셋")
        voice.abort()
        await voice.task
        return tts.spoken

    assert asyncio.run(scenario()) == []


def test_streamed_sentences_carry_the_emotion_context_and_earlier_sentences():
    from relationship_quest_chat.ports.turn_output import EmotionContext

    context = EmotionContext(character="# 캐릭터", user="뭐 해?")

    class ContextTts:
        def __init__(self):
            self.seen = []

        def speak(self, utterance):
            self.seen.append((utterance.text, utterance.emotion_context, utterance.previous))
            return AudioResult(f"tts:{utterance.idempotency_key}")

    async def load_context():
        return context

    async def scenario():
        tts = ContextTts()
        voice = StreamingVoiceDispatch(
            tts,
            load_channel=_channel,
            run_id="run_1",
            turn_ref="3",
            is_safe=lambda text: True,
            load_emotion_context=load_context,
        )
        final = "저는 오전에 잠깐 걸었어요. 날이 흐려서 하늘이 괜찮더라고요."
        voice.finish(character_text_segments(final))
        await voice.task
        return tts.seen

    seen = asyncio.run(scenario())
    assert seen == [
        ("저는 오전에 잠깐 걸었어요.", context, ()),
        ("날이 흐려서 하늘이 괜찮더라고요.", context, ("저는 오전에 잠깐 걸었어요.",)),
    ]


def test_a_failing_emotion_context_still_sends_the_sentences():
    async def broken():
        raise RuntimeError("no persona")

    async def scenario():
        tts = RecordingTts()
        voice = StreamingVoiceDispatch(
            tts,
            load_channel=_channel,
            run_id="run_1",
            turn_ref="3",
            is_safe=lambda text: True,
            load_emotion_context=broken,
        )
        voice.finish(character_text_segments("저는 오전에 잠깐 걸었어요."))
        await voice.task
        return tts.spoken

    assert asyncio.run(scenario()) == [(0, "저는 오전에 잠깐 걸었어요.", "3")]
