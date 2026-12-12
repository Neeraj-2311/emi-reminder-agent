"""Simulated caller for latency runs: a Cartesia voice plays a scripted borrower over LiveKit Cloud.

Needs a running worker (`uv run python -m agent.main dev`); the worker writes logs/latency.jsonl as usual.
This script adds a caller-side measure to logs/caller_latency.jsonl: end of the caller's audio -> first audible
agent frame received, which also counts network and client buffering the worker cannot see.

Run: `uv run python scripts/sim_call.py pay link promise hardship hindi pay`
"""

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

import aiohttp
import numpy as np
from dotenv import load_dotenv
from livekit import api, rtc
from livekit.plugins import cartesia

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.main import AGENT_NAME  # noqa: E402
from agent.speech import DEVANAGARI  # noqa: E402
from agent.state import ROOT  # noqa: E402

OUT_PATH = ROOT / "logs" / "caller_latency.jsonl"
SAMPLE_RATE = 24000
FRAME = 480  # 20 ms
CALLER_TTS_MODEL = "sonic-3"
CALLER_VOICES = {"en": "f786b574-daa5-4673-aa0c-cbe3e8534c02", "hi": "910fb75e-1d20-4840-ac63-ac6b26a71bdc"}
# int16 RMS: agent speech sits far above, silence far below.
AUDIBLE_RMS = 300
# Trailing synth audio quieter than this is cut, so "caller stopped" is the end of speech.
SPEECH_PEAK = 500
# The agent has finished its turn once it has been quiet this long.
AGENT_DONE_S = 1.5
HANG_UP_WAIT_S = 40

SCRIPTS: dict[str, tuple[str, list[str]]] = {
    "pay": ("B001", ["Yes, this is Rahul.", "My date of birth is fourteenth March nineteen ninety.",
                     "I'll pay it on time. I don't need the link.", "Okay, thank you. Bye."]),
    "link": ("B006", ["Yes, speaking.", "My date of birth is twenty fifth December nineteen ninety eight.",
                      "I'll pay it on time.", "Sure, send it please.", "Got it, thanks. Bye."]),
    "promise": ("B001", ["Yes, this is Rahul.", "The last four digits are four eight two one.",
                         "I can't pay by Tuesday. My salary comes late. I'll pay on the twentieth.",
                         "No, I don't need the link. That's all, thanks.", "Bye."]),
    "hardship": ("B004", ["Yes, Arjun here.", "My date of birth is thirtieth September nineteen ninety three.",
                          "I lost my job last month. I really can't pay anything right now.",
                          "Yes, please have someone call me.", "Thank you. Bye."]),
    "hindi": ("B001", ["Yes, this is Rahul.", "My date of birth is fourteenth March nineteen ninety.",
                       "क्या आप हिंदी में बात कर सकती हैं? मुझे हिंदी में आसानी होगी।",
                       "मैं बीस तारीख को पेमेंट कर दूँगा। लिंक नहीं चाहिए।", "ठीक है, धन्यवाद। बाय।"]),
}  # fmt: skip


async def _speech(tts: cartesia.TTS, line: str) -> np.ndarray:
    lang = "hi" if DEVANAGARI.search(line) else "en"
    tts.update_options(language=lang, voice=CALLER_VOICES[lang])
    pcm = np.concatenate([np.frombuffer(ev.frame.data, dtype=np.int16) async for ev in tts.synthesize(line)])
    loud = np.nonzero(np.abs(pcm) > SPEECH_PEAK)[0]
    return pcm[: loud[-1] + 1] if loud.size else pcm


async def call(name: str) -> list[dict]:
    borrower_id, lines = SCRIPTS[name]
    room_name = f"sim-{uuid.uuid4().hex[:6]}"
    lk = api.LiveKitAPI()
    await lk.agent_dispatch.create_dispatch(
        api.CreateAgentDispatchRequest(
            agent_name=AGENT_NAME, room=room_name, metadata=json.dumps({"borrower_id": borrower_id})
        )
    )
    token = (
        api.AccessToken().with_identity("caller").with_grants(api.VideoGrants(room_join=True, room=room_name)).to_jwt()
    )
    room, hung_up = rtc.Room(), asyncio.Event()
    last_audible, waiting_since = 0.0, None
    results: list[dict] = []

    async def listen(track: rtc.Track) -> None:
        nonlocal last_audible, waiting_since
        async for ev in rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1):
            a = np.frombuffer(ev.frame.data, dtype=np.int16).astype(np.float32)
            if a.size and np.sqrt(np.mean(a**2)) > AUDIBLE_RMS:
                last_audible = time.monotonic()
                if waiting_since is not None:
                    results.append({"script": name, "caller_side_e2e": round(last_audible - waiting_since, 3)})
                    waiting_since = None

    def on_track(track: rtc.Track, *_: object) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            asyncio.create_task(listen(track))

    room.on("track_subscribed", on_track)
    room.on("disconnected", lambda *_: hung_up.set())
    await room.connect(os.environ["LIVEKIT_URL"], token)
    source = rtc.AudioSource(SAMPLE_RATE, 1, queue_size_ms=100)
    track = rtc.LocalAudioTrack.create_audio_track("mic", source)
    await room.local_participant.publish_track(track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
    silent = rtc.AudioFrame(b"\0" * FRAME * 2, SAMPLE_RATE, 1, FRAME)

    async def until_agent_done() -> None:
        while not hung_up.is_set() and (
            waiting_since is not None or not last_audible or time.monotonic() - last_audible < AGENT_DONE_S
        ):
            await source.capture_frame(silent)

    async def until_hung_up() -> None:
        while not hung_up.is_set():
            await source.capture_frame(silent)

    async with aiohttp.ClientSession() as http:
        tts = cartesia.TTS(model=CALLER_TTS_MODEL, http_session=http)
        for line in lines:
            await until_agent_done()
            if hung_up.is_set():
                break
            pcm = np.pad(pcm := await _speech(tts, line), (0, -len(pcm) % FRAME))
            print(f"  caller: {line}", flush=True)
            for i in range(0, len(pcm), FRAME):
                await source.capture_frame(rtc.AudioFrame(pcm[i : i + FRAME].tobytes(), SAMPLE_RATE, 1, FRAME))
            await source.wait_for_playout()
            waiting_since = time.monotonic()
        try:
            await asyncio.wait_for(until_hung_up(), timeout=HANG_UP_WAIT_S)
        except TimeoutError:
            print("  no hang-up", flush=True)
    await room.disconnect()
    await lk.aclose()
    return results


async def main(names: list[str]) -> None:
    load_dotenv(ROOT / ".env")
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    for name in names:
        print(name, flush=True)
        with OUT_PATH.open("a") as f:
            for r in await call(name):
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or list(SCRIPTS)))
