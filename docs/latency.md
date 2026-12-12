# Voice latency: where the time went and what we changed

All numbers below come from **simulated-caller calls**, not from people. A Cartesia voice plays a scripted borrower into a LiveKit Cloud room, and the real agent worker answers with Soniox STT, `gpt-4.1-mini` and Cartesia TTS. Browser calls by the author are measured separately in [Browser calls](#browser-calls-13-dec-2026-the-author-as-caller).

## Method

- **Worker:** `uv run python -m agent.main dev`. Every agent reply to a caller turn adds one line to `logs/latency.jsonl` (`agent/latency.py`).
- **Simulated caller:** `uv run python scripts/sim_call.py pay link promise hardship hindi pay`. That is six calls, with 21 caller turns that got a reply. The scripts cover on-time payment, payment link, promise to pay, hardship and a mid-call switch to Hindi. Each caller line is synthesized with a Cartesia voice, its trailing silence is trimmed, and it is played into the room as microphone audio.
- **Summary:** `uv run python -m agent.latency` prints p50 and p90 for all turns, then for plain turns and tool turns separately.
- **Before and after** used the same scripts, borrowers, models and LiveKit project, on the same evening (12 Dec 2026). Each ran from a frozen copy of `agent/`, so later edits could not leak into a run in progress.

### What each column measures

All of these come from LiveKit's own per-message metrics.

| Column | From | Meaning |
|---|---|---|
| `e2e` | agent `started_speaking_at` − caller `stopped_speaking_at` | Caller stops speaking → first agent audio frame is pushed to the room track. Measured on the worker |
| `end_of_turn` | `end_of_turn_delay` | Caller stops → turn committed. With `turn_detection="stt"`, Soniox's endpoint decides this |
| `transcription` | `transcription_delay` | Caller stops → final transcript |
| `llm_ttft` | `llm_node_ttft` | LLM start → first token, for the reply that produced the first audio. Since the spoken-output filter (`SpokenReply`, eval round 3) releases text a sentence at a time, LiveKit measures this to the first released sentence |
| `llm_ttfs` | `llm_node_ttfs` | LLM start → first whole sentence sent to the TTS. This includes the sentence buffering that `tts_ttfb` leaves out |
| `tts_ttfb` | `tts_node_ttfb` | First sentence sent to Cartesia → first audio byte |
| `tool` | `agent/latency.py` | True when a tool started before the first audio: two LLM rounds, or a filler said while the tool ran |

**Caller-side check:** `scripts/sim_call.py` also logs `logs/caller_latency.jsonl`. This runs from the end of the caller's audio to the first audible agent frame the caller receives. It adds the network and client buffering in both directions, which the worker cannot see.

## Diagnosis

The first measurement had 11 turns: e2e p50 2.19 s, p90 4.57 s. End of turn, LLM first token and TTS first byte added up to well under that. The checks below explain the gap.

1. **The pairing is right.** Each caller turn is paired with the first agent message after it: the LLM reply, a filler, or a reply spoken after a handoff. Greetings and silence-ladder lines have no caller turn to pair with and are skipped. Splitting tool turns from plain turns was the missing piece. Most of the p90 was tool turns, whose first audio waits for a whole LLM round plus the tool before the reply LLM even starts. The 4.57 s p90 also held one Soniox endpoint that took 3.1 s on a long date of birth.
2. **Plain turns had an unlogged part: sentence buffering.** LiveKit's `tts_ttfb` clock starts only once a *whole sentence* has gone to Cartesia. The default `blingfire` tokenizer (`min_sentence_len=20`) merges a short opener such as "Thank you, Rahul." (17 characters) into the next sentence. So TTS waited for the long verification question to finish too. Once `llm_ttfs` was logged, plain-turn e2e equalled end of turn + `llm_ttfs` + `tts_ttfb` to within 0.01 s on all 9 baseline plain turns. Nothing else is hidden on the worker side. The wait between first token and first sentence was p50 0.41 s, p90 0.74 s, max 1.02 s.
3. **Hindi replies were not split at all.** blingfire does not treat the danda "।" as a sentence end, so a Hindi reply reached the TTS only after the LLM had finished all of it. This was checked by streaming Hindi text through the tokenizer.
4. **The verification turn ran two LLM rounds.** First `verify_identity` is called, then the handoff, then `ReminderAgent.on_enter` asked the LLM to say the reminder. The reminder sentence is already written by code (`reminder_line`), so the second round only added latency.
5. **STT and end of turn are not a lever here.** Transcript-final to turn-commit took at most 0.005 s across 21 turns (`docs/latency-runs/20261213/latency.jsonl`), because Soniox ends the turn itself. End of turn p50 is 0.47 s. Turn-handling values were not changed.
6. **Network.** The caller-side measure ran about 0.7 s above the worker's e2e at p50 (3.11 s against 2.40 s before the changes). The two logs are not paired turn by turn.

## Changes

| Change | Where | Evidence |
|---|---|---|
| TTS chunks may be as short as 8 characters (was 20), so a short opener plays while the LLM writes the rest | `TTS_MIN_CHUNK_CHARS`, `_SentenceTokenizer` in `agent/main.py` | Plain-turn sentence wait (`llm_ttfs` − `llm_ttft`) p50 0.41 → 0.11 s |
| Sentences also end at the Hindi danda | `_sentences` in `agent/main.py`; `tests/test_main.py` | Tokenizer test: a Hindi reply now streams sentence by sentence |
| Code speaks the reminder after verification ("Thanks for confirming." + `reminder_line` + one question), so there is no second LLM round | `ReminderAgent.on_enter` in `agent/flows.py`; `reminder_opening` in `agent/prompts.py` | Verification turn e2e median 2.69 → 1.90 s (6 calls each; the reply to the identity answer, read from `logs/latency.jsonl`) |
| Shorter replies: usually one sentence, under twenty words, one question | `_STYLE` in `agent/prompts.py` | Text probe (`scripts/llm_probe.py 2`): 21.9 → 20.1 words per agent turn. Live tests check an average of 25 words or fewer and at most one question per turn |
| Filler while the payment link sends, in the call language, never repeated back-to-back | `link_filler` in `agent/prompts.py` | Unchanged trigger (0.7 s idle); see `docs/voice-choice.md` |

## Before and after (simulated caller, worker-side, 21 turns each)

The raw worker-side logs for this table were not kept; the first simulated run (p50 2.19 s / p90 4.57 s, 11 turns) and the caller-side and LLM-probe logs are in `docs/latency-runs/20261212/`.

Columns are p50 / p90 in seconds.

| Component | All turns, before | All turns, after | Plain (9), before | Plain (9), after | Tool (12), before | Tool (12), after |
|---|---|---|---|---|---|---|
| e2e | 2.40 / 2.99 | **1.76** / 2.86 | 1.82 / 2.26 | **1.50** / **1.66** | 2.59 / 3.22 | **2.10** / 3.13 |
| end of turn | 0.47 / 0.54 | 0.46 / 0.61 | 0.47 / 0.57 | 0.45 / 0.60 | 0.47 / 0.52 | 0.50 / 0.61 |
| LLM first token | 0.80 / 1.10 | 0.82 / 0.93 | 0.91 / 1.15 | 0.86 / 0.94 | 0.77 / 0.85 | 0.75 / 0.82 |
| LLM first sentence | 1.01 / 1.55 | 0.99 / 1.05 | 1.24 / 1.76 | 0.98 / 1.06 | 0.93 / 1.07 | 0.99 / 1.03 |
| TTS first byte | 0.09 / 0.11 | 0.10 / 0.10 | 0.10 / 0.10 | 0.09 / 0.10 | 0.09 / 0.11 | 0.10 / 0.10 |

- **Caller-side** (`docs/latency-runs/20261212/caller-before.jsonl`, `caller-after.jsonl`): p50 3.11 → 2.19 s, p90 3.54 → 3.42 s, over 22 turns before and 23 after. One reading of 0.01 s after the change was dropped. In that turn the simulated caller spoke over the payment-link filler, so the agent was already talking when the caller stopped. That is an artefact of the simulator.
- **Outcomes** of the six simulated calls were identical before and after (outcome, promise date, link sent, escalation, final language).
- **Against the 1.5 s p50 budget:** plain turns now meet it on the worker side (1.50 s). All turns together do not (1.76 s), and what a caller hears is later still.
- **What is still slow:** turns that need a second LLM round after a tool. `record_promise`, `flag_escalation`, and `end_call` called without text both took 2.7–3.5 s. The payment-link filler covers only its own tool.

## Final code (13 Dec 2026, simulated caller, 21 turns)

This was re-measured after eval fix rounds 3–4 with the same six calls (`uv run python scripts/sim_call.py pay link promise hardship hindi pay`, then `uv run python -m agent.latency`). Those rounds added the spoken-output filter and the code-written greeting and verify question. Raw logs: `docs/latency-runs/20261213/`. All figures are p50 / p90 in seconds.

| Component | All turns (21) | Plain (8) | Tool (13) |
|---|---|---|---|
| e2e | **1.54** / 2.84 | **1.31** / 1.60 | 2.04 / 2.94 |
| end of turn | 0.45 / 0.62 | 0.43 / 0.70 | 0.45 / 0.60 |
| LLM first token | 0.87 / 1.04 | 0.79 / 0.93 | 1.03 / 1.05 |
| LLM first sentence | 0.88 / 1.05 | 0.79 / 0.93 | 1.04 / 1.10 |
| TTS first byte | 0.09 / 0.10 | 0.09 / 0.10 | 0.09 / 0.10 |

Caller side (end of the caller's audio → first audible agent frame, 23 turns): p50 1.99 s, p90 3.30 s. The earlier run measured 2.21 / 3.45 s.

**How to read this:**
- The plain-turn median is under the 1.5 s budget.
- Tool turns are not. They need a second LLM round. During the payment link the caller hears a filler after 0.7 s; other tools get only the typing sound.
- The tool-turn count now includes the post-verification reminder, which code speaks without any LLM round. That is why only 6 of the 13 tool turns have an LLM value.
- This is one run of six scripted calls, with a synthesized caller on the same laptop as the worker. Real network, human pauses and barge-in are not measured here.

## Browser calls (13 Dec 2026, the author as caller)

The author made 11 real browser calls on 13 Dec (`uv run python -m agent.main dev` + `uv run python -m web.server`). Their per-turn rows are in `docs/latency-runs/20261213-browser/latency.jsonl`. The first two calls ran with Soniox's default end-of-turn ceiling (they are the two calls without a saved transcript: transcript saving shipped in the same restart as the new ceiling) (`max_endpoint_delay_ms` 2000, never set before). In the first, the turns where the caller read out a date of birth took 2.4–2.6 s to end, and 4.4–5.0 s e2e. The ceiling is now 1200 ms (`SONIOX_MAX_ENDPOINT_DELAY_MS` in `agent/main.py`, matching the endpointing max of 1.2 s).

| Browser calls | End of turn, p50 / p90 | e2e, p50 / p90 |
|---|---|---|
| Before the change (2 calls, 9 turns) | 0.79 / 2.43 s | 2.27 / 4.49 s |
| After the change (9 calls, 38 turns) | 0.72 / 1.30 s | 2.02 / 3.29 s |

**How to read this:**
- These are different calls with small samples, so the table shows direction, not size.
- Real browser calls run about 0.5 s slower at the median than the simulated-caller run above (e2e p50 1.54 s). e2e is measured on the worker, so network is not in it; the likely causes are human pauses and longer real turns, not proven here.
- The simulated-caller run above predates this change. Its scripted lines don't pause mid-number, so it would mostly not have hit the ceiling.

## LLM prompt size and caching (text level)

`uv run python scripts/llm_probe.py 2` runs three scripted calls twice each through the real Agent classes with no audio, and reads OpenAI's usage metrics.

| | Before | After |
|---|---|---|
| Requests | 45 | 38 (the reminder after verification no longer uses the LLM) |
| Prompt tokens per request: min / median / max | 777 / 1083 / 1286 | 937 / 1223 / 1425 |
| Requests with cached tokens | 13 of 45 | 12 of 38 |
| TTFT p50 / p90 | 0.96 / 1.63 s | 0.95 / 1.37 s |
| TTFT p50 with / without cached tokens | 1.06 / 0.93 s | 0.98 / 0.91 s |

- **The verify prompt never reaches OpenAI's 1024-token cache floor.** Its requests ran 777–940 tokens, tools included. Reminder-stage requests pass the floor, and cache hits show up from the second request of a call onward.
- **Caching gave no measurable TTFT gain at this size.** Requests with cached tokens were not faster.
- **The prompts grew by about 160 tokens.** That is the acknowledgement rules and the Hindi register, both asked for by the user. TTFT did not move with it, so guardrail text was not cut for speed.

## Rejected or not done

- **Static-first prompt order (rejected).** The aim was to move the per-call facts (name, date, reminder) to the end so that the prompt prefix matches across calls. In 8 text runs of the payment-link scenario (a one-off development observation: ad-hoc runs, no script kept, and the static-first variant is no longer in the code), the payment-link turn then went wrong 4 times: it said goodbye before sending the link, asked "Anything else?" instead of ending, or said "I will end the call now". With the facts first it was right 8 times out of 8. It also could not help the verify prompt, which stays under 1024 tokens. Facts stay first.
- **Preemptive generation (not A/B tested).** It starts the LLM at the final transcript instead of at turn commit. With Soniox ending the turn, those two moments were at most 0.004 s apart across 21 turns, so there is nothing for it to save. It stays off.
- **`max_tokens` cap (not added).** A cap cannot guarantee it stops at a sentence end, and a cut-off sentence is worse than a long one. The prompt and the live checks limit length instead.
- **A smaller or different LLM (not tried).** No change was made that could lower accuracy.

## Side effect found while testing: ending the call mid-question

While the prompt was being changed, the model sometimes asked "When will Rahul be free?" and called `end_call` in the same reply. The old prompt also failed this case: in 8 text runs in the same window (one-off development observations, like the counts below), it invented a 6 pm callback that nobody had given and ended the call.

`end_call` now waits for the reply to play out. If that reply contains a question, it reverts `closing` and returns nothing, so the call goes on and the caller's answer decides how it ends (`agent/tools.py`, `tests/test_tools.py`). In 8 text runs of the wife-answers scenario after this change, all 8 ended `third_party` with the 7 pm callback the wife gave. `pytest -m live` passed 9 of 9 (terminal output, not kept), twice in a row. A later run failed `test_link_then_single_goodbye` once: the goodbye ran to four sentences and said "I'll end the call now". It passed on rerun, so the payment-link close was still flaky.

**Reproducible since then:** the eval suite runs the same cases with an LLM-played borrower, three times each: `uv run python -m evals.run --runs 3 --only on_time link_fails wife_answers` (use `--runs 8` to match the counts above). In the round-2 final run (`20261212-221609`) all 9 passed, with no agent line after the goodbye; in the final round-4 run (`20261213-000057`) 8 of 9 passed and the ninth ended in an OpenAI API timeout ([evals/REPORT.md](../evals/REPORT.md)). That report also covers a related bug the evals found: a tool called beside `end_call` made the agent speak again after its goodbye.

## Still open after the browser calls

- **A larger, varied sample.** The browser numbers above come from one person's 11 calls on one laptop and Wi-Fi link.
- **Number turns still end slowly at times.** Even after the 1200 ms ceiling, some turns where the caller read out a date took about 2 s to end (`docs/latency-runs/20261213-browser/`).
- **Tool turns** (two LLM rounds) remain the slowest, at about 2 s e2e in simulation. Only the payment link has a spoken filler (from 0.7 s); other tools get the typing sound.
- **Prosody at short TTS chunks.** No one has listened specifically for seams where a short first chunk ("Okay, got it.") is sent to Cartesia on its own.
