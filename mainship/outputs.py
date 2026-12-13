"""Outputs: one detection record per object, sent to the systems a site already runs.

Every output is built from the same record (schema `mainship.detection/1`, see docs/detection.schema.json):

    kind: jsonl     append records to a file (audit, testing, other tools tail it)
    kind: webhook   HTTP POST a JSON list of records
    kind: mqtt      publish each record to <topic>/detections/<target id> (needs `pip install paho-mqtt`)
    kind: cot       Cursor-on-Target XML over UDP, so drones show on TAK maps (needs the site's lat/lon)

The same records are on the console server at GET /api/detections and WS /ws/detections.

Sending never blocks detection: records go on a queue and one background thread per output sends them. A full queue
drops the oldest record and counts it. A record for an object is sent at most every `interval_s` seconds, but at once
when its alert opens, changes status or gets an operator's decision.

mainship only detects and reports. A record says what the cameras saw; it is not a decision about what the object is
for, and the CoT affiliation is always 'unknown' ('u'), never hostile.
"""
import json, queue, re, socket, threading, time, urllib.request
from datetime import datetime, timezone
from xml.sax.saxutils import quoteattr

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
        if not x.get("live") or v.get("rejected"): continue
        r = dict(schema=SCHEMA, site=(state.get("site") or {}).get("name"), time=ts, t=state.get("t"), target_id=x["id"],
                 type=v.get("type"), label=x.get("label"), type_confidence=round(float(v.get("type_conf") or 0), 3),
                 confirmed=bool(v.get("confirmed")), cameras=list(x.get("cameras", [])), position=None, velocity=None,
                 bearings=None, alert=None, known_aircraft=v.get("known_aircraft"), remote_id=None)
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
    remarks = f"{r.get('label') or 'object'}; confidence {r.get('type_confidence')}; cameras {','.join(r.get('cameras', []))}" + \
              (f"; alert {alert['id']} {alert['status']}" if alert else "") + "; source mainship (detect-only)"
    return (f'<?xml version="1.0" encoding="UTF-8"?><event version="2.0" uid={quoteattr(uid)} '
            f'type={quoteattr(COT_TYPE.get(r.get("type"), COT_DEFAULT))} how="m-g" time="{t0}" start="{t0}" stale="{st}">'
            f'<point lat="{p["lat"]}" lon="{p["lon"]}" hae="{p.get("alt_m", 0)}" ce="{max(10.0, 0.02 * float(p.get("dist_m") or 0)):.0f}" le="25"/>'
            f'<detail><contact callsign={quoteattr("UAS " + str(r["target_id"]))}/>{track}<remarks>{_esc(remarks)}</remarks></detail></event>')


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Sink(threading.Thread):
    """Base output: a bounded queue and one sending thread. Subclasses implement send(list_of_records)."""
    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.cfg = cfg; self.q = queue.Queue(maxsize=int(cfg.get("queue", 1000)))
        self.stats = dict(sent=0, dropped=0, errors=0, last_error=None); self.stop = False
    def put(self, recs):
        if not recs: return
        try: self.q.put_nowait(recs)
        except queue.Full:
            try: self.q.get_nowait(); self.stats["dropped"] += 1
            except queue.Empty: pass
            self.q.put_nowait(recs)
    def run(self):
        while not self.stop:
            try: recs = self.q.get(timeout=0.5)
            except queue.Empty: continue
            try: self.send(recs); self.stats["sent"] += len(recs)
            except Exception as e:     # an output that is down must never stop detection
                self.stats["errors"] += 1; self.stats["last_error"] = f"{type(e).__name__}: {e}"[:200]
    def close(self): pass


class JsonlSink(Sink):
    def send(self, recs):
        with open(self.cfg["path"], "a") as f:
            for r in recs: f.write(json.dumps(r, separators=(",", ":")) + "\n")


class WebhookSink(Sink):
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


KINDS = dict(jsonl=JsonlSink, webhook=WebhookSink, mqtt=MqttSink, cot=CotSink)


def check_cfg(o):
    """Problems with one `outputs:` entry, as a list of strings (empty = fine)."""
    k = o.get("kind")
    if k not in KINDS: return [f"unknown output kind {k!r} (use one of {', '.join(KINDS)})"]
    need = dict(jsonl=["path"], webhook=["url"]).get(k, [])
    return [f"{k} output needs `{n}`" for n in need if not o.get(n)]


class Outputs:
    """All of a site's outputs. publish(state) once per engine cycle; it decides which records are due."""
    def __init__(self, cfgs, geo=None, sinks=None):
        self.geo = geo; self.sinks = sinks if sinks is not None else []
        for c in cfgs or []:
            bad = check_cfg(c)
            if bad: raise ValueError("; ".join(bad))
            s = KINDS[c["kind"]](c)
            # TAK maps get only objects judged to be drones (or with an alert); the data outputs get every tracked object
            s.only_confirmed = bool(c.get("only_confirmed", c["kind"] == "cot"))
            self.sinks.append((s, float(c.get("interval_s", DEFAULT_INTERVAL_S))))
        for s, _ in self.sinks:
            if not s.is_alive(): s.start()
        self.last = {}          # (sink index, target id) -> (wall time sent, alert status)
        self.latest = []        # newest records, for GET /api/detections
    def publish(self, state, wall=None):
        wall = time.time() if wall is None else wall
        recs = records(state, self.geo, wall); self.latest = recs
        for i, (s, every) in enumerate(self.sinks):
            due = []
            for r in recs:
                if getattr(s, "only_confirmed", False) and not (r["confirmed"] or r["alert"]): continue
                key = (i, r["target_id"]); al = r["alert"] or {}; st = (al.get("status"), al.get("decision"))
                prev = self.last.get(key)
                if prev is None or wall - prev[0] >= every or prev[1] != st:
                    due.append(r); self.last[key] = (wall, st)
            s.put(due)
        if len(self.last) > 10000: self.last = {k: v for k, v in self.last.items() if wall - v[0] < 600}
        return recs
    def status(self):
        return [dict(kind=next(k for k, c in KINDS.items() if isinstance(s, c)), **s.stats) for s, _ in self.sinks]
    def close(self):
        for s, _ in self.sinks: s.stop = True; s.close()
