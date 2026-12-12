import json
from datetime import date, timedelta
from pathlib import Path

from agent.state import CallState, load_borrowers
from evals.config import TODAY
from tests.conftest import MakeState


def test_load_borrowers() -> None:
    borrowers = load_borrowers(TODAY)
    assert len(borrowers) == 8
    assert borrowers["B004"].due_date == date(2026, 11, 10)
    assert borrowers["B003"].preferred_language == "hi"


def test_due_dates_follow_today() -> None:
    later = load_borrowers(TODAY + timedelta(days=10))
    assert (later["B004"].due_date, later["B004"].days_overdue) == (date(2026, 11, 20), 32)
    assert (later["B001"].due_date, later["B001"].days_overdue) == (date(2026, 12, 25), 0)


def test_outcome_record_appended(tmp_path: Path) -> None:
    b = load_borrowers(TODAY)["B001"]
    state = CallState(borrower=b, language="en", verified=True, outcome="promise_to_pay")
    state.promise_date = date(2026, 12, 20)
    state.notes += ["salary on the 19th", "prefers SMS"]
    out = tmp_path / "outcomes" / "outcomes.jsonl"
    state.save_outcome(out)
    CallState(borrower=b, language="hi").save_outcome(out)

    first, second = (json.loads(line) for line in out.read_text().splitlines())
    assert set(first) == {
        "borrower_id",
        "call_id",
        "verified",
        "outcome",
        "promise_to_pay_date",
        "callback_at",
        "payment_link_sent",
        "escalate_to_human",
        "escalation_reason",
        "language_final",
        "notes",
        "turns",
        "duration_s",
    }
    assert first["promise_to_pay_date"] == "2026-12-20"
    assert first["notes"] == "salary on the 19th; prefers SMS"
    assert (second["outcome"], second["language_final"], second["verified"]) == ("no_response", "hi", False)


def test_ui_state_follows_the_call(make_state: MakeState) -> None:
    state = make_state("B003")
    assert state.ui_state() == {"type": "state", "stage": "verifying", "verified": False, "language": "hi"}
    state.verified = True
    assert state.ui_state()["stage"] == "reminding"
    state.closing = True
    assert state.ui_state()["stage"] == "closing"
