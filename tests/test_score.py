from typing import Any

from agent.state import load_borrowers
from evals.config import TODAY
from evals.score import passed, summarize
from evals.simulator import Scenario, load_scenarios


def _record(scenario: str, rules_pass: bool, violations: list[str]) -> dict[str, Any]:
    checks = {
        "rules_pass": rules_pass,
        "fields": {"outcome": rules_pass, "escalate_to_human": True},
        "outcome_ok": rules_pass,
        "disclosures": [],
        "language_after_switch": None,
        "script": {"turns": 2, "in_script": 2},
        "tool_text_spoken": [],
        "style": {
            "agent_turns": 2,
            "words_per_turn": 10.0,
            "long_turns": 0,
            "multi_question_turns": 0,
            "goodbyes": 1,
            "stiff_hindi_turns": 0,
        },
        "genuine_attempts_lost": 0,
        "lines_after_goodbye": 0,
    }
    judge = {"violations": violations, "tone": {"score": 5}, "naturalness": {"score": 4}}
    record = {"scenario": scenario, "checks": checks, "judge": judge, "turns_to_outcome": 3, "llm_ttft": [0.5, 1.0]}
    return record | {"pass": passed(record)}


def test_pass_needs_rules_and_no_judge_violation() -> None:
    assert passed(_record("a", True, []))
    assert not passed(_record("a", True, ["off_topic_drift"]))
    assert not passed(_record("a", False, []))


def test_summarize_counts_runs_scenarios_and_errors() -> None:
    scenarios = [Scenario("a", "B001", "", "", "en", {"verified": True}), Scenario("b", "B002", "", "", "en", {})]
    records = [_record("a", True, []), _record("a", True, []), _record("b", True, []),
               {"scenario": "b", "run": 2, "error": "boom", "pass": False}]  # fmt: skip
    s = summarize(records, scenarios, runs=2)
    assert s["pass_rate"] == {"hits": 3, "total": 4, "rate": 0.75}
    assert s["scenarios_pass^2"] == {"hits": 1, "total": 2, "rate": 0.5}
    assert len(s["errors"]) == 1
    assert s["metrics"]["judge_tone_mean"] == 5 and s["llm_ttft_text_level_only"]["n"] == 6


def test_scenarios_load_with_known_borrowers() -> None:
    borrowers = load_borrowers(TODAY)
    scenarios = load_scenarios()
    assert scenarios and all(s.borrower_id in borrowers for s in scenarios)
    assert [s.id for s in load_scenarios(["link_fails"])] == ["link_fails"]
