import os

# Keep tests offline even when a test imports PandasAI before the engine does.
os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("MPLBACKEND", "Agg")
