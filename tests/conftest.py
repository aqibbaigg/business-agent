"""Shared test setup.

Run from the business_agent folder:
    pytest                  everything (database tests are skipped if PostgreSQL is not reachable)
    pytest -m "not slow"    skip the database health check and the app smoke test
"""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))


def load_module(rel_path, name):
    """Import a project script under a unique name (two folders both have a feature_engineering.py)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _database_reachable():
    try:
        from sqlalchemy import text

        from db import get_engine
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def pytest_collection_modifyitems(config, items):
    if not any("db" in item.keywords for item in items) or _database_reachable():
        return
    skip = pytest.mark.skip(reason="PostgreSQL warehouse not reachable: start the database or check .env")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)
