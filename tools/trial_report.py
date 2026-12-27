"""One-page report for a site that tried mainship: false alerts, planned test flights caught, time to alert, hours watched.

Installed with start.py? This is enough: it finds the log, the cameras and the dates itself.
  python3 tools/trial_report.py --site "Hill Farm"            (Windows: py tools\\trial_report.py ...)
Everything spelled out:
  python tools/trial_report.py --db site/mainship.db --site "Hill Farm" --start 2027-01-20T09:00 --end 2027-02-03T09:00 --cameras yard,gate --flights flights.csv --out report.html

flights.csv, one line per planned flight, times as the clock of mainship's computer shows them:
  start,end,note              start = when the drone came into view, end = when it left
  2027-01-22T14:03:10,2027-01-22T14:05:00,over the yard

Every alert must have been answered (Confirm / Dismiss) in the console first: an alert nobody checked is shown as unchecked and the
false alert mark stays open. The marks are agreed with the site before the trial (--max-false-per-10h, --min-caught, --max-seconds, --min-uptime)."""
import argparse, csv, html, os, sqlite3, sys
from datetime import datetime, timedelta

T = datetime.fromisoformat


def measure(db, start, end, cameras, flights=(), grace_s=15):
    """flights: (start, end, note). -> dict of plain numbers."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    A = [dict(r, at=T(r["opened_at"])) for r in c.execute("SELECT * FROM alerts WHERE status IS NOT 'merged' ORDER BY opened_at") if start <= T(r["opened_at"]) <= end]
    try: W = [r for r in c.execute("SELECT * FROM watched") if start - timedelta(hours=1) < T(r["hour"] + ":00:00") < end and r["camera"] in cameras]
    except sqlite3.OperationalError: W = []                    # recorded before mainship counted hours
    c.close(); F = []; used = set()
    for a, b, note in flights:
        hit = [x for x in A if a <= x["at"] <= b + timedelta(seconds=grace_s)]; used |= {x["id"] for x in hit}
        good = [x for x in hit if x["decision"] != "dismiss"]; F.append(dict(start=a, end=b, note=note, seconds=(good[0]["at"] - a).total_seconds() if good else None))
    rest = [x for x in A if x["id"] not in used]; false = [x for x in A if x["decision"] == "dismiss"]
    hours = sum(r["seconds"] for r in W) / 3600; planned = (end - start).total_seconds() / 3600 * len(cameras)
    return dict(alerts=len(A), false=len(false), unchecked=sum(1 for x in rest if x["decision"] not in ("confirm", "dismiss")), real=sum(1 for x in rest if x["decision"] == "confirm"),
                hours=hours, planned=planned, uptime=hours / planned if planned else 0.0, per10=10 * len(false) / hours if hours else None, flights=F, false_at=[(x["opened_at"], x["cameras"]) for x in false])


def judge(m, max_false=1.0, min_caught=0.8, max_s=5.0, min_up=0.95):
    """[(name, mark, result, "pass" | "miss" | "open")]. Open = not enough to say, never a pass."""
    F = m["flights"]; caught = [f["seconds"] for f in F if f["seconds"] is not None]; mid = sorted(caught)[len(caught) // 2] if caught else None
    if m["per10"] is None: f = ("no hours recorded", "open")
    elif m["per10"] >= max_false: f = (f"{m['per10']:.1f} ({m['false']} in {m['hours']:.0f} h)", "miss")
    elif m["unchecked"]: f = (f"{m['false']} so far, {m['unchecked']} not checked yet", "open")
    elif m["hours"] < 30 / max_false: f = (f"{m['false']} in {m['hours']:.0f} h, too short to say", "open")      # no false alert in 3 x the interval: 95% sure of the rate
    else: f = (f"{m['per10']:.1f} ({m['false']} in {m['hours']:.0f} h)", "pass")
    return [("False alerts per 10 camera hours", f"under {max_false:g}", *f),
            ("Test flights caught", f"{min_caught:.0%} or more", f"{len(caught)} of {len(F)}" if F else "no test flights", "open" if len(F) < 5 else "pass" if len(caught) / len(F) >= min_caught else "miss"),
            ("Time to alert, middle flight", f"{max_s:g} s or less", f"{mid:.0f} s" if caught else "nothing to time", "open" if len(caught) < 3 else "pass" if mid <= max_s else "miss"),
            ("Hours watched", f"{min_up:.0%} or more", f"{m['hours']:.0f} of {m['planned']:.0f} h ({m['uptime']:.0%})", "pass" if m["uptime"] >= min_up else "miss" if m["hours"] else "open")]


CSS = """*{box-sizing:border-box}body{font:16px/1.5 Inter,system-ui,sans-serif;color:#111;background:#fff;margin:0}main{max-width:760px;margin:0 auto;padding:48px 24px}h1{font-size:32px;line-height:1.2;margin:0 0 4px}h2{font-size:19px;margin:36px 0 8px}
p{margin:0 0 10px}.dim{color:#5a5f66}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{text-align:left;padding:10px 12px 10px 0;border-bottom:1px solid #e3e5e8;vertical-align:top}th{font-weight:600;font-size:14px;color:#5a5f66}
.pass{color:#0a7a3d;font-weight:600}.miss{color:#b3261e;font-weight:600}.open{color:#8a5a00;font-weight:600}.w{overflow-x:auto}@media print{main{padding:0}tr{break-inside:avoid}}"""


def page(m, marks, site, start, end, cameras, version=""):
    e = html.escape; d = lambda t: f"{t:%d %B %Y}".lstrip("0"); word = dict(open="Can't say yet", miss="Missed", **{"pass": "Passed"}); n = sum(1 for x in marks if x[3] == "pass")
    row = lambda *c: "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"; head = lambda *c: "<tr>" + "".join(f"<th>{x}</th>" for x in c) + "</tr>"
    out = [f"<!DOCTYPE html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>mainship trial: {e(site)}</title><style>{CSS}</style><main>",
           f"<h1>{e(site)}: {n} of {len(marks)} marks passed</h1><p class='dim'>mainship trial, {d(start)} to {d(end)}. Cameras: {e(', '.join(cameras))}.</p>",
           "<h2>Results</h2><div class='w'><table>" + head("Measure", "Mark agreed before", "Result", "") + "".join(row(e(a), e(b), e(c), f"<span class='{s}'>{word[s]}</span>") for a, b, c, s in marks) + "</table></div>"]
    if m["flights"]: out.append("<h2>Test flights</h2><div class='w'><table>" + head("When", "Where", "Alert after") + "".join(row(f"{f['start']:%d %b, %H:%M}", e(f["note"]), "<span class='miss'>Missed</span>" if f["seconds"] is None else f"{f['seconds']:.0f} s") for f in m["flights"]) + "</table></div>")
    out.append(f"<h2>Other alerts</h2><p>{m['real']} confirmed as real drones by the site, {m['false']} false, {m['unchecked']} not checked.</p>")
    if m["false_at"]: out.append("<div class='w'><table>" + head("False alert", "Camera") + "".join(row(e(a.replace("T", ", ")), e(b.strip('[]').replace('"', ''))) for a, b in m["false_at"][:40]) + "</table></div>" + (f"<p class='dim'>And {len(m['false_at']) - 40} more.</p>" if len(m["false_at"]) > 40 else ""))
    out.append("<h2>How to read this</h2><p>Alerts were judged by the people at the site, not by mainship. These numbers are for these cameras and this period only. mainship watches and alerts: it can miss drones, and does not replace guards, alarms or the police.</p>" + (f"<p class='dim'>mainship {e(version)}</p>" if version else "") + "</main></html>")
    return "".join(out)


def found(db):
    """Cameras and first hour in the log, for a report without --cameras / --start."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try: q = c.execute("SELECT DISTINCT camera FROM watched ORDER BY camera").fetchall(); t = c.execute("SELECT MIN(hour) FROM watched").fetchone()[0]
    except sqlite3.OperationalError: q, t = [], None
    c.close(); return [x[0] for x in q], T(t + ":00:00") if t else None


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
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try: from mainship import __version__ as v
    except Exception: v = ""
    open(o.out, "w", encoding="utf-8").write(page(m, marks, o.site, o.start, o.end, cams, v))
    for a_, b, c, s in marks: print(f"{s.upper():5} {a_}: {c} (mark: {b})")
    print("written:", o.out)


if __name__ == "__main__": main()
