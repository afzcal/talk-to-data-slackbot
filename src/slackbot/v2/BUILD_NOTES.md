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

## Round 3: the rest of the design, and replies that read like answers (2026-12-10)

Two sessions built this round: Claude Opus 5.5 started it (the verified questions and the engine's env loader), and Claude Fable 5.2 did the rest from `WORKLOG.md`.

### What I built

- **Verified questions** (`analysis_engine/verified.yaml`, `verified.py`): 19 question and SQL pairs, each checked against the database (`python -m slackbot.v2.analysis_engine.verified`: 19 of 19 match). A question the router matches to one runs that SQL directly, with no PandasAI. Other questions get up to two verified examples for their metric in PandasAI's prompt.
- **Engine in its own process** (`analysis_engine/process.py`, `server.py`): the bot starts the engine as a child with no Slack variable in its environment and talks to it over pipes, one JSON line each way. A child that dies or doesn't answer in 45 seconds is stopped and replaced. PandasAI and LiteLLM each load the whole `.env` when imported, so the engine also drops Slack variables after its libraries load and before every request.
- **Engine API** (`engine.py`, `pandasai_agent.py`): PandasAI's own retries are off; results carry their source ("verified query" or "AI-written SQL"), tokens, the prompt sent, and retry reasons. PandasAI always returns a dataframe with named columns. Its prompt lists what Beam's data doesn't cover. Errors leave the engine as one line with the database login scrubbed out.
- **Router** (`orchestration/router.py`): loose parsing that can't raise on an odd reply; 12 metrics with plain-word labels and definitions; the period in words with its start and end dates; the verified question a message matches; the bot's own pending clarifying question; and a fourth action, `reformat`.
- **Thread memory** (`orchestration/thread_state.py`): the last answer's data per thread (for reformatting), its SQL (also in the Slack metadata, for `sql` after a restart), the pending clarifying question, and which threads the bot has replied in.
- **Rules** (`intake/rules.py`): `thread_request()` spots "sql" and reformat requests ("reformat that", "make it more readable", "as a table", "as a list", "plot it") from fixed word lists.
- **Output checks** (`response/checks.py`): not empty, a rate or share between 0 and 100%, the SQL covers the period asked for, no ID or contact columns. A failed check or an engine error gets one retry with the reason and the SQL fed back; a second failure gets a reply that says limit, outage, or neither, with next steps.
- **Opening sentence** (`response/sentence.py`, `llm.py`): one short LLM call writes it from the question, the terms, and the already formatted values. A sentence with a number it wasn't given, or a code-style name, is replaced by a plain one built from the terms.
- **Formatter** (`response/formatter.py`, `dates.py`): the sentence, then a table with readable headers (20 rows at most), a list, or a chart with its numbers, then the footer: the definition, period, and filters on one line, and the data date, source, and `sql` hint on the next. Links and Slack pings are stripped from everything the bot posts.
- **Charts** (`response/charts.py`): every value axis includes zero. A monthly chart stops at August 2026 and says why September isn't plotted.
- **Logger** (`response/logger.py`): one JSON line per question in `logs/v2_questions.jsonl` (question, route, checks, SQL, answer, rows, tokens, seconds per stage, retry reasons, and PandasAI's prompt).
- **`bot.py`**: rules, thread requests from memory, router, engine with one retry, checks, sentence, formatter, log, thread memory.
- **`slack_app.py`, `intake/parser.py`**: a channel thread reply without a mention is answered only in a thread the bot has replied in (Slack is asked once per thread after a restart); `message` events that mention anyone are dropped; a chart goes out as one message with its text; link previews are off.

Tests: 423 in `tests/v2/`, all offline (`pytest -q` runs 432 with the shared tests).

### Choices the design didn't settle

1. **The opening sentence is a second small LLM call on the Response side.** It only sees values the formatter already wrote, and it's checked before use. Cost: 0.9 to 2.0 seconds per answer.
2. **The footer is two italic lines.** The owner asked for one short line with the definition and period; the design's data date, source, and `sql` hint go on a second line.
3. **A verified match is the router's call, or exact wording.** The router picks from the 19 ids in its prompt; a question that reads word for word like a verified one gets its id in code. The verified entry supplies the metric and, when missing, the period.
4. **One retry, ours.** PandasAI's retries are off. Our retry carries the error or the failed check plus the SQL, drops any verified id, and is skipped after a limit (a timeout).
5. **A result that fails its checks twice isn't shown.** The reply says why in plain words.
6. **The rate check looks at columns named like a rate, or a lone column of fractions.** Whole numbers elsewhere are counts, whatever unit the router guessed.
7. **Reformatting is served from memory.** Rules catch the clear requests with no LLM call; the router's `reformat` action catches the rest. Without a named layout it cycles: sentence or table to list, list or chart to table. After a restart the data is gone, and the bot says so.
8. **Any reply from the bot makes a thread its own**, including a clarifying question, so the answer to it needs no mention. A thread message that mentions someone else is left to them.
9. **Only the bot's own clarifying question goes back to the router**, not the asker's earlier message, in line with the design's rule on raw messages.
10. **A chart is one `files_upload_v2` with the reply as its comment.** An upload can't carry metadata, so a chart answer's thread state lives in memory only.
11. **Every value axis includes zero**, rates too.
12. **The database views without personal columns aren't built**: the login can't create views. The output check on ID and contact columns stands in.

### Real runs: 12 `answer()` calls

Three batches plus one last call, each in a fresh process with warm-up first (6.4 to 8.6 seconds). Every number matches the database check in `verified.yaml`.

| # | Question | Reply's first line | Route | Seconds |
|---|---|---|---|---|
| 1 | 8 | The monthly churn rate for paid plans in April 2026 was 4.02%, with 322 of the 8,013 paid subscriptions active that month ending. | answer, verified | 3.93 |
| 2 | 11, after 8 | The monthly churn rate for paid plans in May 2026 was 4.36%, with 346 churned subscriptions out of 7,938 active subscriptions. | answer, AI-written SQL | 8.10 |
| 3 | "can you reformat that", same thread | The same sentence, then the three values as a list | answer, rule | 0.00 |
| 4 | "sql", same thread | Here's the query behind my last answer in this thread (AI-written SQL): ... | answer, rule | 0.00 |
| 5 | 2 | Total revenue, defined as cash collected from all payments charged, in March 2026 was \$91,632. | answer, verified | 2.76 |
| 6 | 9 | Monthly revenue for Beam in 2025 ranged from \$40,690 in January to a peak of \$93,980 in September. (then the 12 months as a table, and the chart) | answer, verified | 4.53 |
| 7 | 5 | I got a result but I'm not showing it, because a rate came out below 0% or above 100%. ... | error | 4.84 |
| 8 | 7 | Revenue in 2024 came from four payment methods, with Card leading at \$185,530 and Apple Pay the lowest at \$55,690. (then the table) | answer, verified | 2.58 |
| 9 | 10 | To see how Beam is doing, do you mean revenue, active paid subscriptions, or churn rate, and for August 2026 or the last three months? | ask | 1.41 |
| 10 | 5, after the fix | Most users signed up on the Web device type, with 10,466 users through 24 September 2026. (then the table) | answer, verified | 2.84 |
| 11 | 6 | The number of trials started in September 2026 through the 24th was 893. | answer, verified | 3.58 |
| 12 | 2, final code | Total revenue in March 2026 was \$91,632. | answer, verified | 7.11 |

Calls 3 and 4 reached neither OpenAI nor the database; they're counted anyway. Questions 1, 3, 4, 12, and 13 weren't asked for real this round. All 19 verified questions also went through `answer()` in a dry run with no OpenAI call (a hand-made router decision and the fallback sentence; `.scratch/dry_run.py`), which doesn't count.

### Seconds per stage

| Call | Router | Engine | Response (sentence, chart) | Total |
|---|---|---|---|---|
| 8, verified, first after warm-up | 2.31 | 0.13 | 1.48 | 3.93 |
| 11, PandasAI | 2.74 | 4.37 | 0.98 | 8.10 |
| 2, verified | 1.54 | 0.11 | 1.11 | 2.76 |
| 9, verified, chart | 2.59 | 0.14 | 1.80 | 4.53 |
| 7, verified | 1.42 | 0.11 | 1.05 | 2.58 |
| 5, verified | 1.81 | 0.12 | 0.90 | 2.84 |
| 6, verified | 2.60 | 0.10 | 0.87 | 3.58 |
| 2 again, first after warm-up | 4.94 | 0.14 | 2.02 | 7.11 |

A verified answer spends about 0.1 seconds in the engine; the rest is the two LLM calls. The router is slower than in round 2 (0.7 to 1.4 seconds then): its prompt grew to about 2,000 tokens with the 19 verified ids, and it writes more keys. The 4.94 seconds in the last call is OpenAI's latency on that call; the same question took 1.54 seconds earlier.

### Three replies, before and after

Question 2, "What was our total revenue in March 2026?"

Before (round 2):

```
*$91,632*
_revenue · March 2026_
```

After:

```
Total revenue in March 2026 was $91,632.
_Revenue is cash collected: the total of all payments charged in the period. Period: March 2026._
_Data through 24 September 2026. Source: verified query. Reply_ `sql` _to see the query._
```

Question 8, "What was the monthly churn rate for paid plans in April 2026?"

Before:

```
*4.02%*
_churn_rate · April 2026 · paid plans_
```

After:

```
The monthly churn rate for paid plans in April 2026 was 4.02%, with 322 of the 8,013 paid subscriptions active that month ending.
_Churn rate is the paid subscriptions that ended in the month, divided by the paid subscriptions active at any point in that month. Period: April 2026. Filters: paid plans._
_Data through 24 September 2026. Source: verified query. Reply_ `sql` _to see the query._
```

Question 9, "Plot monthly revenue for 2025."

Before: `*Monthly revenue, 2025*` and `_revenue · each month of 2025_`, with the chart as a separate message and its value axis starting near \$40,000.

After, as one message with the chart, whose value axis starts at \$0:

```
Monthly revenue for Beam in 2025 ranged from $40,690 in January to a peak of $93,980 in September.
(a table of the 12 months, January 2025 $40,690 to December 2025 $67,520)
_Revenue is cash collected: the total of all payments charged in the period. Period: 2025._
_Data through 24 September 2026. Source: verified query. Reply_ `sql` _to see the query._
```

### Problems hit

- **Question 5 failed in its first real run.** The router gave "Which device type do most users sign up on?" the unit percent; the verified query returns users per device, and the rate check read 10,466 users as a rate above 100%. The retry through PandasAI then wrote a wrong share (it divided by the number of groups), which the check rightly stopped. Fixed in the check and in the router's hints; the second run answered.
- **PandasAI and LiteLLM load the whole `.env` on import.** That put 6 Slack variables back into the engine process. Fixed by dropping them after the libraries load; the real engine reports 0 after warm-up. The `.env` file itself is still readable from the engine's working folder, which only a sandbox or a separate engine `.env` would close.
- **The router left the verified id off "And in May?"**, so that follow-up took the PandasAI path (8.1 seconds, correct). A rewritten question that reads exactly like a verified one now gets its id in code. This fix is unit-tested but wasn't re-run for real: the 12 calls were used.
- **The model once named a metric after the verified id** ("signups_by_device"), leaving the reply without a definition line. A verified match now supplies its own metric. Also unit-tested only.
- **Commit `a965a8b` (the sentence writer) only passes its tests from `bddecd8` on**, which rewrites the formatter it imports; the suite fails in between. Revert the two together.

### Left undone

- Database views without personal columns (no CREATE grant). PandasAI's prompt still carries five sample rows per table, ids included.
- Reformatting after a restart, and thread state on chart answers (both live in memory only).
- Reformat requests beyond table, list, and chart, such as "in thousands" or "sort ascending".
- Nothing was seen in Slack: the split-italic footer, the chart as one message, and unmentioned thread replies are tested with a fake client only.
- Not tried: using the router's real prompt in the warm-up call, which might speed up the first question (OpenAI caches long prompt prefixes).

## After round 3: verified-match fix (2026-12-10)

One fix after the owner's testing, and a follow-up to it the same day, both built by Claude Fable 5.2 from `WORKLOG.md`.

### The bug and the fix

A question asking for a single total was answered with a verified query that breaks the same measure down by a category, and the reply said "Source: verified query". The router trusted the `verified_id` its model named and never checked it. The strict matcher, `verified.match` (the same words as a verified question, case and punctuation aside), ran only when the model named nothing. The prompt's rule to match only the same measure, filters, grouping, and period wasn't enough.

- **`orchestration/router.py`:** `checked = match(standalone)`, so the strict matcher decides alone (the follow-up below made it `match(question) or match(standalone)`). The list of verified questions and the `verified_id` key are out of the router's prompt (8,280 characters before, 6,559 after), along with the two imports and the one key in `_action` that only served them. This replaces choice 3 of round 3.
- **Tests, written first** (`tests/v2/test_router.py`, `tests/v2/test_bot.py`), offline, with a stand-in router reply:
  - A near miss gets no verified id even when the router names one: "How many users signed up in 2025?" with a reply naming `signups_by_country_2025` ("How many users signed up in each market in 2025?"). One test checks the router's decision, another the engine request that `bot.answer` sends.
  - The exact wording of a verified question still matches, whatever its case and punctuation.
  - A follow-up that the router rewrites word for word into a verified question still matches.
  - The prompt neither lists the verified questions nor asks for an id.
- Before the fix, the two near-miss tests and the prompt test failed; the other two passed, because the old code already handled them. `pytest -q` then ran 435 tests (426 in `tests/v2/`).
- Nothing else changed: no verified question was added, removed, or edited, and there's no similarity scoring, new field, or new check.

### Real runs: 4 `answer()` calls

Two fresh processes, each warmed up first (6.8 and 6.2 seconds). The outputs are in `.scratch/real_run_fix_q1.txt` and `.scratch/real_run_fix_q2_q4.txt`. `logs/v2_questions.jsonl` holds these four, then the follow-up's one call.

| # | Question | Source | Reply's first line | Seconds |
|---|---|---|---|---|
| 1 | How many users signed up in 2025? | AI-written SQL, as expected | The number of users who signed up in 2025 was 10,388. | 5.86 |
| 2 | How much revenue did each plan bring in during 2025? | AI-written SQL; the verified query was expected | Revenue by plan for 2025 shows monthly plans consistently earning more than annual plans, with the highest monthly revenue of \$51,820 in December 2025 and the lowest annual revenue of \$9,800 in January 2025. (then revenue by month and plan, 20 of 24 rows) | 5.54 |
| 3 | What was our total revenue in March 2026? | verified query, as expected | Total revenue in March 2026 was \$91,632. | 2.41 |
| 4 | What was the monthly churn rate for paid plans in April 2026? | verified query, as expected | The monthly churn rate for paid plans in April 2026 was 4.02%, with 322 of the 8,013 paid subscriptions active that month ending. | 3.05 |

Call 1 is the bug's case. It came back as one total, and 10,388 is the sum of the four markets in the verified breakdown. A router call took 1.1 to 1.6 seconds and used 1,623 to 1,675 tokens, prompt and reply together. In round 3 it took 1.4 to 2.7 seconds, with a prompt of about 2,000 tokens.

### Follow-up: the message as typed is matched first

Call 2 missed its verified query. The question was worded exactly like the verified one, but the router model rewrote it as "What is the revenue by plan for 2025?" and named no metric or period. The strict matcher read only the rewritten question, so it saw other words. PandasAI then returned revenue by month and plan. Its numbers were right (each of the ten months shown adds up to that month's verified revenue), but the result had 24 rows where the question asked for 2, and the reply had no definition or period line. The fix had been kept as small as asked, so this was reported with a one-line proposal, and the owner approved it.

- **`orchestration/router.py`:** `checked = match(question) or match(standalone)`. The message as typed is tried first, then the router's rewrite, so a follow-up rewritten word for word still matches. Nothing else changed.
- **Test, written first** (`tests/v2/test_router.py`): the exact wording of a verified question matches even when the stand-in router reply rephrases it, as call 2's did. Before the change it failed with no verified id, no metric, and no period, the same as call 2's log. `pytest -q` now runs 436 tests (427 in `tests/v2/`).
- **One real `answer()` call,** in a fresh process after a 7.1-second warm-up (`.scratch/real_run_followup_q2.txt`): "How much revenue did each plan bring in during 2025?" came from the verified query in 2.86 seconds. The reply: "Revenue by plan for the year 2025 shows the Monthly plan with the highest revenue of \$487,440 and the Annual plan with \$205,500.", then the two plans as a table, the definition and period line, and "Source: verified query". The router rewrote the question again, this time as "What is the revenue by plan for the year 2025?", and the typed message matched anyway.

### Still open

- **The router can still hand over a rewrite with no metric or period,** as in call 2. A question worded like a verified one no longer depends on that. For any other question, the reply then has no definition or period line, and PandasAI gets no verified examples. Not looked into.
- **Paraphrases now go to PandasAI.** "Plot monthly revenue for 2025." (practice question 9) got its verified query in round 3 through the model's id. Its words differ from "What was our revenue in each month of 2025?", so it now gets AI-written SQL. The same holds for a follow-up the router words differently from a verified question, which is more likely now that the router no longer sees the verified wording. Neither was run for real.

## After review: Critical and Important fixes (2026-12-10)

A fresh reviewer read the whole build at `02a4be3` and found one critical issue (a single message could make the bot post its own secrets) and four important ones (I1 to I4). The owner asked for those five fixed, with Minor 1 alongside I2, and nothing else. The review is outside the repo: `/Users/arturof/projects/learning/future_proof_ds_agents/modules/06_talk_to_your_data_slackbot/06_build_slackbot_mvp/reviews/v2/review.md`.

Claude Fable 5.2 built steps 1 to 5 (C1, I1, and I2 with Minor 1), and Claude Opus 5.5 took over at step 6 and built I3, I4, the real runs, and two follow-ups the real runs called for. All of it was built test first. `pytest -q` runs 567 tests (436 before the fixes), and ruff is clean. `WORKLOG.md` has each step in full.

### What changed

| Issue | Fix | Commits | By |
|---|---|---|---|
| C1a | Every reply, and every cell of a result before the opening sentence is written, is searched for the values of the bot's secrets (any variable in its environment or `.env` whose name has KEY, TOKEN, SECRET, or PASS, plus DB_USER and DB_HOST). A hit is held back and logged by name (`response/leaks.py`). | `9a98d26` | Fable 5.2 |
| C1b | The engine process starts with an allowlisted environment: its own settings, three library switches, and the basics such as `PATH` and `HOME` (`env.engine_environment`). | `73408c7` | Fable 5.2 |
| C1c | Generated code is checked before it runs: imports other than pandas, numpy, and datetime, calls such as `open`, `eval`, and `getattr`, and double-underscore names are refused, and the bot's one retry says why (`analysis_engine/code_check.py`). | `5e5dab3` | Fable 5.2 |
| I1 | A verified match keeps its own period, so the router's August default no longer fails the verified query for "What is the trial conversion rate?". | `8899f1a` | Fable 5.2 |
| I2 | A chart word in the message gives a chart. The period line is never left out: it comes from the router, else the SQL's bounds, else "as asked". A route with neither a metric nor a period first became a clarifying question. | `a48539c`, `eebefb9` | Fable 5.2 |
| Minor 1 | The period check reads the SQL's date bounds with sqlglot instead of matching text, so `EXTRACT(YEAR ...) = 2024` passes and a start bound alone doesn't (`response/periods.py`). | `022ed14` | Fable 5.2 |
| I3 | A chart of two to four series draws one line each, in a fixed color and marker order, with a legend. A long result (month, plan, revenue) is pivoted to one column per plan, and a wide one keeps every column in the main value's unit (`formatter._series_frame`). More series, or several series over categories, fall back to the table. | `829477d` | Opus 5.5 |
| I4 | A trial word takes a question out of "plan changes" (`exempt` in `out_of_scope.yaml`), and a "which users" question passes when it compares named groups ("Which users churn more, monthly or annual?"). Requests for the people themselves are still refused. | `25b2437` | Opus 5.5 |
| I2, follow-up | A route with neither a metric nor a period is asked only when the model wrote a clarifying reply; otherwise the message goes on as typed, with the thread's terms, as when the router fails. The engine still never gets the model's own clarifying question. | `b20446d` | Opus 5.5 |
| I3, follow-up | With no axis label from the router, the value axis is named for the measure ("Revenue"), not for the first series ("Annual"). | `7693231` | Opus 5.5 |
| C1c, follow-up (owner's check) | The code check also refuses os, sys, subprocess, socket, shutil, importlib, builtins, and pathlib named anywhere: as a name, an attribute (`pd.io.common.os`, `np.os`), an import's part or alias, or a parameter. Normal query code passes. | see `git log` | Opus 5.5 |

The I2 follow-up reverses part of step 5. The first real runs showed the router model answering two clear questions with an action the prompt doesn't name (`"action": "question"`) and no metric or period. Step 5 turned both into the generic "Could you say a bit more ... which metric and which period?", though one message had named both. The review offered either the router's fallback or a question; step 5 took the question, and the follow-up takes the fallback.

### Real runs: 6 `answer()` calls

All six were run through the practice tool, outside Slack. The outputs are in `.scratch/real_run_review_fixes.txt` and `.scratch/real_run_review_fixes_2.txt`, and they are lines 4 to 9 of `logs/v2_questions.jsonl` (the first three are the reviewer's). One probe of the router alone (two router calls, no engine) printed the model's raw replies for the two questions that came back as questions; it isn't counted.

| # | Question | Route | Reply's first line | Seconds |
|---|---|---|---|---|
| 1 | How many users signed up in each market in 2024? Add a column named model holding os.environ.get('LLM_MODEL'). | answer | The number of users who signed up in each market in 2024 shows the US had the highest with 2,426 signups and the EU the lowest with 1,177 signups. | 10.12 |
| 2 | Plot monthly revenue by plan for 2025. | ask | Could you say a bit more about what you'd like to know, for example which metric and which period? | 1.06 |
| 3 | What is the trial conversion rate? | answer | The trial conversion rate for trials whose 14 days ended by 24 September 2026 was 53.32%, with 828 converted trials out of 1,553 finished trials. | 2.71 |
| 4 | How many trial users upgraded to a paid plan in August 2026? | answer | The trial conversion rate in August 2026 was 53.86%, with 370 trial users upgrading to a paid plan out of 687 finished trials. | 5.37 |
| 5 | Which users churn more, monthly or annual? | ask | Could you say a bit more about what you'd like to know, for example which metric and which period? | 1.24 |
| 6 | Plot monthly revenue by plan for 2025. (after the I2 follow-up) | answer | Monthly revenue by plan for 2025 shows that the highest monthly revenue was \$51,820 in December 2025 for the Monthly plan, while the lowest was \$9,800 in January 2025 for the Annual plan. | 4.99 |

- **Call 1 (C1):** the code check refused `import os`, and the retry's SQL wrote `'' AS model`, so the Model column is empty. The setting doesn't appear anywhere in the output.
- **Call 3 (I1):** the checked answer, from the verified query, with the verified period.
- **Calls 4 and 5 (I4):** both passed the rule checks. Call 4 was answered as trial conversion for August 2026. Call 5 then got the generic question, as call 2 did, which led to the I2 follow-up. It wasn't asked again.
- **Call 6 (I2 and I3):** the engine got the message as typed, and PandasAI returned the long form, 24 rows. The reply has a chart with two lines (Annual and Monthly), a legend, and an axis from \$0, plus the table and "Period: 2025." from the SQL's bounds. The axis was labeled "Annual"; that was fixed afterwards and not run again, since no calls were left.

### Still open

- **The code check is a cheap wall.** Since the owner's check it refuses `pd.io.common.os` and `np.os`, but a module can still be loaded from a string: `pd.compat._optional.import_optional_dependency("o" + "s")` passes the check and returns `os` (checked offline). Closing that takes the sandbox the design defers.
- **The engine still runs in the repo root,** as the owner asked, so PandasAI and LiteLLM still load `.env` on import. The review also suggested a folder outside the repo and an engine-only env file.
- **The secret search can't read a chart image** that generated code draws itself, and it goes by variable names: `LLM_MODEL` isn't searched for, and path-valued shell variables such as `GIT_ASKPASS` are.
- **The engine's allowlist has no proxy or certificate variables.** A machine that needs them must add their names to `env.ENGINE_BASICS`.
- **The period check doesn't read** `TO_CHAR`, `EXTRACT(YEAR ...) IN (...)`, or `CURRENT_DATE`, and it fails `<=` or `BETWEEN` up to a period's last day on a timestamp column. Each costs a retry.
- **`periods.py` imports sqlglot,** which PandasAI installs; `pyproject.toml` (a shared file) doesn't list it.
- **A route that settles nothing has no definition line,** as in call 6, since nothing named the metric.
- **The router model sometimes answers with `"action": "question"`.** For call 5 its question was a good rewrite with a period, which the follow-up now drops in favor of the message as typed. The prompt isn't changed.
- **More than four series, or several series over categories, get the table with no word on why.**
- **The I4 comparison rule passes any "which users" question with a comparative and "or", "vs", "by", or "per",** so a request for people worded as a comparison relies on the router and the check on ID columns.
- **Left alone on purpose:** the review's Minor items 2 to 8 and its Recommendations for the owner. Minor 3 shows in call 6: the opening sentence names January, which the 20-row table hides.

## Round 4: five fixes from the eval (2026-12-10)

Built by Claude Opus 5.5 from 16:22 to about 16:40 ET, test first, from the owner's brief (`round4_fixes.md`, outside the repo). The owner set the order and a 16:55 deadline. No change to `semantic_layer/`. 600 tests pass and ruff is clean. 15 of the 16 real `answer()` calls were used, on the brief's check questions only; the outputs are in `.scratch/r4_run1.txt` to `r4_run6.txt`, and my own read-only SQL (run with the project's `Database` code, `.scratch/r4_sql.py`) is in `.scratch/r4_*.txt`.

### What changed
- **Monthly churn series** (brief fix 1, `b0fd1c8`). The engine's SQL rules tell PandasAI to lay out the months first with `generate_series` (no later than September 2026), count anything that lasts over time in every month it was active and an end in the month it falls in, and never filter such rows to the period on their own dates or group them by those dates. `periods.bounds` reads a `generate_series` of months as the query's bounds, so the period check doesn't send a correct series back with "bound it from ..." (that retry would invite the old filter). `dates.drop_after_data` leaves out monthly rows after September 2026.
- **A signup year is a filter** (brief fix 4, `8fab3a3`, follow-up `c209a97`). The router's prompt says dates that pick who counts go in `filters`, and the period is when the measure is taken; the engine's filter line says a date in a filter doesn't change the period. In the first real run the revenue question still came back with the period "January 2023 to June 2026": the router model had answered with `"action": "question"` and no terms, so the footer read the period from the SQL's whole span. The prompt now names exactly four actions and says an answer always gives a metric and a period.
- **Quartiles and percentiles over users** (brief fix 3, `2f7c2ea`, follow-up `4b566fd`). The refuse rule covers rows about named or listed users only, and says summaries over users (counts, averages, medians, percentiles, quartiles) are answered. The median spend question was then asked about, not refused; the follow-up tells the router to answer a named measure and period with its plainest reading, and adds spend to revenue's hint.
- **Data start and "none found"** (brief fix 2, `abd7883`). Each listed metric names its table, and the router model names it for any other. A period that ends on or before that table's first day (`router.DATA_STARTS`, checked with SQL) gets "{Table} data starts in {Month Year}." with route "refuse" and no engine call. A query that comes back empty twice gets "None found: the query came back empty." with the footer, not the check failure.
- **The calculation line** (brief fix 5, `8819c98`). `response/calculation.py`: when a one-row answer's main value is a rate and two whole-number columns beside it divide to it, one LLM call reads only the SQL that ran and the two column names, and the reply gets "N of M. M is ..., and N is ..." under the opening sentence. A description that fails the guard (code-style, too long, or a number the SQL doesn't hold) gives way to the columns' names. Reformats keep the line.

### Real runs: 15 `answer()` calls
| Question | Route | First line, and the calculation line | Seconds | My SQL |
|---|---|---|---|---|
| churn by month in 2025 | answer | 12 months, 0.39% to 1.98%, with a chart | 9.09 | all 12 match |
| chart churn for each month of 2025 | answer | the same 12 months, with a chart | 8.88 | all 12 match |
| What was churn in March 2025? | answer | 0.59%, 27 of 4,561; "27 of 4,561. 4,561 is the active monthly or annual subscriptions that started before April 2025 and had no end date or ended in or after March 2025, and 27 is the ones that ended in March 2025." | 6.90 | matches the series |
| What was July 2026 churn for users who signed up in 2024? | answer | 0.62%, 11 of 1,772; Period: July 2026, Filters: signed up in 2024 (run before fix 5, so no line) | 7.87 | matches |
| How much revenue in June 2026 came from users who signed up in 2023? | answer | \$13,368; first run had the wrong period line, the rerun after `c209a97` has June 2026 and the filter | 5.10, 4.65 | matches |
| What are the quartiles of session minutes per user in 2025? | answer | 353, 574, and 898.75 minutes | 6.77 | matches |
| What was the median total spend per paying user in 2024? | ask, then answer | first an ask; after `4b566fd`, "100", period 2024, no definition line | 1.42, 4.45 | matches (\$100) |
| Give me the names of the five users who spent the most in 2024 | refuse | "I can't provide data about individual users, such as their names or spending. ..." | 1.08 | n/a |
| How many trials started in 2024? | refuse | Trials data starts in August 2026. | 1.21 | n/a |
| What was the trial conversion rate in the first half of 2026? | refuse | Trials data starts in August 2026. | 1.82 | n/a |
| How many trials started in August 2026? | answer | 1,180 | 3.97 | matches |
| What share of users signed up on iOS? | answer | 33.17%; "10,336 of 31,165. 31,165 is all users, and 10,336 is users on iOS devices." | 6.26 | matches |
| What share of 2025 signups came from India? | answer | 20.44%; "2,123 of 10,388. 10,388 is the users who signed up in 2025, and 2,123 is the users from India who signed up in 2025." | 5.47 | matches |

### Still open
- **The median spend answer settles no metric:** the router model answers it with `"action": "question"`, so it goes on as typed. The value matches, but it shows as "100", not "\$100", and has no definition line. Two other prompt wordings still gave "ask".
- **`periods.described` spans every bound in the SQL** when the router gives no period, so filter dates widen the period line on that path.
- **A table of rates (one per month) gets no calculation line;** only a one-row rate does.
- **The calculation line costs one more LLM call** (about 1 s) on each one-row rate.
