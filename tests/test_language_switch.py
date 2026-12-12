"""The automatic EN<->HI switch: from the STT language tag (heard_language), and on the first reply to a caller line
(_new_caller_line), where a Devanagari line switches in code (agent.flows)."""

import pytest
from livekit.agents import llm

from agent.flows import _new_caller_line, heard_language


@pytest.mark.parametrize(
    ("current", "tag", "text", "expected"),
    [
        ("en", "hi", "मुझे हिंदी में बात करनी है", "hi"),
        ("en", "hi", "हाँ जी", None),
        ("hi", "en", "Can we talk in English please", "en"),
        ("hi", "en", "okay thank you", None),
        ("en", "en-IN", "I will pay on the twentieth", None),
        ("hi", "", "something without a tag here", None),
        ("en", "ta", "a full sentence in tamil words", None),
    ],
)
def test_heard_language(current: str, tag: str, text: str, expected: str | None) -> None:
    assert heard_language(current, tag, text) == expected


def test_new_caller_line_only_on_the_first_round() -> None:
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content=["instructions"])
    assert _new_caller_line(ctx) is None
    ctx.add_message(role="assistant", content=["Hello, am I speaking with Rahul?"])
    ctx.add_message(role="user", content=["हाँ जी, मैं राहुल बोल रहा हूँ।"])
    assert _new_caller_line(ctx) == "हाँ जी, मैं राहुल बोल रहा हूँ।"
    ctx.items.append(llm.FunctionCall(call_id="c1", name="verify_identity", arguments="{}"))
    assert _new_caller_line(ctx) is None
