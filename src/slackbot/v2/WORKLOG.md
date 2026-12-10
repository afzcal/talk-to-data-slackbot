# v2 build work log
Every builder session keeps this file current: update "Now" and the round checklist after each step, and commit the file with that step's code. Add one line to "Sessions" when you start and when you stop. If a session is cut off, the next one continues from here.

## Now
- Round: 3 of 3 (started 2026-12-10 10:15 ET)
- Real answer() calls used this round: 11 of 12. Batch 1: questions 8, 11, "can you reformat that" and "sql" in question 8's thread (neither reaches OpenAI or the database, counted anyway), and 2. Batch 2: 9, 5, 7, and 10. Batch 3: 5 again (after a fix) and 6. Outputs: `.scratch/real_run_r3_batch1.txt` to `batch3.txt`. One call is left, planned for question 2 with the final code. A dry run of all 19 verified questions with no OpenAI call (`.scratch/dry_run.py`) doesn't count.
- Last commit: see `git log`; this file is committed with each step.
- Uncommitted changes: none expected. `.scratch/` (outside git) holds probes only; the engine test draft is now `tests/v2/test_engine.py`.
- In progress: step 9, real runs and the wrap-up.
- Next steps, in order:
  1. **Engine API. Done.** `EngineRequest` has `verified_id`, `feedback`, `period_start`, and `period_end`; `EngineResult` has `source`, `retries`, `tokens`, and `prompt`. `engine.run_here()` runs a verified id's SQL directly (`pandasai_agent.run_sql`) and everything else through PandasAI with `MAX_RETRIES = 0`. Errors come back as one scrubbed line (`short_error`, `_scrub`), Postgres NUMERIC values as floats, and `to_dict` / `from_dict` (plus the request pair) carry results between processes. `engine.run_question()` still calls `run_here()` in-process until step 2.
  2. **Engine in its own process. Done.** `analysis_engine/process.py` (`EngineProcess`: one child, one lock, a 45-second reply timeout, restart after a death or a hang, stopped at exit) and `analysis_engine/server.py` (the child loop; drops Slack variables, keeps stdout for the protocol). `engine.run_question()` and `engine.warm_up()` call the child; the child calls `engine.run_here()` and `engine.warm_up_here()`. Smoke-tested for real with verified SQL only (`.scratch/smoke_engine_process.py`): warm-up 4.2 s, about 0.1 s per verified query.
  3. **Router. Done.** `orchestration/router.py`: loose parsing (`_parse`, `_action`, `_filters`: no more ValueError), `METRICS` with plain labels and definitions (12 listed), the period in words with `period_start` / `period_end`, `verified_id` (the prompt lists the 19 ids), `pending` (the bot's own clarifying question), tokens, and a fourth action, `reformat` with a `layout` (table, list, chart, or any) for requests the rules in step 5 miss. A failed router falls back to the question as asked plus the thread's metric, definition, and filters. The engine now always asks PandasAI for a dataframe with named columns, and for "which" questions one row per candidate, so an answer can name what was asked even without the router's terms.
  4. **Thread memory. Done.** `orchestration/thread_state.py`: `ThreadState` has `label` and `sql` (capped at 2,500 characters; both ride in the Slack metadata, neither goes into the router prompt). `ThreadStore` is a bounded per-thread store with four shared instances: `STORE` (states), `ANSWERS` (`LastAnswer`: result, decision, sentence, and layout, 200 threads), `PENDING` (the bot's clarifying question), and `REPLIED` (True or False per thread). `tests/v2/conftest.py` empties them for each test.
  5. **Rules. Done.** `intake/rules.py`: `thread_request(text)` returns `("sql", None)`, `("reformat", layout)`, or None. It matches only when every word of a short message is in a small vocabulary, so "Show revenue by plan as a table" stays a question. `check()` lets these through ("change it to a table" used to be refused as a data change); `bot.answer` serves them in step 7.
  6. **Response:**
     - **Done:** `response/checks.py` (not empty; a rate or share between 0 and 1 when the unit is percent; the SQL contains `period_start`; no ID or contact columns; `checks.feedback()` is the text for the retry).
     - **Done:** `response/dates.py` (months and days written out, `split_partial_month()` and its note) and `response/charts.py` (the value axis always includes zero; daily series get day labels). The formatter still has to call `split_partial_month()` before drawing.
     - **Done:** `llm.py` (the bot's own LiteLLM calls) and `response/sentence.py` (`write()` returns an `Opening`; the model's sentence is dropped for the plain `fallback()` when it has a number that wasn't in what it was given, a code-style name, or is empty or too long).
     - **Done:** `response/formatter.py` rewritten: `present()` lays a result out (readable headers, a unit per column, months written out, the partial month marked or split off for charts) and `compose()` writes sentence, body (plain, table, list, or chart with its numbers), note, and the two-line footer. `strip_links()` also removes Slack pings. `failure_reply()` says limit, outage, or neither, with next steps.
     - **Done:** `response/logger.py`: one JSON line per question in `logs/v2_questions.jsonl` (tests write to a temporary folder).
  7. **`bot.answer`. Done.** Rules, then thread requests (`sql`, reformat) from memory, then router (with the pending clarifying question), then `_ask_engine()` (one retry with the error or the failed checks fed back, `verified_id` dropped, no retry after a limit), then present, sentence, compose, thread state, and last answer. Every reply goes through `_Stages.finish()`, which writes the console line and the question log.
  8. **Parser and `slack_app`. Done.** `parse_event` marks a channel thread reply without any mention as `unmentioned`, and drops channel `message` events that mention anyone (the bot's own mentions arrive as `app_mention`; DMs never do, per Slack's docs). `handle_event` answers an unmentioned reply only when `thread_state.REPLIED` says the bot replied in that thread; when it doesn't know, `_read_thread` asks `conversations.replies` once, remembers yes or no, and rebuilds the state. A chart goes out as one `files_upload_v2` with the reply text as `initial_comment`, and the working message is deleted. Posts carry `unfurl_links=False` and `unfurl_media=False` (`chat.update` has no such arguments). If Slack refuses an answer's metadata, it's sent again without.
  9. **Wrap-up (in progress):**
     - Real runs: batches 1 to 3 done (11 calls). Fixes they led to, all committed: `verified.match` for rewritten follow-ups; `pretty_sql` leaves multi-line SQL alone; the sentence prompt doesn't get the definition; the rate check no longer reads counts as rates (question 5 had failed on it); a verified match supplies its own metric and period; router hints keep "which device has most users" on signups and groupings out of the filters.
     - Found by probing, fixed: PandasAI and LiteLLM each load the whole `.env` when imported, which put 6 Slack variables back into the engine process. The engine drops them after its libraries load and before every request; the real child reports 0 after warm-up (`.scratch/probe_real_child_env.py`).
     - A monthly chart that already stops at August 2026 gets the last-complete-month note too.
     - Next: the last real call (question 2), then `BUILD_NOTES.md` round 3 (with the before and after replies; round 2's are below) and the report.

## Round 3 checklist
- 1, design: verified questions (15 or more, each checked against the database). **Done**: `bbd7d1b` (19 pairs, 19 of 19 match, offline rule and safety tests) and `a53e98b`. They're wired into the engine (direct path and prompt examples). The router sets `verified_id`; `bot.answer` passes it on in step 7.
- 1, design: out-of-scope list in the engine. **Done**: the topics and reasons go into every PandasAI prompt (`engine.build_prompt`).
- 1, design: analysis engine in its own process, with no Slack tokens. **Done** (`process.py`, `server.py`; `tests/v2/test_process.py` checks the child's environment has no Slack variable).
- 1, design: output checks. **Done** (`response/checks.py`, run in `bot._ask_engine`; the 20-row cap and link stripping are in the formatter).
- 1, design: footer. **Done** (`formatter.footer`): definition, period, and filters on one italic line; data date, source, and the `sql` hint on the next.
- 1, design: logger. **Done** (`response/logger.py`, written from `bot._Stages.finish`).
- 1, design: `sql` replies. **Done** (`rules.thread_request`, `bot._show_sql`; after a restart the SQL comes from the thread state's metadata).
- 2, answer format (an opening sentence that answers every part, value with unit, plain definition and period line, sentence then readable table). **Done** offline; not yet seen with the real model (step 9).
- 3, charts (zero axis for amounts, numbers in the same message, through the last complete month with the days-of-data note). **Done**: the reply text carries the numbers and the note, and the Slack app sends text and image as one message.
- 4, reshaping the last answer without re-running. **Done** (`bot._reformat`: rules first, the router's `reformat` action second; "any" cycles plain or table to list, list or chart to table).
- 5, thread follow-ups without a mention. **Done** offline (fake Slack client); the owner tests it in Slack.
- Fix: router ValueError and a fallback that names what was asked. **Done** (loose parsing; named columns from the engine; `sentence.fallback` names the question when the router gave no terms).
- Fix: log why each retry happens. **Done**: PandasAI's regenerations (`retry_reasons`) and the bot's own retry ("Retrying the engine once: ...") go to the console and to `retries` in the question log.
- Fix: code-style captions ("churn_rate · April 2026 · paid plans"). **Done** (the footer uses the plain definition; the sentence guard rejects code-style names).
- Fix: chart value axis starting near the data instead of zero. **Done** in `response/charts.py` (every value axis includes zero).
- Fix: "reformat that" re-running the question. **Done** (item 4).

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
- **PandasAI and LiteLLM load the whole `.env` on import** (`pandasai/helpers/session.py`, `litellm/_process_defaults.py`), Slack tokens included, in any process that imports them: the engine child and the pytest process. The engine drops Slack variables again (`env.drop_slack_variables`); tests that count them start from the `no_slack` fixture.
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
