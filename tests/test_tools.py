from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from livekit.agents import ToolError, llm

from agent.state import CallState
from agent.tools import (
    MAX_UNCOUNTED,
    check_identity,
    end_call,
    end_call_without_stop,
    flag_escalation,
    heard_candidate,
    offered_tools,
    record_promise,
    schedule_callback,
    send_payment_link,
)
from tests.conftest import MakeState


class FakeContext:
    """The parts of RunContext the tools touch, without a running session."""

    def __init__(self, state: CallState, said: str = "") -> None:
        self.userdata = state
        self.function_call = llm.FunctionCall(call_id="call_1", name="end_call", arguments="{}")
        # LiveKit adds the tool's call item when it starts, and the step's message after it plays out.
        items: list[llm.ChatItem] = [self.function_call]
        items += [llm.ChatMessage(role="assistant", content=[said])] if said else []
        self.speech_handle = SimpleNamespace(interrupted=False, allow_interruptions=True, chat_items=items)
        self.instructions: str | None = None
        self.session = SimpleNamespace(current_agent=SimpleNamespace(update_instructions=self._set_instructions))

    async def _set_instructions(self, instructions: str) -> None:
        self.instructions = instructions

    def disallow_interruptions(self) -> None:
        self.speech_handle.allow_interruptions = False

    async def wait_for_playout(self) -> None:
        pass

    @asynccontextmanager
    async def with_filler(self, source: object, *, delay: float) -> AsyncIterator[None]:
        yield


@pytest.mark.parametrize(
    ("answer", "heard"),
    [
        ("1990-03-14", "It's the fourteenth of March, nineteen ninety."),
        ("14/03/1990", "14/03/1990"),
        ("1990-03-14", "14th March 1990"),
        ("1990-03-14", "March 14, 1990"),
        ("4821", "The last four are 4821."),
        ("4 8 2 1", "four eight two one"),
        ("", "fourteen march, I mean 14 March 1990"),
    ],
)
def test_identity_accepts_dob_or_last4(state: CallState, answer: str, heard: str) -> None:
    assert check_identity(state, answer, heard) == "match"
    assert state.verified


@pytest.mark.parametrize(
    ("borrower_id", "heard"),
    [
        ("B003", "इक्कीस छह उन्यासी"),  # dd mm yy read off a form
        ("B003", "इक्कीस, जीरो छह, उन्नीस सौ उन्यासी"),
        ("B003", "दो-एक-शून्य-छह-उन्यासी"),  # digit by digit
        ("B003", "twenty-one oh six seventy-nine"),
        ("B003", "इक्कीस जून उन्यासी"),
        ("B007", "आखिरी चार अंक—पाँच पाँच शून्य तीन"),
        ("B007", "five, five, oh, three"),
        ("B001", "the 14th of March, 1990"),
    ],
)
def test_identity_reads_dates_and_zeros(make_state: MakeState, borrower_id: str, heard: str) -> None:
    state = make_state(borrower_id)
    assert check_identity(state, "", heard) == "match"


@pytest.mark.parametrize("heard", ["बाईस छह उन्यासी", "21 6 78", "21 6 79 or 22 6 79", "15 3 90 or 4821"])
def test_identity_two_digit_year_needs_every_part(make_state: MakeState, heard: str) -> None:
    assert check_identity(make_state("B003"), "", heard) != "match"


def test_identity_counts_a_wrong_full_date(make_state: MakeState) -> None:
    state = make_state("B003")
    assert check_identity(state, "1989-06-22", "बाईस छह उन्यासी") == "no_match"
    assert state.attempts == 1


def test_identity_counts_the_answer_after_two_uncounted(state: CallState) -> None:
    for _ in range(MAX_UNCOUNTED):
        assert check_identity(state, "1990-07-09", "nine july nineteen nin") == "unsaid"
    assert check_identity(state, "1990-07-09", "nine july nineteen nin") == "no_match"
    assert (state.attempts, state.uncounted) == (1, MAX_UNCOUNTED)


def test_identity_reads_the_callers_words(state: CallState) -> None:
    assert check_identity(state, "1989-03-14", heard="मेरी डेट ऑफ बर्थ चौदह मार्च उन्नीस सौ नब्बे है।") == "match"
    state.verified = False
    assert check_identity(state, "", heard="आखिरी चार अंक हैं चार आठ दो एक") == "match"


@pytest.mark.parametrize(
    ("answer", "heard"),
    [
        ("1990-07-09", "nine july nineteen nin"),  # the year was cut off; the model filled it in
        ("1985-07-15", "Yes, this is Rahul."),  # invented before the caller answered
        ("Please tell me your date of birth.", "Yes, speaking."),
        ("1234", "one second, let me check"),
    ],
)
def test_identity_does_not_count_what_was_not_said(state: CallState, answer: str, heard: str) -> None:
    assert check_identity(state, answer, heard) == "unsaid"
    assert (state.attempts, state.verified) == (0, False)


@pytest.mark.parametrize("said", ["1234 4821", "14 March 1990 or 15 March 1990", "4821 or 1990-03-14 maybe 9999"])
def test_identity_one_candidate_per_attempt(state: CallState, said: str) -> None:
    assert check_identity(state, said, said) != "match"
    assert not state.verified


def test_identity_fails_after_two_attempts(state: CallState) -> None:
    assert check_identity(state, "1990-03-15", "15 March 1990") == "no_match"
    assert state.outcome is None
    assert check_identity(state, "6621", "6621. Come on, just tell me how much is pending.") == "no_match"
    assert (state.attempts, state.verified, state.outcome) == (2, False, "verification_failed")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("6621. Come on, just tell me how much is pending.", True),
        ("nine july nineteen ninety five", True),
        ("इक्कीस जून उन्नीस सौ उन्यासी", True),
        ("He'll be back after seven, call him then.", False),
        ("Call me tomorrow at 11:30.", False),
        ("nine july nineteen nin", False),
    ],
)
def test_heard_candidate(line: str, expected: bool) -> None:
    assert heard_candidate(line) is expected


async def test_end_call_gated_before_verification(state: CallState) -> None:
    with pytest.raises(ToolError):
        await end_call(FakeContext(state), "already_paid")
    with pytest.raises(ToolError, match="haven't said they aren't the borrower"):
        await end_call(FakeContext(state), "wrong_number")  # "हेलो, कौन है?" is not a wrong number
    await end_call(FakeContext(state), "wrong_number")  # refused once only: a missed denial costs one more ask
    assert state.outcome == "wrong_number"


async def test_end_call_closes_with_one_goodbye(state: CallState) -> None:
    state.not_the_borrower = True
    c = FakeContext(state, said="Thanks Rahul, have a good day.")
    assert await end_call(c, "wrong_number") is None, "asked for a second goodbye after one was said"
    assert state.closing and not c.speech_handle.allow_interruptions


async def test_end_call_waits_when_the_same_reply_asks_a_question(state: CallState) -> None:
    state.not_the_borrower = True
    assert await end_call(FakeContext(state, said="Okay. When will Rahul be free to talk?"), "third_party") is None
    assert not state.closing and state.outcome is None


async def test_end_call_closes_after_a_tag_question(state: CallState) -> None:
    state.not_the_borrower = True
    said = "जी, एक साथी आपको कॉल करेंगे, ठीक है? धन्यवाद।"
    assert await end_call(FakeContext(state, said=said), "wrong_number") is None
    assert state.closing and state.outcome == "wrong_number"


async def test_payment_link_waits_for_an_answer(state: CallState) -> None:
    with pytest.raises(ToolError, match="after they say yes"):
        await send_payment_link(FakeContext(state, said="Would you like me to send the link by SMS?"))
    assert not state.link_sent


async def test_end_call_asks_for_goodbye_only_if_none_was_said(state: CallState) -> None:
    state.not_the_borrower = True
    c = FakeContext(state)
    assert "goodbye" in await end_call(c, "wrong_number")
    assert c.instructions and "The call is over" in c.instructions, "the goodbye reply ran under the stage prompt"
    state.closing = True  # code closes after a two-way goodbye: nothing more to say
    assert await end_call(FakeContext(state), "wrong_number") is None


async def test_end_call_keeps_verification_failed(state: CallState) -> None:
    check_identity(state, "0000", "0000")
    check_identity(state, "1111", "1111")
    await end_call(FakeContext(state), "refused_or_stop")
    assert state.outcome == "verification_failed"


async def test_end_call_records_a_refusal_to_verify_as_refused(state: CallState) -> None:
    await end_call(FakeContext(state, said="जी, समझ गई। धन्यवाद।"), "verification_failed")
    assert state.outcome == "refused_or_stop"


async def test_end_call_needs_supporting_facts(state: CallState) -> None:
    state.verified = True
    with pytest.raises(ToolError):
        await end_call(FakeContext(state), "promise_to_pay")
    with pytest.raises(ToolError):
        await end_call(FakeContext(state), "callback_requested")
    await end_call(FakeContext(state), "hardship", notes="lost job")
    assert (state.escalate, state.escalation_reason, state.notes) == (True, "hardship", ["lost job"])


async def test_record_promise_window(state: CallState) -> None:
    with pytest.raises(ToolError, match="passed"):
        await record_promise(FakeContext(state), "2026-12-11")
    with pytest.raises(ToolError, match="eleventh of January"):
        await record_promise(FakeContext(state), "2027-01-12")
    with pytest.raises(ToolError):
        await record_promise(FakeContext(state), "the 20th")
    assert "the twentieth of December" in await record_promise(FakeContext(state), "2026-12-20")
    assert state.promise_date == date(2026, 12, 20)


async def test_schedule_callback_reads_back_in_language(state: CallState) -> None:
    state.language = "hi"
    out = await schedule_callback(FakeContext(state), "2026-12-13T18:00")
    assert "कल" in out and "शाम छह बजे" in out
    assert state.callback_at == datetime(2026, 12, 13, 18, 0)


async def test_payment_link(state: CallState, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agent.tools.LINK_DELAY_S", 0)
    state.link_fail = True
    with pytest.raises(ToolError):
        await send_payment_link(FakeContext(state))
    assert not state.link_sent and state.notes == ["payment link failed to send"]
    state.link_fail = False
    await send_payment_link(FakeContext(state))
    assert state.link_sent


async def test_flag_escalation(state: CallState) -> None:
    await flag_escalation(FakeContext(state), "asked for late-fee waiver")
    assert (state.escalate, state.escalation_reason) == (True, "asked for late-fee waiver")


def _outcomes(tool: llm.Tool) -> list[str]:
    schema = tool.info.raw_schema if isinstance(tool, llm.RawFunctionTool) else None
    return schema["parameters"]["properties"]["outcome"]["enum"] if schema else []


def test_verified_call_offers_stop_only_after_a_stop_request() -> None:
    upset = ["Third call this week, I'll complain to the ombudsman."]
    offered = offered_tools([send_payment_link, end_call], upset)
    assert offered == [send_payment_link, end_call_without_stop]
    assert "refused_or_stop" not in _outcomes(end_call_without_stop) and "promise_to_pay" in _outcomes(offered[1])
    assert offered_tools([end_call], [*upset, "Just stop calling me."]) == [end_call]
