"""
Business Agent app — column mapping for an uploaded file.

Pure functions (no Streamlit), so they can be tested on their own:
  suggest()       guesses which column supplies each contract field
  build_spec()    turns the user's choices into mapping [fields] + problems to fix
  write_mapping() writes config/mappings/<name>.toml (validated by tomllib first)
"""

import json
import re
import tomllib
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = tomllib.loads((ROOT / "config" / "data_contract.toml").read_text(encoding="utf-8"))

NONE = "— not in my file —"
CALC = "Calculate: quantity × unit price"
PROFIT_CALC = "Calculate from a profit column"
PROFIT_COLUMN = "profit_column"     # not a contract field: the column PROFIT_CALC uses
FIELDS = CONTRACT["fields"]
FRIENDLY = {
    "transaction_id": "Transaction / invoice ID", "transaction_date": "Date", "customer_id": "Customer ID",
    "product_id": "Product ID", "quantity": "Quantity", "net_sales": "Sales amount (after discount)",
    "unit_price": "Unit price", "discount_amount": "Discount", "category": "Category",
    "sub_category": "Sub-category", "product_name": "Product name", "brand": "Brand", "store_id": "Store",
    "unit_cost": "Unit cost (real cost)", "supplier_id": "Supplier", "unit_of_measure": "Unit / pack size",
}
REQUIRED = [f for f, d in FIELDS.items() if d["required"]]
OPTIONAL = ["unit_price", "discount_amount", "category", "sub_category", "product_name", "store_id", "unit_cost"]
ADVANCED = ["brand", "supplier_id", "unit_of_measure"]
HINTS = {
    "transaction_id": ["invoice", "invoiceno", "invoice no", "order id", "orderid", "order no", "basket id",
                       "basket", "transaction id", "transaction", "receipt", "bill no", "order"],
    "transaction_date": ["invoice date", "order date", "transaction date", "date", "timestamp", "datetime", "time"],
    "customer_id": ["customer id", "customerid", "customer", "client id", "client", "household id", "household",
                    "member id", "member", "buyer"],
    "product_id": ["product id", "productid", "sku", "stockcode", "stock code", "item id", "item code",
                   "article", "product code", "product"],
    "quantity": ["quantity", "qty", "units", "unit sold", "count"],
    "net_sales": ["net sales", "sales value", "sales", "revenue", "line total", "amount", "total", "value"],
    "unit_price": ["unit price", "unitprice", "price"],
    "discount_amount": ["discount amount", "discount"],
    "category": ["category", "department", "dept", "product category"],
    "sub_category": ["sub category", "subcategory", "sub cat"],
    "product_name": ["product name", "description", "item name", "item description"],
    "brand": ["brand"],
    "store_id": ["store id", "store", "location", "branch", "shop", "outlet"],
    "unit_cost": ["unit cost", "cost price", "cost"],
    "supplier_id": ["supplier", "manufacturer", "vendor"],
    "unit_of_measure": ["unit of measure", "uom", "pack size", "package size"],
}


# ---------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------

def norm(col):
    return re.sub(r"[\s_\-]+", " ", str(col)).strip().lower()


def suggest(columns):
    """Best guess of which column supplies each field: exact name matches first, then partial ones."""
    taken, guess = set(), {}
    fields = REQUIRED + OPTIONAL + ADVANCED
    for exact in (True, False):
        for f in fields:
            if f in guess:
                continue
            for hint in HINTS.get(f, []):
                hit = next((col for col in columns if col not in taken and
                            (norm(col) == hint if exact else hint in norm(col))), None)
                if hit:
                    guess[f] = hit
                    taken.add(hit)
                    break
    # a file with profit but no cost (common in sales exports): cost can be derived from profit
    if "unit_cost" not in guess:
        profit = next((col for col in columns if col not in taken and norm(col) in ("profit", "gross profit")), None)
        if profit:
            guess["unit_cost"], guess[PROFIT_COLUMN] = PROFIT_CALC, profit
    return guess


def bq(col):
    return f"`{str(col).replace('`', '')}`"


def toml_value(v):
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {json.dumps(x)}" for k, x in v.items()) + " }"
    return json.dumps(v)


def write_mapping(path, name, file, encoding, cur, fields, cleaning):
    lines = ["# Created in the Business Agent app (Data & Run page).", "", "[source]",
             f"name = {json.dumps(name)}", f"file = {json.dumps(file)}"]
    if encoding:
        lines.append(f"encoding = {json.dumps(encoding)}")
    lines += [f"currency = {json.dumps(cur)}", "", "[fields]"]
    lines += [f"{k} = {toml_value(v)}" for k, v in fields.items()]
    for rule in cleaning:
        lines += ["", "[[cleaning]]", f"name = {json.dumps(rule['name'])}", f"drop_if = {json.dumps(rule['drop_if'])}"]
    text = "\n".join(lines) + "\n"
    tomllib.loads(text)                       # never write a file the gate could not read
    Path(path).write_text(text, encoding="utf-8")


def build_spec(choices, df, disc_mode="amount", date_fmt=""):
    """The user's column choices -> ([fields] entries for the mapping, list of problems to fix).

    choices: {field: column | NONE | CALC};  df: a sample of the file;  disc_mode: what the
    discount column holds ("amount", "rate" 0-1, or "percent" 0-100)."""
    problems, spec = [], {}
    chosen = [v for v in choices.values() if v not in (NONE, CALC, PROFIT_CALC, None)]
    dupes = sorted({v for v in chosen if chosen.count(v) > 1})
    if dupes:
        problems.append(f"Each column can supply only one field: {', '.join(dupes)} is used twice.")
    for field in REQUIRED + OPTIONAL + ADVANCED:
        col = choices.get(field, NONE)
        if field == "net_sales" and col == CALC:
            if NONE in (choices.get("quantity", NONE), choices.get("unit_price", NONE)):
                problems.append("To calculate the sales amount, choose both Quantity and Unit price.")
            else:
                spec["net_sales"] = {"expr": f"{bq(choices['quantity'])} * {bq(choices['unit_price'])}"}
            continue
        if field == "unit_cost" and col == PROFIT_CALC:
            profit = choices.get(PROFIT_COLUMN, NONE)
            net = spec.get("net_sales")
            if profit in (NONE, None) or net is None or choices.get("quantity", NONE) == NONE:
                problems.append("To calculate unit cost, choose the profit column (and the sales amount and quantity).")
            else:
                net = net["expr"] if isinstance(net, dict) else bq(net)
                spec["unit_cost"] = {"expr": f"(({net}) - {bq(profit)}) / {bq(choices['quantity'])}"}
            continue
        if col == NONE:
            if field in REQUIRED:
                problems.append(f"Choose a column for **{FRIENDLY[field]}**.")
            continue
        if field == "discount_amount" and disc_mode != "amount":
            if choices.get("net_sales", NONE) in (NONE, CALC):
                net = spec.get("net_sales", {}).get("expr", "0") if isinstance(spec.get("net_sales"), dict) else "0"
            else:
                net = bq(choices["net_sales"])
            rate = bq(col) if disc_mode == "rate" else f"({bq(col)} / 100)"
            spec["discount_amount"] = {"expr": f"({net}) / (1 - {rate}) - ({net})"}
            continue
        entry = {"column": col}
        s = df[col]
        if FIELDS[field]["type"] == "id" and pd.api.types.is_float_dtype(s) and s.dropna().mod(1).eq(0).all():
            entry["parse"] = "numeric_id"                      # 17850.0 -> 17850
        if field == "transaction_date" and date_fmt:
            entry["format"] = date_fmt
        spec[field] = col if len(entry) == 1 else entry
    return spec, problems


def cleaning_rules(drop_bad=True, guest=""):
    """Cleaning rules for the mapping: drop returns / samples, drop one guest customer ID."""
    cleaning = []
    if drop_bad:
        cleaning.append({"name": "zero / negative lines (returns, samples)", "drop_if": "quantity <= 0 or net_sales <= 0"})
    if guest.strip():
        cleaning.append({"name": f"guest / unknown customer ({guest.strip()})",
                         "drop_if": f"customer_id == {json.dumps(guest.strip())}"})
    return cleaning
