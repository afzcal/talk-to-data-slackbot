# v2 build work log
Every builder session keeps this file current: update "Now" and the round checklist after each step, and commit the file with that step's code. Add one line to "Sessions" when you start and when you stop. If a session is cut off, the next one continues from here.

## Now
- Round: 3 of 3 (started 2026-12-10 10:15 ET)
- Real answer() calls used this round: 0 of 12. The verified-question check ran its SQL directly, which doesn't count.
- Last commit: see `git log`; this file is committed with each step.
- Uncommitted changes: none expected. `.scratch/` (outside git) holds probes only; the engine test draft is now `tests/v2/test_engine.py`.
- In progress: step 6, the response side (checks, sentence, formatter, charts, logger).
- Next steps, in order:
  1. **Engine API. Done.** `EngineRequest` has `verified_id`, `feedback`, `period_start`, and `period_end`; `EngineResult` has `source`, `retries`, `tokens`, and `prompt`. `engine.run_here()` runs a verified id's SQL directly (`pandasai_agent.run_sql`) and everything else through PandasAI with `MAX_RETRIES = 0`. Errors come back as one scrubbed line (`short_error`, `_scrub`), Postgres NUMERIC values as floats, and `to_dict` / `from_dict` (plus the request pair) carry results between processes. `engine.run_question()` still calls `run_here()` in-process until step 2.
  2. **Engine in its own process. Done.** `analysis_engine/process.py` (`EngineProcess`: one child, one lock, a 45-second reply timeout, restart after a death or a hang, stopped at exit) and `analysis_engine/server.py` (the child loop; drops Slack variables, keeps stdout for the protocol). `engine.run_question()` and `engine.warm_up()` call the child; the child calls `engine.run_here()` and `engine.warm_up_here()`. Smoke-tested for real with verified SQL only (`.scratch/smoke_engine_process.py`): warm-up 4.2 s, about 0.1 s per verified query.
  3. **Router. Done.** `orchestration/router.py`: loose parsing (`_parse`, `_action`, `_filters`: no more ValueError), `METRICS` with plain labels and definitions (12 listed), the period in words with `period_start` / `period_end`, `verified_id` (the prompt lists the 19 ids), `pending` (the bot's own clarifying question), tokens, and a fourth action, `reformat` with a `layout` (table, list, chart, or any) for requests the rules in step 5 miss. A failed router falls back to the question as asked plus the thread's metric, definition, and filters. The engine now always asks PandasAI for a dataframe with named columns, and for "which" questions one row per candidate, so an answer can name what was asked even without the router's terms.
  4. **Thread memory. Done.** `orchestration/thread_state.py`: `ThreadState` has `label` and `sql` (capped at 2,500 characters; both ride in the Slack metadata, neither goes into the router prompt). `ThreadStore` is a bounded per-thread store with four shared instances: `STORE` (states), `ANSWERS` (`LastAnswer`: result, decision, sentence, and layout, 200 threads), `PENDING` (the bot's clarifying question), and `REPLIED` (True or False per thread). `tests/v2/conftest.py` empties them for each test.
  5. **Rules. Done.** `intake/rules.py`: `thread_request(text)` returns `("sql", None)`, `("reformat", layout)`, or None. It matches only when every word of a short message is in a small vocabulary, so "Show revenue by plan as a table" stays a question. `check()` lets these through ("change it to a table" used to be refused as a data change); `bot.answer` serves them in step 7.
  6. **Response:**
     - **Done:** `response/checks.py` (not empty; a rate or share between 0 and 1 when the unit is percent; the SQL contains `period_start`; no ID or contact columns; `checks.feedback()` is the text for the retry).
     - **Done:** `response/dates.py` (months and days written out, `split_partial_month()` and its note) and `response/charts.py` (the value axis always includes zero; daily series get day labels). The formatter still has to call `split_partial_month()` before drawing.
     - **Next:** `response/sentence.py`: one LLM call that writes the opening sentence from the question, the terms, and the already-formatted values. Guard it: every number in the sentence must appear in what it was given, and no code-style names; otherwise use a plain fallback sentence that names what was asked.
     - **Next:** formatter rewrite: `present()` (readable headers, values formatted by column unit, months written out), then `compose()` for a layout (plain, table, list, or chart): sentence, then the table (at most 20 rows, "showing 20 of N"), the chart note, and the footer in two italic lines (definition and period; then data date, source, and the `sql` hint). Strip links. Failure replies say limit, outage, or neither, with two or three next steps.
     - **Next:** `response/logger.py`: JSON lines in `logs/v2_questions.jsonl` with question, route, checks, SQL, answer, rows, tokens, seconds per stage, retry reasons, and the prompt PandasAI sent.
  7. **`bot.answer`**: rules, then router, then engine. On an error or a failed check, run the engine once more with `feedback`; if that fails too, send a failure reply. Then the formatter, the logger, and thread memory.
  8. **Parser and `slack_app`:**
     - Accept channel thread replies without a mention only in threads the bot has replied in (check `conversations.replies` after a restart, and cache both yes and no).
     - Ignore `message` events that mention the bot (they also arrive as `app_mention`).
     - Send a chart answer as one message: `files_upload_v2(initial_comment=<text with the numbers>)`, then delete the "Working on it..." placeholder.
  9. **Wrap-up:** up to 12 real `answer()` calls on practice questions; the before and after replies (round 2's are below); `BUILD_NOTES.md` round 3; report.

## Round 3 checklist
- 1, design: verified questions (15 or more, each checked against the database). **Done**: `bbd7d1b` (19 pairs, 19 of 19 match, offline rule and safety tests) and `a53e98b`. They're wired into the engine (direct path and prompt examples). The router sets `verified_id`; `bot.answer` passes it on in step 7.
- 1, design: out-of-scope list in the engine. **Done**: the topics and reasons go into every PandasAI prompt (`engine.build_prompt`).
- 1, design: analysis engine in its own process, with no Slack tokens. **Done** (`process.py`, `server.py`; `tests/v2/test_process.py` checks the child's environment has no Slack variable).
- 1, design: output checks. **Written** (`response/checks.py`); `bot.answer` runs them in step 7.
- 1, design: footer. Not started.
- 1, design: logger. Not started.
- 1, design: `sql` replies. Not started.
- 2, answer format (an opening sentence that answers every part, value with unit, plain definition and period line, sentence then readable table). Not started.
- 3, charts (zero axis for amounts, numbers in the same message, through the last complete month with the days-of-data note). Not started.
- 4, reshaping the last answer without re-running. Not started.
- 5, thread follow-ups without a mention. Not started.
- Fix: router ValueError and a fallback that names what was asked. **Parsing done** (step 3); the reply side (a sentence from the named columns) comes with step 6.
- Fix: log why each retry happens. **Half done**: PandasAI's own regenerations are recorded and logged (`retry_reasons`); the bot's retry with feedback comes with step 7.
- Fix: code-style captions ("churn_rate · April 2026 · paid plans"). Not started (part of item 2).
- Fix: chart value axis starting near the data instead of zero. **Done** in `response/charts.py` (every value axis includes zero).
- Fix: "reformat that" re-running the question. Not started (item 4).

## Decisions and gotchas
- **Commands, from the repo root:**
  - `poetry -C . run pytest -q`
  - `poetry -C . run ruff check src tests`
  - `poetry -C . run python -m slackbot.v2.analysis_engine.verified` checks all verified SQL against the database (doesn't count toward the 12).
  - `poetry -C . run python -m slackbot.v2.practice hello 13 12 10 8 11 1 2 9` warms up, asks, and prints seconds per stage. Each call counts toward the 12 when it reaches the router or engine.
  - `.scratch/check_sql.py "$PWD/.env" "<sql>" …` runs read-only SQL directly.
  - Never open `.env`; code loads it with python-dotenv.
- **Pipe test output with `set -o pipefail`.** `pytest … | tail -1 && git commit` committed a failing state once (`bbd7d1b`, fixed in `a53e98b`).
- **Ruff here enables BLE001, RUF100, RUF012, TRY004, and I001 (import order), but not E402.** Catch-all excepts carry `# noqa: BLE001 - <reason>`.
- **The offline safety net** (`tests/v2/conftest.py`): an autouse fixture blocks `litellm.completion`, `pandasai_litellm.litellm.completion`, `env.load`, `env.load_engine_env`, and the real engine process (`process.ENGINE`). A test that needs one patches it again, or keeps its own reference, as `test_env.py` does.
- **PandasAI quirks:**
  - `pai.config.set()` replaces the whole config, so set the LLM and `max_retries` in one call (`pandasai_agent.configure`).
  - Its first chat costs about 0.3 s of setup, which warm-up absorbs with an offline chat (`_prime`).
  - `ChartResponse.__str__` opens an image viewer: never `str()` it.
  - Its LiteLLM wrapper sends only one user message, with no temperature.
  - It re-counted every table on every question until `PooledSqlLoader` cached the counts.
- **Never call `logging.basicConfig` in the bot.** PandasAI's own `basicConfig` then no-ops and `pandasai.log` stops being written. The bot logs through the `slackbot` logger only.
- **Bolt** falls back to v1's `SLACK_SIGNING_SECRET` unless `signing_secret=""` is passed.
- **Thread state rides on each answer as Slack message metadata** (`r2v2_answer`, flat strings), and is rebuilt with `conversations.replies(include_all_metadata=True)`. A chart answer sent with `files_upload_v2` can't carry metadata, so its state lives in memory only.
- **The rate limit applies in the Slack app, not in `answer()`,** so the owner's eval isn't throttled.
- **Speed (round 2):** rule replies take under 0.1 ms, the router 0.7 to 1.4 s, and the engine 2.5 to 4.3 s. Most of the engine time is gpt-4.1-mini writing about 170 tokens of code; the prompt is about 3,700 tokens and mostly cached. Verified matches skip PandasAI entirely. The opening-sentence call adds about 0.7 s.
- **Data facts:** the data ends 2026-09-24, so August 2026 is the last complete month and September 2026 has 24 days. Sessions has 4.3 million rows; users 31,165; paid churn was 4.02% in April 2026 and 4.36% in May 2026.
- **Round 2 replies, the "before" for the report:**
  - Q2: `*$91,632*` + `_revenue · March 2026_`
  - Q8: `*4.02%*` + `_churn_rate · April 2026 · paid plans_`
  - Q9: `*Monthly revenue, 2025*` + `_revenue · each month of 2025_`, with the chart as a separate message and the axis starting near \$40,000.

## Sessions
- 2026-12-09 to 2026-12-10, Claude Opus 5.5: rounds 1 and 2 (see `BUILD_NOTES.md`).
- 2026-12-10 10:15 to 10:23 ET, Claude Opus 5.5 (xhigh): started round 3. Added 19 verified questions checked against the database (19 of 19 match) and the engine's env loader that drops Slack variables, and drafted the round 3 engine tests (in `.scratch/`). Paused on the owner's request before writing the engine code; no real `answer()` calls used.
- 2026-12-10 10:25 ET, Claude Fable 5.2: took over round 3 at step 1 (engine API). The repo matched this log: clean tree, 225 tests passing, ruff clean.
