"""How a call ends: the silence ladder, goodbyes the model leaves hanging, and the hang-up itself."""

import asyncio
import logging
from typing import Literal

from livekit.agents import AgentSession, llm
from livekit.agents.voice.events import (
    AgentStateChangedEvent,
    CloseEvent,
    ConversationItemAddedEvent,
    FunctionToolsExecutedEvent,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
)

from agent.prompts import HI_PHRASING
from agent.speakable import is_agent_goodbye, is_caller_goodbye
from agent.speech import Lang
from agent.state import CallState, Outcome

logger = logging.getLogger("lumen.lifecycle")

USER_AWAY_TIMEOUT_S = 8.0
# Lets the last goodbye frames reach the caller before the room closes.
HANG_UP_TAIL_S = 0.5

_RECORD_OUTCOME = "Both of you have said goodbye. Call end_call with what the call came to. Say nothing."
_END_CALL: llm.ToolChoice = {"type": "function", "function": {"name": "end_call"}}

SilenceStep = Literal["check_in", "warning", "goodbye"]
SILENCE_LADDER: tuple[SilenceStep, ...] = ("check_in", "check_in", "warning", "goodbye")

_SILENCE_LINES: dict[Lang, dict[SilenceStep, tuple[str, ...]]] = {
    "en": {
        "check_in": ("Hello, are you still there?", "Sorry, can you hear me?"),
        "warning": ("If I don't hear from you, I'll end the call in a moment.",),
        "goodbye": ("I'll try you again later. Goodbye.",),
    },
    "hi": {
        "check_in": ("हेलो? क्या आप लाइन पर हैं?", HI_PHRASING["hear_me"][1]),
        "warning": ("आपकी आवाज़ नहीं आ रही है। मैं थोड़ी देर में कॉल रख दूँगी।",),
        "goodbye": ("कोई बात नहीं, मैं बाद में दोबारा कॉल कर लूँगी। नमस्ते।",),
    },
}


def silence_line(step: int, lang: Lang) -> str:
    """The line for this rung of the ladder; repeated rungs take the next wording so it doesn't sound canned."""
    kind = SILENCE_LADDER[step]
    lines = _SILENCE_LINES[lang][kind]
    return lines[SILENCE_LADDER[:step].count(kind) % len(lines)]


def silence_outcome(state: CallState) -> Outcome | None:
    """Silence before verification is no_response; after it, what the call already came to stands."""
    if not state.verified and state.outcome != "verification_failed":
        return "no_response"
    return state.outcome


def two_way_goodbye(agent_text: str | None, caller_text: str | None) -> bool:
    return bool(agent_text and caller_text and is_agent_goodbye(agent_text) and is_caller_goodbye(caller_text))


def last_text(session: AgentSession, role: Literal["user", "assistant"]) -> str | None:
    for item in reversed(session.history.items):
        if isinstance(item, llm.ChatMessage) and item.role == role:
            return item.text_content
    return None


class CallLifecycle:
    """Counts caller turns, runs the silence ladder, and hangs up once the call is closing and the agent is quiet."""

    def __init__(self, session: AgentSession[CallState]) -> None:
        self._session = session
        self._state = session.userdata
        self._ladder: asyncio.Task[None] | None = None
        self._hang_up_task: asyncio.Task[None] | None = None
        self._recording_task: asyncio.Task[None] | None = None
        session.on("user_state_changed", self._on_user_state)
        session.on("agent_state_changed", self._on_agent_state)
        session.on("conversation_item_added", self._on_item)
        session.on("user_input_transcribed", self._on_transcribed)
        session.on("function_tools_executed", self._on_tools)
        session.on("close", self._on_close)

    def leave(self, goodbye: str | None = None) -> None:
        """Close the call once: say the goodbye if given (uninterruptible), let speech drain, then shut down."""
        if self._hang_up_task is not None:
            return
        self._state.closing = True
        self._hang_up_task = asyncio.create_task(self._hang_up(goodbye))

    async def _hang_up(self, goodbye: str | None) -> None:
        if goodbye:
            await self._session.say(goodbye, allow_interruptions=False)
        await asyncio.sleep(HANG_UP_TAIL_S)
        self._session.shutdown(drain=True)

    def _after_goodbyes(self) -> None:
        """The model said goodbye without end_call: get the outcome from it silently, then hang up."""
        logger.info("goodbyes exchanged without end_call; closing from code")
        self._state.closing = True
        self._recording_task = asyncio.create_task(self._record_and_leave())

    async def _record_and_leave(self) -> None:
        await self._session.generate_reply(
            instructions=_RECORD_OUTCOME, tool_choice=_END_CALL, allow_interruptions=False
        )
        self.leave()

    async def _run_ladder(self) -> None:
        for step, kind in enumerate(SILENCE_LADDER):
            line = silence_line(step, self._state.language)
            if kind == "goodbye":
                self._state.outcome = silence_outcome(self._state)
                self.leave(line)
                return
            await self._session.say(line)
            await asyncio.sleep(USER_AWAY_TIMEOUT_S)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.new_state == "away":
            if not self._state.closing and self._ladder is None:
                self._ladder = asyncio.create_task(self._run_ladder())
        elif self._ladder is not None:
            self._ladder.cancel()
            self._ladder = None

    def _on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        # end_call sets closing; the agent going quiet afterwards means its goodbye has played.
        if ev.new_state == "listening" and self._state.closing and self._recording_task is None:
            self.leave()

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not isinstance(item, llm.ChatMessage):
            return
        if item.role == "user":
            self._state.turns += 1
        elif (
            item.role == "assistant"
            and not self._state.closing
            and two_way_goodbye(item.text_content, last_text(self._session, "user"))
        ):
            self._after_goodbyes()

    def _on_tools(self, ev: FunctionToolsExecutedEvent) -> None:
        # Once closing, only end_call's request for a goodbye gets a reply. A tool called beside an end_call that
        # closed after a goodbye (a schedule_callback read-back), or a failed verification that said its own goodbye,
        # would otherwise make the model speak again after the goodbye.
        if self._state.closing and not any(c.name == "end_call" and out.output for c, out in ev.zipped()):
            ev.cancel_tool_reply()

    def _on_transcribed(self, ev: UserInputTranscribedEvent) -> None:
        if not ev.is_final or self._state.closing:
            return
        if two_way_goodbye(last_text(self._session, "assistant"), ev.transcript):
            self._after_goodbyes()

    def _on_close(self, _: CloseEvent) -> None:
        for task in (self._ladder, self._recording_task):
            if task is not None:
                task.cancel()
