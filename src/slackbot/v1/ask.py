"""Ask v1 questions from the terminal, without Slack, and time each answer.

Usage (from the repo root, so charts land in exports/charts/):
    poetry run python -m slackbot.v1.ask "How many users signed up in 2024?" ["next question" ...]
    poetry run python -m slackbot.v1.ask --thread T1 "What was the monthly churn rate ..." "And in May?"
    poetry run python -m slackbot.v1.ask --cold "..."   # skip the warm-up, as the eval's first call does

It warms up first, as the Slack app does at startup, and logs each question's seconds
per stage (intake, router, engine, response). Each question is a real call: it uses
OpenAI and the database.
"""

import argparse
import logging
import time

from slackbot.v1.bot import answer, warm_up


def main(argv: list[str] | None = None) -> None:
    """Run each question through ``answer()`` and print the reply, route, SQL, and time."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("questions", nargs="+")
    parser.add_argument("--thread", default=None, help="thread id shared by all the questions")
    parser.add_argument("--cold", action="store_true", help="skip the warm-up")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not args.cold:
        start = time.perf_counter()
        warm_up()
        print(f"Warm-up: {time.perf_counter() - start:.1f}s", flush=True)
    for question in args.questions:
        start = time.perf_counter()
        reply = answer(question, thread_id=args.thread, user_id="cli")
        seconds = time.perf_counter() - start
        print(f"Q: {question}\n{seconds:.1f}s, route={reply['route']}")
        print(reply["text"])
        if reply["chart_path"]:
            print(f"chart: {reply['chart_path']}")
        if reply["sql"]:
            print(f"SQL:\n{reply['sql']}")
        print("-" * 60, flush=True)


if __name__ == "__main__":
    main()
