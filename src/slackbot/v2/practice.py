"""Ask v2 some of the practice questions for real, without Slack.

Each question calls OpenAI and the database, so it costs money and takes
seconds. Run from the repo root (charts land in ``exports/charts/``):

    poetry run python -m slackbot.v2.practice 1 2 9

Questions 8 and 11 share a thread, so 11 is asked as 8's follow-up.
"""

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


def main(numbers: list[int]) -> None:
    """Ask each numbered question and print the reply, SQL, and time taken."""
    for number in numbers:
        question = QUESTIONS[number]
        started = time.monotonic()
        reply = bot.answer(question, thread_id=SAME_THREAD.get(number, f"practice:q{number}"), user_id="practice")
        seconds = time.monotonic() - started
        print(f"\n=== {number}. {question}  ({seconds:.1f} s, route {reply['route']})")
        print(reply["text"])
        if reply["chart_path"]:
            print(f"[chart] {reply['chart_path']}")
        print(f"[sql] {reply['sql']}")


if __name__ == "__main__":
    main([int(n) for n in sys.argv[1:]])
