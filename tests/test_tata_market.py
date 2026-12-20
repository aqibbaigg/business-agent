"""Tata Motors module: competitor release reading (unit tests) and the tata_market schema (db tests)."""
import sys

import numpy as np
import pandas as pd
import pytest

from conftest import ROOT, load_module

ROOT_APP = ROOT / "app"

# the Tata scripts import their own 'common' (tata_motors/common.py), the app has another (app/common.py):
# give the Tata scripts theirs while they load, then put the app's back
_app_common = sys.modules.pop("common", None)
sys.modules["common"] = load_module("tata_motors/common.py", "tata_common")
try:
    ec = load_module("tata_motors/extract_competitors.py", "tata_extract_competitors")
    vc = load_module("tata_motors/verify_competitors.py", "tata_verify_competitors")
    ld = load_module("tata_motors/load_db.py", "tata_load_db")
    fc = load_module("tata_motors/forecast.py", "tata_forecast")
    vh = load_module("tata_motors/extract_vahan.py", "tata_extract_vahan")
    sys.modules["extract_vahan"] = vh                              # intake_vahan imports it by this name
    iv = load_module("tata_motors/intake_vahan.py", "tata_intake_vahan")
    ep = load_module("tata_motors/extract_presentations.py", "tata_extract_presentations")
    vt = load_module("tata_motors/validate_tata.py", "tata_validate")
    rf = load_module("tata_motors/refresh.py", "tata_refresh")
    cn = load_module("tata_motors/collect_nse_filings.py", "tata_collect_nse")
    pc = load_module("tata_motors/publish_cloud.py", "tata_publish_cloud")
finally:
    sys.modules.pop("common")
    if _app_common is not None:
        sys.modules["common"] = _app_common
    # each Tata script put its folder first on sys.path: move it last, so the app's `import common` (AppTest)
    # finds app/common.py and not tata_motors/common.py
    _tata_dir = str(ROOT / "tata_motors")
    sys.path[:] = [x for x in sys.path if x != _tata_dir] + [_tata_dir]


def test_growth_check_confirms_or_swaps_the_column_order():
    assert ec.check_growth(110, 100, "10%") == "ok"
    assert ec.check_growth(100, 110, "10%") == "swapped"         # last year printed first
    assert ec.check_growth(4410, 5112, "-13.7") == "ok"          # VECV prints growth without '%'
    assert ec.check_growth(90, 100, "(10%)") == "ok"             # Ashok Leyland: (x%) = decline
    assert ec.check_growth(110, 100, "50%") == "bad"
    assert ec.check_growth(7961, 0, "-") == "none"               # April 2020: nothing sold, no growth


def test_rows_follow_the_label_and_swap_when_the_growth_says_so():
    assert ec.rows_in("Total Domestic 4,410 5,112 -13.7% 32,891", r"Total Domestic") == \
        [(4410, 5112, "ok", "Total Domestic")]
    assert ec.rows_in("Total Exports 100 200 100%", r"Total Exports")[0][:2] == (200, 100)
    assert ec.rows_in("Total Domestic Passenger Vehicle Sales 135,879 - 131,385",
                      r"Total Domestic Passenger Vehicle Sales")[0][:2] == (135879, 0)
    assert ec.rows_in("Passenger Vehicles Sales Summary (Domestic)", r"Passenger Vehicles") == []


def test_ashok_leyland_exports_are_total_minus_domestic():
    text = ("DOMESTIC Total M&HCV 7,977 7,406 8% LCV 6,265 5,103 23% Total Vehicles 14,242 12,509 14% "
            "DOMESTIC + EXPORTS Total M&HCV 8,302 7,960 4% LCV 6,344 5,461 16% Total Vehicles 14,646 13,421 9%")
    got = ec.read_tables_text("ASHOKLEY", text)
    assert got["cv_domestic"][:2] == (14242, 12509)
    assert got["total"][:2] == (14646, 13421)
    assert got["exports"][:2] == (404, 912)


def test_mahindra_cv_needs_its_mhcv_row_but_lcv_continues():
    lcv = "LCV < 2T 3386 3444 -2% LCV 2 T – 3.5 T 23342 19252 21% "
    with_mhcv = ec.read_tables_text("M&M", lcv + "LCV > 3.5T + MHCV 949 646 47% Total Exports 2423 2912 -17%")
    assert with_mhcv["cv_domestic"][:2] == (3386 + 23342 + 949, 3444 + 19252 + 646)
    assert with_mhcv["cv_lcv_domestic"][:2] == (26728, 22696)
    without = ec.read_tables_text("M&M", lcv + "Total Exports 4320 3020 43%")
    assert "cv_domestic" not in without and without["cv_lcv_domestic"][0] == 26728


def test_hyundai_takes_the_month_not_the_year_or_a_model():
    text = ("▪ Exports of 1,63,386 units in FY 24-25 ▪ Registers domestic sales of 5,98,666 units in FY 24-25 "
            "▪ VENUE achieved its highest-ever monthly domestic sales of 12,420 units "
            "▪ HMIL achieved total monthly sales of 60,924 units (domestic: 44,024 units + exports: 16,900 units)")
    got = ec.read_hyundai(text)
    assert (got["pv_domestic"][0], got["exports"][0], got["total"][0]) == (44024, 16900, 60924)
    assert got["total"][2] == "adds up"


def test_report_month_prefers_what_the_document_names():
    assert ec.report_month("sales figures for August 2023", "01-Sep-2023 10:00:00") == ("2023-08", "text")
    assert ec.report_month("no month here", "01-Sep-2023 10:00:00") == ("2023-08", "filing date")
    # filed on the 20th, about the previous month: the text decides
    assert ec.report_month("Sales Summary August 2023 ... August 2023", "20-Sep-2023 10:00:00")[0] == "2023-08"


def test_prior_year_readings_move_back_one_year():
    assert vc.shift("2024-03", -1) == "2023-03"


def _seasonal_series(level=1000.0, years=6):
    months = pd.period_range("2020-01", periods=12 * years, freq="M")
    factors = 1 + 0.2 * np.sin(2 * np.pi * (months.month - 1) / 12)
    return pd.Series(level * factors, index=months)


def test_same_month_last_year_repeats_last_year():
    s = _seasonal_series()
    assert np.allclose(fc.same_month_last_year(s, 12), s[-12:].values)


def test_level_x_seasonality_reproduces_a_steady_seasonal_series():
    s = _seasonal_series()
    assert np.allclose(fc.level_x_seasonality(s, 12), s[-12:].values, rtol=0.02)


def test_forecast_is_the_average_of_the_three_methods():
    s = _seasonal_series() * np.linspace(1, 1.3, 72)                    # growing, seasonal
    parts = [fc.same_month_last_year(s, 6), fc.exp_smoothing(s, 6), fc.level_x_seasonality(s, 6)]
    assert np.allclose(fc.average_of_three(s, 6), np.mean(parts, axis=0))


def test_ranges_are_symmetric_and_cover_80_percent():
    rng = np.random.default_rng(0)
    b = pd.DataFrame({"horizon_months": 3, "log_ratio": rng.normal(0.05, 0.1, 400), "band": "1-3"})
    lo, hi = fc.ranges(b)[3]
    assert lo * hi == pytest.approx(1)                                  # x/÷ the same factor
    assert (b.log_ratio.abs() <= np.log(hi)).mean() == pytest.approx(0.8, abs=0.01)


@pytest.mark.parametrize("maker, company", [
    ("TATA MOTORS PASSENGER VEHICLES LTD", "Tata Motors"), ("TATA PASSENGER ELECTRIC MOBILITY LTD", "Tata Motors"),
    ("TATA MOTORS LTD", "Tata Motors"), ("TATA ADVANCED SYSTEMS LTD", "TATA ADVANCED SYSTEMS LTD"),
    ("MARUTI UDYOG LTD", "Maruti Suzuki"), ("MARUTI INDUSTRIES", "MARUTI INDUSTRIES"),
    ("MAHINDRA ELECTRIC AUTOMOBILE LTD", "Mahindra"), ("SML MAHINDRA LTD", "SML Isuzu"),
    ("MAHINDRA & MAHINDRA LIMITED", "Mahindra"),
    ("MAHINDRA & MAHINDRA LIMITED (TRACTOR)", "MAHINDRA & MAHINDRA LIMITED (TRACTOR)"),
    ("MAHINDRA & MAHINDRA LIMITED (SWARAJ DIVISION)", "MAHINDRA & MAHINDRA LIMITED (SWARAJ DIVISION)"),
    ("MERCEDES -BENZ AG", "Mercedes-Benz"), ("JSW MG MOTOR INDIA PVT LTD", "MG (Morris Garages)"),
    ("HONDA MOTORCYCLE AND SCOOTER INDIA (P) LTD", "HONDA MOTORCYCLE AND SCOOTER INDIA (P) LTD"),
    ("JAGUAR LAND ROVER INDIA LIMITED", "Jaguar Land Rover"), ("VOLVO AUTO INDIA PVT LTD", "Volvo Cars"),
])
def test_vahan_makers_are_grouped_into_companies(maker, company):
    assert vh.company_of(maker) == company


def _vahan_report(path, year, rows, months=None):
    """A report laid out like the VAHAN export: title, blank row, header, makers (months out of order)."""
    import openpyxl
    months = months or [f"{year}-Jun", f"{year + 1}-Mar", f"{year}-Apr", f"{year}-May"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([f"Category Group (Four Wheeler) Wise Maker and Month Wise Data for All State ({year}-{year + 1})"])
    ws.append([])
    ws.append(["Maker"] + months + ["Total"])
    for maker, values, total in rows:
        ws.append([maker] + values + [total])
    wb.save(path)


def test_vahan_report_is_read_from_its_title_and_checked(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(vh, "RAW_DIR", tmp_path)
    f = tmp_path / "any name.xlsx"
    _vahan_report(f, 2024, [("TATA MOTORS LTD", [5, 7, 3, 4], 19), ("KIA INDIA PRIVATE LIMITED", [1, 0, 2, 0], 9)])
    os.utime(f, (1_800_000_000, 1_800_000_000))                    # saved in 2027: every month is over
    rows, info = vh.read_file(f)
    assert info["category_group"] == "Four Wheeler" and info["financial_year"] == "FY2024-25"
    assert info["rows_not_adding_up"] == 1 and info["status"].startswith("check")   # Kia: 3 printed as 9
    tata = {r["month"]: r["units"] for r in rows if r["company"] == "Tata Motors"}
    assert tata == {"2024-06": 5, "2025-03": 7, "2024-04": 3, "2024-05": 4}
    assert all(r["units"] > 0 for r in rows)                        # zero months are not stored


def test_vahan_intake_names_files_by_their_content(tmp_path, monkeypatch):
    monkeypatch.setattr(vh, "RAW_DIR", tmp_path)
    f = tmp_path / "maker_monthWise_2026_all_records (3).xlsx"
    _vahan_report(f, 2019, [("TATA MOTORS LTD", [5, 7, 3, 4], 19)])
    _, info = vh.read_file(f)                                       # a file outside the data folder reads too
    assert iv.target_name(info) == "vahan_maker_month_FY2019-20_four_wheeler.xlsx"
    f.rename(tmp_path / "moved.xlsx")                               # and is not left locked after reading


def test_vahan_month_still_running_is_dropped(tmp_path, monkeypatch):
    import os
    from datetime import datetime
    monkeypatch.setattr(vh, "RAW_DIR", tmp_path)
    f = tmp_path / "current year.xlsx"
    _vahan_report(f, 2026, [("TATA MOTORS LTD", [5, 0, 3, 4], 12)])
    saved = datetime(2026, 6, 15).timestamp()                      # saved in June 2026: June is not over
    os.utime(f, (saved, saved))
    rows, info = vh.read_file(f)
    assert sorted(r["month"] for r in rows) == ["2026-04", "2026-05"]
    assert "Jun 2026" in info["note"] and info["months_kept"] == 2


def _dealer_gaps(values_by_year, month=9):
    """vs rows (segment pv) where only the 3 months to `month` carry a gap, given per year."""
    rows = []
    for year, v in values_by_year.items():
        for m in pd.date_range(f"{year}-01-01", f"{year}-12-01", freq="MS"):
            gap = v / 3 if month - 2 <= m.month <= month else 0
            rows.append({"segment": "pv", "month": m.date(), "registrations": 1000, "wholesale": 1000 + gap,
                         "wholesale_minus_registrations": gap})
    return pd.DataFrame(rows)


def test_dealer_stock_compares_the_same_months_of_other_years():
    tm_dir, before = str(ROOT / "tata_motors"), sys.modules.get("common")
    sys.path.insert(0, tm_dir)
    try:
        sys.modules["common"] = load_module("tata_motors/common.py", "tata_common")
        analysis = load_module("tata_motors/analysis.py", "tata_analysis")
    finally:                                                       # put back exactly what was there
        sys.modules.pop("common", None)
        if before is not None:
            sys.modules["common"] = before
        sys.path.remove(tm_dir)
    years = {2015: 3000, 2016: 6000, 2017: 9000, 2018: 12000, 2019: 15000, 2023: 30000, 2024: 3000}
    ds = analysis.dealer_stock(_dealer_gaps(years))
    sep = ds[pd.to_datetime(ds.month).dt.month == 9].set_index(pd.to_datetime(ds[pd.to_datetime(ds.month).dt.month == 9].month).dt.year)
    assert sep.at[2023, "status"] == "highest on record" and sep.at[2023, "rank_highest"] == 1
    assert sep.at[2024, "status"] in ("lowest on record", "below usual")
    assert sep.at[2018, "status"] == "usual"
    assert ds[pd.to_datetime(ds.month).dt.month == 5].status.isin(["usual", "too few years"]).all()   # no gap, no alarm


def _analysis_module():
    tm_dir, before = str(ROOT / "tata_motors"), sys.modules.get("common")
    sys.path.insert(0, tm_dir)
    try:
        sys.modules["common"] = load_module("tata_motors/common.py", "tata_common")
        return load_module("tata_motors/analysis.py", "tata_analysis")
    finally:
        sys.modules.pop("common", None)
        if before is not None:
            sys.modules["common"] = before
        sys.path.remove(tm_dir)


@pytest.mark.parametrize("segment, category, models, family", [
    ("PV", "UVC", "NEXON, PUNCH", "Nexon & Punch (compact SUVs)"),
    ("PV", "UVC", "XON", "Nexon & Punch (compact SUVs)"),                    # a scan misread, kept by its category
    ("PV", "UV1", "SUMO, NEXON", "Nexon & Punch (compact SUVs)"),             # reported together Sep 2017 - Mar 2020
    ("PV", "UV1", "SUMO", "Safari, Harrier & large SUVs"),
    ("PV", "UV1", "CURVV, SIERRA", "Curvv & Sierra (mid-size SUVs)"),
    ("PV", "Compact", "ZEST,BOLT, TIAGO, TIGOR, ALTROZ", "Hatchbacks & sedans"),
    ("PV", "Micro", "NANO", "Hatchbacks & sedans"),
    ("PV", "V1", "VENTURE", "Vans (Venture)"),
    ("CV", "N1-A1", "ACE, ACE EX", "Small cargo & pickups (up to 3.5 t)"),
    ("CV", "N3-B2(d)", "Tractors with suitable Trailers", "Heavy trucks (over 12 t)"),
    ("CV", "V2", "ACE MAGIC, MAGIC IRIS", "Passenger carriers (Magic, Venture)"),
    ("CV", "M3-A1", "Buses", "Buses & vans (Winger, Starbus)"),
])
def test_model_families(segment, category, models, family):
    assert _analysis_module().model_family(segment, category, models) == family


def test_quarter_of_month():
    an = _analysis_module()
    assert [an.quarter_of_month(m) for m in ("2019-04", "2019-06", "2019-07", "2020-01", "2020-03")] ==         ["FY20-Q1", "FY20-Q1", "FY20-Q2", "FY20-Q4", "FY20-Q4"]


def test_quarter_labels():
    sys.path.insert(0, str(ROOT_APP))
    import tata
    assert _analysis_module().previous_year("FY26-Q2") == "FY25-Q2"
    assert tata.quarter_text("FY27-Q2") == "Jul–Sep 2026" and tata.quarter_text("FY26-Q4") == "Jan–Mar 2026"
    assert tata.quarter_start("FY26-Q4") == pd.Timestamp("2026-01-01")


# a TMCV 'P&L Details' slide as pymupdf reads it (Nov 2025 deck): three quarters, then H1 and change columns
PL_SLIDE = ("Copyright, Confidential c 20 P&L Details Commercial Vehicles Segment Q2 FY25 Q1 FY26 Q2 FY26 H1 FY25 "
            "H1 FY26 Q2 vs Q2 YoY Q2 vs Q1 QoQ H1 vs H1 YoY Revenue from operations 17,237 17,008 18,370 35,073 "
            "35,378 1,133 1,362 306 Grant income / incentives 40 90 81 89 171 41 (8) 82 EBITDA 1,840 2,075 2,235 "
            "3,927 4,311 395 160 384 Depreciation and amortization (503) (421) (432) (987) (854) 71 (11) 134 "
            "Profit / (loss) from equity accounted investees & deferral income - - - - - - - - EBIT 1,337 1,654 "
            "1,803 2,939 3,457 466 149 518 Other income (excl. grant income) 120 46 (42) 201 4 (162) (89) (197) "
            "PBT (bei) 1,225 1,632 1,694 2,728 3,326 469 62 598 EBITDA Margin 10.7% 12.2% 12.2% 11.2% 12.2%")


def test_tmcv_slide_keeps_only_the_quarter_columns():
    got = pd.DataFrame(ep.read_pl_page(PL_SLIDE), columns=["quarter", "business", "measure", "value", "adds_up"])
    assert set(got.quarter) == {"FY25-Q2", "FY26-Q1", "FY26-Q2"}           # H1 and YoY / QoQ columns left out
    assert (got.business == "cv").all() and got.adds_up.all() and len(got) == 12
    v = got.set_index(["quarter", "measure"]).value
    assert (v["FY26-Q2", "revenue"], v["FY26-Q2", "ebit"], v["FY25-Q2", "pbt_bei"]) == (18370, 1803, 1225)


def test_tmcv_slide_checks_its_own_arithmetic():
    got = {(q, m): ok for q, _, m, _, ok in ep.read_pl_page(PL_SLIDE.replace("EBIT 1,337", "EBIT 1,437"))}
    assert not got["FY25-Q2", "ebit"] and got["FY26-Q1", "ebit"]          # EBITDA + depreciation != EBIT


def test_tmcv_new_basis_and_image_only_slides():
    standalone = ("P&L Details Standalone including Joint operations Tata Cummins|INDAS | ₹ Cr Particulars Q1 FY26 "
                  "Q4 FY26 Q1 FY27 Q1 vs Q1 YoY Revenue from operations 15,682 24,451 19,329 3,647 EBITDA 1,933 "
                  "3,404 2,263 330 Depreciation and amortization (423) (449) (447) (24) EBIT 1,510 2,955 1,816 306 "
                  "PBT (bei) 1,635 2,970 2,057 422")
    got = ep.read_pl_page(standalone)
    assert {b for _, b, *_ in got} == {"cv_standalone"} and len(got) == 12 and all(ok for *_, ok in got)
    # May 2026 deck: the CV-segment slide's table is a picture, only its heading is text
    assert ep.read_pl_page("P&L Details Commercial Vehicles Segment Commercial Vehicles segment includes TML") is None
    assert ep.read_pl_page("Q3: Revenue ₹21.5K Cr, EBITDA 12.7%") is None


# real slide text (May 2026 Tata Motors deck; Jan 2026 TMCV deck), cut after EBITDA
GROUP_COSTS = ("Tata Motors Passenger Vehicles Group Financials Consolidated Quarter ended March 31, 2026 JLR Tata "
               "Passenger Vehicles Others* Consolidated Revenue from operations 85,625 18,742 1,080 105,447 Grant income "
               "/ incentives 527 536 8 1,071 Expenses : Cost of materials consumed (51,032) (15,276) (270) (66,578) "
               "Employee benefit expenses (10,394) (715) (789) (11,898) Other expenses (net) (10,641) (1,286) 190 "
               "(11,737) Product development and engineering expenses (2,414) (236) 13 (2,637) Exchange gain / loss "
               "(realized) 179 6 (2) 183 EBITDA 11,850 1,770 231 13,851 Depreciation and amortization (4,072)")
TMCV_COSTS = ("P&L Details Commercial Vehicles Segment Q3 FY25 Q2 FY26 Q3 FY26 YTD FY25 YTD FY26 Q3 vs Q3 YoY Revenue "
              "from operations 18,478 18,370 21,533 53,551 56,912 3,055 Grant income / incentives 226 81 168 315 339 (58) "
              "Expenses : Cost of materials consumed (12,662) (12,506) (14,946) (36,515) (38,812) (2,284) Employee "
              "benefit expenses (1,170) (1,221) (1,291) (3,561) (3,730) (120) Other expenses (net) (2,341) (2,268) "
              "(2,554) (6,808) (7,074) (213) Product development and engineering expenses (270) (204) (161) (772) (540) "
              "109 Exchange gain / loss (realized) 30 (18) (26) 9 (60) (56) EBITDA 2,291 2,235 2,724 6,218 7,035 433")


def test_maruti_suv_and_van_rows_must_add_up():
    # 2019 layout: growth % printed on each row
    old = ("Total A: Passenger Cars 105,767 106,325 -0.5% B: Utility vehicles Gypsy, Ertiga, XL6, S-Cross, Vitara "
           "Brezza 23,204 23,512 -1.3% C: Vans Omni, Eeco 10,162 14,053 -27.7% Total Domestic Passenger Vehicle Sales "
           "139,133 143,890 -3.3%")
    got = ec.read_tables_text("MARUTI", old)
    assert got["pv_uv_domestic"][:3] == (23204, 23512, "ok") and got["pv_van_domestic"][:2] == (10162, 14053)
    # 2026 layout: no growth %; 'XL6' is a model name, not a number; mini + 'Compact + Mid-Size' = small cars
    new = ("Mini Alto, S-Presso 16,066 6,332 Compact + Mid-Size Baleno, Celerio, Ciaz, Dzire, Ignis, Swift, WagonR "
           "80,659 61,912 Utility Vehicles Brezza, Ertiga, e Vitara, Fronx, Grand Vitara, Invicto, Jimny, Victoris, XL6 "
           "77,892 70,000 Vans Eeco 13,087 11,438 Total Domestic Passenger Vehicle Sales 187,704 149,682")
    got = ec.read_tables_text("MARUTI", new)
    assert got["pv_uv_domestic"][:3] == (77892, 70000, "adds up") and got["pv_van_domestic"][2] == "adds up"
    # a footnote digit beside the label passes as a value: the rows no longer add up, so they are not confirmed
    misread = new.replace("XL6 77,892 70,000", "XL6 1 77,892")
    got = ec.read_tables_text("MARUTI", misread)
    assert got["pv_uv_domestic"][2] != "adds up" and not ec.maruti_small_cars_add_up(misread, got)


def test_cost_lines_are_read_and_add_up_to_ebitda():
    rows = {r["business"]: r for r in ep.read_costs(GROUP_COSTS)}
    assert set(rows) == {"jlr", "pv", "others", "consolidated"} and all(r["adds_up"] for r in rows.values())
    pv = rows["pv"]
    assert (pv["quarter"], pv["revenue"], pv["materials"], pv["employee"], pv["ebitda"]) == \
        ("FY26-Q4", 18742, -15276, -715, 1770)
    tm = ep.read_costs(TMCV_COSTS, tmcv=True)
    assert [r["quarter"] for r in tm] == ["FY25-Q3", "FY26-Q2", "FY26-Q3"] and all(r["adds_up"] for r in tm)
    broken = ep.read_costs(GROUP_COSTS.replace("(15,276)", "(16,276)"))
    assert [r["adds_up"] for r in broken if r["business"] == "pv"] == [False]       # a misread line is caught


def _growth():
    sys.path.insert(0, str(ROOT_APP))
    import growth
    return growth


def _players(rows):
    d = pd.DataFrame(rows, columns=["segment", "fy", "player", "units"])
    d["group_units"] = d.groupby(["segment", "fy"]).units.transform("sum")
    d["share_pct"] = 100 * d.units / d.group_units
    d["complete"] = d.groupby(["segment", "fy"]).player.transform("nunique") == d.groupby("segment").player.transform("nunique")
    return d


def test_growth_verdicts():
    g = _growth()
    p = _players([("small_trucks", "FY23", "Tata Motors", 100), ("small_trucks", "FY23", "Mahindra", 100),
                  ("small_trucks", "FY26", "Tata Motors", 90), ("small_trucks", "FY26", "Mahindra", 130),
                  ("cars", "FY23", "Tata Motors", 100), ("cars", "FY23", "Maruti Suzuki", 300),
                  ("cars", "FY26", "Tata Motors", 125), ("cars", "FY26", "Maruti Suzuki", 370),
                  ("trucks", "FY23", "Tata Motors", 100), ("trucks", "FY23", "Mahindra", 100),
                  ("trucks", "FY26", "Tata Motors", 90), ("trucks", "FY26", "Mahindra", 80)])
    small = g.compare(p, "small_trucks", "FY23", "FY26")
    assert g.verdict(small)[0] == "losing" and small["top_gainer"][0] == "Mahindra"
    assert g.points_back(small) == pytest.approx(9.1)                        # 50% -> 40.9%
    assert g.verdict(g.compare(p, "cars", "FY23", "FY26"))[0] == "pace"      # +25% vs +23.75%
    assert g.verdict(g.compare(p, "trucks", "FY23", "FY26"))[0] == "shrinking"   # market -15%, Tata -10%
    gap = _players([("truck_exports", "FY23", "Tata Motors", 10), ("truck_exports", "FY26", "Tata Motors", 20),
                    ("truck_exports", "FY26", "Ashok Leyland", 5)])          # a rival without FY23
    assert g.verdict(g.compare(gap, "truck_exports", "FY23", "FY26"))[0] == "none"
    solo = _players([("electric_cars", "FY24", "Tata Motors", 60), ("electric_cars", "FY26", "Tata Motors", 90)])
    assert g.verdict(g.compare(solo, "electric_cars", "FY24", "FY26"))[0] == "own"


@pytest.mark.parametrize("status, now, before, verdict", [
    ("above usual", 93, 97.3, "demand"), ("highest on record", 98, None, "demand"), ("above usual", 103, 96, "watch"),
    ("below usual", 104, 100, "supply"), ("usual", 98, 97, "balanced"), ("below usual", 99, 98, "balanced")])
def test_customers_or_supply(status, now, before, verdict):
    assert _growth().supply(status, now, before)[0] == verdict


def test_prize_and_cost_bridge_add_up():
    g = _growth()
    p = g.prize(1, 4_888_705, 0.0911, 6.94)
    assert p["vehicles"] == pytest.approx(48_887, abs=1) and p["revenue_crore"] == pytest.approx(4453.6, abs=0.5)
    assert p["ebitda_crore"] == pytest.approx(p["revenue_crore"] * 0.0694)
    assert g.prize(2, 1000)["revenue_crore"] is None                         # no value per vehicle: vehicles only
    a = {"materials_pct": 79.8, "employee_pct": 5.5, "other_pct": 9.6, "product_dev_pct": 2.3, "grant_pct": 1.2,
         "fx_pct": 0.0, "ebitda_margin_pct": 4.0}
    b = {"materials_pct": 84.0, "employee_pct": 4.1, "other_pct": 8.3, "product_dev_pct": 1.3, "grant_pct": 2.0,
         "fx_pct": -0.1, "ebitda_margin_pct": 4.3}
    start, steps, end = g.bridge(a, b)
    assert dict(steps)["Materials"] == pytest.approx(-4.2) and dict(steps)["Staff"] == pytest.approx(1.4)
    assert start + sum(v for _, v in steps) == pytest.approx(end)            # the steps make up the whole change


def test_options_say_each_problem_once():
    g = _growth()
    p = _players([(s, fy, pl, u) for s in ("trucks", "small_trucks") for fy, pl, u in
                  (("FY23", "Tata Motors", 100), ("FY23", "Mahindra", 100), ("FY26", "Tata Motors", 90),
                   ("FY26", "Mahindra", 140))])
    fam = pd.DataFrame({"family": ["Small cargo & pickups (up to 3.5 t)", "Heavy trucks (over 12 t)"],
                        "before": [100, 50], "now": [80, 60]})
    fam["change_pct"] = 100 * (fam.now / fam.before - 1)
    findings = {s: {"cmp": g.compare(p, s, "FY23", "FY26"), "families": fam if s == "trucks" else None,
                    "supply": ("demand", "dealers full") if s == "trucks" else None} for s in ("trucks", "small_trucks")}
    for f in findings.values():
        f["verdict"] = g.verdict(f["cmp"])
    titles = [o["title"] for o in g.options(findings)]
    assert titles.count("Win back small trucks") == 1 and "Win back all trucks" not in titles
    assert not any(t.startswith("Falling: Small cargo") for t in titles)    # the same finding as small trucks
    assert any("stock" in t for t in titles)
    first = g.options(findings)[0]
    assert first["priority"] == 1 and "Mahindra" in first["check"] and "trucks a year" in first["stake"]
    # falling faster than a SHRINKING market: said, but not as the first thing to fight for
    p = _players([("small_cars", "FY23", "Tata Motors", 100), ("small_cars", "FY23", "Maruti Suzuki", 600),
                  ("small_cars", "FY26", "Tata Motors", 70), ("small_cars", "FY26", "Maruti Suzuki", 500)])
    f = {"cmp": g.compare(p, "small_cars", "FY23", "FY26")}
    f["verdict"] = g.verdict(f["cmp"])
    o = g.options({"small_cars": f})
    assert f["verdict"][0] == "losing" and o[0]["priority"] == 4 and "shrinking" in o[0]["title"]


@pytest.mark.parametrize("n, text", [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (12, "12th"),
                                     (13, "13th"), (21, "21st"), (22, "22nd")])
def test_ordinal(n, text):
    sys.path.insert(0, str(ROOT_APP))
    import tata
    assert tata.ordinal(n) == text


def test_every_loaded_measure_has_a_definition():
    if not (ld.EXTRACTED / "competitor_monthly.csv").exists():
        pytest.skip("Tata files not extracted on this machine")
    w = ld.wholesale()                                     # raises on an undefined measure
    assert not w.duplicated(["symbol", "month", "measure"]).any()


@pytest.mark.db
class TestTataMarketSchema:
    @staticmethod
    def sql(query):
        from db import read_sql
        return read_sql(query)

    def test_tables_match_the_verified_files(self):
        rows = self.sql("SELECT table_name, rows FROM tata_market.load_runs "
                        "WHERE loaded_at = (SELECT MAX(loaded_at) FROM tata_market.load_runs)")
        expected = len(pd.read_csv(ld.EXTRACTED / "tata_monthly.csv")) + \
            len(pd.read_csv(ld.EXTRACTED / "competitor_monthly.csv"))
        assert rows[rows.table_name == "wholesale_monthly"].rows.iloc[0] == expected
        n = self.sql("SELECT COUNT(*) AS n FROM tata_market.wholesale_monthly").n.iloc[0]
        assert n == expected

    def test_loaded_files_are_the_current_ones(self):
        sha256 = ld.sha256
        runs = self.sql("SELECT DISTINCT input_file, input_sha256 FROM tata_market.load_runs "
                        "WHERE loaded_at = (SELECT MAX(loaded_at) FROM tata_market.load_runs)")
        for r in runs.itertuples():
            assert sha256(ld.EXTRACTED / r.input_file) == r.input_sha256, f"{r.input_file} changed since the load"

    def test_september_2018_total_is_pv_plus_cv(self):
        t = self.sql("SELECT measure, units, status FROM tata_market.wholesale_monthly "
                     "WHERE symbol = 'TATA' AND month = '2018-09-01'").set_index("measure")
        assert t.units["total_domestic"] == t.units["pv_domestic"] + t.units["cv_domestic"] == 64598
        assert t.status["total_domestic"] == "derived"

    def test_months_add_up_to_the_printed_financial_year(self):
        # FY21 (April 2020 - March 2021): Tata printed PV 2,22,025; April 2020 ('NA' in the April 2021 release,
        # lockdown) comes from the printed Q1 FY21 total minus May and June
        fy21 = self.sql("SELECT SUM(units) AS u FROM tata_market.wholesale_monthly WHERE symbol = 'TATA' "
                        "AND measure = 'pv_domestic' AND month BETWEEN '2020-04-01' AND '2021-03-01'").u.iloc[0]
        assert fy21 == 222025

    def test_analysis_tables_are_consistent(self):
        share = self.sql("SELECT peer_set, period, SUM(share_pct) AS s FROM tata_market.analysis_market_share "
                         "GROUP BY 1, 2")
        assert share.s.sub(100).abs().max() < 1e-6
        season = self.sql("SELECT measure, AVG(index) AS a, COUNT(*) AS n FROM tata_market.analysis_seasonality "
                          "GROUP BY 1")
        assert (season.n == 12).all() and season.a.sub(1).abs().max() < 1e-9
        fy = self.sql("SELECT * FROM tata_market.analysis_fy_summary WHERE complete")
        assert (fy.months_counted == 12).all() and (fy.units == fy.units_in_counted_months).all()

    def test_forecasts_are_consistent(self):
        m = self.sql("SELECT * FROM tata_market.forecast_monthly", )
        t = self.sql("SELECT * FROM tata_market.forecast_totals")
        assert set(m.measure) == {"pv_domestic", "cv_domestic", "ev_total"}
        assert (m.groupby("measure").size() == 12).all()
        assert ((m.low <= m.forecast) & (m.forecast <= m.high)).all()
        assert ((t.low <= t.forecast) & (t.forecast <= t.high)).all()
        for x in t.itertuples():                                        # totals = the months they cover
            months = m[(m.measure == x.measure) & (m.months_ahead <= x.horizon_months)]
            assert abs(months.forecast.sum() - x.forecast) <= x.horizon_months
        last = self.sql("SELECT MAX(month) AS m FROM tata_market.wholesale_monthly WHERE symbol = 'TATA' "
                        "AND measure = 'pv_domestic' AND units IS NOT NULL").m.iloc[0]
        assert (pd.to_datetime(m.made_from) == pd.Timestamp(last)).all()

    def test_registration_shares_add_up(self):
        s = self.sql("SELECT category_group, period_type, period, SUM(share_pct) AS s "
                     "FROM tata_market.analysis_registration_share GROUP BY 1, 2, 3")
        assert s.empty or s.s.sub(100).abs().max() < 1e-6
        files = self.sql("SELECT * FROM tata_market.vahan_files")
        reg = self.sql("SELECT DISTINCT source_file FROM tata_market.registrations_monthly")
        assert set(reg.source_file) <= set(files[files.status.isin(["ok", "check: rows don't add up"])].source_file)

    def test_model_mix_adds_up_and_matches_tata_totals(self):
        m = self.sql("SELECT * FROM tata_market.analysis_model_mix")
        sums = m.groupby(["segment", "period_type", "period"]).share_pct.sum()
        assert sums.sub(100).abs().max() < 1e-6
        recent = m[(m.period_type == "fy") & (m.period >= "FY21")].drop_duplicates(["segment", "period"])
        assert recent.vs_total_pct.sub(100).abs().max() < 0.1      # the model rows are a split of verified totals
        assert (m.family != "Other").all()

    def test_forecast_health_is_consistent(self):
        h = self.sql("SELECT * FROM tata_market.forecast_health")
        hs = self.sql("SELECT * FROM tata_market.forecast_health_summary")
        assert set(hs.measure) == {"pv_domestic", "cv_domestic", "ev_total"}
        assert hs.status.isin(["on track", "watch", "problem"]).all()
        assert ((h.low <= h.forecast) & (h.forecast <= h.high)).all()
        assert (h.inside_range == ((h.low <= h.actual) & (h.actual <= h.high))).all()
        last = self.sql("SELECT MAX(month) AS m FROM tata_market.wholesale_monthly WHERE symbol = 'TATA' "
                        "AND measure = 'pv_domestic' AND units IS NOT NULL").m.iloc[0]
        assert pd.Timestamp(h[h.measure == "pv_domestic"].month.max()) == pd.Timestamp(last)   # up to the last month
        for x in hs.itertuples():                                       # the rules on the page
            if isinstance(x.one_way, str) or x.avg_error_recent > 1.5 * x.typical_error:   # NULL comes back as NaN
                assert x.status != "on track"

    def test_financials_are_consistent(self):
        p = self.sql("SELECT * FROM tata_market.financials_presentation")
        f = self.sql("SELECT * FROM tata_market.analysis_financials")
        assert p.adds_up.all()                                       # every slide's own arithmetic holds
        assert {"pv", "cv", "jlr", "cv_standalone"} <= set(f.business)
        assert np.allclose(f.ebitda_margin_pct, 100 * f.ebitda_crore / f.revenue_crore, equal_nan=True)
        x = f.set_index(["business", "quarter"])
        assert x.revenue_yoy_pct["pv", "FY26-Q4"] == pytest.approx(
            100 * (x.revenue_crore["pv", "FY26-Q4"] / x.revenue_crore["pv", "FY25-Q4"] - 1))
        # revenue agrees with the official results tables, except Apr-Jun 2021 (the only readable deck is a year
        # later, on the segments Tata revised in January 2022)
        both = f[f.results_revenue_crore.notna()]
        off = both[(both.revenue_crore / both.results_revenue_crore - 1).abs() > 0.005]
        assert len(both) >= 30 and set(off.quarter) <= {"FY22-Q1"}
        # TMCV's CV-segment slide continues the old CV column: Apr-Jun 2025 was printed by both, alike
        q = p[(p.business == "cv") & (p.quarter == "FY26-Q1") & (p.measure == "revenue")]
        assert len(q) == 1 and q.restated_crore.isna().all()
        assert "FY26-Q3" in set(f[f.business == "cv"].quarter)        # after the split, on the segment basis
        assert f[f.business == "cv_standalone"].quarter.max() >= f[f.business == "pv"].quarter.max()

    def test_growth_tables_are_consistent(self):
        p = self.sql("SELECT * FROM tata_market.analysis_growth_players")
        sums = p.groupby(["segment", "fy"]).share_pct.sum()
        assert sums.sub(100).abs().max() < 1e-6                              # every group adds up to 100%
        cars = p[(p.segment == "cars") & (p.fy == "FY26")]
        reg = self.sql("SELECT SUM(units) AS u FROM tata_market.registrations_monthly WHERE category_group = "
                       "'Four Wheeler' AND month BETWEEN '2025-04-01' AND '2026-03-01'").u.iloc[0]
        assert cars.group_units.iloc[0] == reg                               # the whole market = every registration
        small = p[(p.segment == "small_trucks") & (p.player == "Tata Motors")].set_index("fy").units
        assert small["FY26"] == 150396                                       # Tata's own model report (SIAM)
        c = self.sql("SELECT * FROM tata_market.financials_costs")
        lines = (c.revenue_crore + c.grant_crore.fillna(0) + c.materials_crore + c.employee_crore + c.other_crore
                 + c.product_dev_crore.fillna(0) + c.fx_crore.fillna(0))
        assert ((lines - c.ebitda_crore).abs() <= np.maximum(3, 0.005 * c.revenue_crore)).all()
        f = self.sql("SELECT business, quarter, ebitda_crore FROM tata_market.financials_presentation p JOIN "
                     "(SELECT quarter, business, value_crore AS ebitda_crore FROM tata_market.financials_presentation "
                     "WHERE measure = 'ebitda') e USING (quarter, business) WHERE measure = 'revenue'")
        both = c.merge(f, on=["business", "quarter"], suffixes=("", "_slide"))
        assert len(both) >= 100 and (both.ebitda_crore - both.ebitda_crore_slide).abs().max() <= 2   # same slides
        s = self.sql("SELECT * FROM tata_market.analysis_growth_supply")
        assert np.allclose(s.registered_per_100, 100 * s.registrations / (s.wholesale - s.non_goods))
        v = self.sql("SELECT * FROM tata_market.analysis_growth_value WHERE fy = 'FY26'").set_index("business")
        assert v.margin_basis["cv"] == "cv_standalone" and 5 < v.ebitda_margin_pct["pv"] < 10
        # Maruti's small cars = all its cars - utility vehicles - vans, every month counted
        m = self.sql("SELECT measure, SUM(units) AS u, COUNT(*) AS n FROM tata_market.wholesale_monthly WHERE symbol = "
                     "'MARUTI' AND month BETWEEN '2025-04-01' AND '2026-03-01' AND units IS NOT NULL GROUP BY 1"
                     ).set_index("measure")
        small = p[(p.segment == "small_cars") & (p.player == "Maruti Suzuki")].set_index("fy").units["FY26"]
        assert (m.n == 12).all() and small == m.u["pv_domestic"] - m.u["pv_uv_domestic"] - m.u["pv_van_domestic"]
        st = self.sql("SELECT status, COUNT(*) AS n FROM tata_market.wholesale_monthly WHERE symbol = 'MARUTI' "
                      "AND measure = 'pv_uv_domestic' GROUP BY 1").set_index("status").n
        assert st.get("verified", 0) >= 70 and st.get("conflict", 0) == 0

    def test_tata_series_is_nearly_complete(self):
        s = self.sql("SELECT measure, status, COUNT(*) AS n FROM tata_market.wholesale_monthly "
                     "WHERE symbol = 'TATA' AND measure IN ('pv_domestic', 'cv_domestic') GROUP BY 1, 2")
        empty = s[s.status == "missing"].n.sum()
        assert empty <= 2                                   # January 2017 only (both measures)

    def test_passenger_vehicle_shares_are_plausible(self):
        pv = self.sql("SELECT symbol, units FROM tata_market.wholesale_monthly "
                      "WHERE measure = 'pv_domestic' AND month = '2025-09-01'").set_index("symbol").units
        share = pv / pv.sum()
        assert share["MARUTI"] > share["TATA"] > 0.1        # Maruti leads; Tata a clear second tier


@pytest.mark.db
@pytest.mark.slow
@pytest.mark.parametrize("page", ["tata_executive", "tata_sales", "tata_market", "tata_models", "tata_financials",
                                  "tata_growth", "tata_forecast", "tata_quality"])
def test_tata_page_runs_without_errors(page):
    from streamlit.testing.v1 import AppTest

    from conftest import ROOT
    at = AppTest.from_file(str(ROOT / "app" / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page(f"views/{page}.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.metric) >= 3


@pytest.mark.db
@pytest.mark.slow
def test_financials_page_every_business():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/tata_financials.py")
    at.run()
    for business in ("cv", "jlr", "pv"):
        at.segmented_control(key="tata_fin_business").set_value(business).run()
        assert not at.exception, [e.message for e in at.exception]
        assert [m.label for m in at.metric] == ["Revenue", "EBITDA margin", "EBIT margin", "EBIT"]
        captions = " ".join(x.value for x in at.caption)
        assert ("new basis" in captions or "Standalone (new)" in captions) == (business == "cv")
        assert ("cyber incident" in captions) == (business == "jlr")


@pytest.mark.db
@pytest.mark.slow
def test_financials_page_any_quarter():
    # every quarter of every business: the tiles and the comparison table show that quarter's own figures
    from streamlit.testing.v1 import AppTest

    from db import read_sql
    fin = read_sql("SELECT * FROM tata_market.analysis_financials").set_index(["business", "quarter"])
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/tata_financials.py")
    at.run()

    def figures():
        tiles = {m.label: m.value for m in at.metric}
        table = at.dataframe[0].value.set_index("Figure")
        return tiles, table

    def money(v):
        return f"{'−' if v < 0 else ''}₹{abs(v):,.0f} cr"

    seen = 0
    for business in ("pv", "cv", "jlr"):
        at.segmented_control(key="tata_fin_business").set_value(business).run()
        box = at.selectbox(key=f"tata_fin_quarter_{business}")
        assert box.value == box.options[0]                                  # newest quarter first
        for option in box.options:
            at.selectbox(key=f"tata_fin_quarter_{business}").set_value(option).run()
            assert not at.exception, (business, option, [e.message for e in at.exception])
            quarter = option[option.index("(") + 1:-1]
            bases = [b for b in ([business, "cv_standalone"] if business == "cv" else [business])
                     if (b, quarter) in fin.index]
            if len(bases) == 2:                                             # both printed: try each basis
                choices = {"cv": "CV segment", "cv_standalone": "TMCV standalone (new basis)"}
            else:
                assert not any(s.key == "tata_fin_cv_basis" for s in at.segmented_control)
                choices = {bases[0]: None}
            for basis, text in choices.items():
                if text:
                    at.segmented_control(key="tata_fin_cv_basis").set_value(text).run()
                row = fin.loc[(basis, quarter)]
                tiles, table = figures()
                assert tiles["Revenue"] == money(row.revenue_crore), (basis, quarter)
                assert tiles["EBIT"] == money(row.ebit_crore), (basis, quarter)
                assert tiles["EBITDA margin"] == f"{row.ebitda_margin_pct:.1f}%", (basis, quarter)
                assert tiles["EBIT margin"] == f"{row.ebit_margin_pct:.1f}%", (basis, quarter)
                assert table.loc["EBITDA", option.split(" (")[0]] == f"{row.ebitda_crore:,.0f}", (basis, quarter)
                seen += 1
    assert seen == len(fin.loc[["pv", "cv", "cv_standalone", "jlr"]])       # every printed quarter was looked at


@pytest.mark.db
@pytest.mark.slow
def test_growth_page_every_view():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/tata_growth.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    table = at.dataframe[0].value
    assert len(table) == len(_growth().SEGMENTS) and table.Verdict.str.contains("Losing ground").any()
    for seg in ("cars", "small_cars", "suvs", "small_trucks", "medium_heavy_trucks", "car_exports", "truck_exports",
                "electric_cars", "trucks"):
        at.segmented_control(key="tata_growth_segment").set_value(seg).run()
        assert not at.exception, (seg, [e.message for e in at.exception])
    at.select_slider(key="tata_growth_years").set_value(("FY24", "FY26")).run()
    assert not at.exception
    for biz in ("cv", "cv_standalone", "jlr", "pv"):
        at.segmented_control(key="tata_growth_cost_business").set_value(biz).run()
        assert not at.exception, (biz, [e.message for e in at.exception])
    assert any(m.value.startswith("**Win back") for m in at.markdown)        # the options list


@pytest.mark.db
def test_tata_charts_never_morph(monkeypatch):
    # with layout.transition Plotly leaves the clip rectangle ~22 px short of the axis (the last bar of a
    # 12-month chart was cut off in the browser): Tata charts are drawn through tata.show, which removes it
    sys.path.insert(0, str(ROOT_APP))
    import plotly.graph_objects as go

    import common
    import tata
    fig = common.style(go.Figure(go.Bar(x=["a"], y=[1])))
    assert fig.layout.transition.duration                               # the shared style morphs
    shown = {}
    monkeypatch.setattr(tata.c, "show", lambda f, key=None: shown.setdefault("fig", f))
    tata.show(fig, key="x")
    assert shown["fig"].layout.transition.duration is None


@pytest.mark.db
@pytest.mark.slow
def test_whole_market_year_slider():
    from streamlit.testing.v1 import AppTest
    if not ld.registrations()[0].shape[0]:
        pytest.skip("no VAHAN reports loaded")
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/tata_market.py")
    at.run()
    group = at.segmented_control(key="tata_vahan_group").value
    slider = at.select_slider(key=f"tata_vahan_year_{group}")
    years = slider.options
    slider.set_value(years[0]).run()                                  # the first year has no year before it
    share = next(m for m in at.metric if m.label.startswith("Tata's share, FY") and m.label.endswith(years[0][:4]))
    assert not share.delta
    last = at.select_slider(key=f"tata_vahan_year_{group}").options[-1]       # options = shown labels
    at.select_slider(key=f"tata_vahan_year_{group}").set_value(last.split()[0]).run()   # set_value takes "FY27"
    assert not at.exception, [e.message for e in at.exception]
    share = [m for m in at.metric if m.label.startswith(f"Tata's share, {last[:4]}")]
    assert share and ("same months" in share[0].delta or "so far" not in last)   # a part-year compares like months


def test_validation_status_rules():
    vt.checks.clear()
    vt.check("A", "agrees", [], "ok")
    vt.check("A", "known exception", [], "ok", warn=["FY20: explained"])
    vt.check("A", "disagrees", ["FY21: 5 vs 6"], "ok", warn=["FY20: explained"])     # a real problem beats a known one
    vt.check("A", "a count", [], "12 gaps", info=True)
    assert [c["status"] for c in vt.checks] == ["PASS", "WARN", "FAIL", "INFO"]
    assert "FY21: 5 vs 6" in vt.checks[2]["detail"]
    vt.checks.clear()
    assert vt.quarter_months("FY27-Q1")[0] == pd.Timestamp("2026-04-01")
    assert vt.quarter_months("FY26-Q4")[-1] == pd.Timestamp("2026-03-01")
    assert vt.fy_of("2026-03-01") == "FY26" and vt.fy_of("2026-04-01") == "FY27"


@pytest.mark.db
def test_validation_has_no_failures():
    # the pipeline's last step re-works every page's figures from the base tables: nothing may disagree, and every
    # area of the app is covered
    from db import read_sql
    v = read_sql("SELECT * FROM tata_market.validation_checks")
    assert not (v.status == "FAIL").any(), v[v.status == "FAIL"].detail.tolist()
    assert set(v.area) == {"Sales", "Market share", "Model mix", "Financials", "Growth", "Forecast", "Data quality"}
    assert (v.status == "PASS").sum() >= 15
    docs = read_sql("SELECT kind, source_file FROM tata_market.source_documents WHERE kind = 'tata_presentation'")
    used = read_sql("SELECT DISTINCT source_file FROM tata_market.financials_presentation")
    assert set(used.source_file) <= set(docs.source_file)               # every deck behind the Financials page


@pytest.mark.db
@pytest.mark.slow
def test_forecast_accuracy_every_horizon():
    from streamlit.testing.v1 import AppTest

    from db import read_sql
    fa = read_sql("SELECT * FROM tata_market.forecast_accuracy WHERE period = 'All'")
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/tata_forecast.py")
    at.run()
    for series in ("pv_domestic", "cv_domestic", "ev_total"):
        at.segmented_control(key="tata_fc_series").set_value(series).run()
        for h in (1, 3, 6, 9, 12):
            at.segmented_control(key="tata_fc_acc_horizon").set_value(h).run()
            assert not at.exception, (series, h, [e.message for e in at.exception])
            tiles = {m.label: m.value for m in at.metric}
            row = fa[(fa.measure == series) & (fa.horizon_months == h) & (fa.method == "average of three")].iloc[0]
            assert tiles["Average error (MAPE)"] == f"{row.mape:.1f}%"
            assert tiles["Bias"] == f"{row.bias_pct:+.1f}%"


def _executive():
    sys.path.insert(0, str(ROOT_APP))
    import executive
    return executive


def test_executive_insights():
    x = _executive()
    suv = {"name": "SUVs", "tata_growth": 39, "group_growth": 77, "share0": 33.0, "share1": 25.9, "fy0": "FY23",
           "fy1": "FY26", "gainer": ("Maruti Suzuki", 5.8)}
    small = {"name": "Small cars", "tata_growth": -26, "group_growth": -18, "share0": 14.1, "share1": 12.6,
             "fy0": "FY23", "fy1": "FY26", "gainer": None}
    stock = {"status": "above usual", "months": "Jul–Sep 2026", "added": 17881, "rank": 2, "years": 9}
    facts = {"sales": {"pv_domestic": {"months": "Jul–Sep 2026", "now": 196674, "before": 150000},
                       "cv_domestic": {"months": "Jul–Sep 2026", "now": 100, "before": 100}},
             "losing": [suv, small], "dealer": {"pv": stock, "cv": dict(stock, status="usual")},
             "forecast": {"pv_domestic": {"status": "watch", "one_way": "too low", "total": 813000},
                          "cv_domestic": {"status": "on track", "one_way": None, "total": 475000}},
             "profit": {"pv": {"quarter": "Apr–Jun 2026", "revenue_growth": 64.8, "ebit_margin": -0.5,
                               "ebit_margin_before": -2.8}},
             "share": {"cars": {"period": "FY27 so far", "share": 14.0, "before": 12.5, "rank": 2}}}
    out = x.insights(facts)
    titles = [i["title"] for i in out]
    # the headline joins growing car sales, the SUV share and the dealer stock; each is said once
    assert titles[0] == "Car sales are growing, but SUV share is under pressure"
    assert "the 2nd highest for those months in 9 years" in out[0]["text"]
    assert "SUVs: losing ground" not in titles and "Dealers are holding more cars than usual" not in titles
    assert "The whole market is shrinking too" in out[titles.index("Small cars: losing ground")]["text"]
    assert "may also be low" in out[titles.index("Car forecast: recent misses are larger than usual")]["text"]
    assert "Truck forecast: recent misses are larger than usual" not in titles      # on track
    assert "The car business is growing faster than its profit" in titles            # revenue +65%, EBIT margin < 0
    assert [i["level"] for i in out][-1] == "good"                                     # warnings first
    # no headline when car sales are not growing: the SUV finding and the dealer stock stand on their own
    facts["sales"]["pv_domestic"]["before"] = 200000
    titles = [i["title"] for i in x.insights(facts)]
    assert "SUVs: losing ground" in titles and "Dealers are holding more cars than usual" in titles
    items = [{"level": "watch", "title": str(i)} for i in range(9)] + [{"level": "good", "title": "g"}]
    assert [i["level"] for i in x.pick(items)] == ["watch"] * 7 + ["good"]             # good news always shown


@pytest.mark.db
@pytest.mark.slow
def test_quality_page_shows_the_checks():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/tata_quality.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    tiles = {m.label: m.value for m in at.metric}
    assert tiles["Failures"] == "0"
    grid = at.dataframe[0].value
    assert "Tata Motors" in set(grid.Company) and "FY26" in grid.columns


def test_refresh_compares_before_and_after():
    before = pd.DataFrame({"symbol": ["TATA"] * 3, "month": ["2026-07", "2026-08", "2026-09"],
                           "units": [100.0, 200.0, None], "status": ["single", "single", "missing"]})
    after = pd.DataFrame({"symbol": ["TATA"] * 4, "month": ["2026-07", "2026-08", "2026-09", "2026-10"],
                          "units": [100.0, 210.0, 300.0, 400.0], "status": ["verified", "single", "single", "single"]})
    got = rf.compare(before, after, ["symbol", "month"], "units", "status").set_index("item").change.to_dict()
    assert got == {"TATA 2026-07": "now verified", "TATA 2026-08": "changed", "TATA 2026-09": "added",
                   "TATA 2026-10": "added"}
    gone = rf.compare(after, before, ["symbol", "month"], "units", "status").set_index("item").change.to_dict()
    assert gone["TATA 2026-10"] == "removed" and gone["TATA 2026-09"] == "removed"
    assert rf.compare(before, before, ["symbol", "month"], "units", "status").empty       # nothing changed


def test_index_update_keeps_each_filing_once():
    old = [{"symbol": "TMPV", "seq_id": "1", "attchmntFile": "a.pdf"}, {"symbol": "TMPV", "seq_id": "2", "attchmntFile": "b.pdf"}]
    new = [{"symbol": "TMPV", "seq_id": 2, "attchmntFile": "b.pdf"}, {"symbol": "TMCV", "seq_id": 2, "attchmntFile": "b.pdf"},
           {"symbol": "TMPV", "seq_id": "3", "attchmntFile": "c.pdf"}]
    rows = cn.merge_index(old, new)
    assert [(r["symbol"], str(r["seq_id"])) for r in rows] == [("TMPV", "1"), ("TMPV", "2"), ("TMCV", "2"), ("TMPV", "3")]


@pytest.mark.db
def test_refresh_history_survives_a_rebuild():
    # load_db reloads the refresh log written by refresh.py, so the Data Quality page keeps every refresh
    from db import read_sql
    path = ld.EXTRACTED / "refresh_log.csv"
    history = read_sql("SELECT * FROM tata_market.refresh_history")
    if path.exists():
        assert len(history) == len(pd.read_csv(path))
    assert set(history.status) <= {"ok", "validation failed", "failed during the rebuild"}


@pytest.mark.db
@pytest.mark.slow
@pytest.mark.parametrize("page,state,expect", [
    ("tata_sales", {"drill_ev": ["FY26"]}, "All years"),
    ("tata_sales", {"drill_ev": ["FY26", "2026-03"]}, "EVs, March 2026"),
    ("tata_sales", {"drill_fy": ["FY26", "pv_domestic"]}, "All years"),
    ("tata_sales", {"drill_fy": ["FY26", "cv_domestic", "2025-10"]}, "Commercial vehicles (CV), October 2025"),
    ("tata_sales", {"drill_season": ["pv_domestic", "Oct"]}, "Average year"),
    ("tata_sales", {"drill_line": ["pv_domestic", "2018-08"]}, "Passenger vehicles (PV), August 2018"),
    ("tata_market", {"drill_vahan_Four Wheeler": ["Mahindra"]}, "Tata Motors"),
    ("tata_market", {"drill_peers_pv_tata_maruti_mm": ["MARUTI"]}, "Tata Motors"),
    ("tata_models", {"drill_mix_PV": ["Nexon & Punch (compact SUVs)"]}, "All families"),
    ("tata_financials", {"tata_fin_pick_pv": ["FY25-Q3", "pv"]}, "Oct–Dec 2024 (FY25-Q3)"),
    ("tata_growth", {"tata_growth_segment": "suvs", "drill_who_suvs": ["Maruti Suzuki"]}, "Close"),
    ("tata_growth", {"tata_growth_segment": "cars", "drill_fam_cars": ["Hatchbacks & sedans"]}, "Close"),
])
def test_drill_down_levels(page, state, expect):
    # a click on a chart stores the path in session state: every level must open from it
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    at.switch_page(f"views/{page}.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    seen = [b.label for b in at.button] + [m.label for m in at.metric] + [s.value for s in at.selectbox]
    assert expect in seen, seen
    if state.get("drill_ev") == ["FY26", "2026-03"]:                   # the tile = the database
        from db import read_sql
        ev = read_sql("SELECT units FROM tata_market.wholesale_monthly WHERE symbol = 'TATA' AND measure = 'ev_total' "
                      "AND month = '2026-03-01'").units.iloc[0]
        assert {m.label: m.value for m in at.metric}["EVs, March 2026"] == f"{ev:,.0f}"


@pytest.mark.db
@pytest.mark.slow
@pytest.mark.parametrize("state,crumb,back_to", [
    ({"drill_fy": ["FY26", "cv_domestic", "2025-10"]}, "FY26 · Commercial vehicles (CV)", ["FY26", "cv_domestic"]),
    ({"drill_fy": ["FY26", "cv_domestic", "2025-10"]}, "All years", []),
    ({"drill_fy": ["FY26", "pv_domestic"]}, "All years", []),
    ({"drill_ev": ["FY26", "2026-03"]}, "FY26", ["FY26"]),
    ({"drill_ev": ["FY26", "2026-03"]}, "All years", []),
    ({"drill_season": ["pv_domestic", "Oct"]}, "Average year", []),
    ({"drill_line": ["pv_domestic", "2018-08"]}, "Close", []),
])
def test_drill_down_links_back(state, crumb, back_to):
    # every link in the trail goes back to its own level (a year level holding two values once crashed the page)
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    at.switch_page("views/tata_sales.py")
    at.run()
    name = next(iter(state))
    next(b for b in at.button if b.label == crumb).click()
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state[name] == back_to


@pytest.mark.db
def test_a_broken_drill_path_shows_the_top_level():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.session_state["drill_fy"] = ["FY26"]                  # what the old year link left behind
    at.session_state["drill_season"] = ["pv_domestic"]
    at.run()
    at.switch_page("views/tata_sales.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]


def test_grocery_and_tata_are_separate_apps():
    # the grocery app lists no Tata page; the Tata app lists every Tata view and nothing else
    import re
    grocery = (ROOT_APP / "app.py").read_text(encoding="utf-8")
    tata = (ROOT_APP / "tata_app.py").read_text(encoding="utf-8")
    assert "views/tata_" not in grocery
    listed = set(re.findall(r'st\.Page\("(views/[^"]+)"', tata))
    views = {f"views/{p.name}" for p in (ROOT_APP / "views").glob("tata_*.py")}
    assert listed == views, listed ^ views
    assert (ROOT / "start_drivesight.bat").exists() and "tata_app.py" in (ROOT / "start_drivesight.bat").read_text()


@pytest.mark.db
@pytest.mark.slow
def test_tata_app_opens_on_the_executive_page():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT_APP / "tata_app.py"), default_timeout=300)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("Key insights" in m.value for m in at.markdown) or len(at.metric) >= 5


def test_cloud_publish_copies_only_the_tata_schema():
    dump, restore = pc.commands("x.dump", "postgresql://u:secret@host/db?sslmode=require")
    assert dump[dump.index("-n") + 1] == "tata_market" and "secret" not in " ".join(dump)   # local side only
    assert {"--clean", "--if-exists", "--single-transaction"} <= set(restore)
    assert restore[restore.index("-d") + 1].startswith("postgresql://")


def test_secrets_reach_the_database_settings(monkeypatch):
    sys.path.insert(0, str(ROOT_APP))
    import tata
    for k in ("PGHOST", "PGPASSWORD", "PGSSLMODE"):
        monkeypatch.delenv(k, raising=False)
    copied = tata.secrets_to_env({"PGHOST": "cloud.example", "PGPASSWORD": "pw", "PGSSLMODE": "require", "OTHER": "x"})
    import os
    assert sorted(copied) == ["PGHOST", "PGPASSWORD", "PGSSLMODE"]
    assert os.environ["PGHOST"] == "cloud.example" and "OTHER" not in os.environ

    class NoSecrets:                                       # on your PC: no secrets file, nothing changes
        def items(self):
            raise FileNotFoundError("no secrets.toml")
    assert tata.secrets_to_env(NoSecrets()) == []
