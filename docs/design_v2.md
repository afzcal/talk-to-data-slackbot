# Talk-to-Your-Data Slackbot: design v2 (2026-12-09)

v2 of the design for steps 2 to 5 of `plan.md`. v1 stays in `design.md`. The changes come from `design_v2_proposal.md`, which draws on the research report (`reports/Talk to your data Slackbot ideas.md`; numbers in brackets are its proposal numbers).

v2 keeps v1's shape and makes three changes. PandasAI is walled in, answers rest on verified questions and a list of what's out of scope, and thread memory becomes structured state. The diagram has the same number of components as v1: the Answer Cache comes out, and Verified Questions goes in.

## Purpose and output

**Purpose:** a Slackbot that lets Beam's analysts, product managers, and marketers ask questions about Beam's data in plain English and get an answer in the thread within a minute. It uses the company's own metric definitions, says where each answer came from, and when it can't answer, it says so plainly.

**Example:**

> **Teammate:** What was our paid churn rate in July 2026?
>
> **Bot:** 3.26% of paid subscriptions active in July 2026 ended that month.
> _Definition: churn_rate, meaning paid subscriptions whose end date falls in the month, divided by those active at any point in it. Period: July 2026. Data through 2026-09-24. Source: verified query. AI-generated answer; reply `sql` to see the query._

The data covers five tables: users, subscriptions, payments, sessions, and trials.

## High-level flow

1. **Slack message** (an @mention or a DM) → the Slack app, connected in Socket Mode, receives it and replies "working on it" in the thread. A per-user limit caps questions per minute.

2. **Rule checks** → fixed patterns refuse requests to change data, requests for personal data, and topics on the out-of-scope list, before any LLM call [6].

3. **Router** → one LLM call with three outcomes: answer, ask (one question with two or three options), or refuse. It settles the period, using the latest complete month when none is given, and adds the thread's state for follow-ups [10, 13].

4. **Analysis engine, in its own process** → PandasAI 3.0.0 gets all five schema files, the verified questions as examples, and the out-of-scope list. It turns the question into SQL and runs it on Postgres with a SELECT-only role on views without personal columns, which times out after 15 seconds. It returns a number, a table, or a chart [1, 3, 11, 12].

5. **Output checks** → the result isn't empty, rates fall between 0 and 100%, the period matches the question, no ID or email columns or links appear, and at most 20 rows are shown. On an error or a failed check, the engine retries once with the error fed back. If that fails too, the bot says whether it hit a limit or an outage and suggests two or three next steps [7, 8].

6. **Reply in the thread** → the answer with its footer (definition, period, data date, and source). Links are stripped and Slack's link previews are turned off. Replying `sql` shows the query. The log records each question, its route, the checks, the SQL, the answer, row count, tokens, time taken, and what PandasAI sent to OpenAI [5, 14, 16, 18].

## Components and subsystems

- **System:** Talk-to-Your-Data Slackbot (solid box), run as two processes. The Slack app runs Intake, Orchestration, and Response and holds the Slack tokens. The engine runs the Analysis Engine and holds only the database login and the OpenAI key.

- **Subsystems (dashed boxes) and their components (solid boxes):**
  - **Intake:** Message Parser (strips the @mention, reads the thread id, and applies the rate limit) and Rule Checks.
  - **Orchestration:** Router (answer, ask, or refuse) and Thread State: the last answer's resolved filters, definition, and period, keyed on the thread. After a restart, it is rebuilt from the bot's own replies. Other people's raw messages never go into the prompt [17].
  - **Analysis Engine (own process):** the PandasAI Agent, pinned at 3.0.0 with its own retries capped so they don't stack on ours. The Semantic Layer: one `schema.yaml` per table with the Module 02 rules, plus the out-of-scope list (refunds, ad spend, and plan changes, each with the nearest question the bot can answer). Verified Questions: 15 to 30 question-and-SQL pairs, starting from lesson 2's ten checked questions, changed only through version control and reused as test cases.
  - **Response:** Output Checks, Formatter (footer, links stripped, `sql` replies), and Logger.

- **External environments (solid boxes):** Slack, Postgres (the course database, read through the SELECT-only role), and the OpenAI API (used by both the router and PandasAI).

- **Arrows, each labeled:**
  - Slack → Intake: "question" (dotted, since it triggers the run)
  - Intake → Orchestration: "clean question"
  - Orchestration → Engine: "question, period, thread state"
  - Engine ↔ Postgres: "SELECT / rows"
  - Engine → Response: "result + SQL"
  - Response → Slack: "answer + footer"
  - Router and PandasAI ↔ OpenAI: "prompt / completion"

## Reliability and trust

| Case | What the bot does |
|---|---|
| Vague question ("which market is doing best?") | Asks one question with options: best by revenue, active subscriptions, or churn rate, and over last month or last quarter? |
| No date given | Uses the latest complete month (August 2026) and names it in the footer. |
| Data we don't have (refunds, ad spend, plan changes) | The out-of-scope list catches it: the bot says the data isn't there and offers the nearest question it can answer. |
| User-level personal data, or exports of user IDs | Rule checks refuse and offer counts by market or plan. The database views have no personal columns, and output checks block ID and email columns. |
| A request to change data | Rule checks refuse. The database role has no write grants, so a fooled model can't change anything either. |
| PandasAI errors, returns nothing, or fails a check | Retries once with the error fed back, then says whether it hit a limit or an outage and suggests two or three next steps. |
| Follow-up in a thread ("and June?") | Carries over the thread state's filters and definition, which come only from the bot's own last answer. |
| A message tries to make the bot post a link or leak data | Links are stripped and previews are off, and the engine process has no Slack token. |
| Many questions in a row | The per-user rate limit holds them. |
| Every answer | Carries the footer, so a wrong definition or period is easy to spot. |

Each row becomes a test case, and each of the five test questions is labeled with its expected route: answer, ask, or refuse [19].

## Known risk: PandasAI 3.0.0

PandasAI's last release is 3.0.0, from 2025-10-07, with no commits since 2025-10-28. Three 2026 CVEs against that version have no fix: code injection (CVE-2026-4998), path traversal in its SQL check (CVE-2026-4997), and SQL injection (CVE-2026-30273). It runs its generated Python with `exec()` inside whatever process hosts it. The walls above (the SELECT-only role, its own process, and no outbound links) make it acceptable for the course's fictional data. Before any real data, it needs a Docker sandbox or a replacement [2, 4].

## Decided

1. **SQL is shown on request, through a `sql` reply in the thread.** Replies stay short for non-technical readers, and the SQL is logged under each answer.

2. **There's one router, with no separate clarifier.** It has three outcomes and no table picking, since five tables fit in every call.

## Left out of v2

- Docker sandbox [4]: large, and needed before any real data.
- Our own SQL gate [9].
- A comparison number beside each answer [15].
- Feedback reactions [20].
- Limiting the bot to named channels [22].
- Dropping charts [23].
- Slack's AI-app APIs [24].
