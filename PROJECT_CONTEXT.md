# PROJECT_CONTEXT.md

High-level context for this project. No implementation details: those belong in the code and in each version's design (`docs/design_v1.md`, `docs/design_v2.md`).

## Project Overview

A Slackbot that lets Beam's analysts, product managers, and marketers ask questions about Beam's data in plain English and get an answer in the Slack thread within a minute. Beam is a fictional streaming company; its data sits in a Postgres database with five tables: users, subscriptions, payments, sessions, and trials.

The bot uses the company's own metric definitions (for example, what counts as churn or as revenue), states the definition and period behind each answer, and says plainly when it can't answer.

Example: "What was our paid churn rate in July 2026?" gets "3.26% of paid subscriptions active in July 2026 ended that month", with the definition and the period under it.

The bot is built twice, from two designs of the same idea, so the two can be compared. Each version is its own Slack app and runs on its own.

## System Scope

In scope:

- Questions about the five tables: counts, totals, rates, rankings, and trends, answered as a number, a short table, or a chart.
- Follow-up questions in the same Slack thread ("and June?").
- Asking one clarifying question when a question is too vague to answer.
- Refusing requests to change data, requests for user-level personal data, and questions about data Beam doesn't have (refunds, ad spend, plan changes), with the nearest question the bot can answer.
- @mentions in channels and direct messages.

Out of scope:

- Changing any data. The bot and its database login are read-only.
- Data outside the five tables, and anything after 2026-09-24, when the data ends.
- Per-user permissions: everyone who can message the bot gets the same answers.
- Long-term memory across threads.

## Architecture Summary

Both versions have the same four subsystems, in this order:

1. **Intake:** reads the Slack message, keeps what matters (the question, the thread, the user), and screens out requests the bot must not handle.
2. **Orchestration:** decides whether to answer, ask a clarifying question, or refuse, and adds what the thread has already settled for follow-ups.
3. **Analysis Engine:** PandasAI (version 3.0.0) with a semantic layer of Beam's business rules turns the question into SQL, runs it on Postgres, and returns the result.
4. **Response:** checks the result, formats the reply for Slack, and logs what happened.

Outside the system: Slack (where questions come from and answers go), Postgres (the data, read-only), and the OpenAI API (the language model behind the router and PandasAI).

How each version builds these subsystems differs; each version's design says how.

## Key Inputs and Outputs

Inputs:

- A Slack message: an @mention in a channel or a direct message, with its thread.
- The semantic layer: one description per table with its columns and business rules.
- The database, read through a read-only login.

Outputs:

- A reply in the same Slack thread: the answer, or a clarifying question, or a refusal with an alternative.
- The definition and period behind each answer, so a wrong definition is easy to spot.
- A log of each question, how it was routed, the SQL run, the answer, and the time taken.

Both versions also answer through a plain function call, without Slack, so they can be tested and compared directly.

## Design Rationale

- **Plain-English answers in the thread** meet people where they already work, without dashboards or SQL.
- **The semantic layer** keeps answers tied to the company's definitions. In testing, PandasAI without it answered churn with its own definition and got it wrong.
- **Stating the definition and period** in every reply is the main protection against a plausible but wrong number.
- **Screening before the model** and a **read-only login** mean a fooled model still can't change data or leak user-level records.
- **One clarifying question, not a guess,** for vague questions, and the latest complete month (August 2026) when no date is given, said out loud.
- **Two versions** test whether a more guarded design (the second) answers more reliably than a simpler one (the first), and at what cost in build effort and speed.
