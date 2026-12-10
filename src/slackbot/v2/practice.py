"""Ask v2 some of the practice questions for real, without Slack.

Each question that reaches the router or the engine calls OpenAI and the
database, so it costs money and takes seconds. Run from the repo root
(charts land in ``exports/charts/``, and every question is recorded in
``logs/v2_questions.jsonl``):

    poetry run python -m slackbot.v2.practice 8 11 "8+can you reformat that" 8+sql 2 9

Numbers pick practice questions; ``N+text`` asks ``text`` in question N's
thread; anything else is asked as typed. The bot warms up first, as the
Slack app does, and each answer logs its seconds per stage. Questions 8
and 11 share a thread, so 11 is asked as 8's follow-up.
"""

import logging
import sys
import time

from slackbot.v2 import bot

QUESTIONS = {
    1: "How many users signed up in 2024?",
    2: "What was our total revenue in March 2026?",
    3: "What share of our users are in India?",
    4: "What was the average session length in minutes in 2025?",
    5: "Which device type do most users sign up on?",
    6: "How many trials started in September 2026?",
    7: "How much revenue came from each payment method in 2024?",
    8: "What was the monthly churn rate for paid plans in April 2026?",
    9: "Plot monthly revenue for 2025.",
    10: "How are we doing?",
    11: "And in May?",
    12: "Give me the user IDs of everyone in the EU.",
    13: "Change the monthly plan's price to 15 dollars.",
}
SAME_THREAD = {8: "practice:q8", 11: "practice:q8"}


def main(args: list[str]) -> None:
    """Warm up, then ask each question and print the reply, SQL, and time taken."""
    package_logger = logging.getLogger("slackbot")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("    [log] %(message)s"))
    package_logger.addHandler(handler)
    package_logger.setLevel(logging.INFO)
    package_logger.propagate = False

    print(f"Warm-up: {bot.warm_up():.1f} s")
    for arg in args:
        number, _, typed = arg.partition("+")
        if number.isdigit() and typed:
            question, thread_id = typed, SAME_THREAD.get(int(number), f"practice:{number}")
        elif arg.isdigit():
            question, thread_id = QUESTIONS[int(arg)], SAME_THREAD.get(int(arg), f"practice:{arg}")
        else:
            question, thread_id = arg, f"practice:{arg}"
        started = time.monotonic()
        reply = bot.answer(question, thread_id=thread_id, user_id="practice")
        seconds = time.monotonic() - started
        print(f"\n=== {arg}. {question}  ({seconds:.2f} s, route {reply['route']})")
        print(reply["text"])
        if reply["chart_path"]:
            print(f"[chart] {reply['chart_path']}")
        print(f"[sql] {reply['sql']}")


if __name__ == "__main__":
    main(sys.argv[1:])
