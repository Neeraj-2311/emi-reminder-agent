"""The filter between the model and what the caller hears, and the phrase tables behind it (agent.speakable)."""

import pytest
from livekit.agents import FlushSentinel

from agent.prompts import verify_question
from agent.speakable import (
    SpokenReply,
    asks_question,
    asks_to_stop,
    denies_being,
    is_agent_goodbye,
    is_caller_goodbye,
    speakable,
    verify_ask,
)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ('functions.end_call({outcome:"will_pay_on_time",notes:null})', ""),
        ("Take care, goodbye. functions.end_call({outcome: 'x'})", "Take care, goodbye."),
        ('{"outcome": "will_pay_on_time"}', ""),
        ("I will end the call now.", ""),
        ("I will mark you as will pay on time.", ""),
        ("मैं call खत्म करती हूँ।", ""),
        ("इसलिए मैं कॉल यहाँ खत्म करती हूँ।", ""),
        ("Shall I end the call here?", "Shall I end the call here?"),
        ("The payment link is on its way.", "The payment link is on its way."),
        ("We'll call you back at the end of the month.", "We'll call you back at the end of the month."),
        ("(Wait for user response)", ""),
        ("आपने कब पे किया, ये बताएं। (Wait for user response)", "आपने कब पे किया, ये बताएं।"),
        ("[pause] Sure, no problem.", "Sure, no problem."),
        ("*smiles* Okay.", "Okay."),
        ("Thanks, Rahul. (Then ask about the link", "Thanks, Rahul."),
    ],
)
def test_speakable(sentence: str, expected: str) -> None:
    assert speakable(sentence) == expected


def _stream(chunks: list[str], closing: bool = False) -> list[str | FlushSentinel]:
    reply = SpokenReply(lambda sentence, _: speakable(sentence), closing)
    out = [o for c in chunks for o in reply.push(c)]
    if last := reply.end():
        out.append(last)
    return out


def test_reply_released_by_sentence_with_one_flush() -> None:
    out = _stream(["Sure, Ka", "vya. I've sent", " it. Take care, bye.", " I will end the call now."])
    assert [o for o in out if isinstance(o, str)] == ["Sure, Kavya. ", "I've sent it. ", "Take care, bye. "]
    assert isinstance(out[1], FlushSentinel) and sum(isinstance(o, FlushSentinel) for o in out) == 1


def test_reply_keeps_hindi_and_drops_tool_text() -> None:
    out = _stream(["ठीक है जी। मैं call खत्म करती हूँ। ", 'functions.end_call({outcome:"will_pay_on_time"})'])
    assert [o for o in out if isinstance(o, str)] == ["ठीक है जी। "]


def test_after_a_goodbye_only_questions() -> None:
    out = _stream(["Have a good day. Bye. ", "Anything else I can help with?"])
    assert [o for o in out if isinstance(o, str)] == ["Have a good day. ", "Anything else I can help with?"]


def test_closing_reply_keeps_two_sentences() -> None:
    out = _stream(["I understand. A colleague will call you back. Thank you for your time. Goodbye!"], closing=True)
    assert [o for o in out if isinstance(o, str)] == ["I understand. ", "A colleague will call you back. "]


@pytest.mark.parametrize(
    ("text", "agent", "caller"),
    [
        ("Thank you, goodbye.", True, True),
        ("Okay, bye-bye.", True, True),
        ("Take care!", True, False),
        ("Have a lovely evening.", True, False),
        ("धन्यवाद, आपका दिन शुभ हो।", True, False),
        ("थैंक यू जी, आपका दिन अच्छा रहे।", True, False),
        ("ठीक है, नमस्ते।", False, True),
        ("अलविदा", True, True),
        ("Shall I send the payment link?", False, False),
        ("Maybe by the weekend.", False, False),
    ],
)
def test_goodbyes(text: str, agent: bool, caller: bool) -> None:
    assert (is_agent_goodbye(text), is_caller_goodbye(text)) == (agent, caller)


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Okay. When will Rahul be free to talk?", True),
        ("जी, एक साथी आपको कॉल करेंगे, ठीक है? धन्यवाद।", False),
        ("I'll note that, okay? Bye.", False),
        ("Right? And when can you pay?", True),
        ("Thanks, have a good day.", False),
    ],
)
def test_asks_question(said: str, expected: bool) -> None:
    assert asks_question(said) is expected


_QUESTION = verify_question("en")


@pytest.mark.parametrize(
    ("text", "earlier", "asked", "expected"),
    [
        ("Could you please tell me your date of birth?", [], False, _QUESTION),
        ("aapka janam din kya hai?", [], False, _QUESTION),
        ("जी रमेश जी, आपकी तारीख़-ए-पैदाइश क्या है?", [], False, _QUESTION),
        ("Could you please tell me your date of birth?", [], True, "Could you please tell me your date of birth?"),
        ("Or the last four digits of your mobile.", [_QUESTION], False, ""),
        ("I need your date of birth to go on.", [], False, "I need your date of birth to go on."),
        ("Am I speaking with Rahul?", [], False, "Am I speaking with Rahul?"),
        ("", [], False, ""),
    ],
)
def test_verify_ask(text: str, earlier: list[str], asked: bool, expected: str) -> None:
    assert verify_ask(text, _QUESTION, earlier, asked) == expected


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Please stop calling me.", True),
        ("Don't call me again, just end the call.", True),
        ("मुझे बार बार कॉल मत कीजिए।", True),
        ("आप लोग कॉल करना बंद कीजिए।", True),
        ("बस, रखिए।", True),
        ("phone mat karo yaar", True),
        ("Third call this week! If you don't stop harassing me I'll complain to the ombudsman.", False),
        ("मैं ओम्बड्समैन से शिकायत करूँगी।", False),
        ("फ़ोन नंबर वही है, मैं कल पेमेंट कर दूँगा।", False),
        ("अपना ध्यान रखिए।", False),
    ],
)
def test_asks_to_stop(said: str, expected: bool) -> None:
    assert asks_to_stop(said) is expected


NAMES = ("Sunita", "सुनीता")


@pytest.mark.parametrize(
    "line",
    [
        "कौन सुनीता?",
        "Who is Sunita?",
        "Sorry, wrong number.",
        "रॉन्ग नंबर है।",
        "I'm her husband, she's not here.",
        "मैं उनकी बेटी बोल रही हूँ।",
        "उम्, नहीं, सुनीता जी तो अभी बिज़ी हैं।",
        "वो घर पर नहीं हैं।",
        "No, this is not Sunita.",
        "मैं सुनीता नहीं हूँ।",
        "No, this is Pooja, his wife. Sunita is not at home right now.",
        "Hi, this is Sunita's husband.",
        "अरे नहीं, मैं कमला बोल रही हूँ, सुनीता जी की पड़ोसी।",
        "अभी तो घर पर नहीं है, मार्केट गई है।",
        "This is Kamla speaking.",
        "I'm Sunita's legal counsel, I handle this on her behalf.",
        "मैं सुनीता जी की बेटी हूँ।",
        "He's out right now.",
        "वो ऑफिस गए हैं।",
        "भाई बोल रहा हूँ।",
        "Galat number hai.",
    ],
)
def test_denies_being_the_borrower(line: str) -> None:
    assert denies_being(line, NAMES)


@pytest.mark.parametrize(
    "line",
    [
        "हाँ, मैं ही सुनीता बोल रही हूँ।",
        "Yes, speaking.",
        "Who is calling?",
        "कौन बोल रहा है?",
        "मैं अभी बिज़ी हूँ, बाद में कॉल करो।",
        "हम्म।",
        "My wife handles the payments.",
        "हेलो, कौन है?",
        "Hello, who is this?",
        "It's Sunita here.",
    ],
)
def test_borrower_lines_are_not_denials(line: str) -> None:
    assert not denies_being(line, NAMES)


def test_no_verify_request_to_someone_else() -> None:
    ask = "बस कन्फ़र्म करने के लिए, क्या आप अपनी डेट ऑफ़ बर्थ बता देंगे?"
    assert verify_ask(ask, ask, [], asked=False, not_them=True) == ""
    assert verify_ask("सुनीता जी कब तक फ्री होंगी?", ask, [], asked=False, not_them=True) == "सुनीता जी कब तक फ्री होंगी?"


def test_precomposed_nukta_letters_match() -> None:
    # "सुनीता जी बिज़ी हैं।" with ज़ as one code point (U+095B)
    precomposed = "\u0938\u0941\u0928\u0940\u0924\u093e \u091c\u0940 \u092c\u093f\u095b\u0940 \u0939\u0948\u0902\u0964"
    assert denies_being(precomposed, NAMES)
    assert denies_being("\u0917\u0932\u0924 \u0928\u0902\u092c\u0930 \u0939\u0948", NAMES)  # गलत नंबर
    assert denies_being("\u095a\u0932\u0924 \u0928\u0902\u092c\u0930 \u0939\u0948", NAMES)  # ग़लत with U+095A


def test_borrower_name_spelled_without_nukta_is_not_a_denial() -> None:
    names = ("Irfan", "इरफ़ान")
    assert not denies_being("हाँ, मैं इरफान बोल रहा हूँ।", names)
    assert not denies_being("Yes, this is irfan speaking.", names)
    assert denies_being("मैं सलमा बोल रही हूँ, उनकी पड़ोसी।", names)
