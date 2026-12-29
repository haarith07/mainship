"""mainship Cloud (optional, https://mainship.co/cloud): alerts on your phone anywhere, and a warning when this computer goes quiet.

Off until a site key is pasted in the console (Phone alerts) or `python -m mainship.cloud <site.yaml> <key>` is run. It then sends, over HTTPS:
  - every 2 minutes: the version, the names of the cameras, and whether each gives a picture it can use
  - each alert: its time, cameras, state and your answer. Its picture too, only if you turn pictures on.
It never sends video, camera addresses or passwords, or the site's position. It runs beside the watching: a slow or missing connection never
holds up detection, and alerts wait in the database until the connection is back. The key is kept in cloud.json next to the site file."""
import base64, json, os, re, threading, time, urllib.error, urllib.request
from datetime import datetime
import cv2
from . import __version__
from .cameras import is_live

URL = "https://www.mainship.co/api/cloud/device"       # www: the bare name only redirects there, and the key never follows a redirect
BEAT_S, LOOK_S, KEEP_S = 120.0, 1.0, 7 * 86400
KEY = re.compile(r"msk_[A-Za-z0-9_-]{20,80}")
BAD = ("error", "no signal", "stopped", "ended")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None          # the key goes to one address only

def base():
    u = os.environ.get("MAINSHIP_CLOUD_URL", URL).rstrip("/")
    if not u.startswith("https://") and not re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", u): raise ValueError("MAINSHIP_CLOUD_URL must start with https://")
    return u

def post(key, what, body):
    """Returns (status, answer). 0 = no connection."""
    req = urllib.request.Request(f"{base()}/{what}", data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": f"mainship/{__version__}"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=15) as r: return r.status, json.loads(r.read(100_000) or b"{}")
    except urllib.error.HTTPError as e: return e.code, {}
    except (OSError, ValueError): return 0, {}

def epoch(text):
    try: return datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError): return None

class Cloud:
    def __init__(self, engine, send=post):
        self.engine, self.send = engine, send; self.file = os.path.join(engine.dir, "cloud.json"); self.lock = threading.Lock(); self.wake = threading.Event()
        self.cfg = self._read(); self.state = "connecting" if self.cfg.get("key") else "off"; self.name = self.cfg.get("name"); self.sent = 0; self.seen = {}; self.last_beat = -1e9
        engine.store.q("CREATE TABLE IF NOT EXISTS cloud_sent(alert_id INTEGER PRIMARY KEY, sig TEXT)")

    # ---------- settings ----------
    def _read(self):
        try:
            with open(self.file, encoding="utf-8") as f: c = json.load(f)
            return c if isinstance(c, dict) and KEY.fullmatch(str(c.get("key"))) else {}
        except (OSError, ValueError): return {}
    def _write(self):
        part = self.file + ".part"
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: json.dump(self.cfg, f)
        os.replace(part, self.file)
    def connect(self, key):
        """Tries the key first. Only alerts from now on are sent: earlier ones stay here."""
        key = str(key).strip()
        if not KEY.fullmatch(key): raise ValueError("That isn't a site key. It starts with msk_ and comes from your page on mainship.co")
        code, got = self.send(key, "beat", self.beat())
        if code == 401: raise ValueError("That key isn't known. Copy it again, or make a new one on mainship.co")
        if code == 402: raise ValueError("That key is right, but there's no plan running. Start one on mainship.co/cloud, then try again")
        if code != 200: raise ValueError("mainship.co can't be reached. Check this computer's internet connection and try again")
        with self.lock:
            top = self.engine.store.q("SELECT COALESCE(MAX(id), 0) n FROM alerts", one=True)["n"]
            self.cfg = dict(key=key, name=got.get("name"), after=top, pictures=bool(self.cfg.get("pictures"))); self._write()
            self.name, self.state, self.last_beat = got.get("name"), "on", time.monotonic()
        self.wake.set()
    def pictures(self, on):
        with self.lock:
            if self.cfg: self.cfg["pictures"] = bool(on); self._write()
    def disconnect(self):
        with self.lock:
            self.cfg, self.state, self.name = {}, "off", None
            if os.path.exists(self.file): os.remove(self.file)
    def status(self): return dict(state=self.state, name=self.name, pictures=bool(self.cfg.get("pictures")), sent=self.sent)

    # ---------- what is sent ----------
    def beat(self):
        return dict(version=__version__, cameras=[dict(id=w.cam.id, ok=w.status.get("state") not in BAD and not w.status.get("dark"), **(dict(why="dark") if w.status.get("dark") else {})) for w in list(self.engine.workers)])
    def _live(self, names):
        """An alert from a recorded file is a test: it must not look like a real one on someone's phone."""
        src = {w.cam.id: w.source for w in list(self.engine.workers)}; known = [src[c] for c in names if c in src]
        return not known or any(is_live(s) for s in known)
    def _picture(self, aid):
        p = self.engine.proof.path(aid, "picture.jpg")
        if not os.path.isfile(p): return None
        im = cv2.imread(p)
        if im is None: return None
        k = min(1.0, 960 / im.shape[1])
        if k < 1: im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        for q in (80, 60, 40):
            ok, b = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, q])
            if ok and len(b) < 240_000: return base64.b64encode(b.tobytes()).decode()
        return None
    def due(self, after):
        """Alerts that are new, or that changed since they were sent."""
        out, now = [], time.time()
        for r in self.engine.store.q("SELECT a.*, s.sig FROM alerts a LEFT JOIN cloud_sent s ON s.alert_id = a.id WHERE a.id > ? ORDER BY a.id DESC LIMIT 200", (after,)):
            at = epoch(r["opened_at"]); names = json.loads(r["cameras"] or "[]")
            sig = json.dumps([r["opened_at"], r["status"], r["decision"], r["closed_at"], r["cameras"], r["label"]])
            if at is None or now - at > KEEP_S or r["sig"] == sig: continue
            first = r["sig"] is None or json.loads(r["sig"])[0] != r["opened_at"]            # the second: an older database's alert with this number
            pic = self._picture(r["id"]) if first and self.cfg.get("pictures") else None
            if first and self.cfg.get("pictures") and pic is None and now - at < 3 and r["status"] == "open": continue      # its picture is being saved: next look
            m = dict(ref=f"{r['id']}-{r['opened_at']}", opened_at=at, closed_at=epoch(r["closed_at"]), label=r["label"], status=r["status"], decision=r["decision"],
                     cameras=names, confidence=r["type_conf"], test=not self._live(names))
            if pic: m["picture"] = pic
            out.append((r["id"], sig, m))
            if len(out) == 8: break
        return out

    # ---------- the thread ----------
    def step(self):
        """One look. Returns how long to wait before the next."""
        with self.lock: key, after = self.cfg.get("key"), self.cfg.get("after", 0)
        if not key: return 3600.0
        if time.monotonic() - self.last_beat >= BEAT_S:
            code, got = self.send(key, "beat", self.beat())
            if code != 200: return self._trouble(key, code)
            self.last_beat = time.monotonic(); self._ok(key, got.get("name"))
        due = self.due(after)
        if due:
            code, _ = self.send(key, "alerts", dict(alerts=[m for _, _, m in due]))
            if code != 200: return self._trouble(key, code)
            for aid, sig, _ in due: self.engine.store.q("INSERT INTO cloud_sent VALUES(?,?) ON CONFLICT(alert_id) DO UPDATE SET sig=excluded.sig", (aid, sig))
            self.sent += len(due); self._ok(key, self.name)
        return LOOK_S
    def _ok(self, key, name):
        with self.lock:
            if self.cfg.get("key") == key: self.state, self.name = "on", name or self.name
    def _trouble(self, key, code):
        with self.lock:
            if self.cfg.get("key") == key: self.state = {401: "bad key", 402: "no plan"}.get(code, "no connection")
        self.last_beat = -1e9; return 300.0 if code in (401, 402) else 15.0
    def test(self):
        """One test alert, all the way to the phone."""
        key = self.cfg.get("key")
        if not key: raise ValueError("Paste a site key first")
        now = time.time(); code, _ = self.send(key, "alerts", dict(alerts=[dict(ref=f"test-{now:.0f}", opened_at=now, label="Test alert", status="open", cameras=[], test=True)]))
        if code != 200: raise ValueError("The test didn't get through. Check the internet connection and that your plan is running")
    def run(self):
        while not self.engine.stop:
            try: wait = self.step()
            except Exception as e: self.state = "no connection"; print("cloud:", type(e).__name__, flush=True); wait = 30.0        # never the key
            self.wake.wait(wait); self.wake.clear()
    def start(self): threading.Thread(target=self.run, daemon=True).start()

if __name__ == "__main__":
    import sys, types, yaml
    from .engine import find_db
    from .store import Store
    if len(sys.argv) != 3: sys.exit("usage: python -m mainship.cloud <site.yaml> <site key>      (start mainship again afterwards)")
    cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8")); d = os.path.dirname(os.path.abspath(sys.argv[1]))
    try: c = Cloud(types.SimpleNamespace(dir=d, workers=[], store=Store(find_db(cfg.get("db", "mainship.db"), d)))); c.connect(sys.argv[2])
    except ValueError as e: sys.exit(str(e))
    print(f"Connected to {c.name}. Start mainship again to use it.")
