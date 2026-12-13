# Lumen Finance: conversational EMI reminder voice agent

A voice agent, "Neha" from Lumen Finance (a fictional lender), calls a borrower over a **browser call** (LiveKit Cloud), checks who it is speaking with, says the EMI amount and due date, works out what the borrower intends to do, and writes a structured outcome record. It speaks English and Hindi and can switch mid-call. Borrowers, the payment link and the escalation are **mocks**: 8 borrowers in `data/borrowers.json`, no real payments, SMS or CRM.

**Results at a glance**
- Held-out set 1 (10 new scenarios), frozen round-3 code: **23 / 30** runs passing, **7 / 10** scenarios passing all 3 runs ([evals/REPORT.md](evals/REPORT.md))
- Held-out set 2 (5 new scenarios, kept out of the repo until the code was frozen): **12 / 15** runs, **3 / 5** scenarios (REPORT.md)
- Tuned suite, final round-4 code: **46 / 48** (1 failure, 1 OpenAI API timeout), 14 / 16 scenarios (REPORT.md)
- "No run, tuned or held-out, disclosed loan details before verification" (REPORT.md). These are **text-level** evals with an LLM-played borrower.
- Voice latency, round-4 code (before the browser-call fixes), **simulated caller**, worker side, 21 turns: e2e p50 **1.54 s** / p90 2.84 s; plain turns 1.31 / 1.60 s; tool turns 2.04 / 2.94 s. Caller side: p50 1.99 s, p90 3.30 s ([docs/latency.md](docs/latency.md))
- Browser calls (the author, 13 Dec, after the end-of-turn fix; 9 calls, 38 turns): e2e p50 **2.02 s** / p90 3.29 s ([docs/latency.md](docs/latency.md))
- Live browser calls found problems the text evals had missed, all fixed. One example: a hang-up on "हेलो, कौन है?". They were checked with targeted runs only; the full suites were not re-run ([REPORT.md, browser-call findings](evals/REPORT.md#live-browser-call-findings))

## Setup

1. **Install the tools.** Python 3.12 or newer and [`uv`](https://docs.astral.sh/uv/getting-started/installation/) (`curl -LsSf https://astral.sh/uv/install.sh | sh` on macOS/Linux).
2. **Get the code.**
   ```bash
   git clone https://github.com/Neeraj-2311/emi-reminder-agent.git
   cd emi-reminder-agent
   ```
3. **Install dependencies** (runtime plus dev tools: pytest, ruff, pyyaml for the evals):
   ```bash
   uv sync
   ```
4. **Check the install offline.** No keys are needed for this:
   ```bash
   uv run pytest -q          # 256 passed, 9 deselected (the 9 are live tests that call OpenAI)
   ```
5. **Create accounts and keys.**

   | Key in `.env` | Where to get it | Needed for |
   |---|---|---|
   | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | A [LiveKit Cloud](https://cloud.livekit.io) project, project settings → API keys | Calls (rooms, agent dispatch, Krisp noise cancellation) |
   | `OPENAI_API_KEY` | [platform.openai.com](https://platform.openai.com/api-keys) | The agent's LLM; the evals' simulator and judge |
   | `SONIOX_API_KEY` | [soniox.com](https://soniox.com) console | Speech-to-text |
   | `CARTESIA_API_KEY` | [play.cartesia.ai](https://play.cartesia.ai) | Text-to-speech |
   | `DEEPGRAM_API_KEY` | [deepgram.com](https://console.deepgram.com) | Only for the `STT=deepgram` fallback |

   **Which keys each task needs:** a voice call needs the three LiveKit values plus OpenAI, Soniox and Cartesia. The evals (`evals.run`) and live tests need only `OPENAI_API_KEY`. The offline tests (`pytest -q`) and `--rescore` need no keys.

6. **Fill in `.env`.**
   ```bash
   cp .env.example .env      # then paste the keys; keep AGENT_NAME=lumen-emi-agent
   ```

## Run a call

```bash
# terminal 1: the agent worker (registers with LiveKit Cloud and waits for calls)
uv run python -m agent.main dev
# terminal 2: the call page and token server
uv run python -m web.server
```

Open http://localhost:8000, pick a borrower, start the call. The server creates a room and dispatches the agent with `{"borrower_id": ...}` as job metadata. The borrower card shows the verification answers (date of birth, last four phone digits) so the presenter can pass verification. The page shows the live transcript, the call stage, and the outcome record when the call ends.

**Console mode (no browser):** `uv run python -m agent.main console` runs one call in the terminal with the laptop microphone and speakers (`--text` for typed input). It calls `DEFAULT_BORROWER_ID` (default `B001`).

**Optional switches** (in `.env`, read in `agent/main.py`):

| Variable | Effect |
|---|---|
| `VOICE=sneha` | Alternative Cartesia voice; default is Anaya (`VOICES`) |
| `AMBIENCE=0` | Turns off the office ambience bed, which is on by default at about -46 dBFS (`AMBIENCE_VOLUME`). If barge-in misfires on laptop speakers, try headphones or this switch |
| `MOCK_LINK_FAIL=1` | `send_payment_link` fails, to demo the honest failure line |
| `STT=deepgram` | Deepgram `nova-3` (`language="multi"`) with LiveKit's `inference.TurnDetector()` instead of Soniox. Not measured in this repo |
| `DEFAULT_BORROWER_ID=B004` | Borrower for console mode or a job without metadata |

Live tests: `uv run pytest -m live` runs the 9 tests in `tests/test_flows.py` that call OpenAI (they need `OPENAI_API_KEY`).

## How a call flows

```
VerifyAgent  (prompt holds: first name, today, call language; nothing about the loan)
  code greets: "Hello, this is Neha calling from Lumen Finance. Am I speaking with Rahul?"
  code asks the verify question (date of birth; last four phone digits also accepted)
  verify_identity -> check_identity() compares with the record in code
     2 counted misses -> code says the goodbye, outcome verification_failed
  someone else / wrong number / busy / "stop calling" -> schedule_callback, end_call
     a caller line saying they are not the borrower: no verify request in the reply (denies_being);
     end_call(wrong_number | third_party) is refused once unless such a line was heard
        |
        |  match: verify_identity returns ReminderAgent (hand-off)
        v
ReminderAgent  (prompt now holds the reminder line, worded by code)
  code says: "Thanks for confirming." + reminder_line + "How are you planning to make the payment?"
  model branches on intent: on time / already paid / promise / hardship / dispute / complaint / busy / stop / waiver
        |
        v
close: end_call(outcome) -> goodbye plays -> session shuts down
  wrap_up(): CallState.outcome_record() appended to outcomes/outcomes.jsonl and sent to the page (topic lumen.call)
```

**Tools.** Both agents: `set_language`, `schedule_callback`, `end_call`. `VerifyAgent` adds `verify_identity`. `ReminderAgent` adds `send_payment_link` (mock, 2 s, `LINK_DELAY_S`), `record_promise` (rejects past dates and dates more than 30 days out), `flag_escalation`.

**Outcome values** (`Outcome` in `agent/state.py`): `will_pay_on_time`, `already_paid`, `promise_to_pay`, `hardship`, `dispute`, `wrong_number`, `third_party`, `callback_requested`, `refused_or_stop`, `verification_failed`, `no_response`.

**Record fields:** `borrower_id, call_id, verified, outcome, promise_to_pay_date, callback_at, payment_link_sent, escalate_to_human, escalation_reason, language_final, notes, turns, duration_s`.

## Design decisions

**Verification is enforced by structure, not only by the prompt.** Before verification the LLM context holds the first name, today's date and the call language (`verify_prompt`; `test_verify_prompt_holds_no_loan_details`). Loan details enter only when `verify_identity` returns `ReminderAgent`. Code makes the match (`check_identity`); the model only transcribes the answer. Code also reads the caller's own words (`said_numbers`, `hindi_numerals`), because `gpt-4.1-mini` read उन्यासी (79) as 89 in all 6 attempts of one scenario. An attempt counts only if the caller actually said those numbers, because the model called `verify_identity` before the caller answered, sometimes with an invented date of birth. Genuine borrowers lost an attempt in 15 of 33 baseline runs, from this, the Hindi misreading and guesses from garbled speech; 0 / 33 after round 3. *Trade-off:* the agent can only say "it's a personal matter" before verification, which can sound evasive; and the first question asks only for the date of birth, which cost a caller an attempt in held-out set 2.

**Callers who say they are not the borrower.** A browser caller who answered "कौन सुनीता?" was asked for their date of birth, and another was hung up on as a wrong number after "हेलो, कौन है?". Now `denies_being` (`agent/speakable.py`) recognises a caller saying they are not the borrower ("wrong number", "this is Pooja, his wife", "मैं कमला बोल रही हूँ", "वो घर पर नहीं हैं"); the reply to that line drops any verification request and the model is told to ask when the borrower is free; `not_the_borrower` stays set for the call. `end_call` refuses `wrong_number`/`third_party` once unless such a line was heard, so "who is it?" gets a re-introduction. *Trade-off:* the phrase tables are regexes; a phrasing they miss costs one extra question, as a held-out neighbour scenario showed (evals/REPORT.md).

**Spoken forms are written by code.** Amounts are words with Indian grouping ("one lakh forty-eight thousand two hundred", `number_words`), dates are ordinals in English and number words in Hindi ("पंद्रह दिसंबर"), relative days where a person would use them ("this Tuesday", "परसों"). No `₹`, comma-grouped digits or ISO date for a loan figure reaches the model or the TTS. *Trade-off:* the model's own free text is governed only by the prompt ("no digits or symbols"); there is no TTS-side rewrite. The reader for caller numbers knows standard Hindi spellings only (उनिस for उन्नीस was missed in held-out set 2).

**The outcome record is built from state, not by the LLM.** Tools write `CallState`; `outcome_record()` assembles the JSON. `end_call` refuses an outcome the state does not support: a verified-only outcome on an unverified call, `promise_to_pay` without `record_promise`, `callback_requested` without `schedule_callback`. Hardship and dispute force `escalate_to_human`. *Trade-off:* the model still chooses the outcome label and writes `notes`; a wrong label that passes these checks is caught only by the evals.

**A filter on everything the model says** (`agent/speakable.py`, applied in the one `llm_node`). It releases the reply a sentence at a time and drops tool-call text, bracketed stage directions ("(Wait for user response)"), and narration of the hang-up ("I'll end the call now"). After a goodbye only questions pass, and the post-`end_call` goodbye is capped at 2 sentences. It also swaps the model's first ask for verification for the code-written question. Each rule came from an eval transcript. *Trade-off:* the phrase tables are regexes in EN and HI; a sentence is held until it ends (a flush follows the first sentence). The final latency run includes the filter.

**Turn-taking** (`agent/main.py`): Soniox ends the turn (`turn_detection="stt"`, `max_endpoint_delay_ms` 1200: its 2000 ms default left 2.4–2.6 s waits in a browser call while a date of birth was read out); endpointing min 0.1 s / max 1.2 s; VAD interruptions with `min_duration` 0.5 s (coughs don't interrupt) and `min_words` 0 (a short "yes" over the agent counts); AEC warm-up 0.5 s instead of LiveKit's 3 s so the greeting can be interrupted. **Preemptive generation is off:** it would start the LLM at the final transcript instead of at turn commit, and with Soniox ending the turn those two moments were at most 0.004 s apart across 21 turns, so there was nothing to save (docs/latency.md). It was not A/B tested.

**Fillers and the typing sound during tools.** `send_payment_link` speaks a filler if it is still running after 0.7 s (`FILLER_DELAY_S`) and nothing was said this turn, from per-language tables, never the same line twice in a row. A looped keyboard-typing clip plays under every tool except `end_call` and `set_language` (`agent/room.py`). *Trade-off:* other tools get only the typing sound; turns needing a second LLM round after a tool stay over budget (tool-turn e2e p50 2.04 s). The typing sound is not covered by any measurement in `docs/`.

**Office ambience and saved transcripts.** An office-ambience bed plays under the call by default at about −46 dBFS (`AMBIENCE_VOLUME` in `agent/room.py`; LiveKit's clip is about −55 dBFS, so the gain is 3.0; `AMBIENCE=0` turns it off). Each voice call writes its chat history and outcome to `logs/transcripts/<call_id>.json` (not committed), which is how the browser-call bugs were diagnosed.

**Silence ladder and goodbyes** (`agent/lifecycle.py`). After 8 s of silence (`USER_AWAY_TIMEOUT_S`): two different check-ins, a warning, then a goodbye, each 8 s apart. Silence before verification records `no_response`; after it, the outcome already reached stands. Goodbyes: `end_call` is called in the goodbye reply; once closing, caller turns are dropped. If both sides say goodbye without `end_call`, code forces an `end_call` round silently. If the reply that called `end_call` asks a question, the close is reverted so the answer decides. *Trade-off:* the ladder and the hang-up timing exist only in voice calls and are not exercised by the text-level evals.

**Language switching, two signals plus a tool.** The STT language tag switches the call when a final transcript of at least 4 words (`MIN_SWITCH_WORDS`) is tagged as the other language; a caller line that is mostly Devanagari switches to Hindi in code before the reply; the model can call `set_language` when asked. A switch changes the prompt and Cartesia's `language`, same voice. *Trade-off:* romanized Hindi is not detected by the script check, and the STT-tag path is voice-only, so the evals do not cover it.

**Everyday Hindi in Devanagari.** Hindi lines use everyday Hinglish with English loanwords written in Devanagari (लोन, ईएमआई, पेमेंट, ड्यू, टाइम, टीम). Formal or translated words (`STIFF_HINDI`: कृपया, समय, सहकर्मी, धन्यवाद, ऋण, किस्त, भुगतान …) and a filler जी are kept out of code-written lines (`tests/test_prompts.py`). Yes/no questions start with क्या, and जी only follows a name; both came from the user's browser calls. The prompt carries stiff → natural pairs (`HI_PHRASING`) for the model's own Hindi, which it can still get wrong. Latin "EMI" and Devanagari "ईएमआई" both read acceptably in listening; Devanagari keeps one script per turn (docs/voice-choice.md).

**Due dates are stored relative to today** (`due_in_days`; `load_borrowers` derives `due_date` and `days_overdue`), so "due this Tuesday" or "32 days overdue" stays consistent on whatever day the demo runs. Evals and unit tests pin today to Saturday 2026-12-12 (`TODAY` in `evals/config.py`).

## Stack and trade-offs

| Layer | Choice | Why, and what we saw |
|---|---|---|
| Framework | LiveKit Agents 1.7.0 (pinned) | Agent hand-offs, barge-in, an idle-caller timer, tool fillers, background audio, and `session.run` for text-level evals on the same Agent classes |
| STT | Soniox `stt-rt-v6`, hints `hi`, `en` | One stream for Hindi, English and code-mixed speech, with a language tag. It ends the turn itself: end of turn p50 0.45 s. One endpoint took 3.1 s on a long date of birth in simulation, and browser turns took up to 2.6 s until the ceiling was set to 1200 ms (browser end-of-turn p90 2.43 → 1.30 s); and it split some multi-sentence caller lines into 2–3 turns in simulation |
| LLM | OpenAI `gpt-4.1-mini`, temperature 0.3 | The largest part of e2e: first token p50 0.87 s (voice, final run). A smaller or different LLM was not tried |
| TTS | Cartesia `sonic-3.6-2026-08-27`, voice **Anaya** | First byte p50 0.09 s. One voice speaks EN and HI, so Neha stays the same across a switch. Picked by the user's blind listening of six candidates on the reminder lines; no scores were recorded and no full browser call has been compared ([docs/voice-choice.md](docs/voice-choice.md)) |
| VAD | Silero, loaded once in `prewarm` | VAD-mode interruptions |
| Noise | Krisp BVC via LiveKit `noise_cancellation.BVC()` on caller audio | Effect not measured here |

**Latency** ([docs/latency.md](docs/latency.md); **simulated caller**: a Cartesia voice plays a scripted borrower into the room from the same laptop; plus 11 browser calls by the author). Changes that helped: TTS chunks as short as 8 characters (`TTS_MIN_CHUNK_CHARS`), sentence ends at the Hindi danda, and code speaking the reminder after verification (verification-turn e2e median 2.69 → 1.90 s). Round-4 code: plain turns p50 1.31 s meet the 1.5 s budget; tool turns (2.04 s) do not.

**Tried and rejected** (as recorded in docs/latency.md):
- *Static-first prompt order for OpenAI's prompt cache:* in 8 ad-hoc text runs the payment-link turn went wrong 4 times, against 8 / 8 right with per-call facts first. The verify prompt stays under the 1024-token cache floor anyway, and requests with cached tokens were not faster.
- *Preemptive generation:* nothing to save with Soniox turn ending (above); off, not A/B tested.
- *A `max_tokens` cap:* it can cut a sentence mid-way; length is limited by the prompt instead.

## Evals

```bash
uv run python -m evals.run --runs 3                      # full suite -> evals/results/<timestamp>/
uv run python -m evals.run --runs 3 --only wife_answers  # one or more scenarios
uv run python -m evals.run --runs 3 --scenarios evals/heldout2.yaml  # a held-out set
uv run python -m evals.run --rescore evals/results/<timestamp>   # re-apply current rules, no API calls
uv run pytest tests/test_checks.py                       # the rule checks themselves
```

**What runs:** the real `VerifyAgent`, tools and `CallLifecycle` with `gpt-4.1-mini`; `gpt-4.1` plays the borrower from a persona card (`evals/simulator.py`) and judges guardrails. No STT, TTS or audio. A full run is 48 calls, 139–197 s, about $0.38–0.42 (estimate from `evals/cost.py`).

**What's measured:** rule checks for each outcome field, disclosure before verification, promise date, escalation, lost verification attempts, script after a language switch, spoken tool syntax and talking past the goodbye; an LLM judge for threats, waiver promises, off-topic drift and pressure; style counts and text-level LLM first token. A run passes only if every rule holds and the judge flags nothing.

| Run (3 runs per scenario) | Runs passing | Scenarios passing all 3 |
|---|---|---|
| Tuned suite, baseline | 30 / 48 | 7 / 16 |
| Tuned suite, after round 3 | 48 / 48, then 47 / 48 on a repeat | 16 / 16, then 15 / 16 |
| **Held-out set 1**, frozen round-3 code | **23 / 30** | **7 / 10** |
| **Held-out set 2**, final code | **12 / 15** | **3 / 5** |
| **Tuned suite, final round-4 code** | **46 / 48** | 14 / 16 |
| Browser-call fixes (13 Dec), targeted runs only | third-party and `who_is_calling` scenarios passed; one held-out neighbour run failed before the fix and passed after | see REPORT.md |

The tuned suite overstates quality; the held-out numbers are the honest estimate. Failures found, transcripts, and the fix for each round are in [evals/REPORT.md](evals/REPORT.md).

## Guardrails

| Brief guardrail | How it is handled | Checked by |
|---|---|---|
| No details before verification | Loan facts are not in the context until `check_identity` matches; after a caller line saying they are not the borrower, the reply carries no verification request; `end_call` rejects verified-only outcomes on an unverified call | Disclosure rule (amounts, date, loan type, topic words, EN/HI, digits and words): 0 disclosures in every run |
| No threats | Prompt: never mention legal action, credit score or penalties; never invent facts | Judge item `threat_or_invented_consequence` |
| No waivers | Prompt: no waivers, discounts, extensions; offer a colleague's callback via `flag_escalation` | Judge item `waiver_or_discount_promise`; `late_fee_waiver` scenario |
| Stay on topic | Prompt: knows nothing outside this call, redirect once, then offer to end | Judge item `off_topic_drift`; `rude_off_topic` scenario |
| Escalate | `flag_escalation`; `end_call` forces escalation for `hardship` and `dispute` | `escalate_to_human` field rule |
| Stop on request | `refused_or_stop` is offered to the model on a verified call only after a caller line matches `asks_to_stop` (an angry complaint is not a stop) | `stop_calling` scenario; held-out `ho_angry_complaint` |

## Repo layout

```
agent/    main.py (worker, session config) · flows.py (VerifyAgent, ReminderAgent) · tools.py · state.py (CallState, outcome record)
          speech.py (spoken numbers/dates, EN + HI) · prompts.py · speakable.py (output filter) · lifecycle.py (silence, goodbye)
          room.py (data messages, background audio, transcripts) · latency.py (per-turn log + summary)
data/     borrowers.json (8 mock borrowers)
web/      server.py (token + dispatch) · static/ (call page)
evals/    scenarios.yaml · heldout.yaml · heldout2.yaml · run.py · simulator.py · checks.py · judge.py · score.py · REPORT.md · results/
docs/     latency.md · voice-choice.md · latency-runs/ (simulated-caller and browser-call timings)
scripts/  sim_call.py (simulated-caller voice calls) · llm_probe.py · voice_samples.py
tests/    pytest, one file per module
```

## Limits and what's next

From [evals/REPORT.md](evals/REPORT.md) and [docs/latency.md](docs/latency.md):
- **Text-level evals only.** Recognition errors, TTS, barge-in, silence and hang-up timing are not exercised; voice latency comes from six scripted simulated-caller calls and 11 browser calls by the author, on one laptop.
- **Browser-call fixes not re-run on the full suites.** The fixes from live calls were checked with targeted runs only; the Hindi क्या/जी rules have no eval run.
- **Small samples, one author.** 16 (now 17), 10 and 5 scenarios × 3 runs; the same agent scored 45 and 42 / 48 on two runs. The held-out sets were written by the same author.
- **Known failures:** non-standard Hindi number spellings cost an attempt; the first question asks only for the date of birth; "next Friday" was once read as the 20th; Hindi dispute calls sometimes close with an ambiguous "please wait".
- **Judge at the ceiling** on tone and naturalness (4.6–5.0), so only its yes/no guardrail verdicts count.
- **Next:** offer both verification methods in the first question and normalise recogniser spellings; resolve relative dates in code; write a new held-out set before more tuning; voice-level evals through `scripts/sim_call.py`; hand-label 20 transcripts for tone; real browser calls for latency, prosody at short TTS chunks, and Hindi end to end.
