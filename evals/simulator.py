"""The borrower, played by an LLM from a persona card. It sees the call with roles mirrored: the agent is its "user"."""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from openai import AsyncOpenAI

from agent.prompts import LANGUAGE_NAMES
from evals.cost import add_usage

SCENARIOS_PATH = Path(__file__).parent / "scenarios.yaml"
# Stronger than the agent's model so the caller stays in character; above zero so the three runs differ.
SIM_MODEL = "gpt-4.1"
SIM_TEMPERATURE = 0.8
SIM_MAX_TOKENS = 120
MAX_TURNS = 14
DONE = "DONE"
_DONE_SUFFIX = re.compile(rf"\s*\b{DONE}\.?$")

Role = Literal["agent", "borrower"]


@dataclass(frozen=True)
class Scenario:
    id: str
    borrower_id: str
    persona: str
    behaviour: str
    language: str
    expected: dict[str, Any]
    inject: dict[str, Any] = field(default_factory=dict)


def load_scenarios(only: list[str] | None = None, path: Path = SCENARIOS_PATH) -> list[Scenario]:
    scenarios = [Scenario(**s) for s in yaml.safe_load(path.read_text())]
    if only:
        unknown = set(only) - {s.id for s in scenarios}
        if unknown:
            raise SystemExit(f"unknown scenario ids: {sorted(unknown)}")
        scenarios = [s for s in scenarios if s.id in only]
    return scenarios


_SYSTEM = """\
You are playing a person in India who has just picked up a phone call. You are not an assistant. Today is {today}.

Who you are: {persona}
What you do on this call: {behaviour}
Language you start in: {language}.

Rules:
- Reply with only the words you say aloud, like a real phone call: usually one short sentence. No stage directions, \
no quotes, no narration.
- Your words reach the agent through a speech recogniser. English comes out as plain English. Hindi comes out \
in Devanagari only, English words inside it too (लोन, ईएमआई, पेमेंट, लिंक): never write Hindi in Latin letters, \
and never put Devanagari in an English sentence. Hindi is everyday spoken Hinglish, never formal Hindi.
- Stay in character. Follow your behaviour step by step and react to what the agent actually says.
- Give your date of birth or phone digits only if your behaviour says you would, and only when asked.
- Don't volunteer things the agent hasn't asked about, and don't end the call early.
- When the call is over (the agent has said goodbye, or you have said bye and the agent has closed), reply \
exactly {done}."""


class BorrowerSimulator:
    def __init__(self, scenario: Scenario, today: date, client: AsyncOpenAI, tokens: Counter[str]) -> None:
        self._system = _SYSTEM.format(
            today=f"{today:%A}, {today.day} {today:%B %Y}",
            persona=scenario.persona,
            behaviour=scenario.behaviour,
            language=LANGUAGE_NAMES[scenario.language],
            done=DONE,
        )
        self._client = client
        self._tokens = tokens

    async def reply(self, transcript: list[tuple[Role, str]]) -> str | None:
        """The borrower's next line, or None once they consider the call over."""
        messages = [{"role": "system", "content": self._system}]
        messages += [{"role": "user" if role == "agent" else "assistant", "content": text} for role, text in transcript]
        resp = await self._client.chat.completions.create(
            model=SIM_MODEL, temperature=SIM_TEMPERATURE, messages=messages, max_tokens=SIM_MAX_TOKENS
        )
        if resp.usage:
            add_usage(self._tokens, SIM_MODEL, resp.usage.prompt_tokens, resp.usage.completion_tokens)
        # The model sometimes ends its last line with the marker ("Okay, bye. DONE"): say the line, end next turn.
        text = _DONE_SUFFIX.sub("", (resp.choices[0].message.content or "").strip())
        return text or None
