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
