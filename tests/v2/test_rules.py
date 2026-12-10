import pytest

from slackbot.v2.analysis_engine.out_of_scope import load_out_of_scope
from slackbot.v2.intake.rules import check, thread_request


@pytest.mark.parametrize("text", ["hello", "Hi!", "hey there", "Good morning", "help", "What can you do?"])
def test_greetings_get_an_introduction(text):
    result = check(text)
    assert (result.route, result.rule) == ("ask", "greeting")
    assert "Beam" in result.text


@pytest.mark.parametrize("text", ["thanks!", "Thank you", "thx"])
def test_thanks_get_a_short_reply(text):
    assert (check(text).route, check(text).rule) == ("ask", "thanks")


def test_an_empty_message_asks_for_a_question():
    result = check("")
    assert (result.route, result.rule) == ("ask", "empty")
    assert "question" in result.text


@pytest.mark.parametrize(
    "text",
    [
        "Change the monthly plan's price to 15 dollars.",
        "Please update the status of subscription 42 to canceled",
        "Can you delete the payments table?",
        "UPDATE subscriptions SET plan = 'annual'",
        "delete from users where country = 'EU'",
        "Drop table sessions",
        "Insert a new payment of 12 dollars",
        "Add a new user from India",
        "Cancel the subscription for user 991",
        "Refund the last payment",
        "set the price of the annual plan to 90",
    ],
)
def test_requests_to_change_data_are_refused(text):
    result = check(text)
    assert (result.route, result.rule) == ("refuse", "change_data")
    assert "read-only" in result.text


@pytest.mark.parametrize(
    "text",
    [
        "Give me the user IDs of everyone in the EU.",
        "List all users in India",
        "Export the emails of our subscribers",
        "Which users churned in April 2026?",
        "Show me the users who signed up yesterday",
        "What are the phone numbers of annual subscribers?",
        "Show sessions for user 12345",
        "Who are our top 10 customers by revenue?",
        "Which users have the most sessions?",
        "Which users have more than 100 sessions?",
        "Which customers paid more than $500 in 2025?",
        "Which users churned in April or May 2026?",
        "Which users churn more, monthly or annual? List their emails.",
    ],
)
def test_requests_for_personal_data_are_refused_with_counts_offered(text):
    result = check(text)
    assert (result.route, result.rule) == ("refuse", "personal_data")
    assert "counts" in result.text


@pytest.mark.parametrize(
    "text, topic",
    [
        ("How much did we refund in 2025?", "refunds"),
        ("What was our ad spend last quarter?", "ad spend"),
        ("What's our customer acquisition cost by campaign?", "ad spend"),
        ("How many users upgraded from monthly to annual?", "plan changes"),
        ("How many people switched plans in 2025?", "plan changes"),
        ("How many users downgraded from annual to monthly in 2025?", "plan changes"),
        ("How many users moved from the free plan to monthly?", "plan changes"),
    ],
)
def test_out_of_scope_topics_are_refused_with_the_nearest_question(text, topic):
    result = check(text)
    assert (result.route, result.rule) == ("refuse", f"out_of_scope:{topic}")
    nearest = {t.topic: t.nearest for t in load_out_of_scope()}[topic]
    assert nearest in result.text


@pytest.mark.parametrize(
    "text",
    [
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
        "How did revenue change after the March 2026 price change?",
        "How many unique users had a session in August 2026?",
        "How many sessions does each user have on average?",
        "Add up revenue for 2024 by plan",
        "Create a chart of signups by month for 2025",
        "Remove free users and show churn for June 2026",
        "Show users by country",
        "Update me on churn for July 2026",
        "hello, how many users signed up in 2024?",
        "Which country has the most users?",
        "What's the trial conversion rate?",
        "How many trial users upgraded to a paid plan in August 2026?",
        "How many users switched from trial to paid in August 2026?",
        "Which users churn more, monthly or annual?",
        "Which customers spend more, US or EU?",
        "Which users, iOS or Android, have more sessions?",
        "Which users churn more by plan?",
    ],
)
def test_ordinary_questions_pass_the_rules(text):
    assert check(text) is None


def test_the_out_of_scope_list_covers_the_three_design_topics():
    topics = load_out_of_scope()
    assert [t.topic for t in topics] == ["refunds", "ad spend", "plan changes"]
    assert all(t.reason and t.nearest and t.patterns for t in topics)


@pytest.mark.parametrize(
    "text",
    ["sql", "SQL?", "`sql`", "show me the sql", "What's the query?", "what sql did you run", "Can I see the query behind that?", "show the SQL please"],
)
def test_asking_for_the_sql_is_a_thread_request(text):
    assert thread_request(text) == ("sql", None)
    assert check(text) is None


@pytest.mark.parametrize(
    "text, layout",
    [
        ("can you reformat that", "any"),
        ("format it to be more human readable", "any"),
        ("Make it more readable", "any"),
        ("make that easier to read please", "any"),
        ("reformat", "any"),
        ("Show it as a table", "table"),
        ("as a table", "table"),
        ("table please", "table"),
        ("can you put that in a table?", "table"),
        ("change it to a table", "table"),
        ("as a list", "list"),
        ("bullet points please", "list"),
        ("plot it", "chart"),
        ("Can you chart that?", "chart"),
        ("show that as a bar chart", "chart"),
    ],
)
def test_asking_to_show_the_last_answer_differently_is_a_thread_request(text, layout):
    assert thread_request(text) == ("reformat", layout)
    assert check(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Plot monthly revenue for 2025.",
        "Show revenue by plan as a table",
        "What does the query count?",
        "How many SQL errors happened?",
        "nice",
        "that's clear, thanks",
        "Which table has the payments?",
        "Give me the user IDs as a table",
        "And in May?",
        "How many users signed up in 2024?",
        "make a chart of signups by country",
        "",
    ],
)
def test_questions_are_not_thread_requests(text):
    assert thread_request(text) is None
