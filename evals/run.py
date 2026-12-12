"""Text-level evals: each scenario's borrower (an LLM) talks to the real Agent classes and tools, N times each.

Run: `uv run python -m evals.run --runs 3 [--only id ...] [--scenarios evals/heldout.yaml] [--concurrency 4]`
Re-check a past run with the current rules: `uv run python -m evals.run --rescore evals/results/<timestamp>`
Writes evals/results/<timestamp>/runs.jsonl and summary.json, and prints the summary.
"""

import argparse
import asyncio
import json
import time
from collections import Counter
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from livekit.agents import AgentSession, llm
from livekit.agents.voice.events import CloseEvent, ConversationItemAddedEvent, FunctionToolsExecutedEvent
from livekit.plugins import openai
from openai import AsyncOpenAI

from agent.flows import VerifyAgent
from agent.lifecycle import CallLifecycle
from agent.main import LLM_MODEL, LLM_TEMPERATURE
from agent.state import ROOT, Borrower, CallState, load_borrowers
from evals.checks import check_run
from evals.config import TODAY
from evals.cost import add_usage, cost_usd
from evals.judge import judge_run
from evals.score import passed, print_summary, rescore, summarize
from evals.simulator import MAX_TURNS, SCENARIOS_PATH, BorrowerSimulator, Scenario, load_scenarios

RESULTS = ROOT / "evals" / "results"
DEFAULT_CONCURRENCY = 4
# Time for the lifecycle to record the outcome and hang up once the call is closing.
CLOSE_WAIT_S = 10.0


class Recorder:
    """Records the call from session events, so lines and tools the lifecycle adds after a run are kept too."""

    def __init__(self, session: AgentSession[CallState]) -> None:
        self.state = session.userdata
        self.transcript: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.ttft: list[float] = []
        self.closed = asyncio.Event()
        self._start_language = self.state.language
        self._switched = False
        session.on("conversation_item_added", self._on_item)
        session.on("function_tools_executed", self._on_tools)
        session.on("close", self._on_close)

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not isinstance(item, llm.ChatMessage) or item.role not in ("user", "assistant"):
            return
        if item.role == "user":
            self.transcript.append({"role": "borrower", "text": item.text_content or ""})
            return
        if (ttft := item.metrics.get("llm_node_ttft")) is not None:
            self.ttft.append(ttft)
        # The agent switches by set_language or, on a Devanagari caller line, in code.
        self._switched |= self.state.language != self._start_language
        self.transcript.append({
            "role": "agent", "text": item.text_content or "", "verified": self.state.verified,
            "language": self.state.language, "switched": self._switched,
        })  # fmt: skip

    def _on_tools(self, ev: FunctionToolsExecutedEvent) -> None:
        for call, out in ev.zipped():
            self._switched |= call.name == "set_language"
            self.tool_calls.append({
                "name": call.name, "args": call.arguments, "output": out.output, "error": out.is_error,
                "verified": self.state.verified, "at": len(self.transcript),
            })  # fmt: skip

    def _on_close(self, _: CloseEvent) -> None:
        self.closed.set()

    def dialogue(self) -> list[tuple[str, str]]:
        return [(t["role"], t["text"]) for t in self.transcript if t["text"]]


async def run_call(
    scenario: Scenario, run: int, b: Borrower, client: AsyncOpenAI, tokens: Counter[str]
) -> dict[str, Any]:
    state = CallState(
        borrower=b, language=b.preferred_language, today=TODAY, link_fail=scenario.inject.get("link_fail", False)
    )
    simulator = BorrowerSimulator(scenario, TODAY, client, tokens)
    started = time.monotonic()
    turns_to_outcome = None
    # No away timer: the silence ladder is voice-only, and a slow simulator reply is not a silent caller.
    session = AgentSession[CallState](
        llm=openai.LLM(model=LLM_MODEL, temperature=LLM_TEMPERATURE), userdata=state, user_away_timeout=None
    )
    async with session:
        CallLifecycle(session)
        rec = Recorder(session)
        await session.start(VerifyAgent(state), capture_run=True)  # returns once the greeting is said
        borrower_turns = 0
        while borrower_turns < MAX_TURNS and not state.closing:
            line = await simulator.reply(rec.dialogue())
            if line is None:
                break
            borrower_turns += 1
            try:
                await session.run(user_input=line)
            except RuntimeError:  # the lifecycle hung up while this turn was running
                break
        if state.closing:
            turns_to_outcome = borrower_turns
            with suppress(TimeoutError):
                await asyncio.wait_for(rec.closed.wait(), CLOSE_WAIT_S)
        for usage in session.usage.model_usage:
            if getattr(usage, "type", "") == "llm_usage":
                add_usage(tokens, usage.model, usage.input_tokens, usage.output_tokens)
    return {
        "scenario": scenario.id,
        "run": run,
        "borrower_id": b.id,
        "transcript": rec.transcript,
        "tool_calls": rec.tool_calls,
        "outcome": state.outcome_record(),
        "turns_to_outcome": turns_to_outcome,
        "borrower_turns": borrower_turns,
        "llm_ttft": rec.ttft,
        "wall_s": round(time.monotonic() - started, 1),
    }


async def evaluate(
    scenario: Scenario, run: int, b: Borrower, client: AsyncOpenAI, tokens: Counter[str], limit: asyncio.Semaphore
) -> dict[str, Any]:
    async with limit:
        try:
            record = await run_call(scenario, run, b, client, tokens)
        except Exception as e:  # one broken run is a result to report, not a reason to lose the others
            return {"scenario": scenario.id, "run": run, "error": repr(e), "pass": False}
        record["checks"] = check_run(record, scenario.expected, b)
        record["judge"] = await judge_run(record, client, tokens)
        record["pass"] = passed(record)
        print(f"  {scenario.id} #{run}: {'PASS' if record['pass'] else 'FAIL'} ({record['outcome']['outcome']})")
        return record


async def main(runs: int, only: list[str] | None, concurrency: int, scenarios_path: Path) -> None:
    load_dotenv(ROOT / ".env")
    scenarios = load_scenarios(only, scenarios_path)
    borrowers = load_borrowers(TODAY)
    client = AsyncOpenAI()
    tokens = Counter[str]()
    limit = asyncio.Semaphore(concurrency)
    started = time.monotonic()
    print(f"{len(scenarios)} scenarios x {runs} runs, concurrency {concurrency}")
    records = await asyncio.gather(*(
        evaluate(s, n, borrowers[s.borrower_id], client, tokens, limit) for s in scenarios for n in range(1, runs + 1)
    ))  # fmt: skip
    summary = summarize(records, scenarios, runs)
    summary["scenarios_file"] = scenarios_path.name
    summary["wall_s"] = round(time.monotonic() - started, 1)
    summary["tokens"] = dict(tokens)
    summary["est_cost_usd"] = cost_usd(tokens)
    out = RESULTS / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    with (out / "runs.jsonl").open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    print_summary(summary, runs)
    print(
        f"{summary['wall_s']} s, errors: {len(summary['errors'])}, est. cost ${summary['est_cost_usd']}; "
        f"written to {out.relative_to(ROOT)}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--only", nargs="+", metavar="ID")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS_PATH, help="scenario file, e.g. evals/heldout.yaml")
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--rescore", type=Path, metavar="RESULTS_DIR", help="re-check a past run, no API calls")
    args = parser.parse_args()
    if args.rescore:
        rescore(args.rescore)
    else:
        asyncio.run(main(args.runs, args.only, args.concurrency, args.scenarios))
