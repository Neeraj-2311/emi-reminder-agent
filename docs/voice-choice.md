# Voice choice (Cartesia)

**Status: picked.** The agent speaks with **Anaya** in English and Hindi. **Sneha** is the alternative: run the worker with `VOICE=sneha` (`VOICES` in `agent/main.py`).

## Method

- TTS model: `sonic-3.6-2026-08-27` (`TTS_MODEL` in `agent/main.py`). Speed and emotion are left at their defaults.
- One voice speaks both languages. A language switch changes only Cartesia's `language`, so the pick has to sound natural in English **and** Hindi.
- Every candidate read the same three lines, the reminder sentence as `agent/prompts.reminder_line` wrote it for borrower B001 at the time of the listening test (today set to 2026-12-12):
  - `en.wav`: "Your personal loan EMI of twelve thousand five hundred rupees is due this Tuesday, the fifteenth of December."
  - `hi.wav`: "आपके पर्सनल लोन की ईएमआई, बारह हज़ार पाँच सौ रुपये, इस मंगलवार, 15 दिसंबर को ड्यू है।"
  - `hi_day_in_words.wav`: the same Hindi line with the day written as a word ("पंद्रह दिसंबर").
- `uv run python scripts/voice_samples.py` renders the candidates with today's wording (Hindi days are now words, so it writes only `en.wav` and `hi.wav`) to `samples/<voice>/` and `samples/candidates.json`. The `samples/` folder is gitignored.
- Listening protocol: have someone else shuffle the folder names, then play each voice's three files on headphones and on laptop speakers. Score each voice on naturalness in English, naturalness in Hindi, whether the amount and date are clear, and whether it sounds like a polite call-centre agent. Pick one voice and record the scores and reasons below.

## Candidates

The two seeded voices come first. The script then adds Cartesia library voices that are Hindi, or English with "Indian" in the description. Feminine voices rank first because the persona is "Neha". Within that, voices whose description mentions customer, support, conversation, remind, care, friendly or warm rank higher. The list is capped at six.

| Voice | Cartesia ID | Library language | Why it is a candidate |
|---|---|---|---|
| Siya | `4459a9a5-69d6-4680-b970-e13dc51845b6` | hi | Seeded |
| Sneha | `6b02ffe5-e3cb-48c0-a023-c72f85953375` | hi | Seeded; alternative (`VOICE=sneha`) |
| Anaya | `00218a9c-4b3e-49a1-8c88-f30daf6929f3` | hi | Library search (support voice); **default** |
| Bhumika | `8438df7a-1760-441d-8262-578401260ed2` | hi | Library search |
| Damini | `13a8a903-fe98-4253-9da8-ffe6d20ff2a4` | hi | Library search; described as a voice for payment reminders |
| Diya | `d2d3584d-1b44-428e-aab1-30255d28d978` | hi | Library search |

The library descriptions are Cartesia's own wording. Nobody on this project has confirmed them by listening.

## Hindi numeral dates

Before the listening test, a round trip (Cartesia, then Soniox `stt-rt-v6`) returned the right day and month for 15, 5, 20 and 23 December, whether the day was written "15" or "पंद्रह". It could not show which language Cartesia read the numeral in, because Soniox writes spoken numbers as digits either way.

In the user's listening, the day as a numeral and as a word sounded the same. `spoken_date` in `agent/speech.py` writes it as a word ("पंद्रह दिसंबर") so the spoken form never depends on the TTS's number normalisation.

## Result

User's blind listening, 12 Dec 2026: preferred Anaya and Sneha. No scores were recorded.

- **Default: Anaya** (`00218a9c-4b3e-49a1-8c88-f30daf6929f3`) for both English and Hindi. One voice keeps one persona ("Neha") across a mid-call language switch: only Cartesia's `language` changes.
- **Alternative: Sneha** (`6b02ffe5-e3cb-48c0-a023-c72f85953375`), one switch away (`VOICE=sneha`), in case Anaya sounds wrong on a full call.
- Anaya has since been heard on full browser calls (13 Dec 2026, 11 calls, EN and HI); the user kept it. Sneha has not been heard on a full call.

## Hindi register

The Hindi the agent speaks is everyday phone Hinglish, written in Devanagari so the Hindi voice says the English words the Indian way: लोन, ईएमआई, पेमेंट, लिंक, ड्यू, पेंडिंग, टाइम, टीम, सॉरी, थैंक यू.
- **Banned words.** Formal or translated words (`STIFF_HINDI`: कृपया, बताइए, समय, सहकर्मी, धन्यवाद, ऋण, किस्त, भुगतान and others) are kept out of the code-written lines. `tests/test_prompts.py` checks this.
- **Prompt guidance.** The prompt gives the model a style guide and stiff → natural pairs (`HI_PHRASING`).
- **Rules from the user's browser calls (13 Dec 2026):**
  - Yes/no questions start with क्या ("क्या मेरी बात रमेश जी से हो रही है?").
  - जी only follows a name ("रमेश जी"). As a filler ("थैंक यू जी", "सॉरी जी") it sounded staged, and the same test rejects it in code-written lines.
- **Model-written Hindi.** The prompt steers it, but it can still slip (`evals/REPORT.md`).

- Code-written reminder, B001 (on Saturday 12 Dec): "आपके पर्सनल लोन की बारह हज़ार पाँच सौ रुपये की ईएमआई इस मंगलवार, पंद्रह दिसंबर को ड्यू है।"
- Code-written reminder, B004 (overdue): "आपके होम लोन की अड़तालीस हज़ार दो सौ रुपये की ईएमआई दस नवंबर को ड्यू थी, जो बत्तीस दिन से पेंडिंग है। कुल मिलाकर छियानवे हज़ार चार सौ रुपये पेंडिंग हैं।"
- `uv run python scripts/voice_samples.py --hinglish2` renders the code-written Hindi lines (greeting, verify question, reminder, check-in, failed verification) and the model's target phrasing from `HI_PHRASING` (callback ask, escalation, goodbye) to `samples/hinglish2/`.
- Listening check: `uv run python scripts/voice_samples.py --hinglish` renders both lines in Anaya twice, once with "ईएमआई" and once with "EMI" in Latin script, to `samples/hinglish/`. In the user's listening (12 Dec 2026) both read acceptably. Devanagari is kept: one script per Hindi turn, which the eval's script check relies on, and pronunciation that does not depend on how the Hindi voice handles Latin letters.

## Fillers and acknowledgements

**Tool fillers are picked by code**, from per-language tables in `agent/prompts.py` (`_LINK_FILLERS`). The payment-link tool plays one if it is still running 0.7 s after it starts and nothing has been said this turn. Each pick avoids the line said just before, so a filler never repeats back-to-back.

| Language | Lines |
|---|---|
| EN | "One second, please." / "Just a moment, I'm sending that now." / "Okay, give me a second." |
| HI | "बस एक सेकंड।" / "एक मिनट।" / "हाँ, लिंक भेज रही हूँ।" / "बस एक मिनट, भेज रही हूँ।" |

Why code and not the model: the filler has to come out in the call language at once, with no LLM round, and code can guarantee it never repeats. The Hindi lines started from the user's own phrasing and were shortened in the everyday-Hindi rewrite, without filler जी. They use the feminine first person because the agent is Neha.

**Acknowledgements are asked of the model, sparingly** (`_STYLE` in `agent/prompts.py`): at most one per turn, varied ("Sure.", "Okay, got it.", "Right.", "No problem at all."; "अच्छा।", "ठीक है।", "हाँ, बिल्कुल।"), never next to an amount, a date or a read-back, no "um" or "uh", and "ji"/"जी" only right after a name in Hindi. Sparing because the same opener on every turn is what makes an agent sound scripted, and a marker beside a number blurs the one fact the caller must hear. A live test (`assert_varied_acknowledgements` in `tests/test_flows.py`) fails any call where an acknowledgement opens more than two agent turns in a row.

History: listing "Okay ji." as an example made the model add "ji" to almost every turn in text runs (10 uses in 6 calls, none before). The prompt first said "an occasional ji"; after the user's browser calls it allows जी only after a name.

## Livelier voices compared (13 Dec 2026)

After browser calls, five feminine Hindi library voices described as livelier were rendered on the call opening (greeting + reminder, EN and HI) next to Anaya: Lavanya, Meera, Swati, Kriti and Sana (`ENERGETIC` in `scripts/voice_samples.py`; `uv run python scripts/voice_samples.py --energetic`, to `samples/energetic/`). In the user's listening, Anaya stayed the default. No scores were recorded.
