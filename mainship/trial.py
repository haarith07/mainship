"""A site's 14-day test: is it set up right, planned test flights with one button, and the one-page report. The console's Test page (web/trial.html) and tools/trial_report.py
both use this. Flights and answers come from the people at the site, never from mainship."""
import html, os, sqlite3
from datetime import datetime, timedelta

SCHEMA = "CREATE TABLE IF NOT EXISTS flights(id INTEGER PRIMARY KEY, start TEXT, end TEXT, note TEXT)"
GRACE_S, LONGEST_S, FLIGHTS = 15, 1800, 5
T = datetime.fromisoformat


def measure(db, start, end, cameras, flights=(), grace_s=15, early_s=10):
    """flights: (start, end, note). early_s: mainship can be quicker than the person pressing the button. -> dict of plain numbers."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True); c.row_factory = sqlite3.Row
    A = [dict(r, at=T(r["opened_at"])) for r in c.execute("SELECT * FROM alerts WHERE status IS NOT 'merged' AND cameras IS NOT '[\"Sample\"]' ORDER BY opened_at") if start <= T(r["opened_at"]) <= end]
    try: W = [r for r in c.execute("SELECT * FROM watched") if start - timedelta(hours=1) < T(r["hour"] + ":00:00") < end and r["camera"] in cameras]
    except sqlite3.OperationalError: W = []                    # recorded before mainship counted hours
    c.close(); F = []; used = set()
    for a, b, note in flights:
        hit = [x for x in A if a - timedelta(seconds=early_s) <= x["at"] <= b + timedelta(seconds=grace_s)]; used |= {x["id"] for x in hit}
        good = [x for x in hit if x["decision"] != "dismiss"]; F.append(dict(start=a, end=b, note=note, seconds=max(0.0, (good[0]["at"] - a).total_seconds()) if good else None))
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


class Trial:
    """What the Test page shows and does. now: the computer's clock, the same one alerts are written with."""
    def __init__(self, engine, starter=None, now=lambda: datetime.now().replace(microsecond=0)): self.e, self.starter, self.now = engine, starter, now; getattr(engine, "store", None) and engine.store.q(SCHEMA)
    def _db(self): return next(r["file"] for r in self.e.store.q("PRAGMA database_list") if r["name"] == "main")
    def _all(self):
        R = self.e.store.q("SELECT * FROM flights ORDER BY start, id")
        for r in R:                                              # nobody pressed stop: a forgotten flight must not swallow a day of alerts
            if r["end"] is None and (self.now() - T(r["start"])).total_seconds() > LONGEST_S: r["end"] = (T(r["start"]) + timedelta(seconds=LONGEST_S)).isoformat(); self.e.store.q("UPDATE flights SET end=? WHERE id=?", (r["end"], r["id"]))
        return R
    def flying(self): return next((r for r in self._all() if r["end"] is None), None)
    def begin(self):
        if self.flying(): raise ValueError("A flight is already running")
        self.e.store.insert("INSERT INTO flights(start, end, note) VALUES(?, NULL, '')", (self.now().isoformat(),))
    def finish(self, note=""):
        f = self.flying()
        if not f: raise ValueError("No flight is running")
        self.e.store.q("UPDATE flights SET end=?, note=? WHERE id=?", (max(self.now(), T(f["start"]) + timedelta(seconds=1)).isoformat(), " ".join(str(note).split())[:80], f["id"]))
    def add(self, at, seconds, note=""):
        """A flight from earlier: who flies alone can't press the button."""
        try: a = T(str(at)); s = int(seconds)
        except ValueError: raise ValueError("Give the time it came into view")
        if a.tzinfo or a > self.now() or not 1 <= s <= LONGEST_S: raise ValueError("Give a time that has passed, and 1 second to 30 minutes in view")
        self.e.store.insert("INSERT INTO flights(start, end, note) VALUES(?,?,?)", (a.isoformat(), min(self.now(), a + timedelta(seconds=s)).isoformat(), " ".join(str(note).split())[:80]))
    def forget(self, i): self.e.store.q("DELETE FROM flights WHERE id=?", (int(i),))
    def numbers(self):
        db = self._db(); seen, first = found(db)
        if not first: return None, None, None, seen
        end = self.now(); start = min(first, end - timedelta(seconds=1)); F = [(T(r["start"]), T(r["end"]), r["note"] or "") for r in self._all() if r["end"]]
        have = [w.cam.id for w in self.e.workers]; cams = [c for c in seen if c in have] or seen
        return measure(db, start, end, cams, F), start, end, cams
    def status(self):
        W = self.e.workers; live = [w for w in W if w.status.get("state") == "live"]; slow = max((w.status.get("look_s") or 0.0 for w in live), default=0.0); m, start, end, cams = self.numbers()
        fast = "Not measured yet" if not live or not slow else f"A look every {slow:.1f} seconds" if slow > 1 else f"{1 / slow:.0f} look{'s' if 1 / slow >= 1.5 else ''} a second"
        C = [dict(name="Cameras", ok=bool(W) and len(live) == len(W), say="No camera yet" if not W else f"{len(live)} of {len(W)} giving a picture", link="/cameras", do="Add a camera" if not W else "Cameras"),
             dict(name="Speed", ok=bool(slow) and slow <= 1, say=fast + (". A drone in view for a few seconds can be missed: use fewer cameras or a faster computer" if slow > 1 else ""))]
        if self.starter: on = self.starter.on(); C.append(dict(name="Starts by itself", ok=on, say="Yes, after you log in" if on else "No. After a restart nobody is watching", do="Turn off" if on else "Turn on", act="autostart"))
        flights = [dict(id=r["id"], **{"from": r["start"], "note": r["note"]}) for r in self._all() if r["end"]]
        for f, r in zip(flights, m["flights"] if m else []): f["seconds"] = r["seconds"]
        n = self.e.store.unchecked(); C.append(dict(name="Alerts answered", ok=not n, say="All answered" if not n else f"{n} to check: was it a drone?", link="/history", do="Answer" if n else "History"))
        C.append(dict(name="Test flights", ok=len(flights) >= FLIGHTS, say=f"{len(flights)} of {FLIGHTS}"))
        f = self.flying(); return dict(checks=C, flights=flights[::-1], flying=f and dict(start=f["start"], seconds=int((self.now() - T(f["start"])).total_seconds())), hours=round(m["hours"], 1) if m else 0, since=start and start.isoformat(), day=(end - start).days + 1 if start else 0, false=m["false"] if m else 0)
    def report(self, site, version=""):
        m, start, end, cams = self.numbers()
        return page(m, judge(m), site, start, end, cams, version) if m else None
