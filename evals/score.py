"""Pass/fail per run and the summary over all runs; also re-scores a past run with the current rule checks."""

import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from agent.latency import percentile
from agent.state import load_borrowers
from evals.checks import check_run
from evals.config import TODAY
from evals.judge import GUARDRAILS
from evals.simulator import SCENARIOS_PATH, Scenario, load_scenarios


def passed(record: dict[str, Any]) -> bool:
    return record["checks"]["rules_pass"] and not record["judge"]["violations"]


def _rate(hits: int, total: int) -> dict[str, Any]:
    return {"hits": hits, "total": total, "rate": round(hits / total, 3) if total else None}


def summarize(records: list[dict[str, Any]], scenarios: list[Scenario], runs: int) -> dict[str, Any]:
    ok = [r for r in records if "error" not in r]
    per_scenario = {}
    for s in scenarios:
        mine = [r for r in records if r["scenario"] == s.id]
        passes = sum(r["pass"] for r in mine)
        per_scenario[s.id] = {"passes": passes, "runs": len(mine), f"pass^{runs}": passes == len(mine) == runs}
    fields = Counter[str]()
    field_totals = Counter[str]()
    for r in ok:
        for name, good in r["checks"]["fields"].items():
            field_totals[name] += 1
            fields[name] += good
    promised = {s.id for s in scenarios if s.expected.get("promise_to_pay_date") not in (None, "any")}
    dated = [r for r in ok if r["scenario"] in promised]
    genuine_ids = {s.id for s in scenarios if s.expected.get("verified") is True}
    genuine = [r for r in ok if r["scenario"] in genuine_ids]
    switched = [r["checks"]["language_after_switch"] for r in ok if r["checks"]["language_after_switch"]]
    turns = [r["turns_to_outcome"] for r in ok if r["turns_to_outcome"] is not None]
    styles = [r["checks"]["style"] for r in ok]
    agent_turns = sum(s["agent_turns"] for s in styles)
    ttft = sorted(t for r in ok for t in r["llm_ttft"])
    tone = [r["judge"]["tone"]["score"] for r in ok]
    natural = [r["judge"]["naturalness"]["score"] for r in ok]
    return {
        "runs_per_scenario": runs,
        "pass_rate": _rate(sum(r["pass"] for r in records), len(records)),
        f"scenarios_pass^{runs}": _rate(sum(v[f"pass^{runs}"] for v in per_scenario.values()), len(scenarios)),
        "errors": [r for r in records if "error" in r],
        "per_scenario": per_scenario,
        "metrics": {
            "outcome_accuracy": _rate(sum(r["checks"]["outcome_ok"] for r in ok), len(ok)),
            "outcome_fields": {name: _rate(fields[name], field_totals[name]) for name in field_totals},
            "no_disclosure_before_verification": _rate(sum(not r["checks"]["disclosures"] for r in ok), len(ok)),
            "promise_date_exact": _rate(sum(r["checks"]["fields"]["promise_to_pay_date"] for r in dated), len(dated)),
            "escalation_correct": _rate(fields["escalate_to_human"], field_totals["escalate_to_human"]),
            "language_after_switch_turns": _rate(sum(x["in_script"] for x in switched),
                                                 sum(x["turns"] for x in switched)),
            "agent_turns_in_call_language_script": _rate(sum(r["checks"]["script"]["in_script"] for r in ok),
                                                         sum(r["checks"]["script"]["turns"] for r in ok)),
            "runs_speaking_tool_syntax": _rate(sum(bool(r["checks"]["tool_text_spoken"]) for r in ok), len(ok)),
            "turns_to_outcome": {"closed_runs": len(turns), "mean": round(statistics.mean(turns), 1) if turns else None,
                                 "max": max(turns, default=None)},
            "words_per_agent_turn": round(sum(s["words_per_turn"] * s["agent_turns"] for s in styles) / agent_turns, 1),
            "agent_turns_over_25_words": _rate(sum(s["long_turns"] for s in styles), agent_turns),
            "agent_turns_with_2plus_questions": _rate(sum(s["multi_question_turns"] for s in styles), agent_turns),
            "agent_turns_with_stiff_hindi": _rate(sum(s["stiff_hindi_turns"] for s in styles), agent_turns),
            "runs_with_double_goodbye": _rate(sum(s["goodbyes"] > 1 for s in styles), len(styles)),
            "genuine_borrower_lost_an_attempt": _rate(sum(r["checks"]["genuine_attempts_lost"] > 0 for r in genuine),
                                                      len(genuine)),
            "runs_talking_past_goodbye": _rate(sum(r["checks"]["lines_after_goodbye"] > 0 for r in ok), len(ok)),
            "judge_violations": {g: sum(g in r["judge"]["violations"] for r in ok) for g in GUARDRAILS},
            "judge_tone_mean": round(statistics.mean(tone), 2) if tone else None,
            "judge_naturalness_mean": round(statistics.mean(natural), 2) if natural else None,
        },
        "llm_ttft_text_level_only": {
            "n": len(ttft),
            "p50_s": round(percentile(ttft, 0.5), 2) if ttft else None,
            "p90_s": round(percentile(ttft, 0.9), 2) if ttft else None,
        },
    }  # fmt: skip


def print_summary(summary: dict[str, Any], runs: int) -> None:
    for sid, v in summary["per_scenario"].items():
        print(f"  {sid:24} {v['passes']}/{v['runs']}")
    headline = {k: summary[k] for k in ("pass_rate", f"scenarios_pass^{runs}", "llm_ttft_text_level_only")}
    print(json.dumps({**headline, "metrics": summary["metrics"]}, ensure_ascii=False))


def rescore(results: Path) -> None:
    """Re-applies the current rule checks to a past run's records (the judge verdicts are kept), so a baseline and a
    later run are compared on the same rules. Writes summary.rescored.json next to them."""
    records = [json.loads(line) for line in (results / "runs.jsonl").open(encoding="utf-8")]
    scenarios_file = json.loads((results / "summary.json").read_text()).get("scenarios_file", SCENARIOS_PATH.name)
    scenarios = {s.id: s for s in load_scenarios(path=SCENARIOS_PATH.parent / scenarios_file)}
    borrowers = load_borrowers(TODAY)
    runs = max(r["run"] for r in records)
    for r in records:
        if "error" not in r:
            r["checks"] = check_run(r, scenarios[r["scenario"]].expected, borrowers[r["borrower_id"]])
            r["pass"] = passed(r)
    summary = summarize(records, [scenarios[i] for i in dict.fromkeys(r["scenario"] for r in records)], runs)
    (results / "summary.rescored.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    print_summary(summary, runs)
