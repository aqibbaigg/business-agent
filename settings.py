"""
Business Agent — pipeline settings

Loads config/pipeline_settings.toml once. Scripts use it as

    from settings import SETTINGS
    LABEL_WINDOW_DAYS = SETTINGS["customer_scoring"]["label_window_days"]

so every tunable number lives in that one file.
"""

import tomllib
from pathlib import Path

PATH = Path(__file__).resolve().parent / "config" / "pipeline_settings.toml"
SETTINGS = tomllib.loads(PATH.read_text(encoding="utf-8"))
