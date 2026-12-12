"""Worker and voice session configuration. Run: `uv run python -m agent.main dev` (or `console`)."""

import functools
import json
import os

from dotenv import load_dotenv
from livekit.agents import AgentServer, AgentSession, JobContext, JobProcess, cli, inference, room_io, stt
from livekit.agents.tokenize import blingfire, token_stream
from livekit.agents.voice.turn import TurnDetectionMode, TurnHandlingOptions
from livekit.plugins import cartesia, deepgram, noise_cancellation, openai, silero, soniox

from agent.flows import VerifyAgent
from agent.latency import LatencyLog
from agent.lifecycle import USER_AWAY_TIMEOUT_S, CallLifecycle
from agent.room import CallRoom, wrap_up
from agent.state import CallState, load_borrowers

load_dotenv()

AGENT_NAME = os.environ.get("AGENT_NAME", "lumen-emi-agent")

LLM_MODEL = "gpt-4.1-mini"
LLM_TEMPERATURE = 0.3
SONIOX_MODEL = "stt-rt-v6"
DEEPGRAM_MODEL = "nova-3"
# Soniox ends the turn itself. Its default ceiling (2000 ms) left 2.4-2.6 s end-of-turn waits when a caller paused
# while reading out a date of birth in a browser call (docs/latency-runs/20261213-browser/); 1200 ms matches
# ENDPOINTING["max_delay"].
SONIOX_MAX_ENDPOINT_DELAY_MS = 1200
TTS_MODEL = "sonic-3.6-2026-08-27"
# The user's blind listening preferred Anaya and Sneha (docs/voice-choice.md). One voice speaks EN and HI, so the
# persona stays the same across a language switch.
VOICES = {"anaya": "00218a9c-4b3e-49a1-8c88-f30daf6929f3", "sneha": "6b02ffe5-e3cb-48c0-a023-c72f85953375"}
VOICE_ID = VOICES[os.environ.get("VOICE", "anaya")]
# Shortest text sent to TTS as its own chunk. LiveKit's default 20 holds a short opener ("Thank you, Rahul.") back
# until the next sentence is complete too; 8 lets it play while the LLM writes the rest (docs/latency.md).
TTS_MIN_CHUNK_CHARS = 8
TTS_CONTEXT_CHARS = 10  # LiveKit's default; BufferedSentenceStream needs it passed
# blingfire does not end a sentence at the Hindi danda, so a whole Hindi reply would reach the TTS only once finished.
DANDA = "।"

# max_delay below ~0.8 s cut off callers reading out digits; min_duration 0.5 s keeps coughs from interrupting;
# min_words 0 keeps a short "yes" said over the agent.
ENDPOINTING = {"mode": "fixed", "min_delay": 0.1, "max_delay": 1.2}
INTERRUPTION = {"enabled": True, "mode": "vad", "min_duration": 0.5, "min_words": 0,
                "discard_audio_if_uninterruptible": False}  # fmt: skip
# LiveKit's 3 s default makes the greeting hard to interrupt.
AEC_WARMUP_S = 0.5


def _sentences(text: str, min_sentence_len: int) -> list[tuple[str, int, int]]:
    """blingfire sentences, also ending at the danda: replacing it with "." keeps every offset into the original."""
    spans = blingfire._split_sentences(text.replace(DANDA, "."), min_sentence_len)
    return [(" ".join(text[start:end].split()), start, end) for _, start, end in spans]


class _SentenceTokenizer(blingfire.SentenceTokenizer):
    def stream(self, *, language: str | None = None) -> token_stream.BufferedSentenceStream:
        split = functools.partial(_sentences, min_sentence_len=TTS_MIN_CHUNK_CHARS)
        return token_stream.BufferedSentenceStream(
            tokenizer=split, min_token_len=TTS_MIN_CHUNK_CHARS, min_ctx_len=TTS_CONTEXT_CHARS
        )


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()


def _stt() -> tuple[stt.STT, TurnDetectionMode]:
    """Soniox ends turns itself; the Deepgram fallback (STT=deepgram) needs LiveKit's turn detector."""
    if os.environ.get("STT") == "deepgram":
        return deepgram.STT(model=DEEPGRAM_MODEL, language="multi"), inference.TurnDetector()
    return soniox.STT(
        params=soniox.STTOptions(
            model=SONIOX_MODEL, language_hints=["hi", "en"], max_endpoint_delay_ms=SONIOX_MAX_ENDPOINT_DELAY_MS
        )
    ), "stt"


server = AgentServer(setup_fnc=prewarm)


@server.rtc_session(agent_name=AGENT_NAME, on_session_end=wrap_up)
async def entrypoint(ctx: JobContext) -> None:
    metadata = json.loads(ctx.job.metadata or "{}")
    borrower = load_borrowers()[metadata.get("borrower_id") or os.environ.get("DEFAULT_BORROWER_ID", "B001")]
    state = CallState(
        borrower=borrower, language=borrower.preferred_language, link_fail=os.environ.get("MOCK_LINK_FAIL") == "1"
    )

    stt_model, turn_detection = _stt()
    turn_handling: TurnHandlingOptions = {
        "turn_detection": turn_detection,
        "endpointing": ENDPOINTING,
        "interruption": INTERRUPTION,
        "preemptive_generation": {"enabled": False},
    }
    session = AgentSession[CallState](
        stt=stt_model,
        vad=ctx.proc.userdata["vad"],
        llm=openai.LLM(model=LLM_MODEL, temperature=LLM_TEMPERATURE),
        tts=cartesia.TTS(model=TTS_MODEL, voice=VOICE_ID, language=state.language, tokenizer=_SentenceTokenizer()),
        turn_handling=turn_handling,
        aec_warmup_duration=AEC_WARMUP_S,
        user_away_timeout=USER_AWAY_TIMEOUT_S,
        userdata=state,
    )
    CallLifecycle(session)
    LatencyLog(session, state.call_id)
    # On by default; AMBIENCE=0 turns it off if, on laptop speakers, it leaks into the mic and trips barge-in.
    call_room = CallRoom(ctx, session, ambience=os.environ.get("AMBIENCE", "1") != "0")

    if not ctx.is_fake_job():
        await ctx.wait_for_participant()
    await session.start(
        agent=VerifyAgent(state),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(noise_cancellation=noise_cancellation.BVC())
        ),
    )
    await call_room.start()


if __name__ == "__main__":
    cli.run_app(server)
