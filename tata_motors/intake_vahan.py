"""
Tata Motors module — take the user's VAHAN exports out of a download folder and file them in TATA_RAW_DIR/vahan/.

    python -I tata_motors/intake_vahan.py ["C:/Users/<you>/Downloads"]      (default: the user's Downloads)

The browser names every export alike (maker_monthWise_2026_all_records (3).xlsx), so each file is identified by
the title inside it (group + financial year, read by extract_vahan.read_file) and renamed
vahan_maker_month_FY2019-20_goods_vehicle.xlsx. Nothing is deleted: a file already there for the same group and
year is moved to vahan/replaced/ (with its save time in the name) when the new one differs, and an identical
download is simply removed from the download folder. Prints, per file, the checks and the biggest makers.
"""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import RAW_DIR, raw_dir, sha256  # noqa: E402
from extract_vahan import read_file  # noqa: E402

PATTERNS = ("maker_monthWise*.xlsx", "maker_month*.xlsx", "vahan*.xlsx")


def target_name(info):
    group = info["category_group"].lower().replace(" ", "_")
    return f"vahan_maker_month_{info['financial_year']}_{group}.xlsx"


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Downloads"
    dest = raw_dir("vahan")
    found = sorted({p for pat in PATTERNS for p in src.glob(pat)}, key=lambda p: p.stat().st_mtime)
    if not found:
        print(f"No VAHAN exports in {src}")
        return
    for path in found:
        try:
            rows, info = read_file(path)
        except Exception as e:                                   # not a readable workbook: leave it alone
            print(f"SKIPPED {path.name}: {type(e).__name__}: {e}"[:200])
            continue
        if "financial_year" not in info:
            print(f"SKIPPED {path.name}: {info['status']} ({info.get('note', '')})")
            continue
        total = sum(r["units"] for r in rows)
        by_company = {}
        for r in rows:
            by_company[r["company"]] = by_company.get(r["company"], 0) + r["units"]
        top = sorted(by_company.items(), key=lambda x: -x[1])[:5]
        print(f"\n{path.name}\n  {info['category_group']}, {info['financial_year']}, {info['scope']}: {info['status']}; "
              f"{info['makers']} makers, {info['months_kept']} months, {total:,} registrations"
              + (f"; {info['note']}" if info.get("note") else ""))
        print("  biggest: " + ", ".join(f"{c} {u:,}" for c, u in top))
        target = dest / target_name(info)
        if target.exists():
            if sha256(target) == sha256(path):
                path.unlink()
                print(f"  same as {target.name} already filed: download removed")
                continue
            old = dest / "replaced" / f"{target.stem}_saved_{info['saved_at'].replace(':', '').replace(' ', '_')}.xlsx"
            old.parent.mkdir(exist_ok=True)
            shutil.move(str(target), str(old))
            print(f"  an older {target.name} was moved to replaced/")
        shutil.move(str(path), str(target))
        print(f"  filed as {target.relative_to(RAW_DIR)}")


if __name__ == "__main__":
    main()
