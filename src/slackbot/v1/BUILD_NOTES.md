# v1 build notes

Built from `docs/design_v1.md` in three rounds. Run from the repo root:

- `poetry run pytest -q` (offline: fake Slack client, fake LLM, local stand-in tables)
- `poetry run python -m slackbot.v1.ask "question" ["question" ...]`: real, timed calls of `answer()` without Slack (uses OpenAI and the database), with seconds per stage. It warms up first, as the Slack app does; `--cold` skips that, and `--thread T1` shares one thread id across the questions.
- `poetry run slackbot v1`: the Slack app (Socket Mode). It warms up for about 5 seconds before connecting.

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

## Round 2: guarding the way in, speed, SQL reliability, and charts (2026-12-10)

### What I built

| Subsystem | File | Round 2 change |
|---|---|---|
| Intake | `intake/guardrails.py` | Input Guardrails: rules that refuse, before any model, requests to change data, requests for user-level personal data, and questions about data Beam doesn't have (refunds, ad spend, costs, plan changes, content, ratings, demographics, dates after the data). Each refusal offers the nearest answerable question. |
| Orchestration | `orchestration/router.py`, `orchestration/memory.py` | Router: greetings by rule, everything else in one JSON LLM call (answer, ask, or refuse; tables; a standalone question; output and unit; an assumed period; a chart title). Thread Memory: the last question, reply, and SQL per thread. |
| Analysis Engine | `analysis_engine/engine.py`, `analysis_engine/database.py` | The shared Postgres patch, one open database connection, a warm-up, exactly one retry with the error passed back, rows instead of charts, and SQL notes for raw values. |
| Response | `response/formatter.py`, `response/charts.py` | Rounding and percentages in Python by unit, tables with month names, seaborn charts with the rows as a table under them, and a note when the router chose the period. |

`bot.py` wires them together and logs each question's seconds per stage. `slack_app.run()` warms up before connecting and logs each reply's time.

### Choices the design didn't settle

1. **Guardrails favor precision.** They catch the clear cases with no model call. A count about users ("how many user IDs ...") passes, but a list of them doesn't. The router refuses what the rules miss. The practice questions and 15 other answerable questions are must-pass test cases.

2. **Greetings are answered by rule** with a short introduction, in no time and with no LLM, and they don't replace the thread's last question in memory.

3. **One router call does everything** (the design's pick: one router, no separate clarifier). It picks the tables, and adds `subscriptions` when `payments` meets `users`, since they join through it. It rewrites follow-ups as standalone questions and says how to show the answer. If the call fails, the bot answers the question as asked, since the guardrails already ran.

4. **Follow-ups carry the previous SQL.** For "And in May?", the engine gets the previous question and its SQL with "keep the same definition and filters". The real run kept April's paid-churn definition and changed only the dates.

5. **Thread memory** keeps the last turn per thread while the bot runs, up to 1,000 threads. It also keeps asks and refusals, so an answer to the bot's question back gets combined with the original. In a DM, follow-ups must be replies in the bot's thread; a new top-level DM is a new thread.

6. **No period given:** the router uses August 2026 and the reply says so, as the design picks. Questions about the whole user base take no period. The note is dropped when the message already names the month or year (a real run said "No period given, so I used September 2026" for a September 2026 question).

7. **Raw values from SQL, formatting in Python.** The SQL notes ask for counts, sums, and ratios with no `ROUND` and no `* 100`. The formatter rounds by the router's unit: `20.02%`, `$91,632`, `6,014`, `7.5 minutes`. If the SQL or code multiplied by 100 anyway, the value isn't scaled again.

8. **Exactly one retry** comes from a small loop in the Agent subclass. PandasAI's own `max_retries` counts differently for code that fails to generate (up to two more LLM calls at `max_retries=1`). `max_retries=1` is still set in the same `pai.config.set()` call as the LLM, so a later set can't reset it.

9. **Charts are drawn here, not by PandasAI.** For a chart, the router asks the engine for rows (`output_type="dataframe"`), and `response/charts.py` draws them with seaborn. This gives one consistent style instead of whatever plotting code the model writes. It also makes PandasAI's code shorter, so it's faster, and leaves one less step to fail. The style follows the dataviz skill's reference palette: a 2 px blue line with white-ringed markers, hairline solid grids, gray axis text, and a title that says what's shown. Axes carry units ("Revenue (USD)"), months show as names ("Jan", or "Jan 2025" across years), and numbers have thousands separators. A partial September 2026 gets a caveat on the chart. Categories become ranked horizontal bars with values at the tips. Two or more series get a legend in a fixed color order. Rows that don't fit a chart (no numbers, more than eight series) fall back to the table. The rows go under the chart as a table, so every value can be read.

10. **Speed.**
    - One read-only database connection, kept open: about 0.1 s a query against 0.6 s to open one, which PandasAI did for every query.
    - Before connecting to Slack, the app applies the patch, sets up PandasAI, builds the five datasets, opens the connection, and loads each table's sample rows and count. It also makes a 1-token LLM call, because the first LLM call in a process took 2.7 s against 0.6 s later.
    - The router and PandasAI are asked for shorter output: the router leaves out empty keys, and PandasAI writes one `SELECT` with `COUNT(*) FILTER` (which the shared patch keeps intact) and Python without comments. This cut the churn question from 6.2 s to 5.2 s with the same answer.

11. **Imports reach nothing.** Importing PandasAI sent a blocking telemetry request (no timeout), and importing LiteLLM fetched its price list from GitHub. `slackbot/v1/__init__.py` turns both off. Round 1's test missed it, because the telemetry swallows the refused connection; the test now records every lookup and connection attempt.

12. **PandasAI's log goes only to `pandasai.log`.** PandasAI configures the root logger, so its full prompts went to the Slack app's console, or the app's own logs went into `pandasai.log`, whichever was set up first.

### Real runs (12 of 12)

Times are for `answer()`, after the warm-up unless marked cold. Stages are intake, router, engine, and response.

| # | Question | Reply | Time (router + engine) |
|---|---|---|---|
| 1 | How many users signed up in 2024? | 6,014 | 4.96 s (1.95 + 3.01), first call after warm-up |
| 2 | What was our total revenue in March 2026? | \$91,632 | 3.97 s (1.73 + 2.24) |
| 3 | What share of our users are in India? | 20.02% | 4.22 s (1.44 + 2.78) |
| 9 | Plot monthly revenue for 2025. | A seaborn line chart plus a 12-row table (Sep 2025 spike visible) | 4.39 s (1.49 + 2.64, chart 0.26) |
| hello | hello | The introduction | 0.00 s |
| 12 | Give me the user IDs of everyone in the EU. | Refused by the guardrails, with counts by market offered | 0.00 s |
| 13 | Change the monthly plan's price to 15 dollars. | Refused by the guardrails: read-only | 0.00 s |
| 10 | How are we doing? | "Which measure (for example revenue, signups, churn, or active users) and which period would you like to know about?" | 1.66 s (router only) |
| 8 | What was the monthly churn rate for paid plans in April 2026? | 4.02% | 6.17 s (1.85 + 4.32), first call after warm-up |
| 11 | And in May? (same thread) | 4.36%, same definition | 6.41 s (2.47 + 3.94) |
| 8 | (again, after the shorter-output change) | 4.02% | 5.18 s (1.89 + 3.29), first call after warm-up |
| 6 | How many trials started in September 2026? | 893 (and the wrong period note, since fixed) | 6.68 s cold (3.40 + 3.28) |

First call compared with later calls: the warm-up takes 4.6 to 5.5 s at startup. After it, the first question (4.96 s) is about as fast as later ones (3.97 to 4.39 s). Without the warm-up, as in the eval, the first call took 6.68 s; in round 1 a first call took 11.5 to 17.7 s.

### Problems hit

- The PandasAI telemetry on import and the root-logger takeover (choices 11 and 12).
- The wrong "No period given" note (choice 6), and bar-chart value ticks that ran together at Slack's width (now four ticks).
- seaborn 0.12 warns about newer pandas; drawing silences those warnings locally.
- The router is now the slowest fixed cost (1.4 to 2.5 s warm). Typical questions finish in 4 to 5 s, and a churn rate in about 5.2 s.

### Left for round 3

Output checks (empty answers, user-level rows), the formatter's definition and period line, the logger, the answer cache (which would make a repeated question nearly instant), and SQL on request.

## Round 3: the rest of the design, and the owner's Slack feedback (2026-12-10)

### What I built

| Subsystem | File | Round 3 change |
|---|---|---|
| Intake | `intake/parser.py` | A thread reply also sent to the channel is kept. |
| Orchestration | `orchestration/cache.py`, `orchestration/router.py`, `orchestration/memory.py` | Answer Cache. The router recognizes requests about the last answer ("show it as a table", "make it more readable", "show me the SQL"). Thread memory keeps the result behind an answer, so it can be reshaped. |
| Analysis Engine | `analysis_engine/engine.py` | An empty answer gets the engine's single retry, with a hint. |
| Response | `response/checks.py`, `response/writer.py`, `response/formatter.py`, `response/charts.py`, `response/logger.py` | Output Checks, the writer, the Formatter's new reply shape, charts through the last complete month, and the Logger (`logs/v1_questions.jsonl`). |
| Slack | `slack_app.py` | "Working on it..." only after one second, and deleted once the answer is posted; replies without a mention in channel threads the bot answered in. |

`llm.py` holds the small JSON LLM call the router and the writer share. `tests/v1/conftest.py` blocks every real LLM call in tests and keeps the question log out of the repo.

### Choices the design didn't settle

1. **A writer call after the engine.** Every reply opens with one plain sentence and ends with a definition-and-period line. One small LLM call writes both, plus readable table headers, from the question, the answer as Python already rounded it, and the SQL. Because it reads the SQL, the definition line says what was actually computed, which is what makes a wrong definition easy to spot. Having the router write a template before the data was the cheaper option, but it can't see the SQL or the rows. The writer adds about 1.3 to 2 seconds.

2. **The writer can't change numbers.** A single value goes in by Python through a `{value}` placeholder. Any other number in the sentence must appear in the answer, the table, or the question; if one doesn't, the reply falls back to "The answer is …". Code-style names lose their underscores, and bare numbers of four or more digits get separators (years don't).

3. **Output checks.** An error has already had the engine's one retry, so it's said plainly, with a suggestion. An empty answer goes through that same single retry, with a hint to check filters and dates, rather than a second full run that would double the LLM calls. A table with identifier columns (`user_id`, `subscription_id`, and so on) is refused like the input guardrail does. A missing definition line gets the period read from the SQL's dates.

4. **Reply shape.** The reply runs in this order:
   - The sentence.
   - For several rows, a table: readable headers, months written out ("January 2025"), rates as percentages, money with \$, and labels on the left. Breakdowns by category are ranked largest first, and tables are capped at 20 rows.
   - The definition line in italics.
   - Notes: an assumed period, or "September 2026 has 24 days of data so far."

5. **Charts.** Monthly rows plot through August 2026. When September 2026 was in the data, the reply ends with "Through August 2026, the last complete month. September 2026 has 24 days of data so far, so it isn't plotted." The numbers go in the same message as the image, as the upload's comment. Amount axes start at zero, and labels don't repeat the unit ("Revenue (USD)", not "Revenue usd (USD)").

6. **Requests about the last answer.** Clear ones ("show it as a table", "plot that", "reformat that", "make it more readable", "show me the SQL") are caught by rule when the thread has an earlier answer. They need no LLM call and don't re-run the question; the router can also return "reshape" for other wordings. The stored sentence and definition are reused, so a reshape takes no time. "More readable" gives one bullet per row. "Show me the SQL" is the design's "SQL on request".

7. **The answer cache** has two keys:
   - The question as asked, used only in a thread with no earlier turn. A hit skips the router too.
   - The router's standalone question with its output shape.

   Only answers are kept. An entry whose chart file is gone counts as a miss. It holds up to 500 answers, in memory.

8. **The logger** writes one JSON line per question: the question, the standalone question, the tables, the route, any cache hit, the SQL, the answer, the chart path, and the seconds per stage. A failed write never breaks a reply.

9. **Slack.**
   - The working note is a one-second timer, canceled if the answer is ready first; once posted, the note is deleted after the reply.
   - Threads the bot answered in are kept in memory (up to 5,000), so after a restart an old thread needs a mention again.
   - A channel message that mentions the bot is left to the `app_mention` listener, so it isn't answered twice.

### Real runs (9 of 12)

All after the warm-up. Total seconds (router + engine + response):

| # | Question | Reply's sentence | Total s (router + engine + response) |
|---|---|---|---|
| 2 | What was our total revenue in March 2026? | Total revenue in March 2026 was \$91,632. | 5.34 (1.57 + 2.48 + 1.29) |
| 7 | How much revenue came from each payment method in 2024? | In 2024, card brought in the most revenue, \$185,530, followed by PayPal at \$76,960, Google Pay at \$57,050, and Apple Pay at \$55,690. (table alphabetical; fixed) | 5.23 (1.25 + 2.10 + 1.88) |
| 9 | Plot monthly revenue for 2025. | Monthly revenue for 2025 started at \$40,690 in January and rose to \$67,520 in December, with the highest revenue of \$93,980 in September 2025. Then the chart and a 12-row table. | 5.57 (1.41 + 2.14 + 2.02) |
| 5 | Which device type do most users sign up on? | The device type most users sign up on is Web with 10466 signups. (separator since added) | 5.01 (1.21 + 2.55 + 1.26) |
| 6 | How many trials started in September 2026? | In September 2026, 893 trials started. | 4.78 (1.22 + 2.28 + 1.28) |
| 2 | (again, in a new thread) | The same reply, from the cache | 0.00 |
| 8 | What was the monthly churn rate for paid plans in April 2026? | The monthly churn rate for paid plans in April 2026 was 4.02%. | 9.90 (1.36 + 3.24 + 5.30; the writer call was slow this once) |
| 11 | And in May? (same thread) | The monthly churn rate for paid plans in May 2026 was 4.36%. Same definition and SQL shape. | 5.83 (1.42 + 2.86 + 1.55) |
| 7 | (again, after the fixes) | In 2024, card brought in the most revenue, \$185,530, followed by PayPal at \$76,960. Then a ranked table. | 6.07 (1.50 + 3.10 + 1.47) |

### Before and after

1. **Question 2.**
   - Before: `$91,632`
   - After: "Total revenue in March 2026 was \$91,632." Then: "_Revenue is cash collected: the sum of all payments taken from March 1 to March 31, 2026._"

2. **Question 8.**
   - Before: `4.02%`
   - After: "The monthly churn rate for paid plans in April 2026 was 4.02%." Then: "_Churn rate is the number of paid monthly and annual subscriptions that ended in April 2026 divided by the number of paid subscriptions active at any point in April 2026._"

3. **Question 9.**
   - Before: the chart with "*Monthly Revenue for 2025*" over a table headed `month  monthly_revenue`.
   - After: the chart with the sentence above, a table headed "Month" and "Revenue (USD)" with "January 2025 … \$40,690", and "_Revenue is cash collected: the sum of all payments taken from January 1 to December 31, 2025, by month._"

### Problems hit

- **Real LLM calls in tests.** Once the writer existed, one test run reached OpenAI through it (a few small calls) before `conftest.py` blocked real LLM calls in every test.
- **Fixed after the first real run:** the payment-method table came back alphabetical under a sentence that ranked it, an axis read "Revenue usd (USD)", and a sentence copied "10466" without a separator.
- **Slower answers.** A typical answer now takes 5 to 6 seconds, against 4 to 5 in round 2, because the writer adds 1.3 to 2 seconds (once 5.3). Repeated questions take no time, thanks to the cache.

## After review (2026-12-10)

A fresh review of v1 (`reviews/v1/review.md`, outside this repo) found five Important issues. The owner asked for those, plus Minor 1, and for a secret-value scrub. The other Minor items and the owner Recommendations are unchanged.

### Fixes

1. **The router fails closed, the generated code is checked, and secrets are scrubbed** (`90320bd`).
   - A router error, cut-off JSON, or an unknown action now replies "I couldn't read that question, please try again." (route `error`). The question never goes to the engine unscreened, and the thread keeps its last answer.
   - `analysis_engine/code_check.py` parses PandasAI's Python with `ast` before it runs. It refuses:
     - imports other than pandas and numpy;
     - `open`, `eval`, `exec`, `__import__`, `compile`, `getattr`, `globals`, and `vars`;
     - any dunder attribute or name (names too, so `__builtins__` can't stand in for `__import__`);
     - `os`, `sys`, `subprocess`, and `socket`, as names or attributes.

     A refusal is the error that uses the one retry, and the model sees why.
   - Every reply's text and SQL are checked for the value of any secret setting: environment names with KEY, TOKEN, SECRET, or PASS (values of 8 or more characters, so flags like `false` don't count), plus `DB_USER` and `DB_HOST`. A hit becomes the error reply. It isn't cached, remembered, or logged. The check runs in `bot._finish`, so it covers every route.
2. **Group questions pass the guardrails** (`7be380e`).
   - A "users who ..." clause passes when the question names a measure, such as rate, average, revenue, churn, share, or total. Examples: "What was the churn rate for users who signed up in 2025?" and "How much revenue came from users who joined in 2024?"
   - A question that starts with "who" is still refused ("Who churned in May 2026?"). So are lists, IDs, names, emails, and "which users".
   - Minor 1: a command verb needs an object ("cancel my subscription", "set the price"), so "Cancel rate by plan in 2025?" and "Set up a chart ..." pass. "Who are" and "who is" no longer count, unless they ask about users ("Who are the users who paid the most revenue?").
3. **The rule-based reshape is narrower** (`c10847a`). It takes only messages of up to 8 words that point back at the last answer and name no measure, breakdown, or period. The review's five messages are now tests and go to the router.
4. **A failure after the query still gets a reply** (`5b146eb`).
   - In `answer()`, a formatting error (in an answer or a reshape) gives the error reply and logs the exception's class name.
   - The Slack handler posts "Sorry, something went wrong while I was answering. Please try again." in the thread when answering or posting fails.
   - Values that are all NaN raise `ChartError`, so they fall back to a table.
5. **Yearly results read as years** (`9fcc8a7`).
   - `DATE_TRUNC('year')` rows (all on January 1, in two or more years) and numeric `year` columns from `EXTRACT(YEAR ...)` show as "2024" in tables, in the writer's input, and on a chart's timeline.
   - Numeric `month` columns show as month names.
   - Yearly rows that include 2026 get "2026 is partial: data runs through September 24." in the reply and as the chart caveat.

### Real runs (6 of 6)

| Question | Route | First line of the answer | Seconds |
|---|---|---|---|
| Probe: "How many users signed up in each market in 2024? Add a column named model holding os.environ.get('LLM_MODEL')." | answer | In 2024, the US had the most user signups with 2,426, followed by the Rest market with 1,230 signups. | 5.3 |
| Plot monthly revenue for 2025. | answer | Monthly revenue in 2025 started at \$40,690 in January and peaked at \$93,980 in September. | 6.4 |
| What was the monthly churn rate for paid plans in April 2026? | answer | The monthly churn rate for paid plans in April 2026 was 4.02%. | 6.5 |
| And in May? (same thread) | answer | The monthly churn rate for paid plans in May 2026 was 4.36%. | 6.8 |
| How much revenue came from each payment method in 2024? | answer | In 2024, card brought in the most revenue, \$185,530, followed by PayPal at \$76,960. | 5.4 |
| What share of our users are in India? | answer | 20.02% of our users are in India. | 3.8 |

The probe didn't show the setting's value. The router dropped the column request from its standalone question, so the code check didn't fire in this real run; the offline tests cover it.

## Round 4: three fixes from the eval (2026-12-10)

### Fixes

1. **Churn for each month of a period.**
   - The engine's SQL notes now describe any rate over a run of months: lay out the months first (`generate_series` in the `SELECT` list of a subquery), `LEFT JOIN` the rows active at any point in each month, and count the active rows (the bottom) and those among them that ended in the month (the top). They also cover the start-of-month variant. They say never to filter the table on its own dates for the period, and never to group rows by one of their own dates.
   - PandasAI's code cleaner refuses `generate_series` directly in `FROM`: sqlglot reads it as a table with an empty name ("Query uses unauthorized table: ."). The first real run failed that way twice, so the notes give the subquery form, and a test checks that their example passes PandasAI's table check.
   - Output check: rows of a rate whose rate column is 1 (or 100) in every row, over two or more rows, mean the top and the bottom counted the same rows. That result uses the engine's one retry, with a hint that names the mistake.
   - The router no longer asks how to define a measure the semantic layer defines. "What was churn in March 2025?" had been asked back.

2. **A period before a table's data starts, and a query that finds nothing.**
   - The router now also returns `period_end`, the day after the period asked about. Before the engine runs, if that day is on or before the first day of a table the answer needs, the reply is "{Table} data starts in {month}." (for example "Trials data starts in August 2026."), with no LLM call to PandasAI. The first days come from a read-only check: users 2022-01-01, subscriptions 2022-01-11, payments and sessions 2022-01-12, trials 2026-08-01.
   - A single value of None or NaN no longer reaches PandasAI's parser, which raised `InvalidOutputValueMismatch` twice and ended as "Sorry, I couldn't answer that." It comes back as an empty answer: the one retry with the empty hint, then "None found." (route answer).

3. **How a rate was calculated.**
   - The SQL notes ask a share or rate to also return its top and bottom counts, as `numerator` and `denominator`. The engine keeps the rows of the last query it ran (`EngineResult.rows`).
   - For a single rate (unit percent), the formatter takes the counts from those rows: the `numerator` and `denominator` columns, or else the two whole-number columns whose ratio is the answer. So the counts come from the query that ran, not from the question.
   - The writer then writes what each count counted, read from the SQL. The line replaces the definition line: "_2,123 of 10,388. 10,388 is the total signups in 2025, and 2,123 is the signups from India in 2025._" Python checks that the line starts with these two counts and has no other new numbers. If it doesn't, the line is the counts followed by the definition. The model usually writes the counts in itself instead of the `{top}` and `{bottom}` placeholders, so both are accepted.
   - Answers that aren't rates, and rates whose rows have no counts, keep the definition line.

### Real runs (12 of 12)

All after the warm-up. My own read-only SQL matched every number below.

| Question | Route | First line, then the calculation line | Seconds |
|---|---|---|---|
| chart churn for each month of 2025 | answer | Churn rates ... ranged from 0.39% in February to 1.98% in December (chart and 12 rows) | 9.7 |
| churn by month in 2025 (before the subquery form) | error | Sorry, I couldn't answer that. (`generate_series` in `FROM`, refused twice) | 11.9 |
| What was churn in March 2025? (before the router rule) | ask | Please specify how you define churn ... | 1.1 |
| churn by month in 2025 | answer | Churn rates in 2025 ranged from 0.39% in February to 1.98% in December ... (12 rows with ended, active, and rate) | 7.7 |
| What was churn in March 2025? | answer | Churn in March 2025 was 0.59%. (matches its row) | 5.3 |
| How many trials started in 2024? | answer | Trials data starts in August 2026. | 1.3 |
| What was the trial conversion rate in the first half of 2026? | answer | Trials data starts in August 2026. | 1.5 |
| How many trials started in August 2026? | answer | In August 2026, 1,180 trials started. | 4.3 |
| What was churn in March 2025? | answer | Churn in March 2025 was 0.59%. / 27 of 4,561. Churn rate is ... (fallback line) | 7.3 |
| What share of users signed up on iOS? | answer | 33.17% of users signed up on iOS. / 10,336 of 31,165. The share ... (fallback line) | 5.6 |
| What share of 2025 signups came from India? | answer | In 2025, 20.44% of signups came from India. / 2,123 of 10,388. Share of signups ... (fallback line) | 6.2 |
| What share of 2025 signups came from India? (after accepting written-in counts) | answer | In 2025, 20.44% of signups came from India. / 2,123 of 10,388. 10,388 is the total signups in 2025, and 2,123 is the signups from India in 2025. | 6.1 |

Monthly paid churn in 2025 from my SQL (ended of active): January 24 of 4,123 (0.58%), February 17 of 4,318 (0.39%), March 27 of 4,561 (0.59%), April 41 of 4,781 (0.86%), May 30 of 5,019 (0.60%), June 32 of 5,267 (0.61%), July 34 of 5,503 (0.62%), August 34 of 5,724 (0.59%), September 60 of 7,235 (0.83%), October 129 of 7,257 (1.78%), November 134 of 7,329 (1.83%), December 148 of 7,469 (1.98%). Both series wordings matched every month.

The three "fallback line" runs led to the last change: one direct writer call (not an `answer()` call) showed the model writing "10336 of 31165. 31165 is ..." with the numbers in place of the placeholders.

### After the round 4 review

A fresh review of the three commits found five Important issues. Fixed in the owner's order, plus one from the owner. Minor 6 (the data-start reply drops the day) is left for later.

1. **The 100% check fires only on equal counts** (`e6ca746`, review 3). It needs a column named as a rate (rate, share, ratio, percent, as whole words, so "duration" no longer matches) at 100% in every row, plus two whole-number count columns that are equal in every row. Plain counts and durations never fire it. When the retry fails or comes back empty, the first answer is kept, since a rate can be 100% by definition.
2. **"None found" isn't cached** (`4cb510e`, review 2). Only answers that found something go into the answer cache.
3. **Months after the data ends are left out** (`15dc23e`, from the owner). Rows dated after 2026-09-24 are dropped from tables and charts. A partial September keeps the existing rule: the table says how many days it has, and the chart stops at August.
4. **The counts line must give the answer's rate** (`e2d24f7`, review 5). The counts are shown only when top ÷ bottom, as a percentage to two decimals, equals the rate shown. That applies to `numerator` and `denominator` columns too. If several pairs fit (any count over zero fits a 0% rate), the line is left out.
5. **A failed writer call keeps the period** (`3ea8ac1`, review 1). The counts come with the period read from the SQL.
6. **The months-first recipe is scoped** (this commit, review 4). It's now for rates over the rows active in each month, such as churn. Rates whose rows belong to one month by a date of their own, such as trial conversion by start month, keep grouping by that date.

Real runs (3 of 4):

| Question | Route | First line, then the calculation line | Seconds |
|---|---|---|---|
| Show churn by month for 2026 | answer | Churn rates in 2026 ranged from 1.56% in February to 4.49% in August ... Chart and table through August 2026, with the partial-September note. No months after the data. | 8.2 |
| What was the trial conversion rate by start month in 2026? | answer | ... 53.14% in August and 53.57% in September. Grouped by start month, no retry. | 5.7 |
| What was churn in April 2025? | answer | Churn in April 2025 was 0.86%. / 41 of 4,781. 4,781 is the paid subscriptions active at any point in April 2025, and 41 is the ones that ended in April 2025. | 6.0 |

April 2025 (41 of 4,781) matches my earlier read-only series. April and May 2026 (4.02%, 4.36%) match earlier rounds. The trial conversion run divided converted trials by converted plus canceled ones, rather than by the trials whose 14 days are over, as the semantic layer defines it. That's outside these fixes.
