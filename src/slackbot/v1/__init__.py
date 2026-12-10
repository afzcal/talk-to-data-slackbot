"""v1 of the Talk-to-Your-Data Slackbot, built from docs/design_v1.md.

LiteLLM starts fetching its model price list from GitHub when it's imported; this
turns that off, so importing the bot connects to nothing. PandasAI's import-time
telemetry is turned off by the shared ``slackbot/__init__.py``.
"""

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
