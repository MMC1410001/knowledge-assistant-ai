"""Make a customer's Short FWP from the command line (the app makes the same file from the chat).

Run from the backend folder:  python short_fwp.py customer-a
                              python short_fwp.py customer-a --from 2025-07-03 --to 2026-10-08
Writes reports/Short FWP - <name> - <date>.html and .pdf in the project folder.
"""
import argparse
import shutil
import sys
from pathlib import Path

from app import short_fwp as SF
from app.store import store

OUT = Path(__file__).resolve().parents[1] / "reports"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("customer")
    ap.add_argument("--from", dest="d_from")
    ap.add_argument("--to", dest="d_to")
    ap.add_argument("--html-only", action="store_true")
    x = ap.parse_args()
    c = store.get(x.customer)
    if not c:
        sys.exit(f"Unknown customer {x.customer}")
    try:
        a, b = SF.plans_for(c, x.d_from, x.d_to)
    except ValueError as err:
        sys.exit(str(err))
    OUT.mkdir(exist_ok=True)
    stem = SF.file_name(c, b)
    (OUT / f"{stem}.html").write_text(SF.render(c, a, b), encoding="utf-8")
    print(OUT / f"{stem}.html")
    if not x.html_only:
        shutil.copyfile(SF.pdf(c, a, b), OUT / f"{stem}.pdf")
        print(OUT / f"{stem}.pdf")


if __name__ == "__main__":
    main()
