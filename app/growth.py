"""
Growth Opportunities — the rules behind the page, kept free of Streamlit so they can be tested.

The page compares two full financial years for every segment (tata_market.analysis_growth_players):
  verdict     Tata's growth against its group's growth over the same years (a 5-point gap or more counts)
  supply      of every 100 vehicles Tata sent to dealers, how many customers registered, and the dealer stock now
  prize       what share points are worth: vehicles, and for cars / all trucks revenue and EBITDA
  bridge      why the EBITDA margin moved between two quarters, line by line (costs as a share of revenue)
  options     suggestions built from those findings, each with its evidence and what to check next

Everything here says WHERE and HOW MUCH. The data has no prices, discounts, dealer counts or advertising, so the
WHY is always phrased as what to check, never as a proven cause.
"""

import pandas as pd

GAP = 5.0                    # points of growth: Tata 5+ points faster / slower than its group = beating / losing

SEGMENTS = {
    "cars": {"noun": "cars", "label": "Cars (all of India)", "short": "Cars", "unit": "cars", "business": "pv", "dealer": "pv",
             "families": "PV", "group": "every car maker in India (VAHAN registrations)",
             "sure": "Registrations by customers (VAHAN, the government vehicle registration database), every maker."},
    "small_cars": {"noun": "small cars", "label": "Small cars: hatchbacks & sedans", "short": "Small cars", "unit": "cars", "business": None,
                   "dealer": "pv", "families": None,
                   "group": "Tata and Maruti Suzuki (Maruti's mini, compact and mid-size cars, monthly filings)",
                   "sure": "Maruti sells most of India's small cars, so its figure stands in for the market (Hyundai, "
                           "Honda and others are not in it). Maruti's small cars = all its cars − utility vehicles − "
                           "vans, checked against the small-car rows Maruti prints itself."},
    "suvs": {"noun": "SUVs", "label": "SUVs & utility vehicles", "short": "SUVs", "unit": "cars", "business": None, "dealer": "pv",
             "families": None, "group": "Tata, Maruti Suzuki (utility vehicles) and Mahindra (monthly filings)",
             "sure": "Maruti's utility vehicles include people carriers (Ertiga, XL6); Mahindra's figure is all its "
                     "passenger vehicles, nearly all SUVs. Hyundai, Kia and Toyota are not in this group."},
    "trucks": {"noun": "trucks", "label": "Trucks & pickups (all of India)", "short": "All trucks", "unit": "trucks", "business": "cv",
               "dealer": "cv", "families": "CV", "group": "every goods-vehicle maker in India (VAHAN registrations)",
               "sure": "Registrations of goods vehicles (VAHAN), every maker. Buses are a separate VAHAN group."},
    "small_trucks": {"noun": "small trucks", "label": "Small trucks & pickups (up to 3.5 t)", "short": "Small trucks", "unit": "trucks",
                     "business": None, "dealer": "cv", "families": None,
                     "group": "Tata, Mahindra, Maruti (Super Carry) and Ashok Leyland light trucks (monthly filings)",
                     "sure": "Tata's figure is its own model report (Ace, Intra, Yodha); rivals' are their monthly "
                             "filings. Ashok Leyland's light trucks may include a few above 3.5 tonnes; Mahindra "
                             "re-sorted some light-truck months in 2023-24 (3-10%; first published figures kept)."},
    "medium_heavy_trucks": {"noun": "medium & heavy trucks", "label": "Medium & heavy trucks (over 3.5 t)", "short": "Medium & heavy trucks",
                            "unit": "trucks", "business": None, "dealer": "cv", "families": None,
                            "group": "Tata, Ashok Leyland (medium & heavy) and Volvo Eicher (monthly filings)",
                            "sure": "Rivals' figures include their buses; Tata's are trucks only, so Tata's share is "
                                    "a little understated. Trends are still comparable."},
    "car_exports": {"noun": "car exports", "label": "Car exports", "short": "Car exports", "unit": "cars", "business": None, "dealer": None,
                    "families": None, "group": "Tata and Maruti Suzuki (monthly filings)",
                    "sure": "Hyundai reports only since October 2024, so it is left out of the comparison."},
    "truck_exports": {"noun": "truck exports", "label": "Truck exports", "short": "Truck exports", "unit": "trucks", "business": None,
                      "dealer": None, "families": None, "group": "Tata, Ashok Leyland and Volvo Eicher (monthly filings)",
                      "sure": "Each company's own export figure; Ashok Leyland's includes its buses."},
    "electric_cars": {"noun": "electric cars", "label": "Electric cars", "short": "Electric cars", "unit": "cars", "business": None,
                      "dealer": None, "families": None, "group": None,
                      "sure": "Tata's own electric car sales only: market share needs the electric VAHAN reports."},
}
# what to compare when a segment loses ground ({rival}, {fy0} filled in)
CHECKS = {
    "cars": "Compare Tata's cars with {rival}'s where {rival} grew: model line-up, features and price; check what "
            "{rival} launched since {fy0}.",
    "exports": "Compare where {rival} exports and with which models; check {rival}'s export announcements since {fy0}.",
    "trucks": "Compare Tata's {short} with {rival}'s: price, how much they carry, running cost and the finance on "
              "offer; check what {rival} launched since {fy0}.",
}
# a model family and the segment that compares it with rivals: its fall is that segment's finding
FAMILY_SEGMENT = {"Hatchbacks & sedans": "small_cars",
                  "Small cargo & pickups (up to 3.5 t)": "small_trucks",
                  "Light & medium trucks (3.5-12 t)": "medium_heavy_trucks",
                  "Heavy trucks (over 12 t)": "medium_heavy_trucks"}
VERDICT = {"beating": ("🟢", "Growing faster than the market"), "pace": ("🟡", "Keeping pace"),
           "losing": ("🔴", "Losing ground"), "shrinking": ("🟡", "Market shrinking, Tata holding on"),
           "own": ("⚪", "Tata's own trend only"), "none": ("⚪", "Not comparable for these years")}
SHORT_VERDICT = {"beating": "Faster than market", "pace": "Keeping pace", "losing": "Losing ground",
                 "shrinking": "Market shrinking", "own": "Own trend only", "none": "Not comparable"}
TABLE_NAME = {"cars": "Cars (all India)", "small_cars": "Small cars", "suvs": "SUVs",
              "trucks": "All trucks (all India)", "small_trucks": "Small trucks (≤ 3.5 t)",
              "medium_heavy_trucks": "Medium & heavy trucks", "car_exports": "Car exports",
              "truck_exports": "Truck exports", "electric_cars": "Electric cars"}


def pct_change(new, old):
    return 100 * (new / old - 1) if old else None


def moved(pct):
    """+9.6 -> 'grew 10%', -18.2 -> 'fell 18%'."""
    return f"grew {pct:.0f}%" if pct >= 0 else f"fell {-pct:.0f}%"


def compare(players, segment, fy0, fy1):
    """Tata against its group between two financial years, from analysis_growth_players."""
    d = players[players.segment == segment]
    years = d.groupby("fy").agg(group=("group_units", "first"), complete=("complete", "first"))
    tata = d[d.player == "Tata Motors"].set_index("fy")
    out = {"segment": segment, "fy0": fy0, "fy1": fy1, "ok": False, "solo": SEGMENTS[segment]["group"] is None}
    if fy1 not in tata.index:
        return out
    out.update(tata1=float(tata.units[fy1]), share1=float(tata.share_pct[fy1]), group1=float(years.group[fy1]))
    if fy0 not in tata.index or fy0 not in years.index:
        return out
    out.update(tata0=float(tata.units[fy0]), share0=float(tata.share_pct[fy0]), group0=float(years.group[fy0]),
               tata_growth=pct_change(tata.units[fy1], tata.units[fy0]))
    if out["solo"]:
        return out
    if not (years.complete[fy0] and years.complete[fy1]):
        return out                                   # a player is missing one of the years: shares not comparable
    out.update(ok=True, group_growth=pct_change(years.group[fy1], years.group[fy0]),
               share_change=out["share1"] - out["share0"])
    s0 = d[d.fy == fy0].set_index("player").share_pct
    s1 = d[d.fy == fy1].set_index("player").share_pct
    change = s1.sub(s0, fill_value=0).sort_values(ascending=False)
    out["changes"] = change
    rivals = change.drop("Tata Motors", errors="ignore")
    out["top_gainer"] = (rivals.index[0], float(rivals.iloc[0])) if len(rivals) and rivals.iloc[0] > 0 else None
    return out


def verdict(cmp):
    """('losing' | 'pace' | 'beating' | 'shrinking' | 'own' | 'none', gap in growth points or None)."""
    if cmp.get("solo"):
        return ("own" if "tata_growth" in cmp else "none"), None
    if not cmp.get("ok"):
        return "none", None
    gap = cmp["tata_growth"] - cmp["group_growth"]
    if cmp["group_growth"] <= -2 and gap > -GAP:
        return "shrinking", gap
    return ("beating" if gap >= GAP else "losing" if gap <= -GAP else "pace"), gap


def supply(status, per100_now, per100_before=None):
    """Customers or supply: ('demand' | 'supply' | 'watch' | 'balanced', plain words)."""
    high = status in ("above usual", "highest on record")
    low = status in ("below usual", "lowest on record")
    fell = per100_before is not None and per100_now < per100_before - 2
    if high and (fell or per100_now < 100):
        return "demand", ("Customers are taking fewer than Tata sends, and dealers hold more stock than usual: this "
                          "points to customer demand, not supply, as the limit.")
    if low and per100_now > 100:
        return "supply", ("Customers register more than Tata sends and dealer stock is low: supply may be the limit.")
    if high:
        return "watch", ("Balanced over the year, but dealers hold more stock than usual right now: watch the next "
                         "months' registrations before sending more.")
    return "balanced", "Customers take about as many as Tata sends: neither demand nor supply stands out."


def prize(points, market_units, revenue_per_vehicle_crore=None, margin_pct=None):
    """What `points` share points are worth: vehicles a year, and with a value per vehicle revenue and EBITDA (crore)."""
    vehicles = points * market_units / 100
    revenue = vehicles * revenue_per_vehicle_crore if revenue_per_vehicle_crore else None
    ebitda = revenue * margin_pct / 100 if revenue is not None and margin_pct is not None else None
    return {"vehicles": vehicles, "revenue_crore": revenue, "ebitda_crore": ebitda}


LINES = [("materials_pct", "Materials", -1), ("employee_pct", "Staff", -1), ("other_pct", "Other costs", -1),
         ("product_dev_pct", "Product development", -1), ("grant_pct", "Grants & incentives", 1),
         ("fx_pct", "Exchange gain / loss", 1)]


def bridge(a, b):
    """EBITDA margin from quarter a to quarter b (rows of analysis_cost_shares), line by line: a cost that takes a
    bigger share of revenue lowers the margin by that many points. The steps add up to the change (EBITDA % = 100 +
    grants + exchange - costs)."""
    steps = [(label, sign * (float(b[col]) - float(a[col]))) for col, label, sign in LINES]
    rest = float(b["ebitda_margin_pct"]) - float(a["ebitda_margin_pct"]) - sum(v for _, v in steps)
    if abs(rest) >= 0.05:
        steps.append(("Rounding on the slide", rest))
    return float(a["ebitda_margin_pct"]), steps, float(b["ebitda_margin_pct"])


def points_back(cmp):
    """Share points lost between the two years, rounded as the page's slider rounds them (0 when none were lost)."""
    return max(0.0, round(cmp["share0"] - cmp["share1"], 1)) if cmp.get("ok") else 0.0


def options(findings, costs=None, value=None, quarter_text=str):
    """Suggestions from the findings, most important first. findings: {segment: dict(cmp=..., verdict=..., supply=...,
    families=DataFrame(family, before, now, change_pct) or None)}. costs: analysis_cost_shares; value: analysis_growth_value.
    Each option: priority (1 = most urgent), segment, title, why, check, stake (text). The same problem is said once:
    a losing sub-segment (small trucks) replaces 'all trucks', and the falling model family it is made of."""
    out = []
    losing = {s for s, f in findings.items() if f["verdict"][0] == "losing"}
    sub_trucks = losing & {"small_trucks", "medium_heavy_trucks"}
    for seg, f in findings.items():
        spec, cmp, (v, gap) = SEGMENTS[seg], f["cmp"], f["verdict"]
        years = f"{cmp['fy0']} → {cmp['fy1']}"
        if v == "losing" and not (seg == "trucks" and sub_trucks):
            rival = cmp.get("top_gainer")
            back = points_back(cmp) * cmp["group1"] / 100
            kind = "cars" if seg in ("cars", "small_cars", "suvs") else "exports" if "exports" in seg else "trucks"
            also = ""
            if seg in sub_trucks and findings.get("trucks", {}).get("verdict", ("",))[0] == "losing":
                t = findings["trucks"]["cmp"]
                also = f" Across all trucks Tata's share fell {t['share0']:.1f}% → {t['share1']:.1f}%."
            why = (f"Tata {cmp['tata_growth']:+.0f}% while the group {moved(cmp['group_growth'])} ({years}); "
                   f"Tata's share {cmp['share0']:.1f}% → {cmp['share1']:.1f}%"
                   + (f"; {rival[0]} gained most ({rival[1]:+.1f} points)." if rival else ".") + also)
            stake = f"about {back:,.0f} {spec['unit']} a year back to the {cmp['fy0']} share" if back > 0 else ""
            if cmp["group_growth"] <= -2:                    # falling faster than a shrinking market: not the place
                out.append({"priority": 4, "segment": seg,  # to fight first
                            "title": f"{spec['short']}: falling faster than a shrinking market",
                            "why": why, "check": f"The whole {spec['noun']} market is shrinking: decide whether to "
                                                 "defend share here or steer these buyers to Tata's growing models.",
                            "stake": stake})
                continue
            out.append({
                "priority": 1, "segment": seg, "title": f"Win back {spec['noun']}", "why": why,
                "check": (CHECKS[kind].format(rival=rival[0], fy0=cmp["fy0"], short=spec["noun"])
                          if rival else "Compare Tata's range with the companies that grew."),
                "stake": stake})
        fam = f.get("families")
        if fam is not None and v in ("pace", "beating", "losing") and cmp.get("group_growth", 0) > 0:
            for x in fam[fam.change_pct <= -10].itertuples():
                own = FAMILY_SEGMENT.get(x.family)
                if own in losing:
                    continue                                 # already said as that sub-segment losing ground
                if own in findings and findings[own]["verdict"][0] in ("pace", "shrinking", "beating"):
                    o = findings[own]["cmp"]
                    rivals = (o["group1"] - o["tata1"]) / (o["group0"] - o["tata0"]) - 1
                    out.append({"priority": 6, "segment": own, "title": f"{x.family}: the market is moving, not only Tata",
                                "why": f"Tata {x.change_pct:+.0f}% ({years}); its rivals in "
                                       f"{SEGMENTS[own]['noun']} {100 * rivals:+.0f}% over the same years.",
                                "check": "Don't chase the decline alone: follow where buyers are moving.", "stake": ""})
                    continue
                out.append({"priority": 4, "segment": seg, "title": f"Falling: {x.family}",
                            "why": f"{x.family}: {x.before:,.0f} → {x.now:,.0f} ({x.change_pct:+.0f}%, {years}) while "
                                   f"the {spec['noun']} market {moved(cmp['group_growth'])}.",
                            "check": "Is it Tata's product, or is the whole market moving away from this kind of "
                                     "vehicle? Compare with rivals' figures for the same kind before acting.",
                            "stake": ""})
        sk = f.get("supply")
        if sk and sk[0] in ("demand", "watch"):
            out.append({"priority": 3 if sk[0] == "demand" else 5, "segment": seg,
                        "title": f"{spec['short']}: don't push more stock to dealers",
                        "why": sk[1], "check": "Watch registrations in the coming months; if they don't absorb the "
                                               "stock, send fewer vehicles rather than discounting later.", "stake": ""})
        if v == "beating" and cmp.get("share1", 100) < 10:
            out.append({"priority": 6, "segment": seg, "title": f"{spec['short']}: small but growing",
                        "why": f"Tata {cmp['tata_growth']:+.0f}% ({years}) but still only {cmp['share1']:.1f}% of the "
                               f"group ({cmp['tata1']:,.0f} {spec['unit']}).",
                        "check": "A long-term opportunity: our data shows the gap, not which markets to target.",
                        "stake": ""})
    if costs is not None and value is not None:
        for biz, basis, label in (("pv", ["pv"], "car"), ("cv", ["cv_standalone", "cv"], "truck")):
            c = costs[costs.business.isin(basis)]
            if c.empty:
                continue
            b = next(x for x in basis if x in set(c.business))
            c = c[c.business == b].sort_values("quarter", key=lambda s: s.str[2:4] + s.str[-1])
            last = c.iloc[-1]
            before = c[c.quarter == f"FY{int(last.quarter[2:4]) - 1:02d}{last.quarter[4:]}"]
            if before.empty:
                continue
            rise = float(last.materials_pct - before.iloc[0].materials_pct)
            vv = value[(value.business == biz) & value.revenue_crore.notna()].sort_values("fy")
            if rise >= 1 and len(vv):
                worth = float(vv.iloc[-1].revenue_crore) / 100
                out.append({"priority": 2, "segment": "cars" if biz == "pv" else "trucks",
                            "title": f"Bring down the cost of materials in the {label} business",
                            "why": f"Materials took {last.materials_pct:.1f}% of {label} revenue in "
                                   f"{quarter_text(last.quarter)}, up from {before.iloc[0].materials_pct:.1f}% a year "
                                   "earlier.",
                            "check": "Split the rise: dearer parts and commodities, more expensive models (electric "
                                     "batteries) in the mix, or lower prices (discounts). Each needs a different fix.",
                            "stake": f"each point of revenue saved ≈ ₹{worth:,.0f} crore EBITDA a year "
                                     f"({vv.iloc[-1].fy} revenue)"})
    return sorted(out, key=lambda o: o["priority"])
