"""
Tata Motors module — step 2c: headline numbers from the PROSE monthly sales releases (2015-2019), used to
cross-check the monthly SIAM data of those years (several SIAM files of 2017-2019 have a noisy OCR layer).

The releases state their headlines in sentences, e.g.
    "The domestic sale of Tata commercial and passenger vehicles for February 2016 were at 41,532 nos.
     higher by 3% over 40,322 vehicles sold in February 2015."
For five measures (total incl. exports, domestic total, CV domestic, PV domestic, M&HCV) the sentence
that states it is found by its words; the first number in it (not a percentage or a year) is this
month, a number after 'over' / 'compared to' / 'as against' is the same month a year earlier.
Cumulative (year-to-date) sentences are skipped. The sentence is kept as evidence, and
'pv_plus_cv_matches_domestic' checks the readings against each other.

Output: TATA_RAW_DIR/extracted/prose_headlines.csv. Run with python -I (the PDFs are downloaded files).
"""

import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pymupdf  # noqa: E402

from common import RAW_DIR, raw_dir  # noqa: E402

NUMBER = r"\d{1,3}(?:,\d{2,3})+|\d+"
COMPARE = r"(?:over|compared to|as against|against)"
SKIP = r"cumulative|fiscal|year-to-date|ytd|april\s*-|april\s+20\d\d\s*-|apr-"
MEASURES = {   # measure: (words the sentence must contain, words it must not contain)
    "total_incl_exports": (r"including exports", r"$^"),
    "total_domestic": (r"(domestic sale|domestic market).*commercial and passenger|commercial and passenger.*"
                       r"(domestic sale|domestic market)|registered a growth .* in the domestic market", r"$^"),
    "cv_domestic": (r"commercial vehicles?.*domestic|domestic.*commercial vehicles?|\(cv\) domestic",
                    r"commercial and passenger|passenger and commercial"),
    "pv_domestic": (r"passenger vehicles?.*(domestic|recorded)|domestic.*passenger vehicles?",
                    r"commercial and passenger|passenger and commercial"),
    "cv_mhcv": (r"m\s*&\s*hcv", r"$^"),
}
FIELDS = ["data_month", "measure", "value", "value_prior_year", "sentence", "source_file"]


def numbers(text):
    """Numbers in reading order, without percentages and years."""
    out = []
    for m in re.finditer(NUMBER, text):
        tail = text[m.end():m.end() + 2]
        n = int(m.group(0).replace(",", ""))
        if "%" in tail or (1990 <= n <= 2040 and "," not in m.group(0)) or n < 100:
            continue                                # percentages, years, and dates / small counts ('April 1')
        out.append((m.start(), n))
    return out


def read(path):
    doc = pymupdf.open(path)
    text = " ".join("\n".join(p.get_text() for p in doc).split())
    start = text.find("Mumbai, ")
    text = text[start:] if start >= 0 else text
    sentences = re.split(r"(?<=[a-z0-9)%])\.\s+(?=[A-Z])", text)
    found = {}
    for measure, (must, must_not) in MEASURES.items():
        for s in sentences:
            low = s.lower()
            if measure in found or not re.search(must, low) or re.search(must_not, low) or re.search(SKIP, low):
                continue
            nums = numbers(s)
            if not nums:
                continue
            value = nums[0][1]
            comp = re.search(COMPARE, s)
            prior = next((n for pos, n in nums if comp and pos > comp.end()), None)
            found[measure] = (value, prior, s[:400])
    return found


def main():
    files = list(csv.DictReader((RAW_DIR / "extracted" / "sales_files.csv").open(encoding="utf-8")))
    rows = []
    for f in files:
        if f["status"] != "no table" or f["data_month"] > "2020-03":
            continue
        try:
            found = read(RAW_DIR / f["source_file"])
        except Exception as e:                                   # a damaged file is reported, not fatal
            print(f"  {f['source_file']}: {type(e).__name__}: {e}")
            continue
        for measure, (value, prior, sentence) in found.items():
            rows.append({"data_month": f["data_month"], "measure": measure, "value": value,
                         "value_prior_year": prior, "sentence": sentence, "source_file": f["source_file"]})
    out = raw_dir("extracted") / "prose_headlines.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    months = {r["data_month"] for r in rows}
    print(f"{len(rows)} headline values from {len(months)} months -> {out}")


if __name__ == "__main__":
    main()
