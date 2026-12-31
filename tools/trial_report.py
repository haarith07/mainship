"""One-page report for a site that tried mainship: false alerts, planned test flights caught, time to alert, hours watched.

The console's Test page makes the same report with one button. From the command line, installed with start.py, this is enough: it finds the log, the cameras and the dates itself.
  python3 tools/trial_report.py --site "Hill Farm"            (Windows: py tools\\trial_report.py ...)
Everything spelled out:
  python tools/trial_report.py --db site/mainship.db --site "Hill Farm" --start 2027-01-20T09:00 --end 2027-02-03T09:00 --cameras yard,gate --flights flights.csv --out report.html

flights.csv, one line per planned flight, times as the clock of mainship's computer shows them:
  start,end,note              start = when the drone came into view, end = when it left
  2027-01-22T14:03:10,2027-01-22T14:05:00,over the yard

Every alert must have been answered (Confirm / Dismiss) in the console first: an alert nobody checked is shown as unchecked and the
false alert mark stays open. The marks are agreed with the site before the trial (--max-false-per-10h, --min-caught, --max-seconds, --min-uptime)."""
import argparse, csv, os, sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.trial import T, found, judge, measure, page


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); a = p.add_argument
    a("--db", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".run", "mainship.db")); a("--site", required=True); a("--start", type=T); a("--end", type=T); a("--cameras", default=""); a("--flights"); a("--out", default="trial_report.html")
    a("--max-false-per-10h", type=float, default=1.0); a("--min-caught", type=float, default=0.8); a("--max-seconds", type=float, default=5.0); a("--min-uptime", type=float, default=0.95); o = p.parse_args(argv)
    if not os.path.exists(o.db): sys.exit(f"no log at {o.db}: run mainship first, or give --db")
    seen, first = found(o.db); o.start = o.start or first; o.end = o.end or datetime.now().replace(microsecond=0); cams = [c.strip() for c in o.cameras.split(",") if c.strip()] or seen
    if not o.start or not cams: sys.exit("no watched hours in the log yet: let mainship watch a camera for a few minutes, or give --start and --cameras")
    if o.end <= o.start: sys.exit("--end must be after --start")
    F = [(T(r["start"].strip()), T(r["end"].strip()), (r.get("note") or "").strip()) for r in csv.DictReader(open(o.flights, encoding="utf-8-sig", newline=""))] if o.flights else []
    m = measure(o.db, o.start, o.end, cams, F); marks = judge(m, o.max_false_per_10h, o.min_caught, o.max_seconds, o.min_uptime)
    try: from mainship import __version__ as v
    except Exception: v = ""
    open(o.out, "w", encoding="utf-8").write(page(m, marks, o.site, o.start, o.end, cams, v))
    for a_, b, c, s in marks: print(f"{s.upper():5} {a_}: {c} (mark: {b})")
    print("written:", o.out)


if __name__ == "__main__": main()
