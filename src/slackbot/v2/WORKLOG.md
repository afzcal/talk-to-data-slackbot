# v2 build work log
Every builder session keeps this file current: update "Now" and the round checklist after each step, and commit the file with that step's code. Add one line to "Sessions" when you start and when you stop. If a session is cut off, the next one continues from here.

## Now
- Round: 3 of 3 (started 2026-12-10 10:15 ET)
- Real answer() calls used this round: 0 of 12. The verified-question check ran its SQL directly, which doesn't count.
- Last commit: `ffadbaa` Add v2 work log for the round 3 hand-off
- Uncommitted changes: none in the repo. One draft sits outside git: `.scratch/test_engine_round3_draft.py`, a full rewrite of `tests/v2/test_engine.py` for the round 3 engine API (step 1 below). It fails until that API exists, so it isn't in `tests/`. `.scratch/` is in `.git/info/exclude`.
- In progress: step 1, the engine's round 3 API. Tests were drafted; no engine code was written yet.
- Next steps, in order:
  1. **Engine API.** Implement it in `analysis_engine/engine.py` and `analysis_engine/pandasai_agent.py`, then move the draft back to `tests/v2/test_engine.py` and make it pass:
     - `EngineRequest` gains `verified_id` and `feedback`.
     - `EngineResult` gains `source` ("verified query" or "AI-written SQL"), `retries` (a tuple of reasons), `tokens`, and `prompt`.
     - `build_prompt` adds up to two verified examples for the metric (`verified.examples_for`), the out-of-scope topics, and "A previous attempt failed: …" when `feedback` is set.
     - `run_here(request)` does the in-process work: a valid `verified_id` runs its SQL through `pandasai_agent.run_sql` with no PandasAI; anything else goes through PandasAI. It never raises.
     - `to_dict` / `from_dict` serialize a result; dataframes go as `to_json(orient="table")` so dates survive.
     - In `pandasai_agent`: `MAX_RETRIES = 0`, because our single retry replaces PandasAI's (the design says they mustn't stack). Add a counting LiteLLM subclass and `take_usage()`, which returns (tokens, prompts sent) and resets. `SqlRecordingAgent` records reasons in `retry_reasons` by overriding `_regenerate_code_after_error`, and logs them. `run_sql(sql)` runs on the pool. `_ready()` calls `env.load_engine_env()` instead of `env.load()`.
  2. **Engine in its own process.** `analysis_engine/process.py` is the client: `subprocess.Popen([sys.executable, "-m", "slackbot.v2.analysis_engine.server"], env=env.engine_environment(os.environ), cwd=<repo root>)`, sending one JSON line per request with a per-request timeout, restarting the child if it dies or hangs, and one lock. `analysis_engine/server.py` is the child loop with ops `warm_up` and `run`. Its first lines keep stdout for the protocol: `out = os.fdopen(os.dup(1), "w", buffering=1); os.dup2(2, 1)`, so library prints go to stderr. Then `engine.run_question()` calls the child, and `engine.warm_up()` starts and warms it. Test with a fake child (`sys.executable -c <script>`), offline.
  3. **Router** (`orchestration/router.py`):
     - Parse robustly: take the first `{…}` from the reply, lowercase the action, and coerce filters given as a string. A ValueError on an unknown action caused a bare-number fallback in the owner's test.
     - Rewrite the definitions in `DEFINITIONS` in plain words, with no column names.
     - Return the period in words, plus `period_start` and `period_end` (ISO dates, end exclusive) for the period check.
     - Add `verified_id` when the question matches a verified question exactly (list the ids and questions in the prompt).
     - Put the bot's pending clarifying question in the prompt next to `thread_state`.
     - Return token counts.
  4. **Thread memory** (`orchestration/thread_state.py`): the last result per thread in memory (`EngineResult`, `Decision`, opening sentence), for reformat and `sql` replies. Add `sql` to `ThreadState` and its metadata, capped at about 2,500 characters. Keep pending asks and the set of threads the bot has replied in (a bounded LRU).
  5. **Rules** (`intake/rules.py`): detect a bare "sql" or "show me the sql/query" (reply with the last SQL), and reformat requests ("reformat that", "more readable", "as a table", "as a list", "as a chart"). Neither calls the router or engine.
  6. **Response:**
     - `response/checks.py`: not empty; rates between 0 and 1; the SQL contains `period_start`; no ID, email, or phone columns.
     - `response/sentence.py`: one LLM call that writes the opening sentence from the question, the terms, and the already-formatted values, with a plain fallback that names what was asked.
     - Formatter rewrite: sentence, then a table with readable headers (at most 20 rows, "showing 20 of N"), then one plain footer line (definition, period, data through 24 September 2026, source, and a "reply sql" hint). Strip links, and set `unfurl_links` and `unfurl_media` to False when posting. Failure messages say whether a limit or an outage was hit and give two or three next steps.
     - Charts: start the value axis at zero for amounts (usd, count, minutes). Drop September 2026 and add "Through August 2026, the last complete month. September 2026 has 24 days of data so far, so it isn't plotted."
     - `response/logger.py`: JSON lines in `logs/v2_questions.jsonl` with question, route, checks, SQL, answer, rows, tokens, seconds per stage, retry reasons, and the prompt PandasAI sent.
  7. **`bot.answer`**: rules, then router, then engine. On an error or a failed check, run the engine once more with `feedback`; if that fails too, send a failure reply. Then the formatter, the logger, and thread memory.
  8. **Parser and `slack_app`:**
     - Accept channel thread replies without a mention only in threads the bot has replied in (check `conversations.replies` after a restart, and cache both yes and no).
     - Ignore `message` events that mention the bot (they also arrive as `app_mention`).
     - Send a chart answer as one message: `files_upload_v2(initial_comment=<text with the numbers>)`, then delete the "Working on it..." placeholder.
  9. **Wrap-up:** up to 12 real `answer()` calls on practice questions; the before and after replies (round 2's are below); `BUILD_NOTES.md` round 3; report.

## Round 3 checklist
- 1, design: verified questions (15 or more, each checked against the database). **Done**: `bbd7d1b` (19 pairs, 19 of 19 match, offline rule and safety tests) and `a53e98b`. Wiring them into the engine (direct path and examples) is **in progress** (step 1).
- 1, design: out-of-scope list in the engine. **In progress** (draft test only); the list itself exists (`analysis_engine/out_of_scope.yaml`, round 2).
- 1, design: analysis engine in its own process, with no Slack tokens. **In progress**: `env.load_engine_env()` and `env.engine_environment()` are done in `bbd7d1b`; the process client and server are not started.
- 1, design: output checks. Not started.
- 1, design: footer. Not started.
- 1, design: logger. Not started.
- 1, design: `sql` replies. Not started.
- 2, answer format (an opening sentence that answers every part, value with unit, plain definition and period line, sentence then readable table). Not started.
- 3, charts (zero axis for amounts, numbers in the same message, through the last complete month with the days-of-data note). Not started.
- 4, reshaping the last answer without re-running. Not started.
- 5, thread follow-ups without a mention. Not started.
- Fix: router ValueError and a fallback that names what was asked. Not started.
- Fix: log why each retry happens. **In progress** (draft test for `retry_reasons`).
- Fix: code-style captions ("churn_rate · April 2026 · paid plans"). Not started (part of item 2).
- Fix: chart value axis starting near the data instead of zero. Not started (part of item 3).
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
- **The offline safety net** (`tests/v2/conftest.py`): an autouse fixture blocks `litellm.completion`, `pandasai_litellm.litellm.completion`, `env.load`, and `env.load_engine_env`. A test that needs one patches it again, or keeps its own reference, as `test_env.py` does.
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
