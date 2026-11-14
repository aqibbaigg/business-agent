"""
Tata Motors module — copy the Tata data (schema tata_market only) to the cloud database the online app reads.

    python tata_motors/publish_cloud.py            (from business_agent; refresh.py runs it after a good rebuild)

The online app (Streamlit Community Cloud) cannot reach the database on this PC, so it reads a copy in a cloud
PostgreSQL database (Neon). This dumps tata_market from the local database (pg_dump, the PG* settings in .env) and
restores it into the cloud one, replacing what was there (pg_restore --clean). Nothing else is copied: no grocery
data, no raw files. Then it counts the rows of a few tables on both sides.

Setting in .env (not committed):
    CLOUD_DATABASE_URL=postgresql://<user>:<password>@<host>/<database>?sslmode=require
(Neon: Dashboard -> Connect -> the connection string). Without it this does nothing and says so.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import create_engine, text  # noqa: E402

import common  # noqa: E402,F401  (business_agent on sys.path, .env loaded)
from db import get_engine  # noqa: E402

SCHEMA = "tata_market"
CHECKED = ["wholesale_monthly", "registrations_monthly", "analysis_financials", "forecast_monthly",
           "validation_checks"]


def pg_tool(name):
    found = shutil.which(name)
    if found:
        return found
    hits = sorted(Path("C:/Program Files/PostgreSQL").glob(f"*/bin/{name}.exe"))
    return str(hits[-1]) if hits else None


def commands(dump_file, cloud_url, dump_tool="pg_dump", restore_tool="pg_restore"):
    """The two commands: dump tata_market from the local database, restore it (replacing it) in the cloud one."""
    dump = [dump_tool, "-n", SCHEMA, "-Fc", "--no-owner", "--no-privileges", "-f", str(dump_file)]
    restore = [restore_tool, "--clean", "--if-exists", "--no-owner", "--no-privileges", "--single-transaction",
               "-d", cloud_url, str(dump_file)]
    return dump, restore


def counts(engine):
    with engine.connect() as conn:
        return {t: conn.execute(text(f'SELECT COUNT(*) FROM {SCHEMA}."{t}"')).scalar() for t in CHECKED}


def publish():
    """Returns (ok, message)."""
    url = os.getenv("CLOUD_DATABASE_URL")
    if not url:
        return False, "CLOUD_DATABASE_URL is not set in .env: nothing published"
    dump_tool, restore_tool = pg_tool("pg_dump"), pg_tool("pg_restore")
    if not dump_tool or not restore_tool:
        return False, "pg_dump / pg_restore not found"
    with tempfile.TemporaryDirectory() as tmp:
        dump, restore = commands(Path(tmp) / "tata_market.dump", url, dump_tool, restore_tool)
        for name, cmd in (("dump", dump), ("restore", restore)):
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode:                              # the URL holds a password: never print the command
                return False, f"{name} failed: {r.stderr.strip()[-300:].replace(url, '<cloud database>')}"
    local, cloud = counts(get_engine()), counts(create_engine(url.replace("postgresql://", "postgresql+psycopg2://", 1)))
    differ = [t for t in CHECKED if local[t] != cloud[t]]
    if differ:
        return False, "published, but row counts differ: " + ", ".join(f"{t} {local[t]} vs {cloud[t]}" for t in differ)
    return True, "published to the cloud database: " + ", ".join(f"{t} {n:,}" for t, n in cloud.items())


def main():
    ok, message = publish()
    print(("OK   " if ok else "NOT  ") + message)
    sys.exit(0 if ok or not os.getenv("CLOUD_DATABASE_URL") else 1)


if __name__ == "__main__":
    main()
