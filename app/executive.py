"""Executive Insights: plain-language observations from the Tata Motors figures (no Streamlit here, so the rules
can be tested on their own). Every sentence states what the numbers show and what to watch; none claims a cause
the data cannot prove.

facts (built by views/tata_executive.py, any key may be missing):
  sales     {measure: {"months": "Jul–Sep 2026", "now": units, "before": units a year earlier}}
  share     {"cars" | "trucks": {"period", "share", "before", "rank"}}           whole market (VAHAN)
  losing    [{"name", "noun", "tata_growth", "group_growth", "share0", "share1", "fy0", "fy1", "gainer"}]
  dealer    {"pv" | "cv": {"status", "months", "added", "rank", "years"}}
  forecast  {measure: {"status", "one_way", "total", "change"}}
  profit    {business: {"quarter", "revenue_growth", "ebit_margin", "ebit_margin_before"}}
  materials {business: {"quarter", "now", "before"}}
  models    {"rising": [(family, change %)], "falling": [(family, change %)], "quarter", "before"}
Each insight: {"level": "risk" | "watch" | "good", "title", "text", "page"} (page = where the detail is).
"""
NAME = {"pv_domestic": "Car", "cv_domestic": "Truck", "ev_total": "Electric car",
        "pv": "car", "cv": "truck", "jlr": "Jaguar Land Rover"}
PAGE = {"sales": "views/tata_sales.py", "market": "views/tata_market.py", "models": "views/tata_models.py",
        "financials": "views/tata_financials.py", "growth": "views/tata_growth.py",
        "forecast": "views/tata_forecast.py"}
ORDER = {"risk": 0, "watch": 1, "good": 2}


def pct_change(now, before):
    return 100 * (now / before - 1) if before else None


def stock_text(d):
    """'dealers took 17,881 more cars than customers registered in Jul–Sep 2026, the 2nd highest for those
    months in 9 years'."""
    rank = {1: "the highest", 2: "the 2nd highest", 3: "the 3rd highest"}.get(d.get("rank"))
    where = f", {rank} for those months in {d['years']} years" if rank and d.get("years") else ""
    return f"{d['added']:,.0f} more than customers registered in {d['months']}{where}"


def insights(f):
    out = []
    sales, losing, dealer = f.get("sales", {}), f.get("losing", []), f.get("dealer", {})
    pv = sales.get("pv_domestic")
    pv_growth = pct_change(pv["now"], pv["before"]) if pv else None
    suv = next((x for x in losing if x["name"] == "SUVs"), None)

    # the headline: cars growing while a car segment loses share (and dealers stock up)
    if pv_growth is not None and pv_growth >= 5 and suv:
        text = (f"Tata sent {pv['now']:,.0f} cars to dealers in {pv['months']}, {pv_growth:+.0f}% on a year earlier. "
                f"But among the car makers that publish monthly figures, its share of SUVs (sport utility vehicles) "
                f"fell from {suv['share0']:.1f}% to {suv['share1']:.1f}% ({suv['fy0']} → {suv['fy1']})"
                + (f", with {suv['gainer'][0]} gaining most" if suv.get("gainer") else "") + ".")
        stock = dealer.get("pv")
        if stock and stock["status"] in ("above usual", "highest on record"):
            text += (f" Dealers also took {stock_text(stock)}: watch registrations before reading the growth as "
                     "lasting.")
        out.append({"level": "watch", "title": "Car sales are growing, but SUV share is under pressure",
                    "text": text, "page": PAGE["growth"]})
        losing = [x for x in losing if x is not suv]

    for x in losing:
        out.append({"level": "watch", "title": f"{x['name']}: losing ground",
                    "text": f"Tata {x['tata_growth']:+.0f}% while the group {x['group_growth']:+.0f}% "
                            f"({x['fy0']} → {x['fy1']}): share {x['share0']:.1f}% → {x['share1']:.1f}%"
                            + (f"; {x['gainer'][0]} gained most." if x.get("gainer") else ".")
                            + (" The whole market is shrinking too: decide whether to defend share here or steer "
                               "buyers to Tata's growing models." if x["group_growth"] <= -2 else ""),
                    "page": PAGE["growth"]})

    for seg, d in dealer.items():
        if d["status"] not in ("above usual", "highest on record") or (seg == "pv" and out and "Dealers also" in
                                                                       out[0]["text"]):
            continue
        out.append({"level": "risk" if d["status"] == "highest on record" else "watch",
                    "title": f"Dealers are holding more {NAME[seg]}s than usual",
                    "text": f"Dealers took {stock_text(d)}. If registrations don't catch up, sending fewer "
                            "vehicles avoids discounting later.", "page": PAGE["market"]})

    for measure, d in f.get("forecast", {}).items():
        if d["status"] in ("watch", "problem"):
            lean = (f" The last 6 forecasts were all {d['one_way']}, so the next-12-month figure "
                    f"({d['total']:,.0f}) may also be {d['one_way'].replace('too ', '')}." if isinstance(d.get("one_way"), str)
                    else "")
            out.append({"level": "risk" if d["status"] == "problem" else "watch",
                        "title": f"{NAME[measure]} forecast: recent misses are larger than usual",
                        "text": "Recent one-month forecasts missed by more than the method's usual error." + lean,
                        "page": PAGE["forecast"]})

    for biz, d in f.get("profit", {}).items():
        if d["revenue_growth"] is not None and d["revenue_growth"] >= 10 and d["ebit_margin"] is not None \
                and (d["ebit_margin"] <= 0 or (d["ebit_margin_before"] is not None
                                               and d["ebit_margin"] < d["ebit_margin_before"] - 1)):
            out.append({"level": "watch", "title": f"The {NAME[biz]} business is growing faster than its profit",
                        "text": f"Revenue in {d['quarter']} was {d['revenue_growth']:+.0f}% on a year earlier, but the "
                                f"EBIT margin (earnings before interest and tax, as a share of revenue) was "
                                f"{d['ebit_margin']:.1f}%"
                                + (f" (a year earlier {d['ebit_margin_before']:.1f}%)." if d["ebit_margin_before"]
                                   is not None else "."), "page": PAGE["financials"]})
    for biz, d in f.get("materials", {}).items():
        if d["now"] - d["before"] >= 1:
            out.append({"level": "watch", "title": f"Materials take a bigger share of {NAME[biz]} revenue",
                        "text": f"{d['now']:.1f}% of revenue in {d['quarter']}, up from {d['before']:.1f}% a year "
                                "earlier: each point is about 1% of revenue lost from EBITDA (earnings before "
                                "interest, tax, depreciation and amortisation).", "page": PAGE["growth"]})

    for key, d in f.get("share", {}).items():
        if d.get("before") is None:
            continue
        move = d["share"] - d["before"]
        if abs(move) < 1:
            continue
        out.append({"level": "good" if move > 0 else "watch",
                    "title": f"Share of all {key} registered in India {'up' if move > 0 else 'down'} "
                             f"{abs(move):.1f} points",
                    "text": f"{d['share']:.1f}% in {d['period']} (#{d['rank']}), against {d['before']:.1f}% in the "
                            "same months a year earlier (VAHAN, every maker).", "page": PAGE["market"]})
    m = f.get("models", {})
    if m.get("rising"):
        fam, change = m["rising"][0]
        out.append({"level": "good", "title": f"Strongest model group: {fam}",
                    "text": f"{change:+.0f}% in {m['quarter']} against {m['before']}"
                            + ("; also growing: " + ", ".join(f"{a} {b:+.0f}%" for a, b in m["rising"][1:3])
                               if len(m["rising"]) > 1 else "") + ".", "page": PAGE["models"]})
    if m.get("falling"):
        out.append({"level": "watch", "title": "Model groups selling less than a year earlier",
                    "text": ", ".join(f"{a} {b:+.0f}%" for a, b in m["falling"][:3]) + f" ({m['quarter']} against "
                            f"{m['before']}).", "page": PAGE["models"]})
    for measure, d in sales.items():
        g = pct_change(d["now"], d["before"])
        if measure != "pv_domestic" and g is not None and g >= 10:
            out.append({"level": "good", "title": f"{NAME[measure]} sales up {g:.0f}%",
                        "text": f"{d['now']:,.0f} sent to dealers in {d['months']}, against {d['before']:,.0f} a "
                                "year earlier.", "page": PAGE["sales"]})
    return sorted(out, key=lambda x: ORDER[x["level"]])


def pick(items, n=8, good=2):
    """The insights to show: warnings first, but always room for up to `good` pieces of good news."""
    goods = [i for i in items if i["level"] == "good"][:good]
    rest = [i for i in items if i["level"] != "good"][:n - len(goods)]
    return rest + goods
