"""v1 of the Talk-to-Your-Data Slackbot, built from docs/design_v1.md.

Two libraries reach the network on import unless told not to. PandasAI sends a
telemetry request (blocking, with no timeout) when it's imported, and LiteLLM starts
fetching its model price list from GitHub. Both are turned off here, before any v1
module imports them, so importing the bot connects to nothing.
"""

import os

os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
