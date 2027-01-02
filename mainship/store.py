"""SQLite log. Every alert, every operator decision and every fused position is kept — the audit trail."""
import json, os, sqlite3, threading, time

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

DISK = ("full", "readonly", "read-only", "disk i/o", "unable to open")      # the disk's fault, not ours
KEEP_MB = 400            # a log bigger than this is not copied into memory

class Store:
    """The log lives in one file. When the disk is full or goes away, it moves into memory and the watching goes on: alerts still open, still reach the phone,
    and everything is written back the moment the disk takes it again (mend). Lost only if mainship is closed before that, and the console says so."""
    def __init__(self, path, heal=False):
        """heal: a log file that can't be read any more (a power cut, a dying disk) is put aside, never deleted, and a new one is started."""
        self.lock = threading.RLock(); self.file = None; self.trouble = None; self.put_aside = None; self.opened = None      # opened: called with the number of every new alert
        try: self._open(path)
        except sqlite3.DatabaseError as e:
            if not heal or path == ":memory:" or isinstance(e, sqlite3.OperationalError) and "malformed" not in str(e): raise
            try: self.db.close()
            except Exception: pass
            self.put_aside = f"{path}.broken-{time.strftime('%Y%m%d-%H%M%S')}"; os.replace(path, self.put_aside)
            for x in ("-journal", "-wal", "-shm"):
                if os.path.exists(path + x): os.replace(path + x, self.put_aside + x)
            self._open(path); self.event(None, "log_restarted", None, put_aside=os.path.basename(self.put_aside))
    def _open(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        with self.lock: self.db.executescript(SCHEMA); self.db.commit()
        if path != ":memory:" and self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok": raise sqlite3.DatabaseError("database disk image is malformed")
    def _do(self, f):
        """Every read and write goes through here."""
        with self.lock:
            try: r = f(self.db); self.db.commit(); return r
            except sqlite3.Error as e:
                try: self.db.rollback()
                except sqlite3.Error: pass
                if self.file is not None or not any(w in str(e).lower() for w in DISK): raise
                self._to_memory("The disk is full" if "full" in str(e).lower() else "The disk can't be written to"); r = f(self.db); self.db.commit(); return r
    def _to_memory(self, why):
        n, z = (self.db.execute(f"PRAGMA {x}").fetchone()[0] for x in ("page_count", "page_size"))
        if n * z > KEEP_MB << 20: raise sqlite3.OperationalError(f"{why}, and the log is too big to keep in memory")
        m = sqlite3.connect(":memory:", check_same_thread=False); self.db.backup(m); self.file, self.db, self.trouble = self.db, m, why
    def mend(self):
        """Back to the disk, if it takes the log again. All of it or nothing. -> True when it just came back."""
        with self.lock:
            if self.file is None: return False
            try: self.db.backup(self.file)
            except sqlite3.Error: return False
            self.db.close(); self.db, self.file, self.trouble = self.file, None, None; return True
    def q(self, sql, args=(), one=False):
        def f(db):
            cur = db.execute(sql, args); return cur.fetchall(), [c[0] for c in cur.description] if cur.description else []
        rows, cols = self._do(f); rows = [dict(zip(cols, r)) for r in rows]
        return (rows[0] if rows else None) if one else rows
    def insert(self, sql, args): return self._do(lambda db: db.execute(sql, args).lastrowid)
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
