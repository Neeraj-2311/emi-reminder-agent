# Lumen Finance EMI reminder voice agent

Overview: [README.md](README.md). Build in phases; finish and clean one before the next. Keep it small: a laptop demo, not a platform.

## Stack
Python 3.12, `uv`, LiveKit Agents 1.7.0 (pinned). Soniox STT, OpenAI LLM, Cartesia TTS, Silero VAD.
Secrets only in `.env` (never printed, never committed). `.env.example` mirrors its keys.

## Layout (one home per concern)
- `agent/` voice agent: `main.py` (worker + session config only), `flows.py` (Agent classes), `tools.py`, `state.py` (CallState + outcome record), `speech.py` (spoken numbers/dates, EN + HI), `prompts.py`, `lifecycle.py` (silence ladder, goodbye, turn count), `room.py` (data messages to the page, background audio, transcripts, job close), `speakable.py` (pure filter for what may be spoken: tool text, narration, goodbye/tag-question tables), `latency.py`
- `data/borrowers.json` mock borrowers (shared contract below)
- `web/` browser call page + token server
- `evals/` `scenarios.yaml`, `simulator.py`, `run.py` (runner + CLI), `checks.py` (rules), `judge.py` (LLM judge), `score.py` (pass rule, summary, rescore), `cost.py`, `config.py` (pinned TODAY), `heldout.yaml` + `heldout2.yaml` (held-out sets; first run on frozen code, later partly tuned on, see REPORT.md), `REPORT.md`, `results/` (committed run evidence)
- `scripts/` dev tools: `sim_call.py` (simulated-caller voice calls), `llm_probe.py` (LLM latency probe), `voice_samples.py` (TTS samples)
- `docs/` measured decisions: `latency.md`, `voice-choice.md`, `latency-runs/` (raw timings behind the latency numbers)
- `tests/` pytest, mirrors module names

## Code rules
- No duplication: one helper, one place. Shared pure helpers live in the module that owns the concern (e.g. verbalizing in `speech.py`), never copied into callers.
- No dead code, unused imports, speculative options or wrapper layers with one caller. Add an abstraction only when a second user exists.
- Comments only for a non-obvious *why* (a tuned value, a library gotcha). No narrating comments, no banner comments.
- Config values that are tuned (timeouts, thresholds, model ids) live as named constants at the top of the module that uses them.
- Typed, small functions. `ruff check` and `pytest` pass before a phase is done.

## Shared contracts
- **Borrower record** (`data/borrowers.json`, list): `id, full_name, first_name, name_hi (first name in Devanagari), dob (YYYY-MM-DD), phone_last4, loan_type, loan_id, emi_amount (int INR), due_in_days (int, relative to today; negative = overdue; the loader derives due_date and days_overdue), overdue_amount (int INR), preferred_language ("en"|"hi")`.
- **Dispatch:** web server creates a room and dispatches agent `AGENT_NAME` with job metadata `{"borrower_id": "<id>"}`.
- **Agent → UI data messages**, topic `lumen.call`: `{"type":"state","stage":"verifying|reminding|closing","verified":bool,"language":"en|hi"}` and `{"type":"outcome","record":{...}}`. Transcripts use LiveKit's built-in transcription stream.
- **Outcome record:** fields defined in `agent/state.py` (`CallState`); built by code from call state, appended to `outcomes/outcomes.jsonl`.

## Docs rules (README, REPORT, any .md)
- Accurate, precise, thorough for this assignment. Every number (latency, pass rate, accuracy) comes from this repo's own logs, eval results or listening notes, with the command that reproduces it.
- No claims we cannot show or defend: no vendor marketing figures as facts, no outside provenance ("production-proven", "industry standard"). State a choice, the reason, and the trade-off we observed.
- Report failures and limits plainly. Do not overstate scope (say "mock", "text-level", "browser call" where true).
