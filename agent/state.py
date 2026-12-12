import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

from agent.speech import Lang

ROOT = Path(__file__).resolve().parent.parent
BORROWERS_PATH = ROOT / "data" / "borrowers.json"
OUTCOMES_PATH = ROOT / "outcomes" / "outcomes.jsonl"

Outcome = Literal[
    "will_pay_on_time",
    "already_paid",
    "promise_to_pay",
    "hardship",
    "dispute",
    "wrong_number",
    "third_party",
    "callback_requested",
    "refused_or_stop",
    "verification_failed",
    "no_response",
]


@dataclass(frozen=True)
class Borrower:
    id: str
    full_name: str
    first_name: str
    name_hi: str
    dob: date
    phone_last4: str
    loan_type: str
    loan_id: str
    emi_amount: int
    due_date: date
    days_overdue: int
    overdue_amount: int
    preferred_language: Lang


def load_borrowers(today: date | None = None) -> dict[str, Borrower]:
    """Due dates are stored relative to today (`due_in_days`, negative when overdue), so the mock data stays
    consistent on whatever day the demo runs."""
    today = today or date.today()
    borrowers = {}
    for r in json.loads(BORROWERS_PATH.read_text()):
        offset = r.pop("due_in_days")
        r["dob"] = date.fromisoformat(r["dob"])
        borrowers[r["id"]] = Borrower(**r, due_date=today + timedelta(days=offset), days_overdue=max(0, -offset))
    return borrowers


@dataclass
class CallState:
    borrower: Borrower
    language: Lang
    today: date = field(default_factory=date.today)
    call_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    started_at: float = field(default_factory=time.monotonic)
    verified: bool = False
    attempts: int = 0
    uncounted: int = 0
    not_the_borrower: bool = False  # a caller line said so (speakable.denies_being)
    unconfirmed_end_refused: bool = False
    promise_date: date | None = None
    callback_at: datetime | None = None
    link_sent: bool = False
    escalate: bool = False
    escalation_reason: str | None = None
    outcome: Outcome | None = None
    notes: list[str] = field(default_factory=list)
    turns: int = 0
    closing: bool = False
    last_filler: str | None = None
    link_fail: bool = False  # per call, not an env var, so concurrent eval runs inject it independently

    def ui_state(self) -> dict:
        stage = "closing" if self.closing else "reminding" if self.verified else "verifying"
        return {"type": "state", "stage": stage, "verified": self.verified, "language": self.language}

    def outcome_record(self) -> dict:
        return {
            "borrower_id": self.borrower.id,
            "call_id": self.call_id,
            "verified": self.verified,
            "outcome": self.outcome or "no_response",
            "promise_to_pay_date": self.promise_date.isoformat() if self.promise_date else None,
            "callback_at": self.callback_at.isoformat(timespec="minutes") if self.callback_at else None,
            "payment_link_sent": self.link_sent,
            "escalate_to_human": self.escalate,
            "escalation_reason": self.escalation_reason,
            "language_final": self.language,
            "notes": "; ".join(self.notes),
            "turns": self.turns,
            "duration_s": round(time.monotonic() - self.started_at, 1),
        }

    def save_outcome(self, path: Path = OUTCOMES_PATH) -> dict:
        record = self.outcome_record()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record
