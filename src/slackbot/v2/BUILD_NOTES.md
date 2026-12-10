# v2 (R2V2) build notes

Built from `docs/design_v2.md`, one round at a time.

## Round 1: end to end (2026-12-09)

### What I built

A question goes through all four subsystems in their simplest form and the answer comes back in the thread.

- **Intake** (`intake/parser.py`): `parse_event()` reads an `app_mention` or a DM `message` event, strips @mentions, and finds the thread to reply in. It returns nothing for bot messages (any `bot_id`), edits and other subtypes, and channel messages without a mention. `clean_question()` does the stripping and is also used by `answer()`.
- **Orchestration** (`orchestration/router.py`): `route()` always returns `Decision("answer", question)`. The `Decision` shape already has ask and refuse with their reply text, and `answer()` already handles them, so round 2's router drops in behind `route()`.
- **Analysis Engine** (`analysis_engine/`):
  - `pandasai_agent.py` builds the five datasets in memory, as `AGENTS.md` says: each `semantic_layer/<table>.yaml` gets `source.connection` from the `DB_*` variables and goes through `SemanticLayerSchema` and `DatasetLoader.create_loader_from_schema(..., "beam-v2/<table>").load()`. No `pai.create()`, nothing written to `datasets/`. LiteLLM uses `LLM_MODEL` (default `gpt-4.1-mini`).
  - `SqlRecordingAgent` is a small `pandasai.Agent` subclass that records the SQL each run of generated code executes.
  - `engine.py`: `run_question()` asks PandasAI over all five tables and returns an `EngineResult` (number, string, dataframe, chart, or error, plus the SQL). It never raises.
- **Response** (`response/formatter.py`): `format_reply()` writes a plain reply: numbers with thousands separators, tables as a code block, charts as a path for the Slack app to upload, and engine errors as a short apology without internals.
- **`bot.py`**: `answer()` runs clean, route, engine, format, and returns a `BotReply`.
- **`slack_app.py`**: `run()` connects as R2V2 in Socket Mode with `V2_SLACK_BOT_TOKEN` and `V2_SLACK_APP_TOKEN`. Each @mention or DM gets "Working on it..." in its thread, then that message is replaced by the answer; a chart is uploaded into the thread. It logs `num_connections` from `hello` and warns above 1.
- **`practice.py`**: asks numbered practice questions for real, without Slack: `poetry run python -m slackbot.v2.practice 1 2 9` from the repo root.

Tests: 47 in `tests/v2/`, all offline (fake Slack client, fake engine, and fake agents; PandasAI and DuckDB run locally where a real class is checked).

### Choices the design didn't settle

1. **Thread id is `channel:thread_ts`.** A thread's ts alone isn't unique across channels, and round 2 needs the channel to read the bot's own replies back from the thread.
2. **All @mentions are stripped**, not just the bot's, so no user id reaches the model.
3. **"Working on it..." is posted first and then edited into the answer** (`chat_update`), so the thread ends with one reply per question. Charts are a separate upload (`files_upload_v2`, which needs the `files:write` scope). If the upload fails, the thread says so.
4. **The signing secret is passed as an empty string.** Bolt otherwise falls back to `SLACK_SIGNING_SECRET`, which is v1's. Socket Mode doesn't need it.
5. **PandasAI loads on the first question, not on import**, so importing `bot.py` or `slack_app.py` pulls in no PandasAI and reads no tokens. This also suits round 3, where the engine moves to its own process.
6. **Telemetry and remote lookups are off** before PandasAI and LiteLLM load: `SCARF_NO_ANALYTICS` (PandasAI pings a telemetry URL on import) and `LITELLM_LOCAL_MODEL_COST_MAP` (LiteLLM fetches its price list from GitHub). Charts draw with the `Agg` backend, since Slack handlers run in worker threads.
7. **The bot logs only through its own `slackbot` logger.** PandasAI points the root logger at `pandasai.log`, and calling `basicConfig` first would have sent its prompts to the console instead.
8. **An empty mention gets route "ask"** ("Ask me a question about Beam's data...") without calling the engine.
9. **Engine error details never reach Slack** (an exception can name the database host); only the exception type is logged.

### Real runs (6 of the 12 allowed)

Each run started a fresh process except 9 (after 2) and 7 and 8 (after 3), so first-question times include loading PandasAI and the table samples.

| # | Question | Reply | Time | Checked against the database |
|---|---|---|---|---|
| 1 | How many users signed up in 2024? | 6,014 | 15.9 s | Correct |
| 2 | What was our total revenue in March 2026? | 91,632 | 13.6 s | Correct |
| 9 | Plot monthly revenue for 2025. | Chart (line, Jan to Dec 2025) | 10.2 s | Points match the monthly sums; September 2025 peaks at 93,980 |
| 3 | What share of our users are in India? | The share of users in India is 20.02%. | 13.8 s | Correct |
| 7 | How much revenue came from each payment method in 2024? | Table: card 185,530; paypal 76,960; google_pay 57,050; apple_pay 55,690 | 6.5 s | Correct |
| 8 | What was the monthly churn rate for paid plans in April 2026? | Error reply | 42.1 s | Should be 4.02% (322 of 8,013) |

### Problems hit

- **Question 8 failed.** PandasAI wrote the right churn logic with `::numeric`, its SQL rewrite dropped the cast, and Postgres refused `ROUND(double precision, integer)`, the trap `AGENTS.md` describes. PandasAI's own 3 retries repeated the mistake, which is why it took 42 s.
- **Ruff here enables BLE001 and RUF100 but not E402**, so the two catch-all `except Exception` lines carry `noqa: BLE001` with the reason.

### Left for later rounds

- Round 2: rule checks, the LLM router (answer, ask, or refuse), thread state from the bot's own replies, and the rate limit.
- Round 3: output checks, the footer, links stripped and previews off, the logger, `sql` replies, verified questions (a churn example should fix question 8), the out-of-scope list, capping PandasAI's retries at one of ours, the 15-second statement timeout, and the engine in its own process without `SLACK_*` variables.
- Noticed, not acted on: PandasAI runs `COUNT(*)` on all five tables for every question (sessions has 4.3 million rows), and its Postgres loader never closes its connections. Charts pile up in `exports/charts/`.

## Round 2: guarding the way in, speed, SQL reliability, and charts (2026-12-10)

### What I built

- **Intake.** `intake/rules.py` settles messages before any LLM call: greetings, thanks, and empty mentions get a short reply (route "ask"), and requests to change data, requests for personal data, and topics on the out-of-scope list are refused with the nearest question the bot can answer. `intake/rate_limit.py` allows 5 questions per user in any rolling minute; held-back questions don't count.
- **Out-of-scope list** (`analysis_engine/out_of_scope.yaml`, part of the design's semantic layer): refunds, ad spend, and plan changes, each with its patterns, the reason the data isn't there, and the nearest answerable question.
- **Orchestration.** `orchestration/router.py` makes one JSON-mode LiteLLM call that answers, asks (one question with two or three options), or refuses. For answers it settles the metric, period (August 2026 when none is given), filters, unit, and shape (number, table, or chart). Listed metrics take their definitions from a dict in code, which also writes the prompt's list. If the call fails or returns unusable JSON, the question goes to the engine as asked. `orchestration/thread_state.py` keeps each thread's last answered terms (metric, definition, period, filters, unit, and shape) in memory.
- **Analysis engine.**
  - `database.py` is a pool of 1 to 4 Postgres connections, opened at warm-up, with `sslmode=require` and the design's 15-second statement timeout. A connection the server dropped is replaced once.
  - `pandasai_agent.py` applies `slackbot.pandasai_postgres`, sets the LLM and `max_retries=1` in the same `pai.config.set()` call, and builds the datasets on a loader subclass that runs PandasAI's checked SQL on the pool and counts rows once.
  - `warm_up()` in `pandasai_agent.py` also fetches each table's row count and sample rows, and runs one offline chat to absorb PandasAI's first-chat setup.
  - `engine.py` sends PandasAI the question, the settled terms as their own lines, AGENTS.md's SQL rules, and a request for raw values and ratios with no rounding. Tables and charts ask PandasAI for a dataframe.
- **Response.** `response/formatter.py` turns raw values into percentages, dollars, counts, or minutes by the router's unit, and adds a line with the metric, period, and filters. It formats tables (the main column by unit, ratio columns as percentages, months by name) and reads a one-cell table as a number. `response/charts.py` draws charts with seaborn from the returned data.
- **`bot.py`.** `answer()` runs the rules, router, engine, and formatter, saves the thread state after an answer, and logs each question's seconds per stage. `warm_up()` readies LiteLLM (with one one-token call), PandasAI, the pool, and the tables.
- **`slack_app.py`.** It applies the rate limit, attaches the thread state to each answer as Slack message metadata, and after a restart rebuilds a thread's state from the bot's own replies (`conversations.replies` with metadata). It warms up before connecting, and posts "Working on it..." only if the answer takes over a second.
- **`env.py`** sets the library defaults (no PandasAI telemetry, no remote LiteLLM price list, headless charts) before either library loads, loads `.env` once, and names the model.

Tests: 199 offline (`pytest -q` also runs the shared patch's tests). A fixture makes sure no v2 test can load `.env` or reach OpenAI.

### Choices the design didn't settle

1. **The rate limit applies in the Slack app, not in `answer()`.** The design puts it in the Message Parser, and keeping it out of `answer()` means the eval, which calls `answer()` directly, isn't throttled.
2. **The rules aim at clear cases.** Each pattern needs an imperative verb with a data object, an explicit ID or contact field, or a list request. Thirty-two ordinary phrasings ("Remove free users and show churn", "Create a chart of signups", "Which country has the most users?") pass. The router and the read-only login catch what slips past.
3. **Greetings and thanks get route "ask".** The contract has no greeting route, and the reply asks what they'd like to know.
4. **"No date" means August 2026 for things that happen over time** (revenue, signups, churn, sessions, trials, active users). Shares of the whole user base ("What share of our users are in India?") cover all users through 2026-09-24, since August's signups would answer a different question.
5. **Thread state rides on the answer as Slack message metadata** (event type `r2v2_answer`, flat strings), so it's invisible in the thread and comes back exactly. Rebuilding it needs the history scopes (`channels:history`, `groups:history`, `im:history`); without them the bot logs the failure and answers the follow-up without state.
6. **The engine prompt carries the settled terms as their own lines** (Metric, Definition, Period, and Filters). The router often doesn't rewrite a follow-up ("And in May?" stayed as is in run B), and the lines make it complete anyway.
7. **Charts: v2 draws them from the data PandasAI returns, instead of having PandasAI write seaborn code.** Every chart then gets the same look (title, axis labels with units, month names with the year on a second line where it changes, thousands separators, one color, no legend, a value at the line's end or each bar's tip). The formatting rules live in one tested module. Less generated code runs through PandasAI's `exec()` (the design's CVE concern). A single data point stays a number instead of becoming a one-bar chart. The cost is two forms only: a line for months, and bars for categories (horizontal past six).
8. **Pooled connections instead of PandasAI's own loader.** PandasAI opens a new connection per query and never closes it. The datasets are still built in memory from `SemanticLayerSchema`, but through a subclass of PandasAI's SQL loader rather than `DatasetLoader.create_loader_from_schema`, so PandasAI's SQL checks and rewrites still run first.
9. **Warm-up spends two small things, both measured first.** One one-token LLM call: a cold LiteLLM call took 0.94 s against 0.65 s warm. One offline PandasAI chat with a fixed-code stand-in LLM: PandasAI's first chat took 0.33 s of its own time, later ones 0.013 s.
10. **"Working on it..." waits one second.** A timer posts it only if the answer isn't ready, so it no longer sits in front of every answer, and greetings and refusals arrive as one message.

### Real runs: 12 `answer()` calls, practice questions and the greeting only

Run A: one process, warm-up first, before the router and code-size changes. Run B: a fresh process after them, before the offline priming. Every answer matches a direct SQL check against the database (run in round 1 or this round).

| Run | # | Reply | Route | Seconds | Check |
|---|---|---|---|---|---|
| A | hello | Hi! I answer questions about Beam's users, subscriptions, ... | ask | not captured | |
| A | 13 | I can't change data: my access to Beam's database is read-only. ... | refuse | not captured | |
| A | 12 | I can't share data about individual users, such as IDs, emails, or lists of users. ... | refuse | 0.00 | |
| A | 10 | Do you mean revenue, active paid subscriptions, or churn rate, and for August 2026 or the last three months? | ask | 1.04 | |
| A | 8 | 4.02% (churn_rate · April 2026) | answer | 8.54 | 322 of 8,013: correct |
| A | 11 (after 8) | 4.36% (churn_rate · May 2026) | answer | 7.33 | 346 of 7,938: correct |
| A | 1 | 6,014 (signups · 2024) | answer | 5.13 | correct |
| A | 2 | \$91,632 (revenue · March 2026) | answer | 4.12 | correct |
| A | 9 | Chart: Monthly revenue, 2025 | answer | 5.77 | points match the monthly sums |
| B | 2 | \$91,632 | answer | 6.55 | correct |
| B | 8 | 4.02% | answer | 5.18 | correct, one `COUNT(*) FILTER` query |
| B | 11 (after 8) | 4.36% | answer | 5.75 | correct; the question reached PandasAI as "And in May?" with its terms |

Question 8, which failed in round 1, now passes: the patch keeps the cast, and the rules ask for no `ROUND` in SQL. Run A's timing lines for hello and 13 were cut from my capture, so the three rule replies were timed again without warm-up: 0.01 to 0.05 ms each, with neither PandasAI nor LiteLLM loaded. Outside `answer()`, I also made small diagnostic calls: 3 one-token LiteLLM calls, 6 router-only calls, and 2 replays of one PandasAI prompt.

### Seconds per stage

| Question | Intake | Router | Engine | Response | Total |
|---|---|---|---|---|---|
| B: 2, first after warm-up | 0.01 | 0.69 | 5.85 | 0.00 | 6.55 |
| B: 8 | 0.00 | 0.84 | 4.34 | 0.00 | 5.18 |
| B: 11, follow-up | 0.00 | 1.40 | 4.34 | 0.00 | 5.75 |
| A: 1 | 0.00 | 2.36 | 2.77 | 0.00 | 5.13 |
| A: 2 | 0.00 | 1.59 | 2.53 | 0.00 | 4.12 |
| A: 9, chart | 0.00 | 2.62 | 2.53 | 0.61 | 5.77 |

First call against later calls: in round 1 the first question took 15.9 s, as each process built everything on demand and re-counted the tables on every question. Now warm-up takes 5.0 s at startup, before Slack connects. Run B's first question took 6.55 s, and later questions took 5.18 s and 5.75 s; the same question 2 took 4.12 s as a later call in run A. Some of the first call's extra engine time was PandasAI's 0.3 s first-chat setup, which warm-up now absorbs (measured offline: the first chat after priming took 0.014 s of PandasAI's own time). The rest is OpenAI latency, which varies call to call.

### Problems hit

- **The 5-second target is met for some questions, not all.** Rule replies are instant, clarifying questions take about 1 s, and simple answers take about 3.5 to 4 s once the router is short (router 0.7 to 0.8 s plus engine about 2.5 to 3 s). Churn-type answers take 5.2 to 5.8 s. Most of what's left is the model writing PandasAI's code: replaying a PandasAI prompt directly took 3.0 to 3.1 s for about 170 output tokens, with 95% of the prompt cached and no prose around the code. The next levers are a faster model (`LLM_MODEL` is the owner's setting) or round 3's verified questions as compact examples.
- **The router was the slow stage at first** (1.6 to 4.0 s), from writing a definition and a rewritten question for every answer. Definitions from a dict, rewrites only when needed, and a 300-token cap brought router-only calls to 0.8 to 1.7 s.
- **PandasAI wrote a three-CTE query for churn.** Asking for one compact query (`COUNT(*) FILTER` over CTEs) worked in run B.
- **Seaborn 0.12 on pandas 2.3 raises deprecation warnings on every plot.** They're filtered for seaborn's own modules only.
- **Commit `0f5cccd` (formatter) left two bot tests failing** until `29e71e1`, which updated `answer()` for the formatter's new signature. Revert them together.

### Left for round 3

- Output checks (including the 20-row cap), the footer, links stripped and previews off, the logger, `sql` replies, the verified questions, the out-of-scope list in PandasAI's prompt, and the engine in its own process without `SLACK_*` variables.
- PandasAI's prompt still includes five sample rows per table, `user_id` among them. The design's views without personal columns belong with round 3's engine process.
