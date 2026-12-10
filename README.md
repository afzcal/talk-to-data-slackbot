# Talk-to-Your-Data Slackbot

A Slackbot that answers questions about Beam's data (a fictional streaming company) in plain English, using the company's own metric definitions. It's the capstone of the AI Workflows Bootcamp (Future Proof Data Science), built twice from two designs so they can be compared:

- **v1** (`src/slackbot/v1/`, Slack app `analyst-agent-arturo`): from `docs/design_v1.md`.
- **v2** (`src/slackbot/v2/`, Slack app `R2V2`): from `docs/design_v2.md`.

Work in progress.

## Setup

```bash
poetry install
cp .env.example .env   # then fill in the values
```

## Run

```bash
poetry run slackbot v1   # or v2
poetry run pytest -q
```
