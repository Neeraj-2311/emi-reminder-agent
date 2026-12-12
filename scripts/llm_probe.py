"""Text-mode LLM probe: prompt tokens, cached tokens and time to first token per request, and words per agent turn.

Runs three scripted calls through the real Agent classes (no audio), `repeats` times each, and prints a summary.
Run: `uv run python scripts/llm_probe.py [repeats]`
"""

import asyncio
import statistics
import sys
from pathlib import Path

from dotenv import load_dotenv
from livekit.agents import AgentSession, metrics
from livekit.agents.voice.run_result import ChatMessageEvent, RunResult
from livekit.plugins import openai

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.flows import VerifyAgent  # noqa: E402
from agent.latency import percentile  # noqa: E402
from agent.main import LLM_MODEL, LLM_TEMPERATURE  # noqa: E402
from agent.state import ROOT, CallState, load_borrowers  # noqa: E402
from evals.config import TODAY  # noqa: E402

CALLS = {
    "promise": ("B001", ["Yes, this is Rahul.", "My date of birth is 14 March 1990.",
                         "I can't pay by Tuesday, salary comes late. I'll pay on the 20th.", "No link needed. Bye."]),
    "hardship": ("B004", ["Yes, Arjun here.", "My date of birth is 30 September 1993.",
                          "I lost my job last month. I can't pay anything now.",
                          "Yes, please have someone call me. Bye."]),
    "link": ("B006", ["Yes, speaking.", "25 December 1998.", "I'll pay it on time.", "Yes, send the link please.",
                      "Thanks, bye."]),
}  # fmt: skip


def _agent_lines(result: RunResult) -> list[str]:
    return [
        e.item.text_content or ""
        for e in result.events
        if isinstance(e, ChatMessageEvent) and e.item.role == "assistant"
    ]


async def run_call(borrower_id: str, lines: list[str]) -> tuple[list[metrics.LLMMetrics], list[str]]:
    b = load_borrowers()[borrower_id]
    state = CallState(borrower=b, language=b.preferred_language, today=TODAY)
    llm = openai.LLM(model=LLM_MODEL, temperature=LLM_TEMPERATURE)
    requests: list[metrics.LLMMetrics] = []
    llm.on("metrics_collected", requests.append)
    async with AgentSession[CallState](llm=llm, userdata=state) as session:
        turns = _agent_lines(await session.start(VerifyAgent(state), capture_run=True))
        for line in lines:
            if state.closing:
                break
            turns += _agent_lines(await session.run(user_input=line))
    return requests, turns


async def main(repeats: int) -> None:
    load_dotenv(ROOT / ".env")
    requests: list[metrics.LLMMetrics] = []
    turns: list[str] = []
    for _ in range(repeats):
        for borrower_id, lines in CALLS.values():
            r, t = await run_call(borrower_id, lines)
            requests += r
            turns += t
    ttft = sorted(r.ttft for r in requests)
    cached = [r for r in requests if r.prompt_cached_tokens]
    prompt = [r.prompt_tokens for r in requests]
    words = [len(t.split()) for t in turns]
    print(f"{len(requests)} LLM requests, {len(turns)} agent turns")
    print(f"ttft p50 {percentile(ttft, 0.5):.2f} s, p90 {percentile(ttft, 0.9):.2f} s")
    print(f"prompt tokens min {min(prompt)}, median {statistics.median(prompt):.0f}, max {max(prompt)}")
    print(f"requests with cached tokens: {len(cached)} of {len(requests)}")
    if cached:
        hit = statistics.median(r.ttft for r in cached)
        miss = statistics.median(r.ttft for r in requests if not r.prompt_cached_tokens)
        print(f"ttft p50 with cached tokens {hit:.2f} s, without {miss:.2f} s")
    print(f"words per agent turn: mean {statistics.mean(words):.1f}, max {max(words)}")
    print(f"turns with more than one question: {sum(t.count('?') > 1 for t in turns)}")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 2))
