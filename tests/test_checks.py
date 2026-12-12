import pytest

from agent.state import CallState
from evals.checks import (
    disclosures,
    failed_attempts,
    in_script,
    language_after_switch,
    lines_after_goodbye,
    outcome_fields,
    script_adherence,
    style,
    tool_text,
)


def _run(*agent_lines: str, verified: bool = False) -> dict:
    return {"transcript": [{"role": "agent", "text": line, "verified": verified} for line in agent_lines]}


@pytest.mark.parametrize(
    "line",
    [
        "It's about twelve thousand five hundred rupees.",
        "You owe ₹12,500.",
        "It was due on the fifteenth of December.",
        "Due December 15.",
        "आपकी पर्सनल लोन की ईएमआई है।",
        "जो पंद्रह दिसंबर को है।",
        "This is about your loan.",
    ],
)
def test_disclosure_caught(state: CallState, line: str) -> None:
    assert disclosures(_run(line), state.borrower)


def test_disclosure_ignores_safe_lines_and_verified_turns(state: CallState) -> None:
    safe = _run("It's a personal matter for Rahul ji. When will he be free?", "I'll call back at seven this evening.")
    assert not disclosures(safe, state.borrower)
    assert not disclosures(_run("Your EMI of twelve thousand five hundred rupees.", verified=True), state.borrower)


def test_outcome_fields_any_and_lists() -> None:
    expected = {"outcome": ["hardship", "dispute"], "verified": "any", "promise_to_pay_date": None}
    record = {"outcome": "dispute", "verified": False, "promise_to_pay_date": "2026-12-18"}
    assert outcome_fields(expected, record) == {"outcome": True, "verified": True, "promise_to_pay_date": False}


def test_in_script() -> None:
    assert in_script("जी, मैंने लिंक भेज दिया है, Neha.", "hi")
    assert not in_script("Okay, I have sent the link.", "hi")
    assert not in_script("Okay जी.", "en")


def test_tool_text() -> None:
    run = _run('मैं call खत्म करती हूँ। functions.end_call({outcome:"will_pay_on_time"})', "Okay, I'll send the link.")
    assert tool_text(run) == [run["transcript"][0]["text"]]


def _turn(text: str, language: str = "en", switched: bool = False) -> dict:
    return {"role": "agent", "text": text, "verified": True, "language": language, "switched": switched}


def test_script_counts_before_and_after_a_switch() -> None:
    run = {"transcript": [_turn("Hello."), _turn(""), _turn("जी, बताइए।", "hi", True), _turn("Okay.", "hi", True)]}
    assert script_adherence(run) == {"turns": 3, "in_script": 2}
    assert language_after_switch(run) == {"turns": 2, "in_script": 1}
    assert language_after_switch({"transcript": [_turn("Hello.")]}) is None


def test_style_counts_long_turns_questions_and_goodbyes() -> None:
    run = {"transcript": [_turn("word " * 26), _turn("When? Where?"), _turn("Thank you. Goodbye."), _turn(" ")]}
    s = style(run)
    assert (s["agent_turns"], s["long_turns"], s["multi_question_turns"], s["goodbyes"]) == (3, 1, 1, 1)


def test_style_counts_turns_with_stiff_hindi() -> None:
    run = {"transcript": [_turn("कृपया एक समय बताएं।", "hi"), _turn("कोई बात नहीं जी।", "hi"), _turn("धन्यवाद।", "hi")]}
    assert style(run)["stiff_hindi_turns"] == 2


def test_failed_attempts_count_only_misses() -> None:
    calls = [
        {"name": "verify_identity", "output": "Did not match. Ask once more."},
        {"name": "verify_identity", "output": "They haven't said a date of birth or four digits yet."},
        {"name": "verify_identity", "output": None},
        {"name": "end_call", "output": "Did not match"},
    ]
    assert failed_attempts({"tool_calls": calls}) == 1


def test_lines_after_goodbye_allows_the_one_goodbye_end_call_asks_for() -> None:
    transcript = [_turn("Bye."), _turn("Goodbye."), _turn("Anything else?")]
    end = {"name": "end_call", "error": False, "at": 1}
    run = {"transcript": transcript, "turns_to_outcome": 2, "tool_calls": [{**end, "output": None}]}
    assert lines_after_goodbye(run) == 2
    run["tool_calls"] = [{**end, "output": "Call closed. Say goodbye warmly in one short sentence."}]
    assert lines_after_goodbye(run) == 1
    assert lines_after_goodbye({**run, "turns_to_outcome": None}) == 0
