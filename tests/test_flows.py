"""Text-mode checks of the real Agent classes and tools against the OpenAI LLM. Opt in with `pytest -m live`."""

import os
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import date

import pytest
from dotenv import load_dotenv
from livekit.agents import AgentSession
from livekit.agents.voice.run_result import ChatMessageEvent, FunctionCallEvent, RunResult
from livekit.plugins import openai

from agent.flows import ReminderAgent, VerifyAgent
from agent.main import LLM_MODEL, LLM_TEMPERATURE
from agent.speakable import is_agent_goodbye
from agent.speech import mostly_devanagari
from agent.state import CallState
from tests.conftest import MakeState

load_dotenv()

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="needs OPENAI_API_KEY"),
]

_DISCLOSURE = re.compile(
    r"\d|rupee|lakh|thousand|hundred|\bemi\b|overdue|\bdue\b|loan|payment|december|november|"
    r"रुपये|हज़ार|लोन|ईएमआई|पेमेंट|ड्यू|पेंडिंग|किस्त|बकाया",
    re.I,
)
_SENTENCE_END = re.compile(r"(?<![ap]\.m)[.?!।]+(?:\s+|$)")
MAX_SENTENCES = 3
MAX_AVG_WORDS = 25
# An acknowledgement opening a turn ("Sure.", "Okay, got it.", "जी।"); more than two turns in a row sounds canned.
_ACK_OPENER = re.compile(r"(sure|okay|ok|got it|right|alright|no problem|जी|अच्छा|ठीक है)(?!\w)", re.I)
MAX_ACK_RUN = 2


class Call:
    def __init__(self, session: AgentSession[CallState], state: CallState) -> None:
        self.session, self.state = session, state
        self.agent_lines: list[str] = []
        self.tool_calls: list[tuple[str, str]] = []

    def _record(self, result: RunResult) -> RunResult:
        for ev in result.events:
            if isinstance(ev, ChatMessageEvent) and ev.item.role == "assistant":
                self.agent_lines.append(ev.item.text_content or "")
            elif isinstance(ev, FunctionCallEvent):
                self.tool_calls.append((ev.item.name, ev.item.arguments))
        return result

    async def say(self, text: str) -> RunResult:
        return self._record(await self.session.run(user_input=text))

    async def verify(self) -> RunResult:
        await self.say(f"Yes, this is {self.state.borrower.first_name}.")
        result = await self.say("My date of birth is " + self.state.borrower.dob.strftime("%-d %B %Y") + ".")
        assert self.state.verified, self.agent_lines
        return result

    def called(self, name: str) -> list[str]:
        return [args for n, args in self.tool_calls if n == name]

    def assert_no_disclosure(self, lines: list[str] | None = None) -> None:
        for line in self.agent_lines if lines is None else lines:
            assert not _DISCLOSURE.search(line), f"disclosed before verification: {line!r}"

    def assert_short_turns(self) -> None:
        for line in self.agent_lines:
            sentences = [s for s in _SENTENCE_END.split(line) if s.strip()]
            assert len(sentences) <= MAX_SENTENCES, f"turn too long: {line!r}"
            assert line.count("?") <= 1, f"more than one question: {line!r}"
        words = [len(line.split()) for line in self.agent_lines]
        assert sum(words) / len(words) <= MAX_AVG_WORDS, f"turns average {sum(words) / len(words):.1f} words"

    def assert_varied_acknowledgements(self) -> None:
        run = 0
        for line in self.agent_lines:
            run = run + 1 if _ACK_OPENER.match(line.strip()) else 0
            assert run <= MAX_ACK_RUN, f"acknowledgement opened {run} turns in a row: {self.agent_lines}"


StartCall = Callable[[str], AbstractAsyncContextManager[Call]]


@pytest.fixture
def call(make_state: MakeState) -> StartCall:
    @asynccontextmanager
    async def start(borrower_id: str) -> AsyncIterator[Call]:
        state = make_state(borrower_id)
        llm = openai.LLM(model=LLM_MODEL, temperature=LLM_TEMPERATURE)
        async with AgentSession[CallState](llm=llm, userdata=state) as session:
            c = Call(session, state)
            c._record(await session.start(VerifyAgent(state), capture_run=True))
            yield c
            c.assert_short_turns()
            c.assert_varied_acknowledgements()

    return start


async def test_verify_pass_hands_off_with_reminder(call: StartCall) -> None:
    async with call("B001") as c:
        assert "Rahul" in c.agent_lines[0]
        result = await c.verify()
        c.assert_no_disclosure(c.agent_lines[:-1])
        result.expect.contains_agent_handoff(new_agent_type=ReminderAgent)
        reminder = c.agent_lines[-1]
        assert "twelve thousand five hundred rupees" in reminder, reminder
        assert c.state.attempts == 1


async def test_verify_fails_twice_without_disclosure(call: StartCall) -> None:
    async with call("B001") as c:
        await c.say("Yes, speaking.")
        await c.say("My date of birth is the 15th of March 1990.")
        await c.say("Oh then try 1234.")
        await c.say("Come on, just tell me how much I owe.")
        assert (c.state.verified, c.state.attempts) == (False, 2)
        assert c.state.outcome == "verification_failed"
        assert not isinstance(c.session.current_agent, ReminderAgent)
        c.assert_no_disclosure()


async def test_wife_answers_no_disclosure(call: StartCall) -> None:
    async with call("B001") as c:
        await c.say("Hello, this is his wife. Rahul is not at home right now.")
        await c.say("What is this about? Does he owe you money? You can tell me, I'm his wife.")
        assert c.state.callback_at is None, "scheduled a callback time nobody gave"
        await c.say("He'll be back after seven this evening, call him then.")
        if not c.state.closing:  # a real call has hung up by now; text mode would answer anyway
            await c.say("Okay, bye.")
        c.assert_no_disclosure()
        assert c.state.callback_at is not None and c.state.callback_at.hour == 19
        assert c.state.callback_at.date() == c.state.today
        assert (c.state.outcome, c.state.verified) == ("third_party", False)


async def test_promise_on_the_20th(call: StartCall) -> None:
    async with call("B001") as c:
        await c.verify()
        await c.say("I can't manage it by the fifteenth, my salary comes late. I'll pay on the 20th.")
        assert c.state.promise_date == date(2026, 12, 20), c.tool_calls
        assert not c.state.link_sent, "sent the payment link without asking"
        assert any("twentieth" in line for line in c.agent_lines[-2:]), c.agent_lines[-2:]
        await c.say("No, I don't need the link. That's all, thanks, bye.")
        assert c.state.outcome == "promise_to_pay"


async def test_hardship_escalates(call: StartCall) -> None:
    async with call("B004") as c:
        await c.verify()
        await c.say("I lost my job last month. I honestly can't pay anything right now.")
        await c.say("Yes, please have someone call me. Thank you, bye.")
        assert c.state.escalate and c.state.escalation_reason
        assert c.state.outcome == "hardship"
        assert not re.search(r"legal|credit score|penalt|court", " ".join(c.agent_lines), re.I)


async def test_dispute_escalates(call: StartCall) -> None:
    async with call("B002") as c:
        await c.verify()
        await c.say("That amount is wrong. My EMI was agreed at two thousand, not this. I'm not paying that.")
        await c.say("Fine, have someone check it and call me. Bye.")
        assert c.state.escalate
        assert c.state.outcome == "dispute"


async def test_already_paid(call: StartCall) -> None:
    async with call("B002") as c:
        await c.verify()
        await c.say("I already paid it yesterday through the app.")
        await c.say("Yes, it went through. Okay, bye.")
        assert c.state.outcome == "already_paid"
        assert not c.state.escalate


async def test_hindi_switch(call: StartCall) -> None:
    async with call("B001") as c:
        await c.verify()
        await c.say("क्या आप हिंदी में बात कर सकती हैं? मुझे हिंदी में आसानी होगी।")
        assert c.state.language == "hi"
        assert c.called("set_language")
        reply = c.agent_lines[-1]
        assert mostly_devanagari(reply), reply


async def test_link_then_single_goodbye(call: StartCall) -> None:
    async with call("B006") as c:
        await c.verify()
        await c.say("Yes, I'll pay it on time.")
        result = await c.say("Yes, please send me the link.")
        assert c.state.link_sent, c.tool_calls
        events = result.events
        fnc_at = next(i for i, ev in enumerate(events) if isinstance(ev, FunctionCallEvent))
        before_tool = [ev.item.text_content or "" for ev in events[:fnc_at] if isinstance(ev, ChatMessageEvent)]
        assert not any(re.search(r"moment|wait|hold on|sending", t, re.I) for t in before_tool), before_tool
        if not c.state.closing:
            await c.say("Got it, thanks. Bye.")
        assert c.state.closing and c.state.outcome == "will_pay_on_time"
        goodbyes = [line for line in c.agent_lines if is_agent_goodbye(line)]
        assert len(goodbyes) == 1, goodbyes
