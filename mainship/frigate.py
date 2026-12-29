"""Frigate (optional): use the cameras it already has, and put every drone on its timeline.

Off until its address is given in the console (Cameras > Frigate). Then:
  - its cameras can be added with one press each, through Frigate's own restream, so no camera gets a second connection
  - an alert on one of them becomes a "drone" event in Frigate, with a snapshot and Frigate's own recording, and ends when the alert ends
Everything stays on your network. The login is kept in frigate.json next to the site file."""
import json, os, re, ssl, threading, time, urllib.error, urllib.parse, urllib.request
from . import camera_cli, cameras

LOOK_S = 0.5

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None          # the login goes to the address that was typed, nowhere else

def tidy(address):
    """'192.168.1.10:5000' -> 'http://192.168.1.10:5000'. 8971 is Frigate's port with a login, and it speaks https."""
    a = str(address).strip().rstrip("/"); a = a if re.match(r"(?i)https?://", a) else ("https://" if a.endswith(":8971") else "http://") + a
    u = urllib.parse.urlsplit(a)
    try: port = u.port
    except ValueError: port = -1
    if port == -1 or not re.fullmatch(r"[A-Za-z0-9._-]{1,253}|[0-9a-fA-F:]+", u.hostname or "") or u.username or u.path: raise ValueError("Frigate's address: something like 192.168.1.10:5000")
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"{u.scheme.lower()}://{host}:{port or (8971 if u.scheme.lower() == 'https' else 5000)}"

class Api:
    """The few calls we need. A self-signed certificate, Frigate's default, is remembered the first time and must stay the same."""
    def __init__(self, cfg): self.cfg = cfg; self.token = None; self.lock = threading.Lock()
    def _context(self):
        if not self.cfg["url"].startswith("https"): return None
        c = ssl.create_default_context()
        if self.cfg.get("cert"): c.load_verify_locations(cadata=self.cfg["cert"]); c.check_hostname = False; c.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        return c
    def raw(self, method, path, body=None, timeout=10):
        h = {"Content-Type": "application/json"}
        if self.token: h["Authorization"] = "Bearer " + self.token
        r = urllib.request.Request(self.cfg["url"] + "/api" + path, method=method, headers=h, data=None if body is None else json.dumps(body).encode())
        op = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=self._context()))
        with op.open(r, timeout=timeout) as a: return a.headers, a.read(20_000_000)
    def login(self):
        h, _ = self.raw("POST", "/login", dict(user=self.cfg["username"], password=self.cfg["password"]))
        for c in h.get_all("Set-Cookie") or []:
            v = c.split(";")[0].partition("=")[2]
            if v.count(".") == 2: self.token = v; return
        raise ValueError("Frigate answered the login in a way we don't know")
    def __call__(self, method, path, body=None):
        with self.lock:
            if self.cfg.get("username") and not self.token: self.login()
            try: b = self.raw(method, path, body)[1]
            except urllib.error.HTTPError as e:
                if e.code != 401 or not self.cfg.get("username"): raise
                self.token = None; self.login(); b = self.raw(method, path, body)[1]              # the session ran out
            return json.loads(b or b"{}")

def pin(url):
    u = urllib.parse.urlsplit(url); return ssl.get_server_certificate((u.hostname, u.port), timeout=8)

def why(e):
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (401, 403) or 300 <= e.code < 400: return "Frigate refused the login. Use a Frigate admin's username and password"
        if e.code == 429: return "Frigate is blocking logins after too many tries. Wait a minute"
        return f"Frigate answered with error {e.code}"
    return "No answer from Frigate. Check the address, and that it is running"

def offered(conf):
    """Frigate's cameras -> [{name, stream}]; stream None: Frigate doesn't restream it."""
    S = (conf.get("go2rtc") or {}).get("streams") or {}; out = []
    for name, c in (conf.get("cameras") or {}).items():
        if c.get("enabled") is False: continue
        live = (c.get("live") or {}).get("streams") or {}; live = list(live.values()) if isinstance(live, dict) else []
        out.append(dict(name=name, stream=next((s for s in [name] + live if s in S), None)))
    return out

class Frigate:
    def __init__(self, engine, api=Api, pinned=pin):
        self.engine, self.make, self.pin = engine, api, pinned; self.file = os.path.join(engine.dir, "frigate.json"); self.lock = threading.RLock()
        self.cfg = self._read(); self.api = api(self.cfg) if self.cfg else None; self.state = "connecting" if self.cfg else "off"; self.sent = 0; self.wait = 0.0; self.t = None; self.born = {}

    # ---------- settings ----------
    def _read(self):
        try:
            with open(self.file, encoding="utf-8") as f: c = json.load(f)
            return c if isinstance(c, dict) and c.get("url") else {}
        except (OSError, ValueError): return {}
    def _write(self):
        part = self.file + ".part"
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: json.dump(self.cfg, f)
        os.replace(part, self.file)
    def connect(self, address, username="", password=""):
        cfg = dict(url=tidy(address), username=str(username).strip(), password=str(password), cameras={}, open={})
        try:
            api = self.make(cfg)
            try: conf = api("GET", "/config")
            except urllib.error.URLError as e:
                if not isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError): raise
                cfg["cert"] = self.pin(cfg["url"]); conf = api("GET", "/config")
        except (OSError, ssl.SSLError) as e: raise ValueError(why(e)) from None                    # HTTPError and URLError are OSErrors
        if not isinstance(conf, dict) or "cameras" not in conf: raise ValueError("Something answered there, but it isn't Frigate")
        with self.lock:
            if self.cfg.get("url") == cfg["url"]: cfg.update(cameras=self.cfg.get("cameras") or {}, open=self.cfg.get("open") or {})
            self.cfg, self.api, self.state, self.wait = cfg, api, "on", 0.0; self._write()
        self.start(); return self.cameras(conf)
    def disconnect(self):
        """Forget Frigate. Cameras already added keep working: they are ordinary streams."""
        with self.lock: api, left = self.api, dict(self.cfg.get("open") or {}); self.cfg, self.api, self.state = {}, None, "off"
        for e in left.values():
            try: api("PUT", f"/events/{e}/end", {})
            except (OSError, ValueError): break
        if os.path.exists(self.file): os.remove(self.file)
    def status(self): return dict(state=self.state, url=self.cfg.get("url"), sent=self.sent, cameras=sorted(self.cfg.get("cameras") or {}))
    def cameras(self, conf=None):
        if not self.api: raise ValueError("Connect to Frigate first")
        try: conf = conf or self.api("GET", "/config")
        except (OSError, ValueError) as e: raise ValueError(why(e)) from None
        have = {w.cam.id for w in self.engine.workers}; mine = {f for m, f in (self.cfg.get("cameras") or {}).items() if m in have}
        return [dict(c, added=c["name"] in mine) for c in offered(conf)]
    def add(self, name, by="operator", play=camera_cli.connect):
        """One Frigate camera into mainship, through its restream on port 8554."""
        if not self.api: raise ValueError("Connect to Frigate first")
        try: conf = self.api("GET", "/config")
        except (OSError, ValueError) as e: raise ValueError(why(e)) from None
        c = next((c for c in offered(conf) if c["name"] == name), None)
        if c is None: raise ValueError("Frigate has no camera with that name")
        if c["stream"] is None: raise ValueError(f"Frigate doesn't restream {name}. Add it under go2rtc in Frigate, or add the camera by its own address")
        if any(f == name and any(w.cam.id == m for w in self.engine.workers) for m, f in self.cfg["cameras"].items()): raise ValueError("That camera is already added")
        r = ((conf.get("go2rtc") or {}).get("rtsp") or {}); host = urllib.parse.urlsplit(self.cfg["url"]).hostname; host = f"[{host}]" if ":" in host else host
        q = lambda v: urllib.parse.quote(str(v), safe=""); login = f"{q(r['username'])}:{q(r.get('password') or '')}@" if r.get("username") else ""
        src, w, h, fps = play(None, f"rtsp://{login}{host}:8554/{q(c['stream'])}")
        cid = re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:40] or "frigate"; base, n = cid[:36], 2
        while any(x.id == cid for x in self.engine.cams): cid = f"{base}_{n}"; n += 1
        self.engine.add_camera(cameras.camera_entry(cid, src, w, h), by=by)
        with self.lock: self.cfg["cameras"][cid] = name; self._write()
        return dict(id=cid, width=w, height=h, fps=round(fps, 1))

    def forget(self, cid):
        """A camera was removed from mainship: a new one with its name must not be taken for Frigate's."""
        with self.lock:
            if (self.cfg.get("cameras") or {}).pop(cid, None): self._write()

    # ---------- drones on its timeline ----------
    def _now_open(self):
        """(alert, Frigate camera) -> what to tell, for open alerts on cameras that came from Frigate."""
        with self.engine.lock: T = {x["alert"]["id"]: x for x in self.engine.state.get("targets", []) if x.get("alert")}
        M = self.cfg.get("cameras") or {}; out = {}
        for aid, a in list(self.engine.alerts.alerts.items()):
            if a.get("status") != "open" or a.get("decision") == "dismiss": continue
            row = self.engine.store.q("SELECT cameras, type_conf FROM alerts WHERE id=?", (aid,), one=True)
            for cam in json.loads((row or {"cameras": "[]"})["cameras"] or "[]"):
                if cam in M: out[f"{aid}|{M[cam]}"] = (M[cam], next((b for b in (T.get(aid) or {}).get("boxes", []) if b["camera"] == cam), None), (row["type_conf"] or 0))
        return out
    def step(self):
        """One look. Returns how long to wait before the next."""
        with self.lock: api, O = self.api, dict(self.cfg.get("open") or {})
        if api is None: return 5.0
        now = self._now_open()
        try:
            for k, e in O.items():
                if k in now: continue
                try: api("PUT", f"/events/{e}/end", {})
                except urllib.error.HTTPError as x:
                    if x.code != 404: raise
                    if time.monotonic() - self.born.get(e, -1e9) < 10: continue               # Frigate hasn't written it down yet: next look
                self._note(api, k, None)
            for k, (cam, box, conf) in now.items():
                if k in O: continue
                draw = dict(boxes=[dict(box=[box["left"], box["top"], round(box["right"] - box["left"], 4), round(box["bottom"] - box["top"], 4)], score=round(float(conf), 2))]) if box else {}
                r = api("POST", f"/events/{urllib.parse.quote(cam, safe='')}/drone/create", dict(score=round(float(conf), 2), duration=None, include_recording=True, draw=draw))
                if r.get("event_id"): self.sent += 1; self.born[r["event_id"]] = time.monotonic(); self._note(api, k, r["event_id"])
            if self.state != "on" and not O and not now: api("GET", "/config")                 # after trouble: say "on" only when it answers
            self._say(api, "on", 0.0)
        except (OSError, ValueError) as x: self._say(api, "refused" if isinstance(x, urllib.error.HTTPError) and x.code in (401, 403) else "no connection", 15.0)
        return self.wait or LOOK_S
    def _say(self, api, state, wait):
        with self.lock:
            if api is self.api: self.state, self.wait = state, wait
    def _note(self, api, key, event):
        """Written down, so an event still open when mainship stops is ended by the next start."""
        with self.lock:
            if api is not self.api: return
            if event: self.cfg["open"][key] = event
            else: self.cfg["open"].pop(key, None)
            self._write()
    def start(self):
        if self.api is not None and self.t is None: self.t = threading.Thread(target=self._run, daemon=True); self.t.start()
    def _run(self):
        while not self.engine.stop:
            try: pause = self.step()
            except Exception as e: print(f"Frigate: {type(e).__name__}: {e}", flush=True); pause = 10.0
            time.sleep(pause)
