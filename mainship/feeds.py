"""Outside information about what's in the sky, matched to what the cameras see.

Flight data (ADS-B):  known aircraft broadcast who and where they are. If a target sits where an aircraft says it is,
                      it's labelled "Known aircraft: <callsign>" and never alerts.
Remote ID:            legal drones broadcast serial + position + where the pilot is. A drone that broadcasts is labelled
                      with its serial and pilot location. A confirmed drone that broadcasts nothing is flagged SILENT.

Sources: a local receiver (dump1090/readsb `aircraft.json`; any Remote ID bridge POSTing JSON), OpenSky over the
internet, or a replay file (demo/tests). All positions are converted to site metres via mainship.geo.Site."""
import json, math, re, threading, time, urllib.request
import numpy as np

FT, KT = 0.3048, 0.514444

# ---------------- generic store: latest record per id, with timestamps ----------------
def plain(text, most=40):
    """An ID or callsign comes in over the radio from a stranger: letters, numbers and . _ : - only, never anything a web page could run."""
    return re.sub(r"[^A-Za-z0-9._:-]", "", str(text))[:most]

class Store:
    def __init__(self, max_age): self.max_age = max_age; self.items = {}; self.lock = threading.Lock(); self.last_msg = None
    def put(self, rec):
        with self.lock:
            if rec["id"] not in self.items and len(self.items) >= 500: self.items.pop(min(self.items, key=lambda k: self.items[k]["t"]))      # a flood of made-up IDs must not fill the memory
            self.items[rec["id"]] = rec; self.last_msg = rec["t"]
    def current(self, t):
        with self.lock: return [r for r in self.items.values() if 0 <= t - r["t"] <= self.max_age or (r["t"] > t and r["t"] - t < 1)]
    def alive(self, t, within=30.0):
        return self.last_msg is not None and t - self.last_msg <= within

def predict(rec, t):
    """Position extrapolated to time t using the record's ground velocity."""
    dt = max(0.0, t - rec["t"]); return np.array([rec["x"] + rec.get("vx", 0) * dt, rec["y"] + rec.get("vy", 0) * dt, rec["z"]])

# ---------------- matching ----------------
def match_point(p, recs, t, gate_xy, gate_z):
    best = None
    for r in recs:
        q = predict(r, t); dxy = math.hypot(*(q[:2] - p[:2])); dz = abs(q[2] - p[2])
        age = max(0.0, t - r["t"]); g = gate_xy + 30 * age
        if dxy <= g and dz <= gate_z + 15 * age:
            s = dxy / g + dz / (gate_z + 1e-9)
            if best is None or s < best[0]: best = (s, r, round(dxy), round(dz))
    return best

def match_ray(c, d, recs, t, max_deg):
    best = None
    for r in recs:
        v = predict(r, t) - np.asarray(c, float); n = np.linalg.norm(v)
        if n < 1: continue
        ang = math.degrees(math.acos(float(np.clip(v @ d / n, -1, 1))))
        if ang <= max_deg and (best is None or ang < best[0]): best = (ang, r)
    return best

def _cycle(feed, t):
    """Replay files restart with looping demo videos: `loop_period` (s) in the feed config."""
    per = feed.cfg.get("loop_period")
    if not per: return 0.0
    c = int(t // per)
    if c != feed.cycle: feed.cycle = c; feed.ri = 0; feed.store.items.clear()
    return c * per

# ---------------- flight data (ADS-B) ----------------
class FlightData:
    """kind: dump1090 (url or file path to aircraft.json) | opensky | replay (jsonl in site time)."""
    def __init__(self, cfg, site, clock):
        self.cfg, self.site, self.clock = cfg, site, clock; self.store = Store(cfg.get("max_age", 15.0))
        self.kind = cfg.get("kind", "dump1090"); self.error = None
        if self.kind == "replay": self.replay = [json.loads(l) for l in open(cfg["path"], encoding="utf-8") if l.strip()]; self.ri = 0; self.cycle = 0
        else: threading.Thread(target=self._poll, daemon=True).start()

    def _rec(self, t, hexid, flight, lat, lon, alt_m, gs_ms, track):
        x, y, z = self.site.to_xyz(lat, lon, alt_m); tr = math.radians(track or 0); gs = gs_ms or 0
        return dict(id=hexid, callsign=plain(flight or "") or plain(hexid).upper(), t=t, x=x, y=y, z=z, vx=gs * math.sin(tr), vy=gs * math.cos(tr), source=self.kind)

    def _fetch(self, url):
        if url.startswith(("http://", "https://")):
            with urllib.request.urlopen(url, timeout=5) as r: return json.loads(r.read())
        return json.load(open(url, encoding="utf-8"))

    def _poll(self):
        while True:
            try:
                t = self.clock()
                if self.kind == "dump1090":
                    for a in self._fetch(self.cfg["url"]).get("aircraft", []):
                        if "lat" not in a or "lon" not in a: continue
                        alt = a.get("alt_geom", a.get("alt_baro"))
                        if not isinstance(alt, (int, float)): continue
                        self.store.put(self._rec(t - a.get("seen_pos", 0), a["hex"], a.get("flight"), a["lat"], a["lon"], alt * FT, (a.get("gs") or 0) * KT, a.get("track")))
                elif self.kind == "opensky":
                    s = self.site; dlat, dlon = 0.5, 0.7
                    url = f"https://opensky-network.org/api/states/all?lamin={s.lat-dlat}&lomin={s.lon-dlon}&lamax={s.lat+dlat}&lomax={s.lon+dlon}"
                    for st in self._fetch(url).get("states") or []:
                        if st[5] is None or st[6] is None or st[8]: continue
                        alt = st[13] if st[13] is not None else st[7]
                        if alt is None: continue
                        self.store.put(self._rec(t, st[0], st[1], st[6], st[5], alt, st[9], st[10]))
                self.error = None
            except Exception as e: self.error = str(e)[:120]
            time.sleep(self.cfg.get("interval", 2.0))

    def current(self, t):
        if self.kind == "replay":
            base = _cycle(self, t)
            while self.ri < len(self.replay) and self.replay[self.ri]["t"] + base <= t:
                r = self.replay[self.ri]; self.store.put(self._rec(r["t"] + base, r["hex"], r.get("flight"), r["lat"], r["lon"], r["alt_m"], r.get("gs_ms"), r.get("track"))); self.ri += 1
        return self.store.current(t)

    def status(self, t): return dict(kind=self.kind, aircraft=len(self.store.current(t)), error=self.error)

# ---------------- Remote ID ----------------
KEYS = dict(id=("id", "serial", "basic_id", "uas_id", "mac"), lat=("lat", "latitude"), lon=("lon", "lng", "longitude"),
            alt=("alt", "alt_geo", "altitude", "geodetic_altitude"), speed=("speed", "speed_horizontal"), dir=("direction", "heading", "track"),
            op_lat=("operator_lat", "operator_latitude", "op_lat", "pilot_lat"), op_lon=("operator_lon", "operator_longitude", "op_lon", "pilot_lon"),
            ua_type=("ua_type", "type"))
def _get(m, k):
    for name in KEYS[k]:
        if m.get(name) not in (None, ""): return m[name]
    return None

class RemoteID:
    """Receives Remote ID messages (POST /api/remoteid from any receiver bridge, UDP JSON, or a replay file)."""
    def __init__(self, cfg, site, clock):
        self.cfg, self.site, self.clock = cfg, site, clock; self.store = Store(cfg.get("max_age", 6.0)); self.kind = cfg.get("kind", "http")
        if self.kind == "replay": self.replay = [json.loads(l) for l in open(cfg["path"], encoding="utf-8") if l.strip()]; self.ri = 0; self.cycle = 0
        if self.kind == "udp": threading.Thread(target=self._udp, args=(cfg.get("port", 4777),), daemon=True).start()

    def ingest(self, m, t=None):
        lat, lon, rid = _get(m, "lat"), _get(m, "lon"), _get(m, "id")
        try: rid, lat, lon, high, sp, dr = plain(rid or ""), float(lat), float(lon), float(_get(m, "alt") or self.site.alt), float(_get(m, "speed") or 0), math.radians(float(_get(m, "dir") or 0))
        except (TypeError, ValueError): return False
        if not rid or not all(map(math.isfinite, (lat, lon, high, sp, dr))) or abs(lat) > 90 or abs(lon) > 180: return False
        t = self.clock() if t is None else t
        x, y, z = self.site.to_xyz(lat, lon, high)
        rec = dict(id=str(rid), t=t, x=x, y=y, z=z, vx=sp * math.sin(dr), vy=sp * math.cos(dr), ua_type=plain(_get(m, "ua_type") or "") or None)
        ol, oo = _get(m, "op_lat"), _get(m, "op_lon")
        try: ol, oo = float(ol), float(oo)
        except (TypeError, ValueError): ol = oo = 0.0
        if (ol or oo) and math.isfinite(ol) and math.isfinite(oo) and abs(ol) <= 90 and abs(oo) <= 180:      # 0, 0 = the drone doesn't know where its pilot is
            ox, oy, _ = self.site.to_xyz(ol, oo); rec["operator"] = [round(ox), round(oy)]
        self.store.put(rec); return True

    def _udp(self, port):
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("0.0.0.0", port))
        while True:
            data, _ = s.recvfrom(65535)
            try:
                m = json.loads(data); [self.ingest(x) for x in (m if isinstance(m, list) else [m])]
            except Exception: pass

    def current(self, t):
        if self.kind == "replay":
            base = _cycle(self, t)
            while self.ri < len(self.replay) and self.replay[self.ri]["t"] + base <= t:
                r = self.replay[self.ri]; self.ingest(r, t=r["t"] + base); self.ri += 1
        return self.store.current(t)

    def status(self, t): return dict(kind=self.kind, drones=len(self.store.current(t)), receiving=self.store.alive(t))

# ---------------- apply to fused targets ----------------
SILENT_AFTER_S = 5.0     # a confirmed drone seen this long with no Remote ID while the receiver works → SILENT

def annotate(targets, t, cams, flights=None, rid=None):
    """Adds T.aircraft / T.remote_id / T.rid_state to each live target."""
    ac = flights.current(t) if flights else []; rd = rid.current(t) if rid else []
    rid_alive = bool(rid) and (rid.kind == "replay" or rid.store.alive(t, 60))
    for T in targets.values():
        if not hasattr(T, "current") or t - T.last_t > 0.01: continue
        T.aircraft = T.remote_id = None; T.plane_views = set()
        if all(k[0] in cams and not getattr(cams[k[0]], "placed", True) for k in T.current):
            T.rid_state = "camera not placed"; continue       # its bearings mean nothing: never match (and so silence) on them
        # Views that point straight at a plane we know of. Two lines of sight can cross by chance: a bird close to one camera and that plane behind it
        # in another make an "object" that is neither. Such a view may not vouch for a drone (alerts.py).
        if ac: T.plane_views = {k for k in T.current if k[0] in cams and k in getattr(T, "rays", {}) and match_ray(cams[k[0]].pos, T.rays[k], ac, t, 1.0)}
        if not T.bearing_only and T.hist:
            p = np.asarray(T.hist[-1][1])
            m = match_point(p, ac, t, gate_xy=300, gate_z=200) if ac else None
            if m: T.aircraft = dict(callsign=m[1]["callsign"], hex=m[1]["id"], off_m=m[2])
            elif ac:
                # Far away, two cameras' rays are almost parallel, so the triangulated range can be off by hundreds of
                # metres while each bearing is still good to a fraction of a degree. If EVERY camera ray points at the
                # same aircraft (within 1 deg) it is that aircraft. Found on the test range (birds_only): aircraft at
                # ~3.5 km triangulated 600 m off -> missed the 300 m gate -> alerted as an unknown object.
                hits = [match_ray(cams[k[0]].pos, T.rays[k], ac, t, 1.0) for k in T.current
                        if k[0] in cams and k in getattr(T, "rays", {})]
                if len(hits) >= 2 and all(hits) and len({h[1]["id"] for h in hits}) == 1:
                    T.aircraft = dict(callsign=hits[0][1]["callsign"], hex=hits[0][1]["id"], off_deg=round(max(h[0] for h in hits), 2))
            m = match_point(p, rd, t, gate_xy=60, gate_z=50) if rd else None
            if m: T.remote_id = dict(id=m[1]["id"], ua_type=m[1].get("ua_type"), operator=m[1].get("operator"), off_m=m[2])
        else:
            for k in T.current:
                cam = cams.get(k[0]); d = getattr(T, "rays", {}).get(k)
                if cam is None or d is None: continue
                m = match_ray(cam.pos, d, ac, t, 1.0) if ac else None
                if m: T.aircraft = dict(callsign=m[1]["callsign"], hex=m[1]["id"], off_deg=round(m[0], 2))
                m = match_ray(cam.pos, d, rd, t, 1.5) if rd else None
                if m: T.remote_id = dict(id=m[1]["id"], ua_type=m[1].get("ua_type"), operator=m[1].get("operator"), off_deg=round(m[0], 2))
        if T.remote_id: T.rid_seen = t; T.rid_state = "broadcasting"
        elif getattr(T, "rid_seen", None) and t - T.rid_seen < 10: T.rid_state = "broadcasting"
        elif not rid_alive: T.rid_state = "no receiver"
        else:
            T.rid_first_missing = getattr(T, "rid_first_missing", None) or t
            T.rid_state = "silent" if t - T.rid_first_missing >= SILENT_AFTER_S else "checking"
    return ac, rd
