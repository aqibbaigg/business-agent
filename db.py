"""
Business Agent — PostgreSQL access layer

Every pipeline script reads its inputs and writes its outputs through this
module instead of CSV files. Connection settings come from the .env file in
this folder (copy .env.example to .env and fill in the password).

Two schemas keep stored business data separate from derived results:
    business_agent            — the data warehouse (dim_* / fact_* tables, defined
                          in sql/schema.sql, with keys and foreign keys).
                          This is the system of record.
    business_agent_analytics  — ML features and reports. Fully regenerated on every
                          pipeline run, so it is safe to drop at any time.
"""

import os
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, inspect, text

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

WAREHOUSE_SCHEMA = os.getenv("PG_WAREHOUSE_SCHEMA", "business_agent")
ANALYTICS_SCHEMA = os.getenv("PG_ANALYTICS_SCHEMA", "business_agent_analytics")

WAREHOUSE_TABLES = [  # FK-safe load order: dimensions before facts
    "dim_date", "dim_location", "dim_supplier", "dim_product", "dim_customer",
    "fact_sales", "fact_sales_items", "fact_purchases", "fact_inventory", "fact_expenses",
    "fact_promotions_weekly",          # optional source: empty when a dataset has no promotions
]

_engine = None


def _url(database=None):
    password = os.getenv("PGPASSWORD")
    if not password:
        raise RuntimeError(
            f"PGPASSWORD is not set. Copy {PROJECT_ROOT / '.env.example'} to "
            f"{PROJECT_ROOT / '.env'} and fill in your PostgreSQL password."
        )
    return URL.create(
        "postgresql+psycopg2",
        username=os.getenv("PGUSER", "postgres"),
        password=password,
        host=os.getenv("PGHOST", "localhost"),
        port=int(os.getenv("PGPORT", "5432")),
        database=database or os.getenv("PGDATABASE", "business_agent"),
    )


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(_url())
    return _engine


def schema_for(table):
    return WAREHOUSE_SCHEMA if table in WAREHOUSE_TABLES else ANALYTICS_SCHEMA


def ensure_database():
    """Create the target database if it doesn't exist yet (first-time setup)."""
    name = os.getenv("PGDATABASE", "business_agent")
    admin = create_engine(_url("postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
            print(f"Created database '{name}'.")
    admin.dispose()


def read_table(table, parse_dates=None):
    """Load a whole table. Warehouse tables come from business_agent, everything
    else from business_agent_analytics."""
    return pd.read_sql_table(table, get_engine(), schema=schema_for(table), parse_dates=parse_dates)


def read_sql(query, params=None, parse_dates=None):
    return pd.read_sql_query(text(query), get_engine(), params=params, parse_dates=parse_dates)


def write_table(df, table, index=False):
    """Replace an analytics table with this DataFrame. Refuses warehouse
    tables — those are only written by scripts/build_from_complete_journey.py."""
    if table in WAREHOUSE_TABLES:
        raise ValueError(f"{table} is a warehouse table; write_table only replaces analytics tables.")
    with get_engine().begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{ANALYTICS_SCHEMA}"'))
    df.to_sql(table, get_engine(), schema=ANALYTICS_SCHEMA, if_exists="replace",
              index=index, method="multi", chunksize=5000)


def table_exists(table):
    return inspect(get_engine()).has_table(table, schema=schema_for(table))
