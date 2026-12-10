import io
import json
import os
import sys

import pandas as pd
import pytest

from slackbot.v2 import env
from slackbot.v2.analysis_engine import engine, process, server
from slackbot.v2.analysis_engine.engine import EngineRequest, EngineResult
from slackbot.v2.analysis_engine.process import EngineDied, EngineProcess, EngineTimeout

FAKE_CHILD = r"""
import json, os, sys, time
for line in sys.stdin:
    message = json.loads(line)
    if message["op"] == "crash":
        sys.exit(3)
    if message["op"] == "hang":
        time.sleep(60)
    slack = sorted(name for name in os.environ if "SLACK" in name.upper())
    reply = {"ok": True, "echo": message, "pid": os.getpid(), "slack": slack, "cwd": os.getcwd(), "names": sorted(os.environ)}
    print(json.dumps(reply), flush=True)
"""


@pytest.fixture
def no_slack(monkeypatch):
    """Start without Slack variables: importing PandasAI or LiteLLM in the test process may have loaded some."""
    for name in [name for name in os.environ if "SLACK" in name.upper()]:
        monkeypatch.delenv(name)


@pytest.fixture
def child():
    engine_process = EngineProcess(command=[sys.executable, "-c", FAKE_CHILD], timeout=10)
    yield engine_process
    engine_process.close()


def test_one_child_answers_request_after_request(child):
    first = child.call({"op": "run", "n": 1})
    second = child.call({"op": "run", "n": 2})
    assert first["echo"] == {"op": "run", "n": 1} and second["echo"]["n"] == 2
    assert first["pid"] == second["pid"]


def test_the_child_starts_in_the_repo_root_with_only_the_allowlisted_variables(child, monkeypatch):
    monkeypatch.setenv("V2_SLACK_BOT_TOKEN", "xoxb-v2")
    monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-v1")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-in-the-bots-shell")
    monkeypatch.setenv("DB_HOST", "db.example.invalid")
    reply = child.call({"op": "run"})
    assert reply["slack"] == []
    assert "GITHUB_TOKEN" not in reply["names"]
    assert {"DB_HOST", "PATH"} <= set(reply["names"])
    assert reply["cwd"] == str(process.REPO_ROOT)


def test_a_child_that_dies_is_reported_and_replaced_on_the_next_call(child):
    pid = child.call({"op": "run"})["pid"]
    with pytest.raises(EngineDied):
        child.call({"op": "crash"})
    assert child.call({"op": "run"})["pid"] != pid


def test_a_child_that_hangs_is_stopped_and_replaced(child):
    pid = child.call({"op": "run"})["pid"]
    with pytest.raises(EngineTimeout):
        child.call({"op": "hang"}, timeout=0.3)
    assert child.call({"op": "run"})["pid"] != pid


def test_close_stops_the_child(child):
    child.call({"op": "run"})
    running = child._child
    child.close()
    assert running.poll() is not None


class FakeEngineProcess:
    def __init__(self, reply=None, exc=None):
        self.reply, self.exc, self.calls = reply, exc, []

    def call(self, message, timeout=None):
        self.calls.append((message, timeout))
        if self.exc:
            raise self.exc
        return self.reply


def test_run_question_asks_the_engine_process(monkeypatch):
    answer = EngineResult("number", 0.0402, "SELECT 1", source="verified query", tokens=7)
    fake = FakeEngineProcess({"ok": True, "result": engine.to_dict(answer)})
    monkeypatch.setattr(process, "ENGINE", fake)
    request = EngineRequest("What was churn in April 2026?", metric="churn_rate", filters=("paid plans",))
    assert engine.run_question(request) == answer
    assert fake.calls == [({"op": "run", "request": engine.request_to_dict(request)}, process.RUN_TIMEOUT)]


@pytest.mark.parametrize(
    "fake, expected",
    [
        (FakeEngineProcess(exc=EngineTimeout("no reply in 45 seconds")), "EngineTimeout: no reply in 45 seconds"),
        (FakeEngineProcess(exc=EngineDied("exit code 3")), "EngineDied: exit code 3"),
        (FakeEngineProcess({"ok": False, "error": "KeyError: 'request'"}), "KeyError: 'request'"),
    ],
)
def test_a_failing_engine_process_comes_back_as_an_error_result(monkeypatch, fake, expected):
    monkeypatch.setattr(process, "ENGINE", fake)
    result = engine.run_question(EngineRequest("q"))
    assert (result.kind, result.error) == ("error", expected)


def test_warm_up_warms_the_engine_process(monkeypatch):
    fake = FakeEngineProcess({"ok": True})
    monkeypatch.setattr(process, "ENGINE", fake)
    engine.warm_up()
    assert fake.calls == [({"op": "warm_up"}, process.WARM_UP_TIMEOUT)]


def test_a_failed_warm_up_is_only_logged(monkeypatch, caplog):
    monkeypatch.setattr(process, "ENGINE", FakeEngineProcess(exc=EngineDied("exit code 1")))
    engine.warm_up()
    assert "EngineDied" in caplog.text


def test_the_server_runs_questions_and_warm_up(monkeypatch, no_slack):
    seen = []
    frame = pd.DataFrame({"month": pd.to_datetime(["2025-01-01"]), "revenue_usd": [40690.0]})
    monkeypatch.setattr(engine, "run_here", lambda request: seen.append(request) or EngineResult("dataframe", frame, "SELECT 1"))
    monkeypatch.setattr(engine, "warm_up_here", lambda: seen.append("warm"))
    request = EngineRequest("Plot monthly revenue for 2025.", shape="chart")
    reply = server.handle({"op": "run", "request": engine.request_to_dict(request)})
    assert reply["ok"] and engine.from_dict(reply["result"]).value.equals(frame)
    assert server.handle({"op": "warm_up"}) == {"ok": True, "slack_variables": 0}
    assert seen == [request, "warm"]
    assert server.handle({"op": "dance"}) == {"ok": False, "error": "unknown op 'dance'"}


def test_the_server_answers_every_line_and_survives_a_bad_one(monkeypatch):
    monkeypatch.setattr(engine, "warm_up_here", lambda: None)
    out = io.StringIO()
    server.serve(io.StringIO('not json\n\n{"op": "warm_up"}\n{"op": "run"}\n'), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [reply["ok"] for reply in replies] == [False, True, False]
    assert "JSONDecodeError" in replies[0]["error"] and "KeyError" in replies[2]["error"]


def test_slack_variables_can_be_dropped_from_the_environment(monkeypatch, no_slack):
    monkeypatch.setenv("V2_SLACK_BOT_TOKEN", "xoxb-v2")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "secret")
    monkeypatch.setenv("DB_HOST", "db.example.invalid")
    assert env.drop_slack_variables() == 2
    assert not [name for name in os.environ if "SLACK" in name.upper()]
    assert os.environ["DB_HOST"] == "db.example.invalid"
    assert env.drop_slack_variables() == 0


def test_the_real_engine_server_holds_no_slack_variable_even_after_its_libraries_load_dotenv(tmp_path):
    # PandasAI and LiteLLM each load the whole .env when imported (found 2026-12-10), Slack tokens included.
    # This starts the real server next to a stand-in .env and asks it to load its libraries.
    (tmp_path / ".env").write_text("V2_SLACK_BOT_TOKEN=xoxb-fake\nSLACK_APP_TOKEN=xapp-fake\nDB_HOST=db.example.invalid\n")
    real = EngineProcess(cwd=tmp_path, timeout=60)
    try:
        assert real.call({"op": "ping"}) == {"ok": True, "slack_variables": 0, "dotenv_seen": True}
    finally:
        real.close()


def test_warm_up_reports_and_warns_about_slack_variables_in_the_engine(monkeypatch, caplog):
    monkeypatch.setattr(process, "ENGINE", FakeEngineProcess({"ok": True, "slack_variables": 2}))
    engine.warm_up()
    assert "2 Slack variable(s)" in caplog.text


def test_the_server_clears_slack_variables_before_every_request(monkeypatch):
    seen = []

    def fake_run(request):
        seen.append([name for name in os.environ if "SLACK" in name.upper()])
        return EngineResult("number", 1, None)

    monkeypatch.setattr(engine, "run_here", fake_run)
    monkeypatch.setenv("V2_SLACK_BOT_TOKEN", "xoxb-loaded-by-a-library")
    request = json.dumps({"op": "run", "request": engine.request_to_dict(EngineRequest("q"))})
    server.serve(io.StringIO(request + "\n"), io.StringIO())
    assert seen == [[]]
