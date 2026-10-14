"""
Business Agent — Run Everything

Reads the PostgreSQL warehouse and regenerates every analytics output,
in dependency order:
  validation -> demand forecast -> customer scoring ->
  profit optimization -> model health -> Power BI exports -> final sync validation

Adapts to the loaded dataset. scripts/load_dataset.py records which modules
the data supports (reports/loaded_dataset.json):
  READY    run normally
  LIMITED  run; the reasons are printed (e.g. "no discount field")
  BLOCKED  skipped, and that module's old output tables are dropped first, so
           results from a previously loaded dataset can never be mistaken for
           this one's. Steps that need a skipped module's output are skipped too.
No report (warehouse built by the old build script): every step runs.
Optional steps (SWITCHES) run only when switched on in config/pipeline_settings.toml [pipeline].

Run this whenever data in the warehouse changes. It never modifies the
warehouse itself. Loading the warehouse is a separate step:
  python scripts/load_dataset.py config/mappings/<dataset>.toml --reset
"""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(ROOT, "reports", "loaded_dataset.json")
sys.path.insert(0, ROOT)
from settings import SETTINGS  # noqa: E402

# (folder, script, modules it needs, analytics tables it writes)
STEPS = [
    ("scripts", "validate_and_explore.py", [], []),
    ("ml/demand_forecast", "feature_engineering.py", ["demand_forecast"], ["demand_features"]),
    ("ml/demand_forecast", "train_and_evaluate.py", ["demand_forecast"], []),
    ("ml/demand_forecast", "generate_forecast.py", ["demand_forecast"],
     ["demand_forecast_output", "demand_forecast_weekly"]),
    ("ml/customer_scoring", "feature_engineering.py", ["segmentation"],
     ["customer_features", "customer_features_current"]),
    ("ml/customer_scoring", "churn_model.py", ["churn_prediction"], ["customer_churn_scores", "customer_churn_reasons"]),
    ("ml/customer_scoring", "segmentation.py", ["segmentation"], ["customer_segments"]),
    ("ml/customer_scoring", "clv_estimation.py", ["customer_lifetime_value"], ["customer_clv"]),
    ("ml/customer_scoring", "generate_scorecard.py",
     ["churn_prediction", "segmentation", "customer_lifetime_value"], ["customer_scorecard"]),
    ("ml/profit_optimization", "profit_intelligence.py", ["profit_intelligence"],
     ["profit_by_category", "profit_by_segment", "profit_by_product",
      "high_revenue_high_discount_products", "monthly_margin_waterfall"]),
    ("ml/profit_optimization", "price_elasticity.py", ["price_elasticity"], ["price_elasticity_by_category"]),
    ("ml/profit_optimization", "discount_optimization.py", ["discount_optimization"],
     ["discount_optimization_recommendations"]),
    ("ml/profit_optimization", "margin_leakage.py", ["margin_leakage"], ["margin_leakage_report"]),
    ("ml/profit_optimization", "generate_profit_recommendations.py", ["profit_intelligence"], []),
    ("scripts", "model_health.py", [], ["model_health_checks", "model_input_drift"]),   # leaves out blocked models
    ("bi_analytics", "export_powerbi_datasets.py", [], []),
    ("scripts", "validate_data_sync.py", [], []),   # needs every output above; writes reports/validation_report.json
]
# optional steps: step -> its on/off setting in config/pipeline_settings.toml [pipeline]
SWITCHES = {"bi_analytics/export_powerbi_datasets.py": "power_bi_export"}


def switched_off(name):
    key = SWITCHES.get(name)
    return key is not None and not SETTINGS.get("pipeline", {}).get(key, True)


def load_readiness():
    """{module: (status, reasons)} for the loaded dataset, or None if unknown."""
    if not os.path.exists(REPORT):
        return None, None
    with open(REPORT, encoding="utf-8") as f:
        rep = json.load(f)
    mods = {}
    for m, v in rep.get("modules", {}).items():
        mods[m] = (v, []) if isinstance(v, str) else (v["status"], v.get("reasons", []))
    return rep.get("dataset"), mods


def drop_tables(tables):
    from sqlalchemy import text
    from db import ANALYTICS_SCHEMA, get_engine
    with get_engine().begin() as conn:
        for t in tables:
            conn.execute(text(f'DROP TABLE IF EXISTS "{ANALYTICS_SCHEMA}"."{t}"'))


def main():
    sys.stdout.reconfigure(line_buffering=True)   # keep our lines in order with the steps' output in log files
    python_exe = sys.executable
    dataset, mods = load_readiness()
    if mods is None:
        print("No reports/loaded_dataset.json (warehouse built by the old build script): running every step.")
        mods = {}
    else:
        print(f"Loaded dataset: {dataset}")
        for m, (status, reasons) in mods.items():
            print(f"  {m:<25} {status:<8} {reasons[0] if reasons else ''}")

    blocked = {m for m, (status, _) in mods.items() if status == "BLOCKED"}
    plan = []
    for folder, script, needs, writes in STEPS:
        missing = [m for m in needs if m in blocked]
        plan.append((folder, script, needs, writes, missing))
    stale = [t for *_, writes, missing in plan if missing for t in writes]
    if stale:
        drop_tables(stale)
        print(f"\nDropped {len(stale)} output table(s) of blocked modules so no older results remain: "
              f"{', '.join(stale)}")

    ran, skipped = [], []
    for folder, script, needs, writes, missing in plan:
        name = f"{folder}/{script}"
        if missing:
            print(f"\n{'='*70}\nSKIPPED {name}\n  needs {', '.join(missing)}, which is BLOCKED for this dataset:")
            for m in missing:
                for reason in mods[m][1]:
                    print(f"    - {reason}")
            print("=" * 70)
            skipped.append(name)
            continue
        if switched_off(name):
            print(f"\n{'='*70}\nSKIPPED {name}\n  switched off: {SWITCHES[name]} = false in "
                  f"config/pipeline_settings.toml [pipeline]\n{'='*70}")
            skipped.append(name)
            continue
        limited = [m for m in needs if mods.get(m, ("READY",))[0] == "LIMITED"]
        print(f"\n{'='*70}\nRunning {name}" + (f"   [LIMITED: {', '.join(limited)}]" if limited else "")
              + f"\n{'='*70}")
        result = subprocess.run([python_exe, script], cwd=os.path.join(ROOT, folder))
        if result.returncode != 0:
            print(f"\nSTOPPED: {name} failed (exit code {result.returncode}). "
                  f"Fix the error above before continuing — later steps depend on this one.")
            sys.exit(1)
        ran.append(name)

    print("\n" + "=" * 70)
    print(f"Full pipeline complete: {len(ran)} steps run, {len(skipped)} skipped.")
    for s in skipped:
        print(f"  skipped: {s}" + (" (switched off)" if switched_off(s) else ""))
    print("Results are in the business_agent_analytics schema.")
    if switched_off("bi_analytics/export_powerbi_datasets.py"):
        print("Power BI export is switched off: the CSVs in bi_analytics/exports/ are from the last export "
              "and do not include this run.")
    else:
        print("CSV snapshots for Power BI are in bi_analytics/exports/")
        print("Open Power BI Desktop and refresh, or Get Data > Folder if this is the first run.")


if __name__ == "__main__":
    main()
