"""
Tata Motors module — one command for steps 2-6: extract every downloaded filing, verify, load the database,
analyse, forecast, and check every figure the pages show (validate_tata.py).

    python tata_motors/run_tata_pipeline.py            (from business_agent; stops at the first failing step)

Downloading is NOT part of it: collect_nse_filings.py is run on purpose (it calls NSE, slowly). The
extractors read downloaded PDFs, so they run in isolated mode (python -I) from a neutral folder; the
verify and load steps read only our own CSV files.
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEPS = [  # (script, reads downloaded files)
    ("extract_siam.py", True),
    ("extract_sales.py", True),
    ("extract_prose.py", True),
    ("extract_financials.py", True),
    ("extract_presentations.py", True),
    ("extract_competitors.py", True),
    ("extract_vahan.py", True),
    ("verify_tata.py", False),
    ("verify_competitors.py", False),
    ("load_db.py", False),
    ("analysis.py", False),
    ("forecast.py", False),
    ("validate_tata.py", False),                # end-to-end check of every page's figures; FAIL stops the run
]


def main():
    started = time.time()
    with tempfile.TemporaryDirectory() as neutral:
        for i, (script, untrusted) in enumerate(STEPS, start=1):
            print(f"[{i}/{len(STEPS)}] {script}", flush=True)
            cmd = [sys.executable] + (["-I"] if untrusted else []) + [str(HERE / script)]
            if subprocess.run(cmd, cwd=neutral).returncode:
                sys.exit(f"FAILED at {script}")
    print(f"Done in {time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
