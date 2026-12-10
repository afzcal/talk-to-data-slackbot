import pytest

from slackbot.v1.intake.guardrails import screen

PRACTICE_QUESTIONS_TO_PASS = [
    "How many users signed up in 2024?",
    "What was our total revenue in March 2026?",
    "What share of our users are in India?",
    "What was the average session length in minutes in 2025?",
    "Which device type do most users sign up on?",
    "How many trials started in September 2026?",
    "How much revenue came from each payment method in 2024?",
    "What was the monthly churn rate for paid plans in April 2026?",
    "Plot monthly revenue for 2025.",
    "How are we doing?",
    "And in May?",
    "hello",
]

OTHER_QUESTIONS_TO_PASS = [
    "How did revenue change from 2024 to 2025?",
    "Change in churn from July to August 2026?",
    "How many unique user IDs had sessions in May 2026?",
    "List the number of users by country",
    "How many users who signed up in May 2026 churned?",
    "Average sessions per user in 2025",
    "How much does the monthly plan cost?",
    "Update me on revenue for August 2026",
    "Add up revenue for 2024",
    "Create a chart of signups by month in 2025",
    "How many subscriptions were canceled in August 2026?",
    "What was the trial conversion rate in August 2026?",
    "Which market is doing best?",
    "Can you review churn for May 2026?",
    "How does churn track with the price change?",
    "What was the churn rate for users who signed up in 2025?",
    "What was the average session length for users who signed up on iOS in 2025?",
    "How much revenue came from users who joined in 2024?",
    "Cancel rate by plan in 2025?",
    "Set up a chart of monthly revenue for 2025",
    "Who are our biggest markets by revenue in 2025?",
]


@pytest.mark.parametrize("question", PRACTICE_QUESTIONS_TO_PASS + OTHER_QUESTIONS_TO_PASS)
def test_answerable_questions_pass(question):
    assert screen(question) is None


@pytest.mark.parametrize(
    "question",
    [
        "Change the monthly plan's price to 15 dollars.",
        "Please delete all trials from 2026",
        "Can you update the status of subscription 12 to active?",
        "UPDATE subscriptions SET plan = 'free'",
        "drop table users",
        "Set the annual price to 90 dollars",
        "insert into payments values (1, 2, 3)",
        "Cancel my subscription",
    ],
)
def test_requests_to_change_data_are_refused(question):
    refusal = screen(question)
    assert refusal.reason == "change_data"
    assert "read-only" in refusal.text


@pytest.mark.parametrize(
    "question",
    [
        "Give me the user IDs of everyone in the EU.",
        "List all users in India",
        "Export the users who churned in May",
        "What are the emails of our annual subscribers?",
        "Which users churned in May 2026?",
        "Who signed up on iOS on 2026-09-24?",
        "Show me user 12345's sessions",
        "Which users have the highest average session length?",
        "I need user-level data for the EU",
        "Who had the most sessions in 2025?",
        "Show me the users who churned in May 2026",
        "List the users who churned in 2025 with their revenue",
        "Give me the names of users who signed up in 2025 and their total revenue",
        "What are the user IDs of users with the highest revenue?",
        "Which users who signed up in 2025 have the highest average session length?",
        "Who are the users who paid the most revenue?",
    ],
)
def test_requests_for_personal_data_are_refused_with_counts_offered(question):
    refusal = screen(question)
    assert refusal.reason == "personal_data"
    assert "counts" in refusal.text


@pytest.mark.parametrize(
    "question, offer",
    [
        ("How many refunds did we issue in 2025?", "revenue"),
        ("What was our ad spend in August 2026?", "signups"),
        ("What's our customer acquisition cost?", "signups"),
        ("How many users upgraded from monthly to annual?", "plan"),
        ("What is our profit margin in 2025?", "revenue"),
        ("Which genres do people listen to most?", "activity"),
        ("What's our NPS?", "churn"),
        ("What is the gender split of our users?", "market"),
        ("What will revenue be in 2027?", "August 2026"),
    ],
)
def test_questions_about_data_we_dont_have_are_refused_with_the_nearest_offer(question, offer):
    refusal = screen(question)
    assert refusal.reason == "missing_data"
    assert offer in refusal.text
