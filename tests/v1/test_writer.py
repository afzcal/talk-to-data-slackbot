import json

import pytest

from slackbot.v1.response import writer
from slackbot.v1.response.writer import Wording, write

SQL = "SELECT SUM(amount_usd) FROM payments WHERE payment_date >= '2025-05-01' AND payment_date < '2025-06-01'"
METHODS = "method  revenue\ncard    185,530\npaypal   76,960"


@pytest.fixture
def llm(monkeypatch):
    calls = []

    def use(reply):
        def fake(messages):
            calls.append(messages)
            if isinstance(reply, Exception):
                raise reply
            return reply if isinstance(reply, str) else json.dumps(reply)

        monkeypatch.setattr(writer, "_call_llm", fake)
        return calls

    return use


def test_a_single_value_goes_into_the_sentence_exactly_as_python_formatted_it(llm):
    calls = llm({"sentence": "Revenue in May 2025 was {value}.",
                 "definition": "Revenue is cash collected: the sum of payments taken from May 1 to May 31, 2025."})
    wording = write("What was revenue in May 2025?", SQL, value="$52,700")
    assert wording == Wording("Revenue in May 2025 was $52,700.",
                              "Revenue is cash collected: the sum of payments taken from May 1 to May 31, 2025.")
    user = calls[0][-1]["content"]
    assert "$52,700" in user and SQL in user


def test_a_sentence_with_the_value_written_out_is_accepted(llm):
    llm({"sentence": "Revenue in May 2025 was $52,700.", "definition": "Cash collected in May 2025."})
    assert write("What was revenue in May 2025?", SQL, value="$52,700").sentence == "Revenue in May 2025 was $52,700."


def test_an_invented_number_falls_back_to_a_plain_sentence(llm):
    llm({"sentence": "Revenue in May 2025 was {value}, up 12% from April.", "definition": "Cash collected."})
    assert write("What was revenue in May 2025?", SQL, value="$52,700").sentence == "The answer is $52,700."


def test_a_table_sentence_may_quote_numbers_from_the_table(llm):
    llm({"sentence": "In 2024, card brought in the most revenue, $185,530, ahead of PayPal at $76,960.",
         "definition": "Revenue is cash collected in 2024, by payment method.",
         "headers": ["Payment method", "Revenue (USD)"]})
    wording = write("How much revenue came from each payment method in 2024?", "SELECT ...", table=METHODS,
                    columns=["method", "revenue"])
    assert wording.sentence.startswith("In 2024, card")
    assert wording.headers == ["Payment method", "Revenue (USD)"]


def test_headers_of_the_wrong_length_are_dropped(llm):
    llm({"sentence": "Card brought in the most.", "definition": "Cash collected in 2024.", "headers": ["Method"]})
    assert write("Revenue by method in 2024?", "SELECT ...", table=METHODS, columns=["method", "revenue"]).headers is None


def test_code_style_names_are_cleaned_out_of_the_lines(llm):
    llm({"sentence": "The churn_rate in April 2026 was {value}.",
         "definition": "`churn_rate`: churned_count divided by active_count, April 2026"})
    wording = write("Churn in April 2026?", "SELECT ...", value="4.02%")
    assert wording.sentence == "The churn rate in April 2026 was 4.02%."
    assert wording.definition == "churn rate: churned count divided by active count, April 2026."


def test_a_failed_call_gives_a_plain_sentence_and_no_definition(llm):
    llm(RuntimeError("API down"))
    assert write("How many users signed up in 2024?", "SELECT ...", value="6,014 users") == Wording("The answer is 6,014 users.", "")


def test_a_text_answer_falls_back_to_itself(llm):
    llm("not json")
    wording = write("Which device type do most users sign up on?", "SELECT ...", text="Web, with 10,466 signups.")
    assert wording.sentence == "Web, with 10,466 signups."


def test_the_prompt_keeps_the_data_dates_and_asks_for_plain_words(llm):
    calls = llm({"sentence": "{value}", "definition": "x"})
    write("q", "SELECT 1", value="1")
    system = calls[0][0]["content"]
    assert "2026-09-24" in system and "24 days" in system
    assert "No table or column names" in system


def test_bare_large_numbers_get_thousands_separators_but_years_dont(llm):
    llm({"sentence": "Most users, 10466 of them, sign up on Web; 6014 joined in 2024.", "definition": "All signups."})
    wording = write("Which device type do most users sign up on?", "SELECT ...", text="Web with 10466 signups and 6014")
    assert wording.sentence == "Most users, 10,466 of them, sign up on Web; 6,014 joined in 2024."


def test_the_prompt_keeps_table_sentences_short(llm):
    calls = llm({"sentence": "x", "definition": "y"})
    write("q", "SELECT 1", table="a b", columns=["a", "b"])
    assert "at most the top two rows" in calls[0][0]["content"]
