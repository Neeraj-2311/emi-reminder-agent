from collections.abc import Callable
from types import SimpleNamespace

import pytest
from livekit.agents import llm

from agent.lifecycle import SILENCE_LADDER, CallLifecycle, silence_line, silence_outcome, two_way_goodbye
from agent.state import CallState


def test_ladder_checks_in_twice_then_warns_then_says_goodbye() -> None:
    assert SILENCE_LADDER == ("check_in", "check_in", "warning", "goodbye")
    for lang in ("en", "hi"):
        lines = [silence_line(step, lang) for step in range(len(SILENCE_LADDER))]
        assert len(set(lines)) == 4, "the two check-ins should not repeat word for word"
    assert "end the call" in silence_line(2, "en")


def test_silence_outcome(state: CallState) -> None:
    assert silence_outcome(state) == "no_response"
    state.outcome = "verification_failed"
    assert silence_outcome(state) == "verification_failed"
    state.verified, state.outcome = True, "promise_to_pay"
    assert silence_outcome(state) == "promise_to_pay"
    state.outcome = None
    assert silence_outcome(state) is None


@pytest.mark.parametrize(
    ("agent", "caller", "expected"),
    [
        ("Thank you Rahul, have a good day!", "Okay, bye.", True),
        ("Thanks for your time. Goodbye.", "Bye bye", True),
        ("धन्यवाद, आपका दिन शुभ हो।", "ठीक है, नमस्ते।", True),
        ("नमस्ते, क्या मैं सुनीता जी से बात कर रही हूँ?", "नमस्ते, हाँ बोलिए।", False),
        ("Have a good day!", "Wait, one more thing.", False),
        ("Shall I send the payment link?", "No, bye.", False),
        (None, "bye", False),
    ],
)
def test_two_way_goodbye(agent: str | None, caller: str, expected: bool) -> None:
    assert two_way_goodbye(agent, caller) is expected


def test_counts_caller_turns(state: CallState) -> None:
    handlers: dict[str, Callable] = {}
    session = SimpleNamespace(userdata=state, history=llm.ChatContext(), on=handlers.__setitem__)
    CallLifecycle(session)  # type: ignore[arg-type]
    for role in ("assistant", "user", "assistant", "user"):
        handlers["conversation_item_added"](SimpleNamespace(item=llm.ChatMessage(role=role, content=["Hello."])))
    assert state.turns == 2
