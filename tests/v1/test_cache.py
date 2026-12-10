from slackbot.v1.orchestration.cache import AnswerCache, Cached, normalize

REPLY = {"text": "Revenue in March 2026 was $91,632.", "route": "answer", "sql": "SELECT 1", "chart_path": None}


def entry(chart_path=None):
    return Cached(reply={**REPLY, "chart_path": chart_path}, result=None, decision=None, wording=None)


def test_normalize_ignores_case_spacing_and_punctuation():
    assert normalize("  What was our total REVENUE in March 2026? ") == normalize("what was our total revenue in march 2026")
    assert normalize("Revenue in 2024 vs. 2025") != normalize("Revenue in 2024 vs 2026")


def test_a_repeated_question_gets_the_stored_answer():
    cache = AnswerCache()
    cache.put("k", entry())
    assert cache.get("k").reply == REPLY
    assert cache.get("other") is None


def test_an_entry_whose_chart_file_is_gone_is_a_miss(tmp_path):
    cache = AnswerCache()
    chart = tmp_path / "c.png"
    chart.write_bytes(b"png")
    cache.put("k", entry(str(chart)))
    assert cache.get("k") is not None
    chart.unlink()
    assert cache.get("k") is None


def test_oldest_entries_are_dropped_past_the_cap():
    cache = AnswerCache(max_entries=2)
    for key in ("a", "b", "c"):
        cache.put(key, entry())
    assert cache.get("a") is None and cache.get("c") is not None
