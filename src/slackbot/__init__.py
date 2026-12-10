import os

# PandasAI sends a telemetry request to its maker when it's imported (pandasai/helpers/telemetry.py),
# with no timeout. This runs before either version imports it, so neither one phones home.
os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
