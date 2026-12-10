# Talk-to-Your-Data Slackbot

A Slackbot that answers questions about Beam's data (a fictional streaming company) in plain English, using the company's own metric definitions. It's the capstone of the AI Workflows Bootcamp (Future Proof Data Science), built twice from two designs so they could be compared:

- **v1** (`src/slackbot/v1/`, Slack app `analyst-agent-arturo`), from `docs/design_v1.md`. **This is the version handed in:** it scored higher and more steadily on the eval.
- **v2** (`src/slackbot/v2/`, Slack app `R2V2`), from `docs/design_v2.md`. It stays as it was after its round 3 review fixes.

Both answer through PandasAI 3 with gpt-4.1-mini, the semantic layer in `semantic_layer/`, and a read-only database login.

## Setup

```bash
poetry install
cp .env.example .env   # then fill in the values
```

## Run

```bash
poetry run slackbot v1   # or v2; Slack Socket Mode, so it runs on your machine
poetry run pytest -q
```

The bot runs locally with your own keys; it isn't hosted for others.

## The eval

`eval/` is the course's eval kit, connected to both versions. It asks the bot 29 labeled questions (the kit's 5 examples and 24 of our own), checks each answer with plain rules (no model), and saves every run in `eval/runs/`.

```bash
BOT_VERSION=v1 poetry run python eval/run_eval.py   # or v2
```

- Questions and expected answers: `eval/ground_truth.yaml`; the SQL behind every answer: `eval/ground_truth.sql`.
- Scores, what failed, and the fix: `eval/results.md`.

## Measures

The bot uses one definition for each measure, from `semantic_layer/`:

- **Churn rate** (monthly): paid subscriptions (monthly or annual) whose end date falls in the month, divided by paid subscriptions active at any point in the month. Read from `subscriptions.end_date`, never from status.
- **Trial conversion rate**: converted trials out of trials whose 14 days are over. The trials table starts on 2026-08-01.
- **Data range**: 2022-01-01 to 2026-09-24. August 2026 is the latest complete month.

## Known limits

- PandasAI runs the code its model writes inside the bot's process. The code checks block the known routes to the operating system and files, but not every one, so run the bot only with keys you're comfortable exposing to it (for example an OpenAI key with a low spending limit).
