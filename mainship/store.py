"""SQLite log. Every alert, every operator decision and every fused position is kept — the audit trail."""
import json, sqlite3, threading, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY, target_id INTEGER, opened_t REAL, opened_at TEXT, closed_at TEXT,
  type TEXT, label TEXT, type_conf REAL, status TEXT, decision TEXT, operator TEXT, note TEXT, decided_at TEXT,
  cameras TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at TEXT, t REAL, kind TEXT, alert_id INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS points(target_id INTEGER, t REAL, x REAL, y REAL, z REAL);
CREATE TABLE IF NOT EXISTS watched(hour TEXT, camera TEXT, seconds REAL, PRIMARY KEY(hour, camera));
"""
now = lambda: time.strftime("%Y-%m-%dT%H:%M:%S")

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False); self.lock = threading.Lock()
        with self.lock: self.db.executescript(SCHEMA); self.db.commit()
    def q(self, sql, args=(), one=False):
        with self.lock:
            cur = self.db.execute(sql, args); self.db.commit()
            rows = cur.fetchall(); cols = [c[0] for c in cur.description] if cur.description else []
        rows = [dict(zip(cols, r)) for r in rows]
        return (rows[0] if rows else None) if one else rows
    def insert(self, sql, args):
        with self.lock:
            cur = self.db.execute(sql, args); self.db.commit(); return cur.lastrowid
    def event(self, t, kind, alert_id=None, **data):
        self.insert("INSERT INTO events(at,t,kind,alert_id,data) VALUES(?,?,?,?,?)", (now(), t, kind, alert_id, json.dumps(data)))
    def point(self, tid, t, p):
        self.insert("INSERT INTO points VALUES(?,?,?,?,?)", (tid, t, float(p[0]), float(p[1]), float(p[2])))
    def unchecked(self):
        """Alerts that are over and that nobody has answered yet (the console's "to check")."""
        return self.q("SELECT COUNT(*) n FROM alerts WHERE decision IS NULL AND status NOT IN ('open', 'merged')", one=True)["n"]
    def watched(self, cameras, seconds):
        """Adds to the hours each camera really gave a picture (tools/trial_report.py: false alerts per hour, uptime)."""
        h = time.strftime("%Y-%m-%dT%H")
        for c in cameras: self.insert("INSERT INTO watched VALUES(?,?,?) ON CONFLICT(hour, camera) DO UPDATE SET seconds = seconds + excluded.seconds", (h, c, float(seconds)))
