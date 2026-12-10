# v2 build work log
Every builder session keeps this file current: update "Now" and the round checklist after each step, and commit the file with that step's code. Add one line to "Sessions" when you start and when you stop. If a session is cut off, the next one continues from here.

## Now
- **Review fixes** (started 2026-12-10 14:09 ET, Claude Fable 5.2). A fresh reviewer read the whole v2 build at `02a4be3`, and the owner wants its Critical and Important findings fixed before v2 merges, and nothing else. The review is outside the repo: `/Users/arturof/projects/learning/future_proof_ds_agents/modules/06_talk_to_your_data_slackbot/06_build_slackbot_mvp/reviews/v2/review.md`.
- Rules, unchanged: stay in this folder (the review is the one file outside it that may be read), never open `.env`, never start Slack, test first, ruff clean, one commit per fix with the Fable 5.2 trailer.
- Steps (the next one to do is the first unchecked):
  - [ ] 1. **C1c, check generated code before it runs** (`analysis_engine/pandasai_agent.py`, `SqlRecordingAgent.execute_code`). Reject imports other than pandas, numpy, and datetime; the names open, eval, exec, compile, `__import__`, getattr, globals, and vars; and double-underscore names and attributes. A rejection comes back as an engine error, which uses the bot's one retry.
  - [ ] 2. **C1b, start the engine with an allowlisted environment** (`env.engine_environment`), in place of "everything except Slack's". The engine's working folder stays the repo root.
  - [ ] 3. **C1a, no secret leaves in a reply** (in the bot process, where every reply passes). The reply text and its `sql` are searched for every secret value (names with KEY, TOKEN, SECRET, or PASS, plus DB_USER and DB_HOST), and a failure reply goes out instead if one is found.
  - [ ] 4. **I1, a verified match keeps its own period** (`router._decision`), and the period check doesn't fail it.
  - [ ] 5. **I2 and Minor 1, routes without terms, chart words, the period line, and the period check:**
    - A route with neither a metric nor a period isn't sent on as an answer.
    - A chart word in the typed message gives a chart.
    - A missing period line is filled from the SQL's bounds, or says "as asked".
    - The period check accepts correct bounds written other ways (such as `EXTRACT(YEAR ...) = 2024`) instead of matching substrings.
  - [ ] 6. **I3, one line per series** (`response/formatter.py`, `response/charts.py`): a long frame is pivoted, and two or more series get a line each and a legend, with a test for the long and the wide form.
  - [ ] 7. **I4, rule checks** (`intake/rules.py`, `analysis_engine/out_of_scope.yaml`): trial-upgrade questions and comparisons such as "Which users churn more, monthly or annual?" pass; requests for the people themselves are still refused.
  - [ ] 8. **Real runs:** at most 6 `answer()` calls, on practice questions only. One of them is the reviewer's harmless probe from C1 (a column holding `LLM_MODEL`), which must no longer show the setting.
  - [ ] 9. **Wrap-up:** an "After review" section in `BUILD_NOTES.md`, this log closed, and the report.
- Left alone on purpose: the review's Minor items 2 to 8 and its Recommendations for the owner.
- Real `answer()` calls used for the review fixes: 0 of 6.
- Last commit: see `git log`; this file is committed with each step.
- Uncommitted changes: none. `.scratch/` (outside git) holds probes and the real-run outputs.

## Verified-match fix, as built
- **Verified-match fix and its follow-up: done** (2026-12-10; the fix from 11:35 to 11:54 ET, the follow-up from 12:06 to 12:11 ET). Rounds 1 to 3 and this fix are written up in `BUILD_NOTES.md` (the fix and its follow-up under "After round 3: verified-match fix").
- **The bug** (from the owner's testing): a question asking for a single total was answered with a verified query that breaks the same measure down by a category, and the reply said "Source: verified query". The cause is in `orchestration/router.py`, `_decision`: `checked = by_id(_text(data, "verified_id")) or match(standalone)`. The router model's `verified_id` was trusted and never checked; the strict matcher, `verified.match` (the same words as a verified question, case and punctuation aside), ran only when the model named nothing.
- **The fix, and nothing more:** `checked = match(standalone)`. The list of verified questions and the `verified_id` key come out of the router's prompt, along with any code that only served them. No change to `verified.yaml`, and no similarity scoring, new fields, or new checks. Anything more goes into the report, not the code.
- Steps of the fix (all done):
  - [x] 1. **Start.** Read this log, `AGENTS.md`, `router.py`, and `verified.py`. The tree was clean at `9877a6f`, 432 tests passed, and ruff was clean.
  - [x] 2. **Tests first,** offline, with a stand-in router reply (`tests/v2/test_router.py`, `tests/v2/test_bot.py`). Before the fix, 3 failed as they should (the near miss at the router, the near miss's engine request through `bot.answer`, and a test that the prompt no longer lists verified questions or asks for an id) and 2 passed (exact wording and the rewritten follow-up, which the old code already handled and the fix must keep):
    - A near miss gets no verified query even when the router names one: for "How many users signed up in 2025?", a router reply naming `signups_by_country_2025` ("How many users signed up in each market in 2025?") gives a decision, and an engine request, with no verified id.
    - The exact wording of a verified question, with different case and punctuation, still matches.
    - A follow-up that the router rewrites word for word into a verified question still matches.
  - [x] 3. **Fix `router.py`** as above, committed with the tests. `_decision` has `checked = match(standalone)`. The "Checked questions" list and the `verified_id` key are out of the prompt (8,280 characters before, 6,559 after), `by_id` and `load_verified` are no longer imported there, and `_action` no longer reads `verified_id`. 435 tests pass and ruff is clean. Two older router tests changed with it: `test_a_question_matching_a_verified_one_carries_its_id` asserted the bug itself (a differently worded question getting the id the model named) and gave way to the near-miss test, and `test_every_verified_question_has_a_listed_metric` now takes `load_verified` from `verified.py`.
  - [x] 4. **Real check:** 4 of 4 `answer()` calls used, one per question, at 11:47 ET. Three came out as expected and one didn't. The outputs are in `.scratch/real_run_fix_q1.txt` and `.scratch/real_run_fix_q2_q4.txt`, and these four are the first lines of `logs/v2_questions.jsonl`.
    - "How many users signed up in 2025?": AI-written SQL, as expected. One total, 10,388 (the sum of the four markets in `verified.yaml`), in 5.86 s.
    - "How much revenue did each plan bring in during 2025?": **AI-written SQL, where the verified query was expected**, in 5.54 s. See "What the real check left open" below.
    - "What was our total revenue in March 2026?": verified query, as expected. \$91,632, in 2.41 s.
    - "What was the monthly churn rate for paid plans in April 2026?": verified query, as expected. 4.02%, in 3.05 s.
  - [x] 5. **Wrap-up:** 435 tests pass (426 in `tests/v2/`), ruff is clean, the commits are made, this log is closed, and `BUILD_NOTES.md` has the section "After round 3: verified-match fix".
- **What the real check left open:** a question worded exactly like a verified one could still miss its query, when the router rewrites it (call 2). The router model rewrote "How much revenue did each plan bring in during 2025?" as "What is the revenue by plan for 2025?" and named no metric or period. `match(standalone)` reads the rewrite, so nothing matched. PandasAI then returned revenue by month and plan: right numbers, but 24 rows where the question asked for 2, and a reply with no definition or period line. It was reported, not built, as the brief said.
- **Follow-up, approved by the owner** (the coordinator's message, 12:06 ET): try the message as typed first, `checked = match(question) or match(standalone)` in `router._decision`. Nothing else. Steps (all done):
  - [x] 6. **Test first,** offline: the exact wording of a verified question matches even when the stand-in router reply rephrases it (call 2's case): `test_the_exact_wording_matches_even_when_the_router_rephrases_the_question` in `tests/v2/test_router.py`. It failed before the change with no verified id, no metric, and no period, as in call 2's log; the other 435 tests passed.
  - [x] 7. **Change `router._decision`** to `checked = match(question) or match(standalone)`, committed with the test. 436 tests pass (427 in `tests/v2/`), the near miss and the word-for-word follow-up among them, and ruff is clean. An offline rehearsal of the real call through `bot.answer` (stand-ins for the router model, the engine, and the sentence writer) gave the two plan totals with "Source: verified query", whether the stand-in reply rewrote the question or not.
  - [x] 8. **One real `answer()` call only,** at 12:09 ET: "How much revenue did each plan bring in during 2025?" came from the verified query in 2.86 s (`.scratch/real_run_followup_q2.txt`). The reply: "Revenue by plan for the year 2025 shows the Monthly plan with the highest revenue of \$487,440 and the Annual plan with \$205,500.", then the two plans as a table, the definition and period line, and "Source: verified query". The router rewrote the question again ("What is the revenue by plan for the year 2025?"), and the typed message matched anyway.
  - [x] 9. **Wrap-up:** this log, the "After round 3: verified-match fix" section of `BUILD_NOTES.md` (a new part, "Follow-up: the message as typed is matched first"), and the commit.
- Real `answer()` calls: 4 of 4 for the fix and 1 of 1 for the follow-up. `logs/v2_questions.jsonl` holds exactly these five.
- **Still open** (in `BUILD_NOTES.md`): the router can hand over a rewrite with no metric or period, as in call 2, which leaves a question that isn't worded like a verified one without a definition or period line; and paraphrases of verified questions go to PandasAI.
- `poetry run python .scratch/check_proposed_typed_match.py` replays four stand-in replies through the router as it was before the follow-up (`match(standalone)`, patched in memory) and as it is now, offline.
- To ask a question for real: `poetry run python -m slackbot.v2.practice "<question>" …` (a question that isn't a number is asked as typed, each in its own thread). Run with no question, it only warms up, which shows whether OpenAI and the database answer before a call is spent.
- The question log is cleared between phases by whoever runs them: when the review fixes started, `logs/v2_questions.jsonl` held only the reviewer's three real calls.

## Round 3, as built
- Round 3 of 3 ran on 2026-12-10 from 10:15 to 11:09 ET. Steps 1 to 9 below are all done. `BUILD_NOTES.md` has the round 3 write-up: what was built, the choices, the 12 real runs, seconds per stage, three replies before and after, problems, and what's left undone.
- Real answer() calls used in round 3: 12 of 12. Batch 1: questions 8, 11, "can you reformat that" and "sql" in question 8's thread (neither reaches OpenAI or the database, counted anyway), and 2. Batch 2: 9, 5, 7, and 10. Batch 3: 5 again (after a fix) and 6. Last call: 2 with the final code. Outputs: `.scratch/real_run_r3_batch1.txt` to `batch4.txt`. `logs/v2_questions.jsonl` held exactly these 12 when the round ended; the file wasn't there when the verified-match fix started (`logs/` held only `slack_round3.log`, a Slack run that started at 11:12 and logged no question). A dry run of all 19 verified questions with no OpenAI call (`.scratch/dry_run.py`) doesn't count.
- If the owner sends changes after the Slack test, start from "Not verified for real" below.
- What each step built:
  1. **Engine API.** `EngineRequest` has `verified_id`, `feedback`, `period_start`, and `period_end`; `EngineResult` has `source`, `retries`, `tokens`, and `prompt`. `engine.run_here()` runs a verified id's SQL directly (`pandasai_agent.run_sql`) and everything else through PandasAI with `MAX_RETRIES = 0`, always asking for a dataframe with named columns. Errors come back as one scrubbed line (`short_error`, `_scrub`), Postgres NUMERIC values as floats, and `to_dict` / `from_dict` (plus the request pair) carry results between processes.
  2. **Engine in its own process.** `analysis_engine/process.py` (`EngineProcess`: one child, one lock, a 45-second reply timeout, restart after a death or a hang, stopped at exit) and `analysis_engine/server.py` (the child loop: ops `ping`, `warm_up`, and `run`; keeps stdout for the protocol; drops Slack variables at start, after its libraries load, and before every request). `engine.run_question()` and `engine.warm_up()` call the child; the child calls `engine.run_here()` and `engine.warm_up_here()`.
  3. **Router.** `orchestration/router.py`: loose parsing (`_parse`, `_action`, `_filters`), `METRICS` with plain labels and definitions (12 listed), the period in words with `period_start` / `period_end`, a verified match (`verified.match` on exact wording only since the verified-match fix; in round 3 the model's `verified_id` came first; the verified entry supplies the metric and a missing period), `pending` (the bot's own clarifying question), tokens, and a fourth action, `reformat` with a `layout`. A failed router falls back to the question as asked plus the thread's metric, definition, and filters.
  4. **Thread memory.** `orchestration/thread_state.py`: `ThreadState` has `label` and `sql` (capped at 2,500 characters; both ride in the Slack metadata, neither goes into the router prompt). `ThreadStore` is a bounded per-thread store with four shared instances: `STORE` (states), `ANSWERS` (`LastAnswer`), `PENDING`, and `REPLIED`. `tests/v2/conftest.py` empties them for each test.
  5. **Rules.** `intake/rules.py`: `thread_request(text)` returns `("sql", None)`, `("reformat", layout)`, or None, matching only when every word of a short message is in a small vocabulary. `check()` lets these through.
  6. **Response.** `response/checks.py` (four checks and `feedback()`), `response/dates.py` (months written out, `split_partial_month()`), `response/charts.py` (zero-based value axis), `llm.py` and `response/sentence.py` (the guarded opening sentence and its `fallback()`), `response/formatter.py` (`present()`, `compose()`, `footer()`, `strip_links()`, `failure_reply()`), and `response/logger.py` (the question log).
  7. **`bot.answer`.** Rules, then thread requests (`_show_sql`, `_reformat`) from memory, then router, then `_ask_engine()` (one retry with the reason and the SQL fed back, `verified_id` dropped, no retry after a limit), then present, sentence, compose (guarded: a result that can't be laid out gets a failure reply), thread state, and last answer. Every reply goes through `_Stages.finish()`, which writes the console line and the question log.
  8. **Parser and `slack_app`.** `parse_event` marks a channel thread reply without any mention as `unmentioned`, and drops channel `message` events that mention anyone. `handle_event` answers an unmentioned reply only when `thread_state.REPLIED` says the bot replied in that thread; when it doesn't know, `_read_thread` asks `conversations.replies` once, remembers yes or no, and rebuilds the state. A chart goes out as one `files_upload_v2` with the reply text as `initial_comment`, and the working message is deleted. Posts carry `unfurl_links=False` and `unfurl_media=False`. If Slack refuses an answer's metadata, it's sent again without.
  9. **Wrap-up.** 12 real calls, the fixes they led to, `BUILD_NOTES.md` round 3, and the report.
- **Not verified for real** (unit-tested only, because the 12 calls were used or it needs Slack):
  - "And in May?" taking the verified path through `verified.match` (in the real run it went through PandasAI, correctly, in 8.1 s). Since the verified-match fix the router no longer sees the verified wording, so its rewrite is less likely to be word for word.
  - A verified match supplying its own metric (question 5's reply had no definition line in its real run; the fix came after).
  - Everything in Slack: the footer's italics split around `sql`, a chart as one message with its numbers, the working message being deleted, and unmentioned thread replies.
- **Not built:** the design's database views without personal columns (the login can't create views); reformatting after a restart; thread state on chart answers.

## Round 3 checklist
- 1, design: verified questions (15 or more, each checked against the database). **Done**: `bbd7d1b` (19 pairs, 19 of 19 match, offline rule and safety tests) and `a53e98b`. They're wired into the engine (direct path and prompt examples). The router matches a question to one (`verified_id`; by exact wording only since the verified-match fix), and `bot.answer` passes it to the engine.
- 1, design: out-of-scope list in the engine. **Done**: the topics and reasons go into every PandasAI prompt (`engine.build_prompt`).
- 1, design: analysis engine in its own process, with no Slack tokens. **Done** (`process.py`, `server.py`; `tests/v2/test_process.py` checks the child's environment has no Slack variable).
- 1, design: output checks. **Done** (`response/checks.py`, run in `bot._ask_engine`; the 20-row cap and link stripping are in the formatter).
- 1, design: footer. **Done** (`formatter.footer`): definition, period, and filters on one italic line; data date, source, and the `sql` hint on the next.
- 1, design: logger. **Done** (`response/logger.py`, written from `bot._Stages.finish`).
- 1, design: `sql` replies. **Done** (`rules.thread_request`, `bot._show_sql`; after a restart the SQL comes from the thread state's metadata).
- 2, answer format (an opening sentence that answers every part, value with unit, plain definition and period line, sentence then readable table). **Done**, and seen with the real model in 8 answers.
- 3, charts (zero axis for amounts, numbers in the same message, through the last complete month with the days-of-data note). **Done**: the reply text carries the numbers and the note, and the Slack app sends text and image as one message.
- 4, reshaping the last answer without re-running. **Done** (`bot._reformat`: rules first, the router's `reformat` action second; "any" cycles plain or table to list, list or chart to table).
- 5, thread follow-ups without a mention. **Done** offline (fake Slack client); the owner tests it in Slack.
- Fix: router ValueError and a fallback that names what was asked. **Done** (loose parsing; named columns from the engine; `sentence.fallback` names the question when the router gave no terms).
- Fix: log why each retry happens. **Done**: PandasAI's regenerations (`retry_reasons`) and the bot's own retry ("Retrying the engine once: ...") go to the console and to `retries` in the question log.
- Fix: code-style captions ("churn_rate · April 2026 · paid plans"). **Done** (the footer uses the plain definition; the sentence guard rejects code-style names).
- Fix: chart value axis starting near the data instead of zero. **Done** in `response/charts.py` (every value axis includes zero).
- Fix: "reformat that" re-running the question. **Done** (item 4).

## Decisions and gotchas
- **Commands, from the repo root:**
  - `poetry -C . run pytest -q`
  - `poetry -C . run ruff check src tests`
  - `poetry -C . run python -m slackbot.v2.analysis_engine.verified` checks all verified SQL against the database (doesn't count toward the 12).
  - `poetry -C . run python -m slackbot.v2.practice 8 11 "8+can you reformat that" 8+sql 2 9` warms up, asks, and prints seconds per stage (`N+text` asks `text` in question N's thread). Every call counts toward the 12.
  - `poetry -C . run python .scratch/dry_run.py [verified ids]` sends verified questions through `answer()` with no OpenAI call (a hand-made router decision and the fallback sentence); it writes its log to `.scratch/`, and doesn't count.
  - `poetry -C . run python .scratch/probe_real_child_env.py` starts the real engine child and prints how many Slack variables it holds (0 expected).
  - `.scratch/check_sql.py "$PWD/.env" "<sql>" …` runs read-only SQL directly.
  - Never open `.env`; code loads it with python-dotenv.
- **Pipe test output with `set -o pipefail`.** `pytest … | tail -1 && git commit` committed a failing state once (`bbd7d1b`, fixed in `a53e98b`).
- **Ruff here enables BLE001, RUF100, RUF012, TRY004, and I001 (import order), but not E402.** Catch-all excepts carry `# noqa: BLE001 - <reason>`.
- **The offline safety net** (`tests/v2/conftest.py`): an autouse fixture blocks `litellm.completion`, `pandasai_litellm.litellm.completion`, `env.load`, `env.load_engine_env`, and the real engine process (`process.ENGINE`). A test that needs one patches it again, or keeps its own reference, as `test_env.py` does.
- **PandasAI and LiteLLM load the whole `.env` on import** (`pandasai/helpers/session.py`, `litellm/_process_defaults.py`), Slack tokens included, in any process that imports them: the engine child and the pytest process. The engine drops Slack variables again (`env.drop_slack_variables`); tests that count them start from the `no_slack` fixture.
- **PandasAI quirks:**
  - `pai.config.set()` replaces the whole config, so set the LLM and `max_retries` in one call (`pandasai_agent.configure`).
  - Its first chat costs about 0.3 s of setup, which warm-up absorbs with an offline chat (`_prime`).
  - `ChartResponse.__str__` opens an image viewer: never `str()` it.
  - Its LiteLLM wrapper sends only one user message, with no temperature.
  - It re-counted every table on every question until `PooledSqlLoader` cached the counts.
- **A verified match means the same words** as a verified question, case and punctuation aside: `verified.match` on the message as typed, then on the router's standalone question, in `router._decision`. The router model doesn't see the verified questions and isn't asked for an id. When it was (round 3), it named a verified breakdown for a question that asked for one total, and the id was trusted. A paraphrase ("Plot monthly revenue for 2025.") or a follow-up the router words differently goes to PandasAI, which still gets the verified questions for its metric as examples. The typed message comes first because the model rewrites questions that are already complete: it did so in the fix's real call 2, which then missed its verified query, and again in the follow-up's call, which matched.
- **Never call `logging.basicConfig` in the bot.** PandasAI's own `basicConfig` then no-ops and `pandasai.log` stops being written. The bot logs through the `slackbot` logger only.
- **Bolt** falls back to v1's `SLACK_SIGNING_SECRET` unless `signing_secret=""` is passed.
- **Thread state rides on each answer as Slack message metadata** (`r2v2_answer`, flat strings), and is rebuilt with `conversations.replies(include_all_metadata=True)`. A chart answer sent with `files_upload_v2` can't carry metadata, so its state lives in memory only.
- **The rate limit applies in the Slack app, not in `answer()`,** so the owner's eval isn't throttled.
- **Speed (round 2):** rule replies take under 0.1 ms, the router 0.7 to 1.4 s, and the engine 2.5 to 4.3 s. Most of the engine time is gpt-4.1-mini writing about 170 tokens of code; the prompt is about 3,700 tokens and mostly cached. Verified matches skip PandasAI entirely. The opening-sentence call adds about 0.7 s.
- **Speed (round 3):** a verified answer takes 2.6 to 4.5 s: router 1.4 to 2.7 s (its prompt is now about 2,000 tokens), engine 0.1 s, and the opening sentence 0.9 to 1.8 s. A PandasAI answer took 8.1 s (engine 4.4 s). One call had a 4.9 s router and a 2.0 s sentence (OpenAI latency). Warm-up takes 6.4 to 8.6 s.
- **Speed (verified-match fix):** the router's prompt is 6,559 characters (8,280 with the list of verified questions). In the 4 real calls a router call took 1.1 to 1.6 s and used 1,623 to 1,675 tokens, prompt and reply together. The two verified answers took 2.4 and 3.1 s; the two PandasAI answers took 5.5 and 5.9 s (engine 2.8 and 3.2 s). Warm-up took 6.2 to 7.1 s. The follow-up's verified answer took 2.9 s (router 0.8 s, engine 0.15 s, opening sentence 1.9 s).
- **Data facts:** the data ends 2026-09-24, so August 2026 is the last complete month and September 2026 has 24 days. Sessions has 4.3 million rows; users 31,165; paid churn was 4.02% in April 2026 and 4.36% in May 2026.
- **Round 2 replies, the "before" for the report:**
  - Q2: `*$91,632*` + `_revenue · March 2026_`
  - Q8: `*4.02%*` + `_churn_rate · April 2026 · paid plans_`
  - Q9: `*Monthly revenue, 2025*` + `_revenue · each month of 2025_`, with the chart as a separate message and the axis starting near \$40,000.

## Sessions
- 2026-12-09 to 2026-12-10, Claude Opus 5.5: rounds 1 and 2 (see `BUILD_NOTES.md`).
- 2026-12-10 10:15 to 10:23 ET, Claude Opus 5.5 (xhigh): started round 3. Added 19 verified questions checked against the database (19 of 19 match) and the engine's env loader that drops Slack variables, and drafted the round 3 engine tests (in `.scratch/`). Paused on the owner's request before writing the engine code; no real `answer()` calls used.
- 2026-12-10 10:25 ET, Claude Fable 5.2: took over round 3 at step 1 (engine API). The repo matched this log: clean tree, 225 tests passing, ruff clean.
- 2026-12-10 10:25 to 11:09 ET, Claude Fable 5.2: finished round 3 (steps 1 to 9). 432 tests pass (423 in `tests/v2/`), ruff is clean, and all 12 real `answer()` calls are used. Stopped with nothing in progress.
- 2026-12-10 11:35 ET, Claude Fable 5.2: started the verified-match fix (the router model's `verified_id` put a verified breakdown under a question that asked for one total). The repo matched this log (clean tree at `9877a6f`, 432 tests passing, ruff clean), except that `logs/v2_questions.jsonl` wasn't there.
- 2026-12-10 11:35 to 11:54 ET, Claude Fable 5.2: built the verified-match fix (`e49774a`) and wrote it up. 435 tests pass (426 in `tests/v2/`), ruff is clean, and all 4 real `answer()` calls are used. Three came out as expected; the fourth, a question worded exactly like a verified one, went to AI-written SQL because the router rewrote it (see "Open" under "Now"). Stopped with nothing in progress.
- 2026-12-10 12:06 ET, Claude Fable 5.2: started the follow-up the owner approved: match the message as typed before the router's rewrite. The repo matched this log (clean tree at `6df15d6`).
- 2026-12-10 12:06 to 12:11 ET, Claude Fable 5.2: built the follow-up (`abccb55`): `checked = match(question) or match(standalone)`, test first. 436 tests pass (427 in `tests/v2/`), ruff is clean, and the one real `answer()` call came from the verified query. Stopped with nothing in progress.
- 2026-12-10 14:09 ET, Claude Fable 5.2: started the review fixes (C1, I1, I2 with Minor 1, I3, and I4 of the review of `6031095..02a4be3`). The repo matched this log: clean tree at `02a4be3`, 436 tests passing, ruff clean.
