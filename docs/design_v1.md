# Talk-to-Your-Data Slackbot: design (draft, 2026-12-08)

This is a draft for steps 2 to 5 of `plan.md`, for you to change. Where I made a choice you might want to make differently, it's marked **(my pick)**.

## Purpose and output

**Purpose:** a Slackbot that lets Beam's analysts, product managers, and marketers ask questions about Beam's data in plain English and get an answer in the thread within a minute. It uses the company's own metric definitions, and when it can't answer, it says so plainly.

**Example:**

> **Teammate:** What was our paid churn rate in July 2026?
>
> **Bot:** 3.26% of paid subscriptions active in July 2026 ended that month.
> Definition: churn_rate, meaning paid subscriptions whose end date falls in the month, divided by those active at any point in it. Data runs through 2026-09-24.

The data covers five tables: users, subscriptions, payments, sessions, and trials.

## High-level flow

1. **Slack message** (an @mention or a DM) → the Slack app receives it and replies "working on it" in the thread.

2. **Intake guardrails** → refuse requests to change data, requests for user-level personal data, and questions about data we don't have, such as refunds or ad spend.

3. **Router** → decide whether to answer, ask what the user means, or refuse. If it answers, pick the tables it needs, and add the earlier question from the same thread for follow-ups.

4. **PandasAI v3, with the semantic layer** → turn the question into SQL, run it on Postgres with the read-only login, and return a number, a table, or a chart.

5. **Output checks** → catch an error or empty answer (retry once, then say it failed), and make sure the reply states its period and definition and has no user-level rows.

6. **Reply in the thread** → the answer, its definition and period, and the SQL on request. Every question, its SQL, the answer, and the time taken go to the log.

## Components and subsystems

- **System:** Talk-to-Your-Data Slackbot (solid box).

- **Subsystems (dashed boxes) and their components (solid boxes):**
  - **Intake:** Message Parser (strips the @mention and reads the thread id) and Input Guardrails.
  - **Orchestration:** Router, Thread Memory (the last question and answer in the thread), and an Answer Cache. Memory lasts only within a thread **(my pick)**. The cache lets a repeated question reuse its answer, since the data doesn't change **(my pick)**.
  - **Analysis Engine:** the PandasAI Agent and the Semantic Layer (one `schema.yaml` per table, with the Module 02 rules).
  - **Response:** Output Checks, Formatter, and Logger.

- **External environments (solid boxes):** Slack, Postgres (the course database), and the OpenAI API (used by both the router and PandasAI).

- **Arrows, each labeled:**
  - Slack → Intake: "question" (dotted, since it triggers the run)
  - Intake → Orchestration: "clean question"
  - Orchestration → Engine: "question, tables, context"
  - Engine ↔ Postgres: "SQL / rows"
  - Engine → Response: "result + SQL"
  - Response → Slack: "answer"
  - Router and PandasAI ↔ OpenAI: "prompt / completion"

## Reliability and trust

| Case | What the bot does |
|---|---|
| Vague question ("which market is doing best?") | Asks one question back: best by which measure, over which period? |
| No date given | Uses the latest complete month (August 2026) and says so in the reply **(my pick)**. |
| Data we don't have (refunds, ad spend, plan changes) | Says the data isn't there and offers the nearest thing it can answer. |
| User-level personal data, or exports of user IDs | Refuses and offers counts by market or plan instead. |
| A request to change data | Refuses: the bot is read-only, and so is its database login. |
| PandasAI errors or returns nothing | Retries once, then says it couldn't answer and suggests rewording. |
| Follow-up in a thread ("and June?") | Keeps the first question's filters and definition. |
| Every answer | States its definition and period, so a wrong definition is easy to spot. |

## Open questions for you

1. Should replies always show the SQL, or only when asked? I picked on request, to keep replies short for non-technical readers.

2. One router, or a router plus a separate clarifier? I picked one router, since lesson 4's evals tool showed that only a few questions need clarifying, and a simpler design is easier to test first.
