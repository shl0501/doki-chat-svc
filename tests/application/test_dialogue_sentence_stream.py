from relationship_quest_chat.application.chapter_generation import _DialogueSentenceStream


def _stream():
    emitted: list[str] = []
    return _DialogueSentenceStream(emitted.append, is_safe_prefix=lambda text: True), emitted


def test_full_width_sentence_is_emitted_once_the_next_one_starts() -> None:
    """Catch Cantonese dialogue streaming to voice only after the whole reply ends."""
    stream, emitted = _stream()
    stream.feed_text("你到咗未呀？")
    assert emitted == []
    stream.feed_text("我喺門口等緊你。")
    assert emitted == ["你到咗未呀？"]
    stream.finish("你到咗未呀？我喺門口等緊你。")
    assert emitted == ["你到咗未呀？", "我喺門口等緊你。"]


def test_full_width_terminal_run_is_not_split_mid_stream() -> None:
    """Catch "？" being voiced alone when "！" arrives in the next delta."""
    stream, emitted = _stream()
    stream.feed_text("真係？")
    stream.feed_text("！咁好")
    assert emitted == ["真係？！"]


def test_closing_bracket_stays_with_the_streamed_sentence() -> None:
    stream, emitted = _stream()
    stream.feed_text("佢話：「你好。")
    stream.feed_text("」我就走咗。")
    assert emitted == ["佢話：「你好。」"]


def test_half_width_mark_after_full_width_run_stays_in_the_sentence() -> None:
    stream, emitted = _stream()
    stream.feed_text("你真係咁講？")
    stream.feed_text("!我唔信呀。")
    assert emitted == ["你真係咁講？!"]
