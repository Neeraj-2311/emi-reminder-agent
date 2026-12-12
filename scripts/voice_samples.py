"""Voice bake-off prep: pick up to 6 Cartesia voices for Hindi / Indian English and render the same lines with each.

Run: `uv run python scripts/voice_samples.py`. Writes samples/<voice>/{en,hi}.wav and samples/candidates.json
(samples/ is gitignored). Listen blind; record the pick in docs/voice-choice.md.
`--hinglish` instead renders the Hindi reminder with "EMI" in Devanagari and in Latin script, in the default voice,
to samples/hinglish/. `--hinglish2` renders the everyday-Hindi call lines in the default voice to samples/hinglish2/.
`--energetic` renders the greeting and reminder (EN and HI) in the livelier voices in ENERGETIC, against the default,
to samples/energetic/.
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from livekit.plugins.cartesia.constants import API_VERSION

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.lifecycle import silence_line  # noqa: E402
from agent.main import TTS_MODEL, VOICE_ID, VOICES  # noqa: E402
from agent.prompts import HI_PHRASING, greeting, reminder_line, reminder_opening, verify_failed_line, verify_question  # noqa: E402
from agent.speech import Lang  # noqa: E402
from agent.state import ROOT, CallState, load_borrowers  # noqa: E402
from evals.config import TODAY  # noqa: E402

API = "https://api.cartesia.ai"
OUT_DIR = ROOT / "samples"
MAX_VOICES = 6
SEEDED = {"4459a9a5-69d6-4680-b970-e13dc51845b6": "Siya", VOICES["sneha"]: "Sneha"}
# Ranks library voices whose description fits a customer-service phone call.
_FIT = re.compile(r"customer|support|conversation|remind|care|friendly|warm", re.I)
LANGS: tuple[Lang, ...] = ("en", "hi")
# Feminine Hindi library voices whose descriptions read livelier than the calm default (Cartesia API, 13 Dec 2026).
ENERGETIC = {
    "lavanya": "c6bbc7d5-4b35-4d49-b1c6-4417019a61c1",  # "approachable and upbeat"
    "meera": "a81fccdc-5595-4dfc-ae76-4de6a515b8a2",  # "Bright Companion"
    "swati": "126a0835-beea-4e77-a883-f66eabcf6dd4",  # "Bright Professional"
    "kriti": "5283efe8-07d1-4e3a-b615-2ae4a81c1b73",  # "inviting, friendly"
    "sana": "e6b71342-48f1-4c70-a13a-d197b176ff24",  # "Friendly Concierge"
}


def _request(path: str, body: dict | None = None) -> bytes:
    headers = {"X-API-Key": os.environ["CARTESIA_API_KEY"], "Cartesia-Version": API_VERSION}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(API + path, data=data, headers=headers), timeout=60) as r:
        return r.read()


def library_voices() -> list[dict]:
    """Hindi voices, plus English voices described as Indian, feminine first (the persona is Neha)."""
    found: dict[str, dict] = {}
    for query in ({"language": "hi", "limit": 100}, {"q": "indian", "limit": 100}):
        for v in json.loads(_request("/voices?" + urllib.parse.urlencode(query)))["data"]:
            indian_english = v.get("language") == "en" and "indian" in (v.get("description") or "").lower()
            if v.get("language") == "hi" or indian_english:
                found[v["id"]] = {k: v.get(k) for k in ("id", "name", "language", "gender", "description")}
    return sorted(
        found.values(),
        key=lambda v: (v.get("gender") != "feminine", not _FIT.search(v.get("description") or ""), v["name"]),
    )


def candidates() -> list[dict]:
    library = library_voices()
    by_id = {v["id"]: v for v in library}
    picked = [by_id.get(vid, {"id": vid, "name": name}) for vid, name in SEEDED.items()]
    picked += [v for v in library if v["id"] not in SEEDED][: MAX_VOICES - len(picked)]
    return picked


def _sample_state(borrower_id: str, lang: Lang) -> CallState:
    return CallState(borrower=load_borrowers(TODAY)[borrower_id], language=lang, today=TODAY)


def synthesize(voice_id: str, text: str, language: str) -> bytes:
    return _request(
        "/tts/bytes",
        {
            "model_id": TTS_MODEL,
            "transcript": text,
            "voice": {"mode": "id", "id": voice_id},
            "language": language,
            "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 24000},
        },
    )


def render(folder: Path, takes: dict[str, tuple[str, Lang, str]]) -> None:
    """Writes each take, (voice id, language, text) by file name, to folder/<name>.wav."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, (voice_id, lang, text) in takes.items():
        (folder / f"{name}.wav").write_bytes(synthesize(voice_id, text, lang))
        print(f"{name}: {text}")


def hinglish() -> None:
    """Does the voice read the English loanword better in Devanagari or in Latin script?"""
    takes = {}
    for borrower_id in ("B001", "B004"):
        line = reminder_line(_sample_state(borrower_id, "hi"), "hi")
        for script, text in (("devanagari", line), ("latin", line.replace("ईएमआई", "EMI"))):
            takes[f"{borrower_id}_{script}"] = (VOICE_ID, "hi", text)
    render(OUT_DIR / "hinglish", takes)


def hinglish2() -> None:
    """The Hindi lines code says, plus the model's target phrasing from the prompt, to listen to the register."""
    state = _sample_state("B007", "hi")
    lines = {
        "1_greeting": greeting(state),
        "2_verify_ask": verify_question("hi"),
        "3_reminder": reminder_opening(state),
        "4_check_in": silence_line(1, "hi"),
        "5_third_party_callback_ask": HI_PHRASING["callback_time"][1],
        "6_escalation": HI_PHRASING["escalation"][1],
        "7_verify_failed": verify_failed_line("hi"),
        "8_goodbye": HI_PHRASING["goodbye"][1],
    }
    render(OUT_DIR / "hinglish2", {name: (VOICE_ID, "hi", text) for name, text in lines.items()})


def energetic() -> None:
    """The opening of a call (greeting, then the reminder) in each livelier voice and in the default, EN and HI."""
    states = [_sample_state("B007", lang) for lang in LANGS]
    openings = {s.language: f"{greeting(s)} {reminder_opening(s)}" for s in states}
    voices = {"anaya_default": VOICE_ID, **ENERGETIC}
    takes = {f"{name}_{lang}": (vid, lang, text) for name, vid in voices.items() for lang, text in openings.items()}
    render(OUT_DIR / "energetic", takes)


def main() -> None:
    load_dotenv(ROOT / ".env")
    if "--hinglish" in sys.argv:
        return hinglish()
    if "--hinglish2" in sys.argv:
        return hinglish2()
    if "--energetic" in sys.argv:
        return energetic()
    state = _sample_state("B001", "en")
    lines = {lang: reminder_line(state, lang) for lang in LANGS}
    voices = candidates()
    for v in voices:
        folder = OUT_DIR / re.sub(r"[^a-z0-9]+", "-", v["name"].split(" - ")[0].lower()).strip("-")
        render(folder, {lang: (v["id"], lang, text) for lang, text in lines.items()})
        print(f"{v['name']:<40} {v['id']}  -> {folder.relative_to(ROOT)}")
    manifest = {"model": TTS_MODEL, "lines": lines, "voices": voices}
    (OUT_DIR / "candidates.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
