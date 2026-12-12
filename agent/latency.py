"""Per-turn voice latency: one JSONL line per agent reply to a caller turn, and a p50/p90 summary.

Summary: `uv run python -m agent.latency [path]`.
"""

import json
import sys
import time
from collections.abc import Iterable
from pathlib import Path

from livekit.agents import AgentSession, llm
from livekit.agents.voice.events import ConversationItemAddedEvent, ToolCallStarted
from livekit.agents.voice.events import ToolExecutionUpdatedEvent as ToolEvent

from agent.state import ROOT

LATENCY_PATH = ROOT / "logs" / "latency.jsonl"

# e2e is caller stopped speaking -> first agent audio; the others are its main parts. llm_ttfs runs from LLM
# start to the first whole sentence reaching the TTS, so it includes the sentence buffering that tts_ttfb leaves out.
COMPONENTS = ("e2e", "end_of_turn", "transcription", "llm_ttft", "llm_ttfs", "tts_ttfb")


def turn_record(
    call_id: str, user: llm.MetricsReport, agent: llm.MetricsReport, tool_started_at: float | None = None
) -> dict | None:
    """Timings of the first agent message after a caller turn; None when there is no caller turn to answer.

    `tool` marks a turn whose first audio waited on a tool call: two LLM rounds, or a filler said during the tool.
    """
    if not user:
        return None
    started, stopped = agent.get("started_speaking_at"), user.get("stopped_speaking_at")
    # LiveKit leaves e2e out of a reply that came from a handoff's on_enter or a filler, so derive it.
    e2e = agent.get("e2e_latency") or (started - stopped if started and stopped else None)
    if e2e is None:
        return None
    values = {
        "e2e": e2e,
        "end_of_turn": user.get("end_of_turn_delay"),
        "transcription": user.get("transcription_delay"),
        "llm_ttft": agent.get("llm_node_ttft"),
        "llm_ttfs": agent.get("llm_node_ttfs"),
        "tts_ttfb": agent.get("tts_node_ttfb"),
    }
    tool = tool_started_at is not None and started is not None and tool_started_at < started
    return {"ts": round(time.time(), 3), "call_id": call_id, "tool": tool} | {
        k: round(v, 3) if v is not None else None for k, v in values.items()
    }


def percentile(sorted_values: list[float], p: float) -> float:
    """Linear interpolation between closest ranks."""
    pos = (len(sorted_values) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def summarize(records: Iterable[dict]) -> dict[str, dict[str, float]]:
    """p50, p90 and count per component, over the turns that report it."""
    records = list(records)
    summary = {}
    for name in COMPONENTS:
        values = sorted(r[name] for r in records if r.get(name) is not None)
        if values:
            summary[name] = {"p50": percentile(values, 0.5), "p90": percentile(values, 0.9), "n": len(values)}
    return summary


class LatencyLog:
    """Pairs each caller turn with the first agent audio after it and appends the timings to a JSONL file."""

    def __init__(self, session: AgentSession, call_id: str, path: Path = LATENCY_PATH) -> None:
        self._call_id, self._path = call_id, path
        self._user: llm.MetricsReport = {}
        self._tool_started_at: float | None = None
        session.on("conversation_item_added", self._on_item)
        session.on("tool_execution_updated", self._on_tool)

    def _on_tool(self, ev: ToolEvent) -> None:
        if isinstance(ev.update, ToolCallStarted) and self._user and self._tool_started_at is None:
            self._tool_started_at = time.time()

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not isinstance(item, llm.ChatMessage):
            return
        if item.role == "user":
            self._user, self._tool_started_at = item.metrics, None
        elif item.role == "assistant" and (
            record := turn_record(self._call_id, self._user, item.metrics, self._tool_started_at)
        ):
            self._user, self._tool_started_at = {}, None
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")


def main(path: Path) -> None:
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    groups = {
        "all": records,
        "plain": [r for r in records if not r.get("tool")],
        "tool": [r for r in records if r.get("tool")],
    }
    print(f"{len(records)} turns from {path}")
    for group, rows in groups.items():
        print(f"\n{group} turns ({len(rows)})\n{'component':<14}{'p50 s':>8}{'p90 s':>8}{'n':>6}")
        for name, s in summarize(rows).items():
            print(f"{name:<14}{s['p50']:>8.2f}{s['p90']:>8.2f}{s['n']:>6}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else LATENCY_PATH)
