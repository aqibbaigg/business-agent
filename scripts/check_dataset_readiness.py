"""
Business Agent — Dataset Readiness Check (the gate before any dataset is loaded)

Takes a mapping file (config/mappings/*.toml) that says which source columns
supply each canonical field of the data contract (config/data_contract.toml),
and answers, before anything touches the warehouse:

  1. Can this dataset be loaded at all?   (required fields present and parseable,
                                            few empty values, few invalid rows)
  2. What is in it?                        (rows removed by each cleaning rule,
                                            duplicates, placeholder customers,
                                            transactions with two customers ...)
  3. Which modules can run on it?          READY   / LIMITED (runs without some
                                            inputs) / BLOCKED (not enough data)

Module thresholds that are model settings (history windows, lags, backtest
size, elasticity minimums ...) are read from the pipeline scripts themselves,
so the gate and the models always agree.

Read-only: it never writes to PostgreSQL. Output: terminal report plus
reports/readiness/<mapping>.json.

    python check_dataset_readiness.py ../config/mappings/uci_online_retail.toml
    python check_dataset_readiness.py --all        # every mapping in config/mappings/

Exit code 1 if a dataset is refused (unless its mapping declares
expected_verdict = "CANNOT LOAD", as the broken test fixture does).
"""

import argparse
import importlib.util
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CONTRACT = ROOT / "config" / "data_contract.toml"
MAPPINGS = ROOT / "config" / "mappings"
OUT_DIR = ROOT / "reports" / "readiness"

READY, LIMITED, BLOCKED = "READY", "LIMITED", "BLOCKED"


def _module(rel_path, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pipeline_settings():
    """The model settings each module check depends on, read from the scripts that use them."""
    churn = _module("ml/customer_scoring/feature_engineering.py", "churn_fe")
    demand = _module("ml/demand_forecast/feature_engineering.py", "demand_fe")
    train = _module("ml/demand_forecast/train_and_evaluate.py", "demand_train")
    seg = _module("ml/customer_scoring/segmentation.py", "segmentation")
    elas = _module("ml/profit_optimization/price_elasticity.py", "elasticity")
    leak = _module("ml/profit_optimization/margin_leakage.py", "leakage")
    build = _module("scripts/build_from_complete_journey.py", "build_cj")
    return {
        "churn_history_days": churn.TRAILING_WINDOW_DAYS, "churn_label_days": churn.LABEL_WINDOW_DAYS,
        "forecast_top_n": demand.TOP_N_PRODUCTS, "forecast_max_lag_weeks": max(demand.LAGS),
        "forecast_backtest_weeks": train.N_BACKTEST_FOLDS * train.FOLD_SIZE_WEEKS,
        "segmentation_clusters": seg.N_CLUSTERS,
        "elasticity_min_products": elas.MIN_PRODUCTS, "elasticity_min_weeks_sold": elas.MIN_WEEKS_SOLD,
        "leakage_min_months": leak.MIN_MONTHS, "cost_estimate_min_lines": build.COST_ESTIMATE_MIN_LINES,
    }


# ---------------------------------------------------------------------
# 1. Read the source and map it onto the contract
# ---------------------------------------------------------------------

def read_file(path, encoding=None, str_cols=()):
    path = ROOT / path
    if not path.exists():
        raise FileNotFoundError(f"source file not found: {path.relative_to(ROOT)}")
    suffix = path.suffix.lower()
    if suffix in (".rds", ".rda", ".rdata"):
        import pyreadr
        df = next(iter(pyreadr.read_r(str(path)).values()))
    elif suffix == ".csv":
        header = pd.read_csv(path, nrows=0, encoding=encoding).columns
        df = pd.read_csv(path, encoding=encoding, low_memory=False,
                         dtype={c: str for c in str_cols if c in header})
    elif suffix in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype={c: str for c in str_cols})
    elif suffix == ".parquet":
        df = pd.read_parquet(path)
    else:
        raise ValueError(f"unsupported file type: {suffix}")
    for col in df.columns:  # R factors arrive as pandas categoricals
        if isinstance(df[col].dtype, pd.CategoricalDtype):
            df[col] = df[col].astype(object).where(df[col].notna(), None)
    return df


def numeric_id(s):
    return pd.to_numeric(s, errors="coerce").round().astype("Int64")


def field_spec(spec):
    """Normalize a mapping entry to a dict: {column|expr, parse, format}."""
    if spec in (None, ""):
        return None
    return {"column": spec} if isinstance(spec, str) else dict(spec)


def load_source(mapping, contract):
    src = mapping["source"]
    specs = {f: field_spec(mapping.get("fields", {}).get(f)) for f in contract["fields"]}
    # id and date columns are read as text so nothing is silently reformatted
    str_cols = [s["column"] for f, s in specs.items() if s and "column" in s
                and contract["fields"][f]["type"] in ("id", "date") and s.get("parse") != "numeric_id"]
    df = read_file(src["file"], src.get("encoding"), str_cols)
    joins = []
    for j in src.get("joins", []):
        right = read_file(j["file"], j.get("encoding"))
        key = j["on"]
        if j.get("key_parse") == "numeric_id":
            df[key], right[key] = numeric_id(df[key]), numeric_id(right[key])
        dup = int(right[key].duplicated().sum())
        right = right.drop_duplicates(key)
        before = len(df)
        df = df.merge(right, on=key, how="left", suffixes=("", "_joined"))
        assert len(df) == before
        unmatched = int((~df[key].isin(right[key])).sum())
        joins.append({"file": j["file"], "on": key, "unmatched_rows": unmatched, "duplicate_keys_dropped": dup})
    return df, specs, joins


def map_fields(df, specs, contract):
    """Build the canonical frame. Returns (canon, field_report)."""
    canon = pd.DataFrame(index=df.index)
    report = {}
    for f, spec in specs.items():
        ftype = contract["fields"][f]["type"]
        if spec is None:
            report[f] = {"status": "not mapped"}
            continue
        try:
            if "expr" in spec:
                raw = df.eval(spec["expr"], engine="python")
                source = f"expr: {spec['expr']}"
            else:
                col = spec["column"]
                if col not in df.columns:
                    report[f] = {"status": "missing column", "source": col}
                    continue
                raw = df[col]
                source = col
        except Exception as e:  # bad expression or missing column inside it
            report[f] = {"status": "expression error", "source": spec.get("expr"), "error": str(e)}
            continue

        present = raw.notna() & (raw.astype(str).str.strip() != "")
        if ftype == "id":
            val = (numeric_id(raw) if spec.get("parse") == "numeric_id" else raw).astype("string").str.strip()
            val = val.where(val != "", pd.NA)
        elif ftype == "date":
            val = raw if pd.api.types.is_datetime64_any_dtype(raw) else \
                pd.to_datetime(raw, format=spec.get("format"), errors="coerce")
        elif ftype == "number":
            val = pd.to_numeric(raw, errors="coerce").replace([np.inf, -np.inf], np.nan)
        else:
            val = raw.astype("string")
        bad = int((present & val.isna()).sum())
        canon[f] = val
        report[f] = {"status": "mapped", "source": source, "unparseable": bad,
                     "unparseable_pct": round(bad / max(int(present.sum()), 1) * 100, 3)}
    # derive what can be calculated exactly from other fields
    def have(f): return f in canon.columns
    if not have("gross_amount") and have("net_sales") and have("discount_amount"):
        canon["gross_amount"] = canon.net_sales + canon.discount_amount
        report["gross_amount"] = {"status": "derived", "source": "net_sales + discount_amount"}
    if not have("discount_amount") and have("gross_amount") and have("net_sales"):
        canon["discount_amount"] = canon.gross_amount - canon.net_sales
        report["discount_amount"] = {"status": "derived", "source": "gross_amount - net_sales"}
    if not have("unit_price") and have("quantity") and (have("gross_amount") or have("net_sales")):
        basis = "gross_amount" if have("gross_amount") else "net_sales"
        canon["unit_price"] = canon[basis] / canon.quantity
        report["unit_price"] = {"status": "derived", "source": f"{basis} / quantity"}
    return canon, report


def apply_cleaning(df, canon, rules):
    """Run the mapping's cleaning rules in order. Expressions see canonical fields and source columns."""
    env = pd.concat([df.drop(columns=[c for c in canon.columns if c in df.columns]), canon], axis=1)
    keep = pd.Series(True, index=env.index)
    removed = []
    for rule in rules:
        hit = env[keep].eval(rule["drop_if"], engine="python").fillna(False).astype(bool)
        n = int(hit.sum())
        keep.loc[hit[hit].index] = False
        removed.append({"rule": rule["name"], "expression": rule["drop_if"], "rows_removed": n})
    return canon[keep], removed


# ---------------------------------------------------------------------
# 2. Load rules and content checks
# ---------------------------------------------------------------------

def complete_weeks(dates):
    first, last = dates.min().normalize(), dates.max().normalize()
    first_monday = first + pd.Timedelta(days=(7 - first.dayofweek) % 7)
    last_sunday = last - pd.Timedelta(days=(last.dayofweek + 1) % 7)
    return pd.date_range(first_monday, last_sunday - pd.Timedelta(days=6), freq="W-MON")


def check_load(field_report, canon_all, clean, contract):
    rules, req = contract["load_rules"], [f for f, d in contract["fields"].items() if d["required"]]
    failures, warnings = [], []
    for f in req:
        r = field_report[f]
        if r["status"] != "mapped":
            failures.append(f"required field '{f}': {r['status']}" + (f" ({r.get('source')})" if r.get("source") else ""))
        elif r["unparseable_pct"] > rules["max_unparseable_pct"]:
            failures.append(f"required field '{f}': {r['unparseable']:,} values ({r['unparseable_pct']}%) "
                            f"cannot be parsed as {contract['fields'][f]['type']}")
        elif r["unparseable"]:
            warnings.append(f"'{f}': {r['unparseable']:,} values cannot be parsed (dropped at load)")
    if failures:
        return failures, warnings, None
    nulls = clean[req].isna().any(axis=1)
    null_pct = nulls.mean() * 100 if len(clean) else 100
    if null_pct > rules["max_required_null_pct"]:
        failures.append(f"{int(nulls.sum()):,} rows ({null_pct:.2f}%) have an empty required field")
    elif nulls.any():
        warnings.append(f"{int(nulls.sum()):,} rows have an empty required field (dropped at load)")
    rest = clean[~nulls]
    invalid = (rest.quantity <= 0) | (rest.net_sales <= 0)
    inv_pct = invalid.mean() * 100 if len(rest) else 100
    if inv_pct > rules["max_invalid_pct"]:
        failures.append(f"{int(invalid.sum()):,} rows ({inv_pct:.2f}%) have quantity or net_sales <= 0 "
                        f"after cleaning: add a cleaning rule (returns? samples?)")
    elif invalid.any():
        warnings.append(f"{int(invalid.sum()):,} rows have quantity or net_sales <= 0 (dropped at load)")
    valid = rest[~invalid]
    if len(valid) < rules["min_rows"]:
        failures.append(f"only {len(valid):,} usable rows (minimum {rules['min_rows']:,})")
    return failures, warnings, valid


def content_checks(valid, field_report, contract, settings):
    cr = contract["content_rules"]
    facts, warnings = {}, []
    facts["rows"] = len(valid)
    facts["transactions"] = int(valid.transaction_id.nunique())
    facts["customers"] = int(valid.customer_id.nunique())
    facts["products"] = int(valid.product_id.nunique())
    facts["net_sales_total"] = round(float(valid.net_sales.sum()), 2)
    d = valid.transaction_date
    facts["date_from"], facts["date_to"] = str(d.min().date()), str(d.max().date())
    facts["span_days"] = int((d.max().normalize() - d.min().normalize()).days)
    facts["complete_weeks"] = len(complete_weeks(d))
    facts["months"] = int(d.dt.to_period("M").nunique())

    facts["exact_duplicate_lines"] = int(valid.duplicated().sum())
    facts["repeat_transaction_product_lines"] = int(valid.duplicated(["transaction_id", "product_id"]).sum())
    if facts["exact_duplicate_lines"]:
        warnings.append(f"{facts['exact_duplicate_lines']:,} lines are exact duplicates of another line")

    per_tx = valid.groupby("transaction_id").agg(c=("customer_id", "nunique"), d=("transaction_date", lambda s: s.dt.normalize().nunique()))
    multi = int(((per_tx.c > 1) | (per_tx.d > 1)).sum())
    facts["transactions_with_several_customers_or_dates"] = multi
    if multi / max(len(per_tx), 1) * 100 > cr["max_multi_customer_tx_pct"]:
        warnings.append(f"{multi:,} transactions carry more than one customer or date: is transaction_id really unique?")

    top = valid.customer_id.value_counts(normalize=True)
    facts["top_customer_id"], facts["top_customer_share_pct"] = str(top.index[0]), round(float(top.iloc[0]) * 100, 2)
    facts["placeholder_customer_suspected"] = facts["top_customer_share_pct"] > cr["placeholder_customer_share_pct"]
    if facts["placeholder_customer_suspected"]:
        warnings.append(f"customer '{top.index[0]}' is on {facts['top_customer_share_pct']}% of rows: looks like a "
                        f"guest/unknown placeholder, which would become one fake mega-customer")

    src = lambda f: field_report.get(f, {}).get("status") == "mapped"  # noqa: E731
    if src("unit_price") and src("gross_amount"):
        off = (valid.quantity * valid.unit_price - valid.gross_amount).abs() > cr["amount_tolerance"] + 1e-4 * valid.quantity
        facts["price_amount_mismatch_lines"] = int(off.sum())
        if off.any():
            warnings.append(f"{int(off.sum()):,} lines where quantity x unit_price differs from gross_amount")
    if "discount_amount" in valid:
        bad = (valid.discount_amount < -0.005) | (valid.discount_amount > valid.gross_amount + 0.005)
        facts["impossible_discount_lines"] = int(bad.sum())
        if bad.any():
            warnings.append(f"{int(bad.sum()):,} lines with a negative discount or one larger than the gross amount")

    cutoff = d.max().normalize() - pd.Timedelta(days=settings["churn_label_days"])
    first_seen = d.dt.normalize().groupby(valid.customer_id).min()
    facts["customers_first_seen_after_scoring_cutoff"] = int((first_seen > cutoff).sum())
    return facts, warnings


# ---------------------------------------------------------------------
# 3. Module readiness
# ---------------------------------------------------------------------

def verdict(blocked, limited):
    return BLOCKED if blocked else LIMITED if limited else READY


def module_checks(valid, field_report, facts, contract, s):
    mr = contract["module_rules"]
    has = lambda f: field_report.get(f, {}).get("status") in ("mapped", "derived")  # noqa: E731
    mods = {}
    d = valid.transaction_date.dt.normalize()   # windows compare calendar dates, as the pipeline does
    weeks = complete_weeks(d)
    week_start = d.dt.normalize() - pd.to_timedelta(d.dt.dayofweek, unit="D")
    in_weeks = week_start.isin(weeks)
    placeholder = facts["placeholder_customer_suspected"]

    # demand forecast
    need_weeks = s["forecast_max_lag_weeks"] + s["forecast_backtest_weeks"] + mr["forecast_min_train_weeks"]
    weeks_sold = valid[in_weeks].assign(w=week_start[in_weeks]).groupby("product_id").w.nunique()
    regular = int((weeks_sold >= mr["forecast_regular_share"] * len(weeks)).sum())
    b, l = [], []
    if len(weeks) < need_weeks:
        b.append(f"{len(weeks)} complete weeks; needs {need_weeks} ({s['forecast_max_lag_weeks']} lag warm-up + "
                 f"{s['forecast_backtest_weeks']} backtest + {mr['forecast_min_train_weeks']} training)")
    if regular < mr["forecast_min_products"]:
        b.append(f"only {regular} products sell in {mr['forecast_regular_share']:.0%}+ of weeks "
                 f"(minimum {mr['forecast_min_products']})")
    elif regular < s["forecast_top_n"]:
        l.append(f"only {regular} products sell regularly; the top {s['forecast_top_n']} would include sporadic sellers")
    if not has("discount_amount"):
        l.append("no discount field: the discount features (the #1 demand driver on The Complete Journey) cannot be built")
    if not has("category"):
        l.append("no category field: category features left out")
    mods["demand_forecast"] = {"status": verdict(b, l), "reasons": b + l,
                               "facts": {"complete_weeks": len(weeks), "weeks_needed": need_weeks,
                                         "regular_products": regular}}

    # churn
    b, l, f = [], [], {}
    need_days = s["churn_history_days"] + s["churn_label_days"]
    if facts["span_days"] < need_days:
        b.append(f"{facts['span_days']} days of data; needs {need_days} ({s['churn_history_days']} history + "
                 f"{s['churn_label_days']} label window)")
    else:
        cutoff = d.max().normalize() - pd.Timedelta(days=s["churn_label_days"])
        hist = valid[(d > cutoff - pd.Timedelta(days=s["churn_history_days"])) & (d <= cutoff)]
        tx_per = hist.groupby("customer_id").transaction_id.nunique()
        later = set(valid.customer_id[(d > cutoff) & (d <= cutoff + pd.Timedelta(days=s["churn_label_days"]))])
        churn_rate = float((~tx_per.index.isin(later)).mean() * 100) if len(tx_per) else 0.0
        days = valid[["customer_id", "transaction_date"]].assign(t=d.dt.normalize()).drop_duplicates(["customer_id", "t"])
        gaps = days.sort_values("t").groupby("customer_id").t.diff().dt.days.dropna()
        med_gap = float(gaps.groupby(days.loc[gaps.index, "customer_id"]).median().median()) if len(gaps) else float("nan")
        f = {"cutoff": str(cutoff.date()), "active_customers": int(len(tx_per)),
             "repeat_customers": int((tx_per >= 2).sum()), "churn_rate_pct": round(churn_rate, 2),
             "median_days_between_visits": med_gap}
        lo, hi = mr["churn_rate_range_pct"]
        if f["repeat_customers"] < mr["churn_min_repeat_customers"]:
            b.append(f"only {f['repeat_customers']} customers with 2+ transactions in the history window "
                     f"(minimum {mr['churn_min_repeat_customers']})")
        if not lo <= churn_rate <= hi:
            l.append(f"churn rate {churn_rate:.1f}% is outside {lo:g}-{hi:g}%: the label would be too "
                     f"{'rare' if churn_rate < lo else 'common'} to learn from")
        if med_gap > s["churn_label_days"]:
            l.append(f"customers typically return every {med_gap:.0f} days, longer than the "
                     f"{s['churn_label_days']}-day label window: 'churn' would mostly mean 'not due yet'")
    if placeholder:
        b.append("a placeholder customer ID is present: add a cleaning rule first")
    mods["churn_prediction"] = {"status": verdict(b, l), "reasons": b + l, "facts": f}

    # segmentation (RFM + K-Means)
    b = []
    if facts["customers"] < mr["segmentation_min_customers"]:
        b.append(f"{facts['customers']} customers (minimum {mr['segmentation_min_customers']})")
    if placeholder:
        b.append("a placeholder customer ID is present: add a cleaning rule first")
    mods["segmentation"] = {"status": verdict(b, []), "reasons": b,
                            "facts": {"customers": facts["customers"], "clusters": s["segmentation_clusters"]}}

    # cost: real or estimated
    lines = valid.groupby("product_id").size()
    est_products = lines.index[lines >= s["cost_estimate_min_lines"]]
    est_cov = float(valid.net_sales[valid.product_id.isin(est_products)].sum() / valid.net_sales.sum() * 100)
    cost_note = (None if has("unit_cost") else
                 f"no real cost: profit uses the minimum-cost estimate (products with {s['cost_estimate_min_lines']}+ "
                 f"sales, {est_cov:.1f}% of revenue)")

    # CLV
    b = [f"churn prediction is {mods['churn_prediction']['status']}"] if mods["churn_prediction"]["status"] == BLOCKED else []
    l = [cost_note] if cost_note else []
    if mods["churn_prediction"]["status"] == LIMITED:
        l.append("churn prediction is LIMITED, so expected lifetimes inherit its weaknesses")
    mods["customer_lifetime_value"] = {"status": verdict(b, l), "reasons": b + l, "facts": {}}

    # profit intelligence
    l = [cost_note] if cost_note else []
    if not has("discount_amount"):
        l.append("no discount field: discount-rate views will be empty")
    if not has("category"):
        l.append("no category field: only product and customer views")
    mods["profit_intelligence"] = {"status": verdict([], l), "reasons": l,
                                   "facts": {"cost_estimate_revenue_coverage_pct": None if has("unit_cost") else round(est_cov, 1)}}

    # price elasticity
    b, l, f = [], [], {}
    if not has("category"):
        b.append("no category field: elasticity is estimated per category")
    else:
        wk = valid[in_weeks].assign(w=week_start[in_weeks])
        pw = wk.groupby(["category", "product_id", "w"]).unit_price.mean().reset_index()
        per_prod = pw.groupby(["category", "product_id"]).agg(n=("w", "size"), mean=("unit_price", "mean"),
                                                               std=("unit_price", "std"))
        eligible = per_prod[per_prod.n >= s["elasticity_min_weeks_sold"]]
        per_cat = eligible.groupby(level="category").size()
        cats = per_cat[per_cat >= s["elasticity_min_products"]]
        varies = float(((eligible["std"] / eligible["mean"]) > mr["price_variation_cv"]).mean() * 100) if len(eligible) else 0.0
        f = {"eligible_categories": int(len(cats)), "eligible_products": int(len(eligible)),
             "products_with_price_variation_pct": round(varies, 1)}
        if len(cats) == 0:
            b.append(f"no category has {s['elasticity_min_products']}+ products sold in "
                     f"{s['elasticity_min_weeks_sold']}+ weeks")
        elif varies < 10:
            l.append(f"prices barely move ({varies:.0f}% of products vary): most estimates will be 'not significant'")
    if not has("discount_amount"):
        l.append("no discount field: price changes cannot be split into shelf price and promotions")
    mods["price_elasticity"] = {"status": verdict(b, l), "reasons": b + l, "facts": f}

    # discount optimization
    b = []
    if not has("discount_amount"):
        b.append("no discount field: nothing to optimize")
    if mods["price_elasticity"]["status"] == BLOCKED:
        b.append("price elasticity is BLOCKED")
    mods["discount_optimization"] = {"status": verdict(b, []), "reasons": b, "facts": {}}

    # margin leakage
    b, l = [], []
    if facts["months"] < s["leakage_min_months"]:
        b.append(f"{facts['months']} months of data (minimum {s['leakage_min_months']})")
    if cost_note:
        l.append("no real cost: the estimate is one fixed number per product, so cost changes cannot be detected")
    if not has("discount_amount"):
        l.append("no discount field: declines cannot be attributed to discounting")
    mods["margin_leakage"] = {"status": verdict(b, l), "reasons": b + l, "facts": {"months": facts["months"]}}

    mods["powerbi_export"] = {"status": READY, "reasons": [], "facts": {}}
    return mods


# ---------------------------------------------------------------------

def run(mapping_path, contract, settings, keep_data=False):
    """Check one mapping. With keep_data, returns (report, data) where data holds the cleaned
    canonical rows ('valid'), the field report and the parsed mapping, for the loader."""
    mapping = tomllib.loads(Path(mapping_path).read_text(encoding="utf-8"))
    out = (lambda rep, data=None: (rep, data) if keep_data else rep)  # noqa: E731
    name = mapping["source"].get("name", Path(mapping_path).stem)
    report = {"dataset": name, "mapping": str(Path(mapping_path).resolve().relative_to(ROOT)),
              "checked_at": datetime.now().isoformat(timespec="seconds"), "settings_used": settings}
    print("=" * 72 + f"\nDATASET READINESS: {name}\n" + "=" * 72)
    print(f"Mapping: {report['mapping']}   Source: {mapping['source']['file']}\n")

    try:
        df, specs, joins = load_source(mapping, contract)
    except Exception as e:
        report.update(verdict="CANNOT LOAD", failures=[str(e)])
        print(f"  [FAIL] {e}\n\nVERDICT: CANNOT LOAD")
        return out(report)
    print(f"  Source rows: {len(df):,}   columns: {len(df.columns)}")
    for j in joins:
        print(f"  Joined {j['file']} on {j['on']}: {j['unmatched_rows']:,} rows without a match")
    canon, fields = map_fields(df, specs, contract)
    report.update(source_rows=len(df), joins=joins, fields=fields)

    print("\n--- Fields -------------------------------------------------------------")
    for f, d in contract["fields"].items():
        r = fields[f]
        tag = "required" if d["required"] else "optional"
        extra = f", {r['unparseable']:,} unparseable" if r.get("unparseable") else ""
        print(f"  {f:<17} {tag:<9} {r['status']:<16} {r.get('source', '')}{extra}")

    removed = []
    if all(fields[f]["status"] == "mapped" for f, d in contract["fields"].items() if d["required"]):
        clean, removed = apply_cleaning(df, canon, mapping.get("cleaning", []))
        if removed:
            print("\n--- Cleaning rules ----------------------------------------------------")
            for r_ in removed:
                print(f"  {r_['rows_removed']:>10,}  removed: {r_['rule']}")
            print(f"  {len(clean):>10,}  kept")
    else:
        clean = canon
    report["cleaning"] = removed

    failures, warnings, valid = check_load(fields, canon, clean, contract)
    if failures:
        print("\n--- Load check --------------------------------------------------------")
        for x in failures:
            print(f"  [FAIL] {x}")
        for x in warnings:
            print(f"  [WARN] {x}")
        report.update(verdict="CANNOT LOAD", failures=failures, warnings=warnings)
        print("\nVERDICT: CANNOT LOAD (nothing would be written to the warehouse)\n")
        return out(report)

    facts, cw = content_checks(valid, fields, contract, settings)
    warnings += cw
    print("\n--- Content -----------------------------------------------------------")
    print(f"  Usable rows {facts['rows']:,} | transactions {facts['transactions']:,} | customers "
          f"{facts['customers']:,} | products {facts['products']:,} | net sales {facts['net_sales_total']:,.2f}")
    print(f"  Dates {facts['date_from']} to {facts['date_to']} ({facts['span_days']} days, "
          f"{facts['complete_weeks']} complete weeks, {facts['months']} months)")
    print(f"  Largest customer: {facts['top_customer_id']} on {facts['top_customer_share_pct']}% of rows")
    print(f"  Customers first seen after the scoring cutoff (excluded at load): "
          f"{facts['customers_first_seen_after_scoring_cutoff']:,}")
    for x in warnings:
        print(f"  [WARN] {x}")
    if not warnings:
        print("  [PASS] no content problems found")

    mods = module_checks(valid, fields, facts, contract, settings)
    print("\n--- Modules -----------------------------------------------------------")
    for m, r_ in mods.items():
        print(f"  {m:<25} {r_['status']:<8} {r_['reasons'][0] if r_['reasons'] else ''}")
        for extra in r_["reasons"][1:]:
            print(f"  {'':<34} {extra}")
    counts = {k: sum(r_["status"] == k for r_ in mods.values()) for k in (READY, LIMITED, BLOCKED)}
    report.update(verdict="CAN LOAD", warnings=warnings, content=facts, modules=mods, module_counts=counts)
    print(f"\nVERDICT: CAN LOAD ({counts[READY]} ready, {counts[LIMITED]} limited, {counts[BLOCKED]} blocked)\n")
    return out(report, {"valid": valid, "fields": fields, "mapping": mapping})


def main():
    p = argparse.ArgumentParser(description="Check a dataset against the data contract before loading it.")
    p.add_argument("mappings", nargs="*", help="mapping .toml files")
    p.add_argument("--all", action="store_true", help="check every mapping in config/mappings/")
    a = p.parse_args()
    paths = sorted(MAPPINGS.glob("*.toml")) if a.all else [Path(m) for m in a.mappings]
    if not paths:
        p.error("give a mapping file or --all")
    contract = tomllib.loads(CONTRACT.read_text(encoding="utf-8"))
    settings = pipeline_settings()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    results, unexpected = [], 0
    for path in paths:
        expected = tomllib.loads(path.read_text(encoding="utf-8"))["source"].get("expected_verdict")
        r = run(path, contract, settings)
        (OUT_DIR / f"{path.stem}.json").write_text(json.dumps(r, indent=2, default=str), encoding="utf-8")
        ok = r["verdict"] == (expected or "CAN LOAD")
        unexpected += not ok
        results.append((r["dataset"], r["verdict"], r.get("module_counts"), expected, ok))

    if len(results) > 1:
        print("=" * 72 + "\nSUMMARY\n" + "=" * 72)
        print(f"  {'Dataset':<36}{'Verdict':<13}{'Ready':>6}{'Limited':>8}{'Blocked':>8}  Expected")
        for name, v, c, exp, ok in results:
            c = c or {}
            print(f"  {name:<36}{v:<13}{c.get(READY, '-'):>6}{c.get(LIMITED, '-'):>8}{c.get(BLOCKED, '-'):>8}  "
                  f"{(exp or 'CAN LOAD') + (' ok' if ok else ' MISMATCH')}")
    print(f"\nReports saved to {OUT_DIR.relative_to(ROOT)}/")
    sys.exit(1 if unexpected else 0)


if __name__ == "__main__":
    main()
