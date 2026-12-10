import os
import subprocess
import sys

# Counts the web requests PandasAI makes while it's imported through the slackbot package.
PROBE = """
import requests
calls = []
requests.get = lambda *args, **kwargs: calls.append(args)
import slackbot
import pandasai
print(len(calls))
"""


def test_importing_pandasai_through_slackbot_sends_no_telemetry():
    env = {key: value for key, value in os.environ.items() if key not in ("SCARF_NO_ANALYTICS", "DO_NOT_TRACK")}
    result = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, check=True)
    assert result.stdout.strip().splitlines()[-1] == "0"
