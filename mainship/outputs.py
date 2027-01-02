"""Outputs: one detection record per object, sent to the systems a site already runs.

Every output is built from the same record (schema `mainship.detection/1`, see docs/detection.schema.json):

    kind: jsonl     append records to a file (audit, testing, other tools tail it)
    kind: webhook   HTTP POST a JSON list of records
    kind: mqtt      publish each record to <topic>/detections/<target id> (needs `pip install paho-mqtt`)
    kind: cot       Cursor-on-Target XML over UDP, so drones show on TAK maps (needs the site's lat/lon)
    kind: milestone Milestone XProtect analytics event (XML over HTTP to the Event Server, port 9090) when an alert opens,
                    tied to the XProtect camera that saw it, with the box drawn on the video
    kind: onvif     ONVIF analytics metadata stream per camera over RTSP (boxes on the video in a VMS; mainship/onvif.py)
    kind: sapient   SAPIENT / BSI Flex 335 v2.0 detection reports to a fusion node or C2 system (mainship/sapient.py)

The same records are on the console server at GET /api/detections and WS /ws/detections.

Sending never blocks detection: records go on a queue and one background thread per output sends them. A full queue
drops the oldest record and counts it. A record for an object is sent at most every `interval_s` seconds, but at once
when its alert opens, changes status or gets an operator's decision.

A webhook or Milestone server that doesn't answer misses ordinary records, but never an alert: those are kept for a day and sent,
with their own time, as soon as it answers again, also after a restart or a power cut. MQTT keeps them by itself. TAK (CoT over UDP) has no answer to wait for.

mainship only detects and reports. A record says what the cameras saw; it is not a decision about what the object is
for, and the CoT affiliation is always 'unknown' ('u'), never hostile.
"""
import http.client, json, os, queue, re, socket, threading, time, urllib.request, zlib
from datetime import datetime, timezone
from xml.sax.saxutils import quoteattr

from . import keep

SCHEMA = "mainship.detection/1"
DEFAULT_INTERVAL_S = 1.0

# CoT type per mainship type: atom (a), unknown affiliation (u), air (A), military (M), fixed-wing (F) or rotary (H), UAV (Q).
# The affiliation is never set by mainship: an operator decides what an object is.
COT_TYPE = {"quadcopter": "a-u-A-M-H-Q", "fpv_quad": "a-u-A-M-H-Q", "delta_owa": "a-u-A-M-F-Q",
            "fixed_wing_recon": "a-u-A-M-F-Q", "x_wing_loiter": "a-u-A-M-F-Q", "flying_wing": "a-u-A-M-F-Q"}
COT_DEFAULT = "a-u-A"


def iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def records(state, geo=None, wall=None):
    """Detection records (schema mainship.detection/1) for every live, not rejected target in an engine state dict.
    `geo` = the site's mainship.geo.Site (adds lat/lon/alt), `wall` = UNIX time of the state (default: now)."""
    out, ts = [], iso(wall)
    for x in state.get("targets", []):
        v = x.get("verdict") or {}
        if not x.get("live") or v.get("rejected") or x.get("cameras") == ["Sample"]: continue      # the sample clip is not a drone over anybody's site
        r = dict(schema=SCHEMA, site=(state.get("site") or {}).get("name"), time=ts, t=state.get("t"), target_id=x["id"],
                 type=v.get("type"), label=x.get("label"), type_confidence=round(float(v.get("type_conf") or 0), 3),
                 confirmed=bool(v.get("confirmed")), cameras=list(x.get("cameras", [])), position=None, velocity=None,
                 bearings=None, boxes=list(x.get("boxes") or []), alert=None, known_aircraft=v.get("known_aircraft"), remote_id=None)
        k = x.get("kin")
        if k:
            px, py, pz = (float(c) for c in k["pos"])
            pos = dict(x_m=round(px, 1), y_m=round(py, 1), z_m=round(pz, 1), dist_m=k.get("dist"))
            if geo is not None:
                lat, lon, alt = geo.to_lla(px, py, pz); pos.update(lat=round(lat, 7), lon=round(lon, 7), alt_m=round(alt, 1))
            r["position"] = pos
            vx, vy, vz = (float(c) for c in k["vel"])
            r["velocity"] = dict(east_ms=round(vx, 2), north_ms=round(vy, 2), up_ms=round(vz, 2), speed_kmh=k.get("speed_kmh"), heading_deg=k.get("heading"))
        elif x.get("rays"):
            r["bearings"] = [dict(camera=b["cam"], azimuth_deg=b["az"], elevation_deg=b["el"]) for b in x["rays"]]
        a = x.get("alert")
        if a: r["alert"] = dict(id=a["id"], status=a["status"], decision=a.get("decision"))
        rid = x.get("remote_id")
        if rid: r["remote_id"] = dict(serial=rid.get("id"), operator=rid.get("operator"))
        out.append(r)
    return out


def cot_xml(r, stale_s=10.0, uid_prefix="mainship"):
    """One Cursor-on-Target event for a record that has lat/lon, else None. Positions only come from 2+ cameras."""
    p = r.get("position") or {}
    if "lat" not in p: return None
    now = datetime.now(timezone.utc)
    t0 = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    st = datetime.fromtimestamp(now.timestamp() + stale_s, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    uid = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{uid_prefix}-{r.get('site') or 'site'}-{r['target_id']}").strip("_")
    v = r.get("velocity") or {}
    track = ""
    if v.get("heading_deg") is not None:
        track = f'<track course={quoteattr(str(v["heading_deg"]))} speed={quoteattr(str(round((v.get("speed_kmh") or 0) / 3.6, 2)))}/>'
    alert = r.get("alert") or {}
    remarks = ("TEST - not a real detection; " if r.get("test") else "") + f"{r.get('label') or 'object'}; confidence {r.get('type_confidence')}; cameras {','.join(r.get('cameras', []))}" + \
              (f"; alert {alert['id']} {alert['status']}" if alert else "") + "; source mainship (detect-only)"
    return (f'<?xml version="1.0" encoding="UTF-8"?><event version="2.0" uid={quoteattr(uid)} '
            f'type={quoteattr(COT_TYPE.get(r.get("type"), COT_DEFAULT))} how="m-g" time="{t0}" start="{t0}" stale="{st}">'
            f'<point lat="{p["lat"]}" lon="{p["lon"]}" hae="{p.get("alt_m", 0)}" ce="{max(10.0, 0.02 * float(p.get("dist_m") or 0)):.0f}" le="25"/>'
            f'<detail><contact callsign={quoteattr("MAINSHIP TEST" if r.get("test") else "UAS " + str(r["target_id"]))}/>{track}<remarks>{_esc(remarks)}</remarks></detail></event>')


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Sink(threading.Thread):
    """Base output: a bounded queue and one sending thread. Subclasses implement send(list_of_records)."""
    KEEP = False; KEEP_S, KEEP_MAX, WAIT_S = 86400.0, 500, (2.0, 60.0)         # keep undelivered alerts? how long, how many, and the first and longest wait between tries
    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.held = {}; self.file = None; self.lock = threading.Lock(); self.wait = self.WAIT_S[0]; self.again = 0.0
        self.cfg = cfg; self.q = queue.Queue(maxsize=int(cfg.get("queue", 1000)))
        self.stats = dict(sent=0, dropped=0, errors=0, last_error=None); self.stop = False
    def put(self, recs):
        if not recs: return
        try: self.q.put_nowait(recs)
        except queue.Full:
            try: self._hold(self.q.get_nowait()); self.stats["dropped"] += 1
            except queue.Empty: pass
            self.q.put_nowait(recs)
    def run(self):
        while not self.stop:
            try: recs = self.q.get(timeout=0.5)
            except queue.Empty: recs = None
            if recs is not None:
                self._settle(recs)
                if self._out(recs): self.again = 0.0                          # it answers again: no need to wait
                else: self._hold(recs)
            if self.held and time.monotonic() >= self.again: self._catch_up()
    def remember(self, path):
        """Keep the alerts that wait in this file too, and take up the ones a restart left behind."""
        self.file = path
        try:
            for at, r in json.load(open(path, encoding="utf-8")):
                a = r["alert"]; self.held[(a["id"], a.get("status"), a.get("decision"))] = (float(at), r)
            self.stats["waiting"] = len(self.held)
        except FileNotFoundError: pass
        except Exception: self.held = {}                                       # ruined file: start with none
    def _save(self):
        """Called with the lock held, only when something joined or left."""
        self.stats["waiting"] = len(self.held)
        if self.file is None: return
        try:
            if self.held: keep.write(self.file, json.dumps(list(self.held.values())), private=True)
            elif os.path.exists(self.file): os.remove(self.file)
        except OSError: pass                                                   # a full disk: they are still in memory
    def _out(self, recs):
        try: self.send(recs); self.stats["sent"] += len(recs)
        except Exception as e:     # an output that is down must never stop detection
            self.stats["errors"] += 1; self.stats["last_error"] = self.failed = f"{type(e).__name__}: {e}"[:200]; return False
        if self.stats["last_error"] is not None and self.stats["last_error"] == getattr(self, "failed", None): self.stats["last_error"] = None      # over: don't show it as broken for ever
        return True
    def _settle(self, recs):
        """Somebody said "not a drone" before the alert got through: nobody else needs to be woken for it."""
        ids = {r["alert"]["id"] for r in recs if (r.get("alert") or {}).get("decision") == "dismiss"}
        if ids:
            with self.lock:
                left = {k: v for k, v in self.held.items() if k[0] not in ids}
                if len(left) < len(self.held): self.held = left; self._save()
    def _hold(self, recs):
        if not self.KEEP: return
        with self.lock:
            had = len(self.held)
            for r in recs:
                a = r.get("alert")
                if a and not r.get("test"): self.held.setdefault((a["id"], a.get("status"), a.get("decision")), (time.time(), r))      # the first of each: it has the time it happened
            if len(self.held) == had: return
            while len(self.held) > self.KEEP_MAX: self.held.pop(next(iter(self.held)))
            self._save()
    def _catch_up(self):
        now = time.monotonic(); wall = time.time()
        with self.lock:
            self.held = {k: v for k, v in self.held.items() if wall - v[0] < self.KEEP_S}; todo = list(self.held.items())[:20]
        if todo and not self._out([v[1] for _, v in todo]): self.again = now + self.wait; self.wait = min(self.wait * 2, self.WAIT_S[1]); return
        self.wait = self.WAIT_S[0]; self.again = 0.0
        with self.lock:
            for k, _ in todo: self.held.pop(k, None)
            self._save()
    def close(self): pass


class JsonlSink(Sink):
    def send(self, recs):
        with open(self.cfg["path"], "a", encoding="utf-8") as f:
            for r in recs: f.write(json.dumps(r, separators=(",", ":")) + "\n")


class WebhookSink(Sink):
    KEEP = True
    def send(self, recs):
        req = urllib.request.Request(self.cfg["url"], data=json.dumps(recs).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **self.cfg.get("headers", {})})
        with urllib.request.urlopen(req, timeout=float(self.cfg.get("timeout_s", 5))) as resp: resp.read()


class MqttSink(Sink):
    def __init__(self, cfg, client=None):
        super().__init__(cfg)
        self.topic = cfg.get("topic", "mainship").rstrip("/")
        if client is None:
            try: import paho.mqtt.client as mqtt
            except ImportError as e: raise RuntimeError("mqtt output needs `pip install paho-mqtt`") from e
            try: client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cfg.get("client_id", ""))
            except AttributeError: client = mqtt.Client(client_id=cfg.get("client_id", ""))
            if cfg.get("username"): client.username_pw_set(cfg["username"], cfg.get("password"))
            if cfg.get("tls"): client.tls_set()
            client.connect_async(cfg.get("host", "localhost"), int(cfg.get("port", 1883)), keepalive=30); client.loop_start()
        self.client = client
    def send(self, recs):
        for r in recs:
            self.client.publish(f"{self.topic}/detections/{r['target_id']}", json.dumps(r), qos=int(self.cfg.get("qos", 0)))
            if r.get("alert"): self.client.publish(f"{self.topic}/alerts/{r['alert']['id']}", json.dumps(r), qos=1, retain=True)
    def close(self):
        try: self.client.loop_stop(); self.client.disconnect()
        except Exception: pass


class CotSink(Sink):
    """Cursor-on-Target over UDP. Default: the TAK SA multicast group 239.2.3.1:6969 (ATAK/WinTAK on the same network)."""
    def __init__(self, cfg, sock=None):
        super().__init__(cfg)
        self.addr = (cfg.get("host", "239.2.3.1"), int(cfg.get("port", 6969)))
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, int(cfg.get("ttl", 1)))
        self.sock = sock
    def send(self, recs):
        for r in recs:
            x = cot_xml(r, float(self.cfg.get("stale_s", 10)))
            if x: self.sock.sendto(x.encode(), self.addr)
    def close(self):
        try: self.sock.close()
        except Exception: pass


def milestone_xml(r, source, message="mainship drone alert", camera=None):
    """One Milestone XProtect AnalyticsEvent (urn:milestone-systems, element order as in Milestone's AnalyticsEvent.xsd).
    `source` = how XProtect knows the camera: its address ("10.0.0.5", "10.0.0.5:8080,1" for channel 2) or {"guid": ...}."""
    a = r.get("alert") or {}
    if isinstance(source, dict) and source.get("guid"): src = f"<FQID><ObjectId>{_esc(str(source['guid']))}</ObjectId></FQID>"
    else: src = f"<Name>{_esc(str(source))}</Name>"
    objs = ""
    for b in r.get("boxes") or []:
        if camera is not None and b["camera"] != camera: continue
        objs += (f"<Object><Name>{_esc(r.get('label') or 'object')}</Name><Type>{_esc(r.get('type') or 'unknown')}</Type>"
                 f"<Confidence>{float(b.get('confidence', r.get('type_confidence') or 0))}</Confidence>"
                 f"<Value>{_esc('target ' + str(r['target_id']))}</Value><AlarmTrigger>true</AlarmTrigger>"
                 f"<BoundingBox><Top>{b['top']}</Top><Left>{b['left']}</Left><Bottom>{b['bottom']}</Bottom><Right>{b['right']}</Right></BoundingBox></Object>")
    p = r.get("position") or {}
    where = f" at {p['lat']}, {p['lon']}, {p.get('alt_m')} m" if "lat" in p else ""
    desc = ("TEST - not a real detection. " if r.get("test") else "") + (f"{r.get('label') or 'object'} (confidence {r.get('type_confidence')}), seen by {', '.join(r.get('cameras', []))}{where}. "
            "mainship detects and reports only; an operator decides what it is.")
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<AnalyticsEvent xmlns:i="http://www.w3.org/2001/XMLSchema-instance" xmlns="urn:milestone-systems">'
            f'<EventHeader><ID>00000000-0000-0000-0000-000000000000</ID><Timestamp>{r["time"]}</Timestamp><Type>mainship</Type>'
            f'<Message>{_esc(message)}</Message><CustomTag>{_esc("alert " + str(a.get("id", "")) + " target " + str(r["target_id"]))}</CustomTag>'
            f'<Source>{src}</Source></EventHeader>'
            f'<Description>{_esc(desc)}</Description><Location>{_esc(str(r.get("site") or ""))}</Location>'
            + (f"<ObjectList>{objs}</ObjectList>" if objs else "") +
            '<Vendor><Name>mainship</Name></Vendor></AnalyticsEvent>')


class MilestoneSink(Sink):
    """Milestone XProtect: one analytics event per camera when an alert opens, so XProtect can raise an alarm on that camera.
    `cameras` maps mainship camera ids to XProtect cameras. Port 9090 must be enabled in the Management Client
    (Tools > Options > Analytics Events) and should only accept mainship's address: it has no login."""
    KEEP = True; RETRY_S = 120.0           # an event XProtect couldn't place goes in its log each time: not too often
    def __init__(self, cfg, conn=None):
        super().__init__(cfg)
        self.host, self.port = cfg.get("host", "localhost"), int(cfg.get("port", 9090))
        self.conn = conn or (lambda: http.client.HTTPConnection(self.host, self.port, timeout=float(cfg.get("timeout_s", 5))))
        self.done = set(); self.later = {}; self.stats["events"] = 0      # later: events XProtect took but couldn't place, and when to try them again
    def send(self, recs):
        cams = self.cfg.get("cameras") or {}; lost = None
        for r in recs:
            a = r.get("alert") or {}
            if a.get("status") != "open" or a.get("decision") == "dismiss": continue
            for cam in r.get("cameras", []):
                key = (a["id"], cam)
                if key in self.done: continue
                if key in self.later and time.monotonic() < self.later[key][0]: lost = lost or self.later[key][1]; continue
                src = cams.get(cam, self.cfg.get("source"))
                if src is None:
                    self.stats["last_error"] = f"camera {cam} is not in the milestone output's `cameras` map"; self.done.add(key); continue
                body = milestone_xml(r, src, self.cfg.get("message", "mainship drone alert"), cam).encode("utf-8")
                c = self.conn()
                try:
                    c.request("POST", "/", body, {"Content-Type": "text/xml", "Content-Length": str(len(body))})
                    resp = c.getresponse(); text = resp.read().decode("utf-8", "replace").strip()
                finally: c.close()
                if resp.status == 403: raise RuntimeError("XProtect refused this computer (403). Allow its address in Tools > Options > Analytics Events")
                if resp.status != 200: raise RuntimeError(f"XProtect answered {resp.status}: {text[:150]}")
                # "200 OK" with one of these two warnings means no alarm can come of it (Milestone's protocol page): not delivered. Keep it until the set-up is put right
                why = (f"XProtect doesn't know the camera '{src}' ({cam})" if "device not known" in text.lower() else
                       f"XProtect has no analytics event named '{self.cfg.get('message', 'mainship drone alert')}'" if "message not known" in text.lower() else None)
                if why: why += ", so no alarm was raised. Trying again"; lost = lost or why; self.later[key] = (time.monotonic() + self.RETRY_S, why); continue
                if text: self.stats["last_error"] = f"XProtect: {text[:150]}"
                self.later.pop(key, None); self.done.add(key); self.stats["events"] += 1
        if len(self.done) > 20000: self.done.clear()
        if len(self.later) > 2000: self.later.clear()
        if lost: raise RuntimeError(lost)                                     # held like an alert that couldn't be sent, the others went out


def _onvif(cfg, **kw):
    from .onvif import OnvifSink
    return OnvifSink(cfg, **kw)


def _sapient(cfg, **kw):
    from .sapient import SapientSink
    return SapientSink(cfg, **kw)


KINDS = dict(jsonl=JsonlSink, webhook=WebhookSink, mqtt=MqttSink, cot=CotSink, milestone=MilestoneSink, onvif=_onvif, sapient=_sapient)


def check_cfg(o):
    """Problems with one `outputs:` entry, as a list of strings (empty = fine)."""
    k = o.get("kind")
    if k not in KINDS: return [f"unknown output kind {k!r} (use one of {', '.join(KINDS)})"]
    need = dict(jsonl=["path"], webhook=["url"], milestone=["host"], sapient=["host", "port"]).get(k, [])
    if k == "onvif" and not o.get("allow_no_login"): need = ["username", "password"]
    return [f"{k} output needs `{n}`" for n in need if not o.get(n)]


class Outputs:
    """All of a site's outputs. publish(state) once per engine cycle; it decides which records are due."""
    def __init__(self, cfgs, geo=None, sinks=None, site_name=None, cameras=None, folder=None):
        self.geo = geo; self.sinks = sinks if sinks is not None else []
        for c in cfgs or []:
            bad = check_cfg(c)
            if bad: raise ValueError("; ".join(bad))
            if c["kind"] == "sapient": s = _sapient(c, geo=geo, site_name=site_name)
            elif c["kind"] == "onvif": s = _onvif(c, cameras=cameras, site_name=site_name)
            else: s = KINDS[c["kind"]](c)
            s.kind = c["kind"]
            # TAK maps get only objects judged to be drones (or with an alert); the data outputs get every tracked object
            s.only_confirmed = bool(c.get("only_confirmed", c["kind"] in ("cot", "sapient")))
            self.sinks.append((s, float(c.get("interval_s", DEFAULT_INTERVAL_S))))
        for s, _ in self.sinks:
            if folder and getattr(s, "KEEP", False):
                where = json.dumps([s.kind, s.cfg.get("url"), s.cfg.get("host"), s.cfg.get("port")]); s.remember(os.path.join(folder, f".waiting-{s.kind}-{zlib.crc32(where.encode()):08x}.json"))      # one file for each place, so a changed address never gets another's alerts
            if not s.is_alive(): s.start()
        self.last = {}          # (sink index, target id) -> (wall time sent, alert status)
        self.latest = []        # newest records, for GET /api/detections
    def publish(self, state, wall=None):
        tick = time.monotonic() if wall is None else wall; wall = time.time() if wall is None else wall      # tick: how long since the last one, also when somebody sets the clock
        recs = records(state, self.geo, wall); self.latest = recs
        for i, (s, every) in enumerate(self.sinks):
            if getattr(s, "wants_every_cycle", False):          # video metadata: every object, every cycle
                s.put([r for r in recs if not getattr(s, "only_confirmed", False) or r["confirmed"] or r["alert"]]); continue
            due = []
            for r in recs:
                if getattr(s, "only_confirmed", False) and not (r["confirmed"] or r["alert"]): continue
                key = (i, r["target_id"]); al = r["alert"] or {}; st = (al.get("status"), al.get("decision"))
                prev = self.last.get(key)
                if prev is None or tick - prev[0] >= every or prev[1] != st:
                    due.append(r); self.last[key] = (tick, st)
            s.put(due)
        if len(self.last) > 10000: self.last = {k: v for k, v in self.last.items() if tick - v[0] < 600}
        return recs
    def status(self):
        return [dict(kind=getattr(s, "kind", type(s).__name__.replace("Sink", "").lower()), **s.stats) for s, _ in self.sinks]
    def close(self):
        for s, _ in self.sinks: s.stop = True; s.close()
