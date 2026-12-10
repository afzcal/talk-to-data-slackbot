import pytest

from slackbot.v2.analysis_engine.code_check import UnsafeCode, check

# What gpt-4.1-mini wrote for a real question (pandasai.log, 2026-12-10).
ORDINARY = '''import pandas as pd

sql_query = """
SELECT country, COUNT(*) AS signups
FROM users
WHERE signup_date >= '2024-01-01' AND signup_date < '2025-01-01'
GROUP BY country
"""

df = execute_sql_query(sql_query)

result = {"type": "dataframe", "value": df}
'''


@pytest.mark.parametrize(
    "code",
    [
        ORDINARY,
        "import numpy as np\nfrom datetime import datetime, timedelta\nimport pandas.api.types\nx = np.mean([1, 2])",
        'df = execute_sql_query("SELECT 1 AS open FROM users")\nresult = {"type": "number", "value": int(df.open.iloc[0])}',
        'df = execute_sql_query("SELECT 1 AS n FROM users")\ndf["share"] = df.eval("n / n")\nresult = {"type": "dataframe", "value": df}',
    ],
)
def test_ordinary_generated_code_passes(code):
    check(code)


@pytest.mark.parametrize(
    "code, found",
    [
        ("import os\ndf['model'] = os.environ.get('LLM_MODEL')", "it imports os"),
        ("import os.path as p", "it imports os.path"),
        ("from os import environ", "it imports os"),
        ("import pandas as pd, subprocess", "it imports subprocess"),
        ("from . import secrets", "it imports ."),
        ("import matplotlib.pyplot as plt", "it imports matplotlib.pyplot"),
        ("def f():\n    import sys\n    return sys.modules", "it imports sys"),
        ("text = open('.env').read()", "it uses open"),
        ("reader = open\ntext = reader('.env').read()", "it uses open"),
        ("x = eval('1 + 1')", "it uses eval"),
        ("exec('import os')", "it uses exec"),
        ("code = compile('1', 'x', 'eval')", "it uses compile"),
        ("os = __import__('os')", "it uses __import__"),
        ("os = getattr(pd.io.common, 'os')", "it uses getattr"),
        ("names = globals()", "it uses globals"),
        ("names = vars()", "it uses vars"),
        ("opener = __builtins__['open']", "it uses __builtins__"),
        ("base = ().__class__.__bases__[0]", "it uses the attribute __bases__"),
        ("names = pd.__dict__", "it uses the attribute __dict__"),
    ],
)
def test_code_that_reaches_outside_the_data_is_refused_with_the_reason_and_the_rules(code, found):
    with pytest.raises(UnsafeCode) as refused:
        check(code)
    message = str(refused.value)
    assert found in message
    assert "Only pandas, numpy, and datetime may be imported" in message and "execute_sql_query" in message
    assert "\n" not in message
