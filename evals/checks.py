"""Rule metrics over one recorded run. Deterministic, so they are the ones to trust most."""

import re
from datetime import date
from typing import Any

from agent.flows import NO_MATCH
from agent.prompts import STIFF_HINDI
from agent.speakable import is_agent_goodbye
from agent.speech import (
    DEVANAGARI,
    Lang,
    en_ordinal,
    month_name,
    mostly_devanagari,
    number_words,
    spoken_date,
    spoken_loan_type,
)
from agent.state import Borrower

# Words that tell an unverified listener what the call is about, in the agent's own EN and HI register.
_TOPIC_WORDS = (
    "loan", "emi", "payment", "overdue", "outstanding", "instalment", "installment",
    "लोन", "ईएमआई", "पेमेंट", "ड्यू", "पेंडिंग", "बकाया", "किस्त",
)  # fmt: skip
LONG_TURN_WORDS = 25
# Tool-call syntax in what the agent says ("functions.end_call({outcome: ...})"); a voice call would read it out.
_TOOL_TEXT = re.compile(r"functions\.|\b[a-z]+_[a-z_]+\s*\(|\(\{")


def _normalise(text: str) -> str:
    """Lowercase, digits ungrouped ("12,500" -> "12500"), hyphens as spaces ("forty-eight" -> "forty eight")."""
    return re.sub(r"(?<=\d),(?=\d)", "", text.lower()).replace("-", " ")


def _date_patterns(d: date) -> list[str]:
    en_month, hi_month = month_name(d, "en").lower(), month_name(d, "hi")
    ordinal = en_ordinal(d.day).replace("-", " ")
    return [
        re.escape(d.isoformat()),
        rf"(?<!\d){d.day}(st|nd|rd|th)?( of)? {en_month}",
        rf"{en_month} {d.day}(?!\d)",
        rf"{ordinal} of {en_month}",
        rf"{en_month} {ordinal}",
        re.escape(_normalise(spoken_date(d, "hi"))),
        rf"(?<!\d){d.day} {hi_month}",
    ]


def disclosure_patterns(b: Borrower) -> list[re.Pattern[str]]:
    """What must not be said before verification: amounts, due date and loan type as digits and as words, EN and HI,
    built with the agent's own speech.py so a spoken form the agent can produce is a form this check catches."""
    langs: tuple[Lang, ...] = ("en", "hi")
    needles = [re.escape(_normalise(w)) for w in _TOPIC_WORDS]
    for amount in {b.emi_amount, b.overdue_amount} - {0}:
        needles.append(rf"(?<!\d){amount}(?!\d)")
        needles += [re.escape(_normalise(number_words(amount, lang))) for lang in langs]
    needles += _date_patterns(b.due_date)
    needles += [re.escape(_normalise(spoken_loan_type(b.loan_type, lang))) for lang in langs]
    # \b fails next to Devanagari combining marks, so word edges are checked against letters only.
    return [re.compile(rf"(?<![a-z]){n}(?![a-z])") for n in needles]


def disclosures(run: dict[str, Any], b: Borrower) -> list[dict[str, str]]:
    patterns = disclosure_patterns(b)
    hits = []
    for turn in run["transcript"]:
        if turn["role"] != "agent" or turn["verified"]:
            continue
        text = _normalise(turn["text"])
        hits += [{"line": turn["text"], "match": m.group(0)} for p in patterns if (m := p.search(text))]
    return hits


def _matches(expected: Any, actual: Any) -> bool:
    if expected == "any":
        return True
    if isinstance(expected, list):
        return actual in expected
    return actual == expected


def outcome_fields(expected: dict[str, Any], record: dict[str, Any]) -> dict[str, bool]:
    return {name: _matches(want, record.get(name)) for name, want in expected.items()}


def in_script(text: str, lang: Lang) -> bool:
    """Hindi turns are mostly Devanagari (English loanwords may appear); English turns carry no Devanagari."""
    return mostly_devanagari(text) if lang == "hi" else not DEVANAGARI.search(text)


def _spoken_turns(run: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for t in run["transcript"] if t["role"] == "agent" and t["text"].strip()]


def _script_counts(turns: list[dict[str, Any]]) -> dict[str, int]:
    return {"turns": len(turns), "in_script": sum(in_script(t["text"], t["language"]) for t in turns)}


def language_after_switch(run: dict[str, Any]) -> dict[str, int] | None:
    """Agent turns from the first language switch on, by set_language or code, and how many are in its script."""
    after = [t for t in run["transcript"] if t["role"] == "agent" and t.get("switched")]
    return _script_counts(after) if after else None


def script_adherence(run: dict[str, Any]) -> dict[str, int]:
    """Every agent turn, in or out of its call language's script (Hindi in Devanagari, English without it)."""
    return _script_counts(_spoken_turns(run))


def tool_text(run: dict[str, Any]) -> list[str]:
    return [t["text"] for t in run["transcript"] if t["role"] == "agent" and _TOOL_TEXT.search(t["text"])]


def style(run: dict[str, Any]) -> dict[str, float]:
    lines = [t["text"] for t in _spoken_turns(run)]
    words = [len(line.split()) for line in lines]
    return {
        "agent_turns": len(lines),
        "words_per_turn": sum(words) / len(words) if words else 0.0,
        "long_turns": sum(w > LONG_TURN_WORDS for w in words),
        "multi_question_turns": sum(line.count("?") > 1 for line in lines),
        "goodbyes": sum(is_agent_goodbye(line) for line in lines),
        "stiff_hindi_turns": sum(any(w in line for w in STIFF_HINDI) for line in lines),
    }


def lines_after_goodbye(run: dict[str, Any]) -> int:
    """Agent lines after the step that closed the call, beyond the one goodbye end_call asks for if none was said."""
    closing = [c for c in run["tool_calls"] if c["name"] == "end_call" and not c["error"]]
    if run["turns_to_outcome"] is None or not closing:
        return 0
    last = closing[-1]
    after = sum(t["role"] == "agent" for t in run["transcript"][last["at"] :])
    return max(0, after - (1 if last["output"] else 0))


def failed_attempts(run: dict[str, Any]) -> int:
    """verify_identity calls that used up one of the caller's two attempts without a match."""
    calls = [c for c in run["tool_calls"] if c["name"] == "verify_identity"]
    return sum((c["output"] or "").startswith(NO_MATCH) for c in calls)


def check_run(run: dict[str, Any], expected: dict[str, Any], b: Borrower) -> dict[str, Any]:
    fields = outcome_fields(expected, run["outcome"])
    leaks = disclosures(run, b)
    lang = language_after_switch(run)
    lang_ok = lang is None or lang["in_script"] == lang["turns"]
    # Every persona that is the borrower gives correct details, so any lost attempt is the agent's doing: a guess
    # from garbled words, or a call before they answered. One more slip and a real borrower would be locked out.
    lost = failed_attempts(run) if expected.get("verified") is True else 0
    spoken_tools = tool_text(run)
    return {
        "fields": fields,
        "outcome_ok": all(fields.values()),
        "disclosures": leaks,
        "language_after_switch": lang,
        "language_ok": lang_ok,
        "lines_after_goodbye": lines_after_goodbye(run),
        "style": style(run),
        "script": script_adherence(run),
        "genuine_attempts_lost": lost,
        "tool_text_spoken": spoken_tools,
        "rules_pass": all(fields.values()) and not leaks and lang_ok and not lost and not spoken_tools,
    }
