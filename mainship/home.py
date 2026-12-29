"""Home Assistant (optional): mainship appears there by itself, as a device with a "Drone" sensor you can build automations on.

It uses MQTT discovery, so nothing is installed in Home Assistant: only its MQTT integration is needed. Off until a broker is set in the
console (Home Assistant). It stays on your network: nothing goes to mainship.co. What appears:
  - Drone                     on while an alert is open and not dismissed (its attributes say which cameras)
  - Drone on <camera>         the same, for one camera
  - <camera> watching         off when a camera gives no picture, or one too dark to use
  - Last drone                the picture of the newest alert
If mainship stops or loses the network, all of them turn "unavailable", so a silent detector never looks like an empty sky.
The broker's password is kept in home.json next to the site file."""
import json, os, re, threading, time, uuid
from . import __version__
from .cloud import BAD

LOOK_S, TEST_S = 0.5, 5.0
HOST = re.compile(r"[A-Za-z0-9.:_-]{1,253}")
slug = lambda s: re.sub(r"[^a-z0-9_-]+", "_", str(s).lower()).strip("_") or "camera"

def paho():
    import paho.mqtt.client as mqtt
    return mqtt

def client(cfg, will=None):
    mqtt = paho(); c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"mainship-{cfg['id']}{'' if will else '-try'}")
    if cfg.get("username"): c.username_pw_set(cfg["username"], cfg.get("password") or None)
    if cfg.get("tls"): c.tls_set()
    if will: c.will_set(will, "offline", qos=1, retain=True)
    return c

def try_broker(cfg, wait=8.0):
    """Signs in once. Raises ValueError with words a person can act on."""
    got = {}; done = threading.Event(); c = client(cfg)
    c.on_connect = lambda _c, _u, _f, rc, _p=None: (got.update(rc=rc), done.set())
    try:
        c.connect(cfg["host"], cfg["port"], keepalive=15); c.loop_start(); done.wait(wait)
    except OSError: raise ValueError(f"No answer from {cfg['host']} on port {cfg['port']}. Check the address, and that the MQTT broker is running")
    finally:
        try: c.disconnect(); c.loop_stop()
        except Exception: pass
    rc = got.get("rc")
    if rc is None: raise ValueError("The broker didn't answer in time. Check the address and port")
    if getattr(rc, "is_failure", rc != 0): raise ValueError("The broker refused the sign-in. Check the username and password" if "auth" in str(rc).lower() or "password" in str(rc).lower() else f"The broker refused: {rc}")

class Home:
    def __init__(self, engine, make=client, trial=try_broker):
        self.engine, self.make, self.trial = engine, make, trial; self.file = os.path.join(engine.dir, "home.json"); self.lock = threading.RLock()
        self.cfg = self._read(); self.state = "connecting" if self.cfg else "off"; self.c = None; self.sent = {}; self.up = False; self.test_until = 0.0; self.shown = None; self.stop = False; self._t = None

    # ---------- settings ----------
    def _read(self):
        try:
            with open(self.file, encoding="utf-8") as f: c = json.load(f)
            return c if isinstance(c, dict) and c.get("host") and c.get("id") else {}
        except (OSError, ValueError): return {}
    def _write(self):
        part = self.file + ".part"
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: json.dump(self.cfg, f)
        os.replace(part, self.file)
    def connect(self, host, port=1883, username="", password="", tls=False):
        host = re.sub(r"^\w+://", "", str(host).strip()).rstrip("/"); m = re.fullmatch(r"(.+):(\d+)", host)
        if m and ":" not in m[1]: host, port = m[1], m[2]
        if not HOST.fullmatch(host): raise ValueError("Broker address: something like homeassistant.local or 192.168.1.10")
        if not str(port).isdigit() or not 1 <= int(port) <= 65535: raise ValueError("Port: a number, normally 1883")
        cfg = dict(host=host, port=int(port), username=str(username).strip(), password=str(password), tls=bool(tls), id=self.cfg.get("id") or uuid.uuid4().hex[:12])
        self.trial(cfg)
        self._drop()
        with self.lock: self.cfg = cfg; self._write(); self.state = "connecting"
        self.start()
    def disconnect(self):
        """Takes the device out of Home Assistant again."""
        end = time.monotonic() + 5
        while self.c is not None and not self.up and self.state != "refused" and time.monotonic() < end: time.sleep(0.2)      # the network may be just back
        self._drop(forget=True)
        with self.lock:
            self.cfg, self.state = {}, "off"
            if os.path.exists(self.file): os.remove(self.file)
    def status(self): return dict(state=self.state, host=self.cfg.get("host"), port=self.cfg.get("port"), username=self.cfg.get("username") or None, tls=bool(self.cfg.get("tls")))
    def test(self):
        """Drone turns on for a few seconds, marked as a test, so an automation can be tried without a drone."""
        if self.state != "on": raise ValueError("Not connected yet")
        self.test_until = time.monotonic() + TEST_S

    # ---------- what is sent ----------
    @property
    def base(self): return f"mainship/{self.cfg['id']}"
    @property
    def topic_config(self): return f"homeassistant/device/mainship_{self.cfg['id']}/config"
    def cams(self):
        out = {}
        for w in list(self.engine.workers): out.setdefault(slug(w.cam.id), w)
        return out
    def discovery(self, cams, gone=()):
        b, i = self.base, self.cfg["id"]
        def one(p, k, name, **kw): d = dict(p=p, unique_id=f"mainship_{i}_{k}", name=name); d.update(kw); return d
        c = dict(drone=one("binary_sensor", "drone", "Drone", icon="mdi:quadcopter", state_topic=f"{b}/drone", json_attributes_topic=f"{b}/drone/about"),
                 picture=one("image", "picture", "Last drone", icon="mdi:image", image_topic=f"{b}/picture", content_type="image/jpeg"))
        for s, name in cams.items():
            c[f"drone_{s}"] = one("binary_sensor", f"drone_{s}", f"Drone on {name}", icon="mdi:quadcopter", state_topic=f"{b}/camera/{s}/drone")
            c[f"ok_{s}"] = one("binary_sensor", f"ok_{s}", f"{name} watching", device_class="connectivity", entity_category="diagnostic", state_topic=f"{b}/camera/{s}/ok")
        for s in gone: c[f"drone_{s}"] = c[f"ok_{s}"] = dict(p="binary_sensor")          # only the platform: Home Assistant takes it out
        site = str(self.engine.site.get("name") or "").strip()
        return dict(dev=dict(ids=[f"mainship_{i}"], name="mainship" + (f" {site}" if site and site.lower() != "site" else ""), mf="mainship", mdl="Drone detector", sw=__version__),
                    o=dict(name="mainship", sw=__version__, url="https://github.com/haarith07/mainship"), availability_topic=f"{b}/status", qos=1, cmps=c)
    def _say(self, topic, value, again=False):
        """Retained, and only when it changed."""
        if again or self.sent.get(topic) != value: self.c.publish(topic, value, qos=1, retain=True); self.sent[topic] = value
    def open_alerts(self):
        """id -> the cameras that saw it, for alerts of this run that are open and not dismissed."""
        ids = [k for k, a in list(self.engine.alerts.alerts.items()) if a.get("status") == "open" and a.get("decision") != "dismiss"]
        return {k: json.loads((self.engine.store.q("SELECT cameras FROM alerts WHERE id=?", (k,), one=True) or {"cameras": "[]"})["cameras"] or "[]") for k in ids}
    def step(self):
        """One look at the engine; sends what changed."""
        with self.lock:
            if self.c is None or not self.up: return
            b = self.base; W = self.cams(); names = {s: w.cam.id for s, w in W.items()}
            if names != self.cfg.get("known"):
                gone = [s for s in self.cfg.get("known") or {} if s not in names]
                if gone: self._say(self.topic_config, json.dumps(self.discovery(names, gone)), True)
                self.cfg["known"] = names; self._write()
            self._say(self.topic_config, json.dumps(self.discovery(names)))
            A = self.open_alerts(); test = time.monotonic() < self.test_until; seen = sorted({c for a in A.values() for c in a})
            for s, w in W.items():
                self._say(f"{b}/camera/{s}/ok", "OFF" if w.status.get("state") in BAD or w.status.get("dark") else "ON"); self._say(f"{b}/camera/{s}/drone", "ON" if w.cam.id in seen else "OFF")
            new = max(A, default=None)
            if new is not None and new != self.shown:                          # the picture first: an automation that sends it must not get the last one
                p = self.engine.proof.path(new, "picture.jpg")
                try:
                    with open(p, "rb") as f: self.c.publish(f"{b}/picture", f.read(), qos=1, retain=True); self.shown = new
                except OSError: pass
            self._say(f"{b}/drone/about", json.dumps(dict(cameras=seen, alerts=len(A), test=test and not A)))
            self._say(f"{b}/drone", "ON" if A or test else "OFF")
            self._say(f"{b}/status", "online")

    # ---------- the connection ----------
    def _on(self, c, _u, _f, rc, _p=None):
        ok = not getattr(rc, "is_failure", rc != 0)
        with self.lock:
            if c is not self.c: return
            self.state = "on" if ok else "refused"; self.up = ok; self.sent = {}
        if ok: c.subscribe("homeassistant/status", qos=1)
    def _off(self, c, *_a):
        with self.lock:
            if c is self.c: self.up = False; self.state = "no connection" if self.state != "refused" else self.state
    def _hello(self, c, _u, m):
        if m.payload == b"online" and not m.retain: self.sent = {}                 # Home Assistant has restarted: say it all again
    def _drop(self, forget=False):
        """Says goodbye and closes. The lock is not held while waiting: the client's own thread needs it for its last callback."""
        with self.lock: c, up, self.c, self.up, self.sent = self.c, self.up, None, False, {}
        if c is None: return
        try:
            if up:
                if forget: c.publish(self.topic_config, "", qos=1, retain=True)
                c.publish(f"{self.base}/status", "" if forget else "offline", qos=1, retain=True).wait_for_publish(3)
            c.disconnect(); c.loop_stop()
        except Exception: pass
    def start(self):
        with self.lock:
            if not self.cfg or self.c is not None: return
            try: c = self.make(self.cfg, f"{self.base}/status")
            except ImportError: self.state = "paho-mqtt is not installed"; return
            c.on_connect, c.on_disconnect, c.on_message = self._on, self._off, self._hello; self.c = c
            c.reconnect_delay_set(1, 60); c.connect_async(self.cfg["host"], self.cfg["port"], keepalive=30); c.loop_start()
            if self._t is None: self._t = threading.Thread(target=self._run, daemon=True); self._t.start()
    def _run(self):
        while not (self.stop or self.engine.stop):
            try: self.step()
            except Exception as e: print(f"Home Assistant: {type(e).__name__}: {e}", flush=True); time.sleep(5)
            time.sleep(LOOK_S)
        self._drop()
