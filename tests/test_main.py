from agent.main import TTS_MIN_CHUNK_CHARS, _sentences


def _split(text: str) -> list[str]:
    return [s for s, _, _ in _sentences(text, TTS_MIN_CHUNK_CHARS)]


def test_sentences_end_at_hindi_danda() -> None:
    text = "जी, ठीक है। आपकी ईएमआई बारह हज़ार रुपये है। आप पेमेंट कैसे करेंगे?"
    assert _split(text) == ["जी, ठीक है।", "आपकी ईएमआई बारह हज़ार रुपये है।", "आप पेमेंट कैसे करेंगे?"]


def test_short_opener_is_its_own_chunk_but_a_bare_word_merges_forward() -> None:
    assert _split("Thank you, Rahul. Sure. Okay, got it.") == ["Thank you, Rahul.", "Sure. Okay, got it."]
