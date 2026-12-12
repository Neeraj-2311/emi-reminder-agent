import asyncio
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Literal

from livekit.agents import RunContext, ToolError, function_tool, llm

from agent.prompts import closing_prompt, link_filler
from agent.speakable import asks_question, asks_to_stop
from agent.speech import (
    dates_and_four_digits,
    digit_groups,
    said_numbers,
    spoken_date,
    spoken_day,
    spoken_time,
    written_date,
)
from agent.state import Borrower, CallState, Outcome

MAX_VERIFY_ATTEMPTS = 2
# Answers verify_identity could not count (cut off, garbled, unread) before the next one counts as an attempt: in a
# held-out eval the agent asked a caller for her date of birth seven times and the call ran out of turns.
MAX_UNCOUNTED = 2
LINK_DELAY_S = 2.0
PROMISE_WINDOW_DAYS = 30
# Silence a caller notices on a phone line; shorter tools finish before the filler would start.
FILLER_DELAY_S = 0.7

Verdict = Literal["match", "no_match", "unsaid"]
_PRE_VERIFY_OUTCOMES: frozenset[Outcome] = frozenset(
    {"wrong_number", "third_party", "callback_requested", "refused_or_stop", "no_response"}
)


def _said_this_step(context: RunContext[CallState]) -> str:
    """What the reply that called this tool said, if anything. Its message is added after the tool's call item; a
    parallel tool's output can land after the message, so the newest item is not always it."""
    items = context.speech_handle.chat_items
    start = next((i for i, item in enumerate(items) if item is context.function_call), len(items))
    said = [m for m in items[start:] if isinstance(m, llm.ChatMessage) and m.role == "assistant"]
    return (said[-1].text_content or "") if said else ""


def _matches(b: Borrower, text: str) -> bool:
    """One date of birth or one four-digit number in the text, equal to the record. With several, none counts: a
    caller reading out a list must not get to try them all on one attempt."""
    if (whole := written_date(text)) is not None:
        return whole == b.dob
    found = dates_and_four_digits(text, b.dob.year)
    return len(found) == 1 and bool(found[0] & {b.dob, b.phone_last4})


def _claimed(answer: str) -> str | None:
    """The four digits the model's answer stands on: a date's year, or the phone digits."""
    if (dob := written_date(answer)) is not None:
        return str(dob.year)
    digits = re.sub(r"\D", "", answer)
    return digits if len(digits) == 4 else None


def check_identity(state: CallState, answer: str, heard: str) -> Verdict:
    """Compares with the borrower record in code; the LLM never judges the match.

    `heard` is the caller's own words, read by code first, because the model misread Hindi number words ("उन्नीस सौ
    उन्यासी" as 1989) in evals. `answer` is the model's reading; it counts as an attempt only if its year or digits
    are in what the caller said: the model filled in a cut-off year ("nineteen nin" as 1990) and invented dates of
    birth before the caller answered, each costing a genuine borrower one of two attempts (evals/REPORT.md). A full
    date that is not theirs counts. After MAX_UNCOUNTED answers that did not count, the next one does."""
    said = said_numbers(heard)
    heard_match = _matches(state.borrower, said)
    claim = _claimed(answer)
    readings = [r for found in dates_and_four_digits(said, state.borrower.dob.year) for r in found]
    said_a_date = any(isinstance(r, date) for r in readings)
    said_the_claim = claim is not None and any(claim in group for group in digit_groups(said))
    if not (heard_match or said_a_date or said_the_claim) and state.uncounted < MAX_UNCOUNTED:
        state.uncounted += 1
        return "unsaid"
    state.attempts += 1
    state.verified = heard_match or _matches(state.borrower, answer)
    if not state.verified and state.attempts >= MAX_VERIFY_ATTEMPTS:
        state.outcome = "verification_failed"
    return "match" if state.verified else "no_match"


def heard_candidate(text: str) -> bool:
    """Whether a caller's line holds something to verify with: four or more digits in a row, or a year."""
    return any(len(group) >= 4 for group in digit_groups(said_numbers(text)))


@function_tool
async def send_payment_link(context: RunContext[CallState]) -> str:
    """Send the payment link by SMS to the borrower's registered mobile number. Offer it before calling."""
    state = context.userdata
    await context.wait_for_playout()
    if asks_question(_said_this_step(context)):
        # Once in 48 eval runs the model asked "Would you like the link?" and sent it in the same reply.
        raise ToolError("You just asked them; send it only after they say yes.")

    def filler(_: int) -> str | None:
        if _said_this_step(context):
            return None
        state.last_filler = link_filler(state.language, state.last_filler)
        return state.last_filler

    async with context.with_filler(filler, delay=FILLER_DELAY_S):
        await asyncio.sleep(LINK_DELAY_S)
    if state.link_fail:
        state.notes.append("payment link failed to send")
        raise ToolError(
            "The link could not be sent. Say honestly that you can't send it right now and it will come by SMS shortly."
        )
    state.link_sent = True
    # The reply after this ran to four sentences in text runs; the step that ends the call is where it is said.
    return (
        "Sent by SMS. Reply in one or two short sentences, such as \"Done, it's on your phone. Thanks, have a good "
        'day!"; if nothing else is open, call end_call in the same reply.'
    )


@function_tool
async def record_promise(context: RunContext[CallState], date_iso: str) -> str:
    """Record the date the borrower promises to pay.

    Args:
        date_iso: The promised date as YYYY-MM-DD, resolved from what they said ("on the 20th", "next Friday").
    """
    state = context.userdata
    try:
        promised = date.fromisoformat(date_iso)
    except ValueError as e:
        raise ToolError("That is not a date. Ask them for the day they will pay.") from e
    latest = state.today + timedelta(days=PROMISE_WINDOW_DAYS)
    if promised < state.today:
        raise ToolError("That date has already passed. Ask which upcoming day they can pay.")
    if promised > latest:
        raise ToolError(
            f"That is too far out; we can note a date up to {spoken_date(latest, state.language)}. "
            "Ask for an earlier date, or offer a callback from a colleague."
        )
    state.promise_date = promised
    return f"Recorded. Read it back as: {spoken_day(promised, state.today, state.language)}."


@function_tool
async def flag_escalation(context: RunContext[CallState], reason: str) -> str:
    """Hand the account to a human colleague for a callback: hardship, dispute, waiver request or a complaint.

    Args:
        reason: A few words on why, for the colleague.
    """
    state = context.userdata
    state.escalate = True
    state.escalation_reason = reason
    return "Escalated. Tell them someone from our team will call them back; promise nothing else."


@function_tool
async def schedule_callback(context: RunContext[CallState], when_iso: str) -> str:
    """Record when to call back.

    Args:
        when_iso: Local date and time as YYYY-MM-DDTHH:MM. Turn vague times into a sensible one (evening is 18:00).
    """
    state = context.userdata
    try:
        when = datetime.fromisoformat(when_iso)
    except ValueError as e:
        raise ToolError("That is not a time. Ask when would suit.") from e
    if when.date() < state.today:
        raise ToolError("That time has passed. Ask for an upcoming time.")
    state.callback_at = when
    day = spoken_day(when.date(), state.today, state.language)
    return f"Recorded. Read it back as: {day}, {spoken_time(when.time(), state.language)}."


@function_tool
async def end_call(context: RunContext[CallState], outcome: Outcome, notes: str = "") -> str | None:
    """End the call. Call it in the same reply as your goodbye, every time you say goodbye. Never say you're ending it.

    Args:
        outcome: What the call came to.
        notes: One short line for the collections team, if useful.
    """
    state = context.userdata
    goodbye_said = state.closing  # code closes the call only after both sides said goodbye
    if state.outcome == "verification_failed":
        outcome = "verification_failed"
    elif outcome == "verification_failed":
        # Only code fails verification. The model asked for it for a caller who refused to answer, was refused, and
        # said goodbye without end_call, leaving no_response (evals).
        outcome = "refused_or_stop"
    elif not state.verified and outcome not in _PRE_VERIFY_OUTCOMES:
        raise ToolError("The caller is not verified, so only a wrong number, third party, callback or stop can end it.")
    elif outcome in ("wrong_number", "third_party") and not (state.not_the_borrower or state.unconfirmed_end_refused):
        # A browser caller answered "हेलो, कौन है?" over the greeting and the model hung up as a wrong number. Refused
        # once only: a denial the phrase tables miss then costs one more ask, not a loop (held-out neighbour, evals).
        state.unconfirmed_end_refused = True
        raise ToolError("They haven't said they aren't the borrower. Say who you are again and ask for them by name.")
    elif outcome == "promise_to_pay" and state.promise_date is None:
        raise ToolError("Call record_promise with the date first.")
    elif outcome == "callback_requested" and state.callback_at is None:
        raise ToolError("Ask when to call back and call schedule_callback first.")
    state.closing = True  # set before playout so caller turns during the goodbye are dropped
    if not context.speech_handle.interrupted:
        context.disallow_interruptions()
    await context.wait_for_playout()
    said = _said_this_step(context)
    if not goodbye_said and asks_question(said):
        # The model sometimes asks "When will he be free?" and ends the call in the same reply; the answer decides.
        state.closing = False
        return None
    if outcome in ("hardship", "dispute") and not state.escalate:
        state.escalate, state.escalation_reason = True, outcome
    state.outcome = outcome
    if notes:
        state.notes.append(notes)
    # The goodbye said alongside this call is the last line; asking for another one is what doubled goodbyes.
    if goodbye_said or said:
        return None
    # Under the verify prompt the goodbye reply once went on to ask for the date of birth again (evals).
    await context.session.current_agent.update_instructions(closing_prompt(state))
    return "Call closed. Say goodbye warmly in one short sentence."


# end_call as offered to the model on a verified call until the caller asks to stop: without refused_or_stop. In
# held-out evals an upset borrower threatening to complain got an instant goodbye recorded as a stop request, which
# would also stop future reminders. LiveKit runs the agent's own end_call by name, so only the choice changes.
_END_CALL_SCHEMA = llm.utils.build_strict_openai_schema(end_call)["function"]
_END_CALL_SCHEMA["parameters"]["properties"]["outcome"]["enum"].remove("refused_or_stop")
end_call_without_stop = function_tool(end_call, raw_schema=_END_CALL_SCHEMA)


def offered_tools(tools: list[llm.Tool], caller_lines: Iterable[str]) -> list[llm.Tool]:
    """A verified call's tools as offered to the model: end_call without refused_or_stop until a caller line asked to
    stop calling or to end the call."""
    if any(asks_to_stop(line) for line in caller_lines):
        return tools
    return [end_call_without_stop if t is end_call else t for t in tools]
