"""What the call puts in the LiveKit room besides the voice (data messages for the call page, background sounds), and
the transcript and outcome it writes when the call ends."""

import asyncio
import json
import logging
from collections.abc import Coroutine

from livekit.agents import AgentSession, AudioConfig, BackgroundAudioPlayer, BuiltinAudioClip, JobContext, PlayHandle
from livekit.agents.voice.events import ToolCallEnded, ToolCallStarted
from livekit.agents.voice.events import ToolExecutionUpdatedEvent as ToolEvent

from agent.state import ROOT, CallState

logger = logging.getLogger("lumen.room")

DATA_TOPIC = "lumen.call"
TRANSCRIPTS_DIR = ROOT / "logs" / "transcripts"
TYPING_VOLUME = 0.5
# LiveKit's office-ambience clip is recorded very quietly (about -55 dBFS RMS); a gain of 3 puts it near -46 dBFS,
# a quiet office bed well under the voice. The player applies the gain without clamping.
AMBIENCE_VOLUME = 3.0
# Typing under these would play over the goodbye or a language switch that is instant anyway.
_QUIET_TOOLS = frozenset({"end_call", "set_language"})


async def publish(ctx: JobContext, message: dict) -> None:
    if not ctx.is_fake_job() and ctx.room.isconnected():
        payload = json.dumps(message, ensure_ascii=False)
        await ctx.room.local_participant.publish_data(payload, topic=DATA_TOPIC, reliable=True)


async def wrap_up(ctx: JobContext) -> None:
    """Runs after the session has closed, while the room is still connected."""
    try:
        session: AgentSession[CallState] = ctx.primary_session
    except RuntimeError:
        return  # the session never started
    state = session.userdata
    record = state.save_outcome()
    logger.info("call outcome", extra={"record": record})
    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    history = session.history.to_dict(exclude_timestamp=False)
    (TRANSCRIPTS_DIR / f"{state.call_id}.json").write_text(
        json.dumps({"outcome": record, "history": history}, ensure_ascii=False, indent=1)
    )
    await publish(ctx, {"type": "outcome", "record": record})
    await ctx.delete_room()


class CallRoom:
    """Publishes the call state to the page as it changes, plays background sounds, and ends the job on close."""

    def __init__(self, ctx: JobContext, session: AgentSession[CallState], ambience: bool) -> None:
        self._ctx, self._session = ctx, session
        self._last_ui_state: dict = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._typing: dict[str, PlayHandle] = {}
        self._background = BackgroundAudioPlayer(
            ambient_sound=AudioConfig(BuiltinAudioClip.OFFICE_AMBIENCE, volume=AMBIENCE_VOLUME) if ambience else None
        )
        session.on("agent_state_changed", self._publish_state)
        session.on("function_tools_executed", self._publish_state)
        session.on("close", lambda _: self._spawn(self._close_job()))

    async def start(self) -> None:
        """Call after session.start: the background player needs the running session."""
        await self._background.start(room=self._ctx.room, agent_session=self._session)
        self._session.on("tool_execution_updated", self._on_tool)
        self._publish_state()

    def _spawn(self, coro: Coroutine[None, None, None]) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _publish_state(self, _: object = None) -> None:
        if (ui_state := self._session.userdata.ui_state()) != self._last_ui_state:
            self._last_ui_state = ui_state
            self._spawn(publish(self._ctx, ui_state))

    def _on_tool(self, ev: ToolEvent) -> None:
        update = ev.update
        if isinstance(update, ToolCallStarted) and update.function_call.name not in _QUIET_TOOLS:
            sound = AudioConfig(BuiltinAudioClip.KEYBOARD_TYPING, volume=TYPING_VOLUME)
            self._typing[update.function_call.call_id] = self._background.play(sound, loop=True)
        elif isinstance(update, ToolCallEnded) and (handle := self._typing.pop(update.call_id, None)):
            handle.stop()

    async def _close_job(self) -> None:
        await self._background.aclose()
        self._ctx.shutdown(reason="call ended")
