import pytest

from slackbot.v1.analysis_engine.code_check import UnsafeCodeError, check_code

SAFE = [
    'import pandas as pd\ndf = execute_sql_query("SELECT COUNT(*) AS n FROM users")\nresult = {"type": "number", "value": int(df["n"].iloc[0])}',
    "import numpy as np\nimport pandas\nfrom pandas import DataFrame\nresult = {'type': 'number', 'value': float(np.mean([1, 2]))}",
    'df = execute_sql_query("SELECT plan, COUNT(*) AS n FROM subscriptions GROUP BY plan")\ndf["share"] = df["n"] / df["n"].sum()\nresult = {"type": "dataframe", "value": df}',
]


@pytest.mark.parametrize("code", SAFE)
def test_ordinary_pandas_code_passes(code):
    check_code(code)


@pytest.mark.parametrize(
    "code, named",
    [
        ("import os\nresult = {'type': 'string', 'value': str(os.environ)}", "import os"),
        ("import subprocess", "import subprocess"),
        ("import socket", "import socket"),
        ("import sys", "import sys"),
        ("import matplotlib.pyplot as plt", "import matplotlib.pyplot"),
        ("from os import environ", "from os import"),
        ("from pandas.io.common import os", "os"),
        ("x = __import__('os')", "__import__"),
        ("x = eval('1 + 1')", "eval"),
        ("exec('x = 1')", "exec"),
        ("x = open('/etc/hosts').read()", "open"),
        ("x = compile('1', 'f', 'eval')", "compile"),
        ("x = getattr(pd, 'io')", "getattr"),
        ("x = globals()", "globals"),
        ("x = vars()", "vars"),
        ("x = ().__class__.__bases__", "__bases__"),
        ("x = __builtins__", "__builtins__"),
        ("x = pd.io.common.os.environ", "os"),
        ("x = np.sys.modules", "sys"),
    ],
)
def test_code_that_reaches_outside_the_data_is_refused(code, named):
    with pytest.raises(UnsafeCodeError, match="not allowed") as caught:
        check_code(code)
    assert named in str(caught.value)
    assert "pandas, numpy, and execute_sql_query" in str(caught.value)
