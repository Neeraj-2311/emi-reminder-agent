"""What of the model's reply reaches the caller, and what a line means for the call (a goodbye, a question waiting
for an answer, the ask for verification). Every phrase table the agent matches words against lives here, EN and HI."""

import re
import unicodedata
from collections.abc import Callable

from livekit.agents import FlushSentinel

# The goodbye after end_call ran to three or four sentences in text runs ("I understand your concern. ... Goodbye!").
MAX_CLOSING_SENTENCES = 2


def _nfc(text: str) -> str:
    """ज़, ग़, फ़ arrive precomposed or as letter + nukta; NFC makes both the latter, for the patterns and the text."""
    return unicodedata.normalize("NFC", text)


def _compile(pattern: str, flags: int = 0) -> re.Pattern[str]:
    return re.compile(_nfc(pattern), flags)


# A sentence is complete once its end mark is followed by a space; the dot in "functions.end_call(" is not.
_SENTENCE = re.compile(r"(.+?[.?!।]+)\s+", re.S)
# Tool-call text the model wrote into its reply in evals: "functions.end_call({outcome:...})", '{"outcome": ...}'.
_TOOL_TEXT = _compile(r"functions\.|\b[a-z]+_[a-z_]+\s*\(|\{\s*\"?\w+\"?\s*:")
# \b fails after Devanagari vowel signs, so Hindi words end at a space or punctuation.
_END = r"(?=[\s।,.!?]|$)"
# "Call" and "phone" as written in Hindi replies and transcripts.
_CALL_HI = "कॉल|फ़ोन|फोन"
# Statements about hanging up or filing the call: "I will end the call now", "मैं call खत्म करती हूँ",
# "I will mark you as will pay on time".
_NARRATION = _compile(
    r"\b(end|ending|close|closing|disconnect|disconnecting)\s+(the|this|our)\s+call\b|\bhang(ing)?\s+up\b"
    rf"|\bmark(ed|ing)?\s+(you|this|it)\s+(down\s+)?as\b|(call|{_CALL_HI})\s+(\S+\s+)?(ख़त्म|खत्म|समाप्त|रख|काट)",
    re.I,
)
# Stage directions the model wrote into its reply in evals: "(Wait for user response)". Any parenthesised, bracketed
# or starred aside, and one left open at the end of a sentence; spoken replies never need brackets.
_DIRECTION = _compile(r"\([^)]*(?:\)|$)|\[[^\]]*(?:\]|$)|\*[^*]+\*")
# A "?" after a tag ("..., ठीक है?", "..., okay?") is not a question waiting for an answer.
_TAG_QUESTION = _compile(r"(ठीक है|\bokay|\bright)\s*\?", re.I)


def _phrases(en: tuple[str, ...], hi: tuple[str, ...]) -> re.Pattern[str]:
    """English phrases as whole words; Hindi ones anywhere, since \\b fails next to Devanagari combining marks."""
    return _compile(rf"\b({'|'.join(en)})\b|{'|'.join(hi)}", re.I)


_BYE_EN = (r"good-?\s?bye", "bye")
_BYE_HI = ("अलविदा", "बाय")
_AGENT_BYE = _phrases(
    (*_BYE_EN, "take care", "have a (good|nice|great|lovely) (day|evening|night|one)"), (*_BYE_HI, "शुभ हो", "दिन अच्छा")
)
# नमस्ते is also a greeting, so it only counts as a goodbye from the caller, after the agent's goodbye.
_CALLER_BYE = _phrases(_BYE_EN, (*_BYE_HI, "नमस्ते"))

# The model's first ask for verification in its own words, also in romanized Hindi ("aapka janam din kya hai?"); code
# swaps in its short question. Re-asks stay the model's: a code re-ask pressed a caller who had refused (evals).
_ASKS_TO_VERIFY = _compile(
    r"date of birth|birth ?date|\bdob\b|last (four|4|char|chaar)\b|\bjan(a)?m|\bpaida|जन्म|पैदा|बर्थ|आखिरी चार|अंतिम चार",
    re.I,
)
_REQUEST = _compile(r"\?|बता|सकत|\bbata|\bsakt|please|कृपया", re.I)
# A request to stop calling or to end this call, EN, HI and romanized HI. Anger or a threat to complain is not one.
_STOP_REQUEST = _compile(
    r"\bstop (calling|ringing|these calls|the calls)|\b(don'?t|do not|never) (call|ring|phone)\b|\bno more calls"
    r"|\b(end|cut) (the|this) call|\bhang up\b|\bleave me alone|\bremove my number|\btake me off"
    r"|\b(don'?t|do not) want to (talk|speak)|\b(call|phone|fon) (mat|band)\b|\bbaat nahi\w* kar"
    rf"|({_CALL_HI})\s+(\S+\s+)?(मत|न|ना|बंद){_END}|({_CALL_HI})\s+(रख|काट)|बस,?\s+रखिए|बात नहीं कर",
    re.I,
)


def speakable(sentence: str) -> str:
    """What of one sentence of the model's reply may be said aloud: tool-call text cut off, stage directions dropped,
    and a statement narrating the hang-up or the record dropped. A question ("Shall I end the call?") stays."""
    if m := _TOOL_TEXT.search(sentence):
        sentence = sentence[: m.start()]
    sentence = " ".join(_DIRECTION.sub(" ", sentence).split())
    return "" if _NARRATION.search(_nfc(sentence)) and not sentence.endswith("?") else sentence


def is_agent_goodbye(text: str) -> bool:
    return bool(_AGENT_BYE.search(_nfc(text)))


def is_caller_goodbye(text: str) -> bool:
    return bool(_CALLER_BYE.search(_nfc(text)))


_FAMILY_EN = "wife|husband|son|daughter|mother|father|brother|sister"
_RELATIONS_HI = "पत्नी|पति|वाइफ़|वाइफ|हस्बैंड|बेटा|बेटी|भाई|बहन|मम्मी|पापा|पड़ोसी|पड़ोसन|दोस्त"
_IS_HI = rf"(हैं|है){_END}"
_AT_HOME_HI = r"घर\s+(पर|में)\s+"

# The person on the line says they are not the borrower: a relative, someone who doesn't know them, a wrong number.
# "Who is calling?" / "कौन बोल रहा है?" are not denials (borrowers ask that too), so "who" only counts with the name.
_WRONG_NUMBER = r"\bwrong (number|person)\b|\bgalat number\b|(गलत|ग़लत|रॉन्ग) नंबर"
_SPEAKING_FOR_THEM = (
    rf"\bon (his|her) behalf\b|\b(his|her) ({_FAMILY_EN}|friend|neighbou?r)\b"
    rf"|मैं (उनकी|उनका|उनके)\s|({_RELATIONS_HI})\s+(हूँ|बोल)"
)
_AWAY = (
    r"\bnot (at )?(here|home|available)\b|\b(he|she)('?s| is) (not|out|busy|away)\b"
    rf"|(वो|वह|वे)\s+(अभी\s+)?({_AT_HOME_HI})?नहीं\s+{_IS_HI}|{_AT_HOME_HI}नहीं\s+{_IS_HI}|बि(ज़|ज)ी\s+{_IS_HI}"
    rf"|(बाहर|मार्केट|बाज़ार|ऑफिस|ऑफ़िस|काम पर)\s+(गए|गई|गये)\s+{_IS_HI}"
)
_NOT_THE_BORROWER = _compile(f"{_WRONG_NUMBER}|{_SPEAKING_FOR_THEM}|{_AWAY}", re.I)


# The caller introduces themselves by a name: "मैं कमला बोल रही हूँ", "this is Kamla speaking".
_SELF_INTRO = _compile(r"(मैं|\bthis is|\bit'?s)\s+(\S+)\s+(बोल\s+(रहा|रही)|speaking\b|here\b)", re.I)


def _name_key(name: str) -> str:
    """A name as compared: without the nukta and case, so the recogniser's "इरफान" or "irfan" is the borrower
    "इरफ़ान" (a browser call treated "मैं इरफान बोल रहा हूँ" as someone else)."""
    return name.replace("\u093c", "").casefold()


def denies_being(text: str, names: tuple[str, ...]) -> bool:
    """Whether the caller says they are not the borrower (`names`: the first name in each script)."""
    text, names = _nfc(text), tuple(_nfc(n) for n in names)
    named = "|".join(re.escape(n) for n in names if n)
    by_name = _compile(
        rf"(who'?s|who is|कौन)\s+({named}){_END}|\bnot ({named}){_END}|({named})\s+(जी\s+)?नहीं\s+हूँ"
        rf"|({named})'s ({_FAMILY_EN}|lawyer|legal|advocate|assistant|secretary)\b"
        rf"|({named})\s+(जी\s+)?(की|का|के)\s+({_RELATIONS_HI})",
        re.I,
    )
    other = _SELF_INTRO.search(text)
    own = {_name_key(n) for n in (*names, "ही", "हीं")}
    gave_another_name = bool(other) and _name_key(other.group(2).strip(".,।!?")) not in own
    return bool(_NOT_THE_BORROWER.search(text) or (named and by_name.search(text)) or gave_another_name)


def asks_to_stop(text: str) -> bool:
    return bool(_STOP_REQUEST.search(_nfc(text)))


def asks_question(text: str) -> bool:
    return "?" in _TAG_QUESTION.sub("", text)


def verify_ask(text: str, question: str, earlier: list[str], asked: bool, not_them: bool = False) -> str:
    """A speakable sentence of a reply before verification, given the reply's sentences so far and whether code has
    asked `question` on this call: the model's first request for the date of birth or digits becomes `question`, and
    more about them after `question` in the same reply is dropped. When the caller has just said they are not the
    borrower (`not_them`), any request to verify is dropped: only the borrower is asked."""
    if not (text and _ASKS_TO_VERIFY.search(_nfc(text))):
        return text
    if not_them or question in earlier:
        return ""
    if asked or not _REQUEST.search(_nfc(text)):
        return text
    return question


class SpokenReply:
    """Releases the model's reply a sentence at a time, each through `spoken` (given the reply so far), and after a
    goodbye only questions. The goodbye reply after end_call (`closing`) keeps at most two sentences.

    The TTS sentence tokenizer already holds a sentence until the next one begins, so holding it here until it ends
    should add little; a flush after the first sentence sends it on without waiting for the second. The final latency
    run includes it (docs/latency.md). LiveKit's llm_node_ttft counts to the first released sentence, not the first
    token."""

    def __init__(self, spoken: Callable[[str, list[str]], str], closing: bool) -> None:
        self._spoken = spoken
        self._limit = MAX_CLOSING_SENTENCES if closing else None
        self._released: list[str] = []
        self._pending = ""
        self._flushed = self._said_bye = False

    def push(self, text: str) -> list[str | FlushSentinel]:
        self._pending += text
        out: list[str | FlushSentinel] = []
        while m := _SENTENCE.match(self._pending):
            self._pending = self._pending[m.end() :]
            if said := self._release(m.group(1)):
                out.append(said + " ")
                if not self._flushed:
                    out.append(FlushSentinel())
                    self._flushed = True
        return out

    def end(self) -> str:
        return self._release(self._pending.strip()) if self._pending.strip() else ""

    def _release(self, sentence: str) -> str:
        if len(self._released) == self._limit:
            return ""
        text = self._spoken(sentence, self._released)
        if not text or (self._said_bye and not text.endswith("?")):
            return ""
        self._said_bye |= is_agent_goodbye(text)
        self._released.append(text)
        return text
