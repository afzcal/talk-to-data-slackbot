# v1 build notes

Built from `docs/design_v1.md` in three rounds. Run from the repo root:

- `poetry run pytest -q` (offline: fake Slack client, fake LLM, local stand-in tables)
- `poetry run python -m slackbot.v1.ask "question" ["question" ...]`: real, timed calls of `answer()` without Slack (uses OpenAI and the database). `--thread T1` shares one thread id across the questions.
- `poetry run slackbot v1`: the Slack app (Socket Mode).

## Round 1: end to end (2026-12-09)

### What I built

A message goes through all four subsystems in their simplest form, and the answer goes back in the thread.

| Subsystem | File | Round 1 form |
|---|---|---|
| Intake | `intake/parser.py` | Message Parser: strips @mentions, undoes Slack's `&lt; &gt; &amp;`, reads the thread, drops bot events, edits, and empty messages. |
| Orchestration | `orchestration/router.py` | Router returns a `Decision` (answer, ask, or refuse; question; tables; context; reply text). Round 1 always answers, with all five tables. |
| Analysis Engine | `analysis_engine/semantic_layer.py`, `analysis_engine/engine.py` | The five YAMLs become PandasAI datasets in memory, with the connection from `DB_*`. PandasAI 3.0.0 answers through one Agent over all five tables and returns a number, string, table, chart, or error, plus the SQL it ran. |
| Response | `response/formatter.py` | A plain reply: the value itself (numbers with separators, tables as a code block of up to 20 rows, "Here's the chart." for charts, an apology for errors). |

Around them: `bot.py` (`answer()`, the contract), `slack_app.py` (`run()`), and `ask.py` (the command line above).

### Choices the design didn't settle

1. **Thread key `"<channel>:<thread_ts>"`.** A Slack `thread_ts` is unique only within its channel.

2. **A "Working on it..." reply first, then the answer as a second reply** in the thread, as in the design's step 1.

3. **SQL notes in front of every question** (the rewrite-safe SQL rules from `AGENTS.md`: `DATE_TRUNC`, `NUMERIC` casts, no comments, `<` the next period's first day). PandasAI's `LiteLLM` sends only the user prompt and ignores the agent description and system message, so the question is the only place to put them.

4. **SQL capture by subclassing PandasAI's `Agent`** and recording each query its generated code passes to `execute_sql_query`. PandasAI keeps only the Python code, not the SQL.

5. **`temperature=0`**, as PandasAI's v3 docs suggest for repeatable answers. Model from `LLM_MODEL` (default `gpt-4.1-mini`).

6. **A 15-second statement timeout** through `PGOPTIONS`, since PandasAI's Postgres connector sets none. Checked on this database: `SHOW statement_timeout` returns `15s`.

7. **Matplotlib's `Agg` backend, and one engine call at a time.** Bolt runs listeners in worker threads, and the default macOS backend needs the main thread. PandasAI's config and pyplot are global, so a lock serializes calls. The code never calls `str()` on a `ChartResponse` (that opens an image viewer).

8. **Row counts cached per table.** PandasAI runs `COUNT(*)` on every table for every prompt; that was about 4 of the 8.5 seconds a warm answer took. The data no longer changes. Warm answers now take about 3 seconds.

9. **Lazy setup.** `.env` is loaded, the LLM set, and the tables built on the first `answer()`, so importing `bot.py` reads no tokens and connects to nothing (a test checks this with networking switched off).

10. **Charts are uploaded with `files_upload_v2`** in the thread, with the reply text as the comment. If the upload fails (for example, without the `files:write` scope), the text is posted with a note that the chart couldn't be uploaded.

11. **Socket Mode with the two tokens only:** `signing_secret=""` and request verification off, since Socket Mode events don't arrive as signed HTTP requests.

12. **DMs answered once.** DMs come through the `message` listener (`channel_type == "im"`); an `app_mention` in a DM channel is ignored so a mention in a DM can't be answered twice.

13. **Empty question** (just the mention): route `ask`, "What would you like to know about Beam's data?", without calling the engine.

### Real runs (6 of 12)

Times are for `answer()` alone. The first call in a process also loads the libraries and the five tables' sample rows.

| # | Question | Answer | Time |
|---|---|---|---|
| 1 | How many users signed up in 2024? | 6,014 | 17.7 s (first call) |
| 2 | What was our total revenue in March 2026? | 91,632 | 13.7 s (first call) |
| 9 | Plot monthly revenue for 2025. | Here's the chart. (a correct line chart, Sep 2025 spike visible) | 8.5 s |
| 3 | What share of our users are in India? | 0.2002 | 11.5 s (first call, with cached counts) |
| 7 | How much revenue came from each payment method in 2024? | card 185,530; paypal 76,960; google_pay 57,050; apple_pay 55,690 (table) | 3.1 s |
| 5 | Which device type do most users sign up on? | Most users sign up on the Web device with 10466 signups. | 3.0 s |

Questions 1, 2, and 9 ran before the row-count cache; 3, 7, and 5 after it.

### Problems hit

- The first answer took 17.7 seconds: library imports, then five sample-row queries and five row counts, each on a new SSL connection. Fixed the repeated counts (choice 8); the first call per process is still slow.
- The lint config in effect enables BLE001 (blind `except`). The two catch-alls at the engine and `answer()` boundaries are intended, so they carry `noqa` with the reason.
- Question 7's SQL joins `subscriptions` for no reason. Harmless here, since every payment has a subscription.
- PandasAI's Postgres connector opens a new connection for each query and never closes it. Left as is.

### Left for later rounds

- **Round 2:** input guardrails, the router's ask and refuse, table picking, and thread memory. Until then, questions 10 to 13 reach PandasAI unscreened (not run). Writes are still blocked by PandasAI's SQL keyword check and the read-only login, but a request for user IDs would get a table of them.
- **Round 3:** output checks (retry once, empty answers, user-level rows), the formatter's definition and period (so 0.2002 reads as 20.02% of users, all time), the logger, the answer cache, and SQL on request.
