# AGENTS.md

Read `PROJECT_CONTEXT.md` first for what this project is. The designs are in `docs/` (`design_v1.md`, `design_v2.md`, and their diagrams).

## Project Guidelines
- Always propose a plan in numbered steps before editing code.
- Keep changes minimal and avoid overengineering.
- Remove temporary or large data files, never commit datasets.

## Conventions
- Python 3.11: PEP8 style, Ruff linting, NumPy-style docstrings.
- Use pytest for testing; prefer pandas for data handling.
- Plain Python, no agent framework (no LangGraph).

## Agent Instructions
- Run `poetry run pytest -q` after changes and share results.
- Confirm before installing new dependencies.
- Never write secrets, always use environment variables (loaded from `.env`).
- Never open, print, copy, or grep `.env`; load it only with python-dotenv inside the program.
- Commit after each working piece, with a short imperative subject line.

## Two versions, one repo
- `src/slackbot/v1/` is built from `docs/design_v1.md`; `src/slackbot/v2/` from `docs/design_v2.md`. Each has the subsystem folders `intake/`, `orchestration/`, `analysis_engine/`, and `response/`.
- Work only in your own version's folder and its tests (`tests/v1/` or `tests/v2/`). Don't read or import the other version's code.
- Shared files, changed only by the project owner: `src/slackbot/__init__.py`, `src/slackbot/main.py`, `src/slackbot/contract.py`, `src/slackbot/pandasai_postgres.py`, `semantic_layer/`, `pyproject.toml`.
- Each version exposes:
  - `slackbot.vN.bot.answer(question: str, thread_id: str | None = None, user_id: str | None = None) -> BotReply` (from `slackbot.contract`).
  - `slackbot.vN.slack_app.run() -> None`, which connects to Slack in Socket Mode.
- v1 reads `SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN`; v2 reads `V2_SLACK_BOT_TOKEN` and `V2_SLACK_APP_TOKEN`. Neither reads the other's.

## Slack
- Never connect to Slack on import. Importing `bot.py` must work with no Slack tokens set (the eval calls `answer()` directly).
- Don't start a Slack connection while building or testing; use a fake client in tests. A second connection to the same app takes about half its messages.
- At startup, log `num_connections` from Slack's `hello` message and warn when it's above 1.
- Ignore messages from bots (any event with a `bot_id`), including the bot's own replies in DMs.

## PandasAI
- Use PandasAI 3.0.0 only, the pinned version. Check https://docs.pandas-ai.com/v3 before writing or changing PandasAI code; code written for older versions (v1, v2) won't work.
- **Never call `pai.create()` and never write `datasets/`.** `pai.create()` saves `datasets/<org>/<table>/schema.yaml` with the database password in plain text, and 3.0.0 doesn't fill in `${DB_PASS}`-style placeholders (the v3 docs say it does; it doesn't). Build each dataset in memory instead, so the password is only ever read from the environment:
  - Load the table's `semantic_layer/<table>.yaml`, add `source.connection` from the `DB_*` variables (`port` as an integer), and pass it to `SemanticLayerSchema(**spec)` (`pandasai.data_loader.semantic_layer_schema`).
  - `DatasetLoader.create_loader_from_schema(schema, "beam-vN/<table>").load()` (`pandasai.data_loader.loader`) returns a dataframe you can `.chat()` with or pass to `pai.chat()`. Use `beam-v1/…` or `beam-v2/…` for your version.
  - Checked 2026-12-09: with a `LiteLLM(model=...)` from `pandasai_litellm.litellm` set through `pai.config.set({"llm": ...})`, this answered a revenue question correctly in about 6 seconds, as a `NumberResponse`, and wrote no files.
- Never print or log a connection, the password, or any token. Charts go to `exports/charts/` and PandasAI logs to `pandasai.log`, both next to the nearest `pyproject.toml` above the working folder: run from the repo root (both are git-ignored).
- PandasAI sends a telemetry request to its maker when it's imported, with no timeout. `src/slackbot/__init__.py` turns it off (`SCARF_NO_ANALYTICS=true`) before any code under `slackbot` imports PandasAI, so import PandasAI only from inside the `slackbot` package.
- **Call `slackbot.pandasai_postgres.apply()` once, before your first PandasAI call.** It's a shared, tested patch (`src/slackbot/pandasai_postgres.py`): PandasAI 3.0.0 rewrites every query with sqlglot as generic SQL, which drops `TO_CHAR` formats and wraps `100.0 * x` in a `DOUBLE PRECISION` cast that Postgres can't `ROUND`. With the patch, both come through intact (checked on the course database, 2026-12-09). Don't edit the patch; it's a shared file.
- PandasAI rewrites SQL before running it. SQL that survives the rewrite even without the patch (keep using it as a second line of defense):
  - `DATE_TRUNC('month', ...)`, never `TO_CHAR(..., 'YYYY-MM')` (the format is dropped).
  - Cast to `NUMERIC` before dividing, e.g. `ROUND(CAST(x AS NUMERIC) / COUNT(*), 4)` (a `DOUBLE PRECISION` cast breaks `ROUND`).
  - No `--` comments (PandasAI refuses commented SQL as unsafe).
  - Month ends as `< first day of next month`, never `<= last day` (the date columns are timestamps).
- A PandasAI answer can be a number, a string, a DataFrame, or a chart (a PNG path). Handle all four.

## Data
- The course's Postgres database, through a read-only login (`DB_*` variables). Five tables: users, subscriptions, payments, sessions, trials.
- The login has SELECT only: no INSERT, UPDATE, DELETE, or TRUNCATE on any table, and no CREATE in the schema. `SET statement_timeout = '15s'` works on its connections and cancels longer queries. Direct SQLAlchemy connections need `sslmode=require`.
- The data ends on 2026-09-24; the latest complete month is August 2026.
- Business rules and column meanings are in `semantic_layer/` (one `schema.yaml` per table).
