"""SAPIENT output (BSI Flex 335 v2.0): mainship as a SAPIENT sensor node (an ASM) feeding a fusion node / C2 system.

    outputs:
      - kind: sapient
        host: 10.0.0.20          # the fusion node or Dstl SAPIENT middleware
        port: 5020               # its port for sensor nodes
        node_id: <uuid>          # optional: this node's UUID (default: made from the site name, stays the same)
        status_interval_s: 5     # heartbeat (StatusReport) interval

What it sends, over TCP, each message as a 4-byte little-endian length then a protobuf SapientMessage (the framing used by
Dstl's middleware and test harness):

    Registration     once per connection: a fixed EO camera node, detection only, that reports air vehicles
                     ('Air Vehicle' > 'UAV Rotary Wing' / 'UAV Fixed Wing'), lat/lon positions and ENU velocity
    StatusReport     every status_interval_s, with the site location
    DetectionReport  one per record: location (lat/lon/alt, when 2+ cameras fix it) or range-bearing (one camera),
                     velocity, confidence, classification, and the Remote ID serial when one is matched
    Alert            when a mainship alert opens (ACTIVE), an operator confirms (ACKNOWLEDGE) or dismisses it (REJECT),
                     or it ends (CLEAR); linked to the object's detection reports
    TaskAck          any Task is rejected: mainship only detects and reports, it never takes tasks

mainship is detect-only. Nothing here can steer, track with or act on anything; a person decides what an object is.
"""
import os, random, socket, struct, threading, time, uuid

from .outputs import Sink

ICD_VERSION = "BSI Flex 335 v2.0"
MODE = "Default"
ROTARY = {"quadcopter", "fpv_quad"}
FIXED = {"delta_owa", "fixed_wing_recon", "x_wing_loiter", "flying_wing"}
_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _pb():
    try:
        from .sapient_pb import (sapient_message_pb2 as sm, registration_pb2 as rg, detection_report_pb2 as dr, location_pb2 as lo,
                                 range_bearing_pb2 as rb, velocity_pb2 as ve, status_report_pb2 as sr, task_ack_pb2 as ta)
    except ImportError as e:
        raise RuntimeError("sapient output needs `pip install protobuf`") from e
    return sm, rg, dr, lo, rb, ve, sr, ta


def ulid(ts=None):
    """A ULID (26 characters, Crockford base32): 48-bit millisecond time + 80 random bits. SAPIENT uses them for report/object ids."""
    n = (int((time.time() if ts is None else ts) * 1000) << 80) | random.getrandbits(80)
    return "".join(_B32[(n >> (5 * i)) & 31] for i in range(25, -1, -1))


def node_uuid(site_name):
    """The node's UUID: the same every run for the same site, so the fusion node sees one sensor, not a new one per restart."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"mainship:{site_name or 'site'}"))


def frame(msg):
    b = msg.SerializeToString()
    return struct.pack("<I", len(b)) + b


def read_frames(buf):
    """Split received bytes into complete messages. Returns (list of payloads, leftover bytes)."""
    out = []
    while len(buf) >= 4:
        n = struct.unpack("<I", buf[:4])[0]
        if len(buf) < 4 + n: break
        out.append(buf[4:4 + n]); buf = buf[4 + n:]
    return out, buf


def _ts(field, t=None):
    field.FromNanoseconds(int((time.time() if t is None else t) * 1e9))


def message(node_id, t=None):
    sm = _pb()[0]
    m = sm.SapientMessage(node_id=node_id); _ts(m.timestamp, t)
    return m


def registration(node_id, name="mainship", interval_s=5.0, version=None):
    from . import __version__
    version = version or __version__
    sm, rg, dr, lo, rb, ve, *_ = _pb(); R = rg.Registration
    LL, WGS = lo.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M, lo.LOCATION_DATUM_WGS84_E
    m = message(node_id); r = m.registration
    r.node_definition.add(node_type=R.NODE_TYPE_CAMERA, node_sub_type=["Electro-optical camera network"])
    r.icd_version = ICD_VERSION; r.name = name; r.short_name = name[:16]
    r.capabilities.add(category="Detection", type="Detect only (no effectors, no tasking)", value="true")
    r.capabilities.add(category="Classification", type="Air Vehicle > UAV Rotary Wing / UAV Fixed Wing")
    sd = r.status_definition
    sd.status_interval.units = R.TIME_UNITS_SECONDS; sd.status_interval.value = float(interval_s)
    sd.location_definition.location_units = LL; sd.location_definition.location_datum = WGS
    md = r.mode_definition.add(mode_name=MODE, mode_type=R.MODE_TYPE_DEFAULT, mode_description="Continuous drone detection",
                               scan_type=R.SCAN_TYPE_FIXED, tracking_type=R.TRACKING_TYPE_TRACK)
    md.settle_time.units = R.TIME_UNITS_SECONDS; md.settle_time.value = 0.0
    md.maximum_latency.units = R.TIME_UNITS_SECONDS; md.maximum_latency.value = 1.0
    for geo in (True, False):                     # lat/lon positions (2+ cameras) and range-bearing (one camera)
        dd = md.detection_definition.add()
        if geo: dd.location_type.location_units = LL; dd.location_type.location_datum = WGS
        else: dd.location_type.range_bearing_units = rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M; dd.location_type.range_bearing_datum = rb.RANGE_BEARING_DATUM_TRUE
        cd = dd.detection_class_definition.add(confidence_definition=R.CONFIDENCE_DEFINITION_SINGLE_CLASS)
        c = cd.class_definition.add(type="Air Vehicle", units="probability")
        for s in ("UAV Rotary Wing", "UAV Fixed Wing"): c.sub_class.add(type=s, units="probability", level=1)
        vu = dd.velocity_type.enu_velocity_units; vu.east_north_rate_units = ve.SPEED_UNITS_MS; vu.up_rate_units = ve.SPEED_UNITS_MS
        dd.velocity_type.location_datum = WGS
    td = md.task; td.concurrent_tasks = 0                      # takes no tasks
    rd = td.region_definition; rd.region_type.append(R.REGION_TYPE_AREA_OF_INTEREST)
    a = rd.region_area.add(); a.location_units = LL; a.location_datum = WGS
    r.config_data.add(manufacturer="mainship (open source)", model="mainship", software_version=str(version))
    return m


def status_report(node_id, site=None, first=False, ok=True):
    sm, rg, dr, lo, rb, ve, sr, ta = _pb(); S = sr.StatusReport
    m = message(node_id); s = m.status_report
    s.report_id = ulid(); s.system = S.SYSTEM_OK if ok else S.SYSTEM_WARNING
    s.info = S.INFO_NEW if first else S.INFO_UNCHANGED; s.mode = MODE
    if site is not None:
        s.node_location.x = site.lon; s.node_location.y = site.lat; s.node_location.z = site.alt
        s.node_location.coordinate_system = lo.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M; s.node_location.datum = lo.LOCATION_DATUM_WGS84_E
    return m


def detection_report(node_id, r, object_id):
    """One SAPIENT DetectionReport for a mainship.detection/1 record, or None when it has neither a position nor a bearing."""
    sm, rg, dr, lo, rb, ve, sr, ta = _pb()
    p, b = r.get("position") or {}, r.get("bearings") or []
    if "lat" not in p and not b: return None
    m = message(node_id); d = m.detection_report
    d.report_id = ulid(); d.object_id = object_id
    if "lat" in p:
        L = d.location; L.x = p["lon"]; L.y = p["lat"]; L.z = p.get("alt_m", 0.0)
        L.coordinate_system = lo.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M; L.datum = lo.LOCATION_DATUM_WGS84_E
    else:          # one camera: a direction, no range. Measured from that camera, which is near the site centre (the node location).
        B = d.range_bearing; B.azimuth = b[0]["azimuth_deg"]; B.elevation = b[0]["elevation_deg"]
        B.coordinate_system = rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M; B.datum = rb.RANGE_BEARING_DATUM_TRUE
    conf = max([x.get("confidence", 0) for x in r.get("boxes") or []] + [r.get("type_confidence") or 0])
    d.detection_confidence = float(min(1.0, conf))
    if r.get("confirmed") or r.get("alert"):
        c = d.classification.add(type="Air Vehicle", confidence=float(r.get("type_confidence") or conf))
        sub = "UAV Rotary Wing" if r.get("type") in ROTARY else "UAV Fixed Wing" if r.get("type") in FIXED else None
        if sub: c.sub_class.add(type=sub, level=1, confidence=float(r.get("type_confidence") or conf))
    v = r.get("velocity")
    if v:
        d.enu_velocity.east_rate = v["east_ms"]; d.enu_velocity.north_rate = v["north_ms"]; d.enu_velocity.up_rate = v["up_ms"]
    a = r.get("alert") or {}
    if a.get("status") == "lost": d.state = "lost"
    rid = (r.get("remote_id") or {}).get("serial")
    if rid: d.id = str(rid)
    return m


ALERT_STATUS = {"open": 1, "confirm": 2, "dismiss": 3}          # ACTIVE, ACKNOWLEDGE (operator confirmed), REJECT (dismissed)


def alert_state(r):
    """SAPIENT AlertStatus for a record's mainship alert: active while open, acknowledged / rejected by an operator's
    decision, cleared once lost, auto-rejected, matched to a known aircraft or merged."""
    a = r.get("alert") or {}
    if not a: return None
    if a.get("status") != "open": return 5                                     # CLEAR: it is over
    return ALERT_STATUS.get(a.get("decision") or "open", 1)


def alert_message(node_id, r, alert_id, object_id):
    """A SAPIENT Alert for a record that has a mainship alert (None if it has none)."""
    sm, rg, dr, lo, rb, ve, sr, ta = _pb()
    from .sapient_pb import alert_pb2 as al, associated_detection_pb2 as ad
    st = alert_state(r)
    if st is None: return None
    m = message(node_id); a = m.alert; A = al.Alert
    a.alert_id = alert_id; a.status = st; a.alert_type = A.ALERT_TYPE_WARNING
    a.priority = A.DISCRETE_PRIORITY_HIGH if r.get("confirmed") else A.DISCRETE_PRIORITY_MEDIUM
    a.confidence = float(min(1.0, r.get("type_confidence") or 0))
    a.description = (f"Possible drone ({r.get('label') or r.get('type') or 'unknown type'}) seen by {', '.join(r.get('cameras', []))}. "
                     "Detect-only sensor: an operator decides what it is.")[:250]
    p, b = r.get("position") or {}, r.get("bearings") or []
    if "lat" in p:
        a.location.x = p["lon"]; a.location.y = p["lat"]; a.location.z = p.get("alt_m", 0.0)
        a.location.coordinate_system = lo.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M; a.location.datum = lo.LOCATION_DATUM_WGS84_E
    elif b:
        a.range_bearing.azimuth = b[0]["azimuth_deg"]; a.range_bearing.elevation = b[0]["elevation_deg"]
        a.range_bearing.coordinate_system = rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M; a.range_bearing.datum = rb.RANGE_BEARING_DATUM_TRUE
    d = a.associated_detection.add(node_id=node_id, object_id=object_id, association_type=ad.ASSOCIATION_RELATION_PARENT)
    _ts(d.timestamp)
    return m


def task_reject(node_id, task_id):
    *_, ta = _pb()
    m = message(node_id); a = m.task_ack
    a.task_id = task_id; a.task_status = ta.TaskAck.TASK_STATUS_REJECTED
    a.reason.append("mainship is a detect-only sensor and does not accept tasks")
    return m


def validate(msg, path=""):
    """Problems with a SAPIENT message against the mandatory / ULID / UUID marks in the BSI Flex 335 v2.0 proto files
    (the same rules Dstl's test harness checks first). Empty list = fine."""
    from .sapient_pb import proto_options_pb2 as po
    out = []
    for f in msg.DESCRIPTOR.fields:
        opts = f.GetOptions().Extensions[po.field_options] if f.GetOptions().HasExtension(po.field_options) else None
        name = f"{path}{f.name}"
        rep = f.label == f.LABEL_REPEATED if hasattr(f, "label") else f.is_repeated
        has = len(getattr(msg, f.name)) > 0 if rep else msg.HasField(f.name) if f.has_presence else True
        if opts and opts.is_mandatory and not has: out.append(f"{name} is mandatory")
        if not has: continue
        vals = list(getattr(msg, f.name)) if rep else [getattr(msg, f.name)]
        for i, v in enumerate(vals):
            if opts and opts.is_ulid and not (len(v) == 26 and all(ch in _B32 for ch in v)): out.append(f"{name} is not a ULID")
            if opts and opts.is_uuid:
                try: uuid.UUID(v)
                except ValueError: out.append(f"{name} is not a UUID")
            if f.message_type is not None and f.message_type.full_name != "google.protobuf.Timestamp":
                out += validate(v, f"{name}{'[%d]' % i if rep else ''}.")
            if f.enum_type is not None and v == 0 and opts and opts.is_mandatory: out.append(f"{name} is unspecified")
    for o in msg.DESCRIPTOR.oneofs:
        oo = o.GetOptions().Extensions[po.oneof_options] if o.GetOptions().HasExtension(po.oneof_options) else None
        if oo and oo.is_mandatory and msg.WhichOneof(o.name) is None: out.append(f"{path}{o.name}: one of its fields is mandatory")
    return out


class SapientSink(Sink):
    """Keeps a TCP connection to the fusion node: registers, sends heartbeats and detection reports, rejects tasks.
    While disconnected it retries every 5 s and drops records (they are live reports, not a log)."""
    def __init__(self, cfg, geo=None, site_name=None, connect=None):
        super().__init__(cfg)
        _pb()
        self.geo = geo; self.node_id = cfg.get("node_id") or node_uuid(site_name)
        self.addr = (cfg.get("host", "localhost"), int(cfg["port"]))
        self.interval = float(cfg.get("status_interval_s", 5)); self.name = cfg.get("name", f"mainship {site_name or ''}".strip())
        self._connect = connect or (lambda: socket.create_connection(self.addr, timeout=5))
        self.sock = None; self.objects = {}; self.next_status = 0.0; self.next_try = 0.0; self.first_status = True
        self.stats.update(connected=False, registered=None, tasks_rejected=0, alerts_sent=0, alert_acks=0)
        self.alert_ids = {}; self.alert_last = {}
        self.wlock = threading.Lock()

    def _send(self, m):
        with self.wlock: self.sock.sendall(frame(m))

    def _open(self):
        self.sock = self._connect(); self.sock.settimeout(5)
        self._send(registration(self.node_id, self.name, self.interval)); self.first_status = True; self.next_status = 0.0
        self.stats["connected"] = True; self.stats["registered"] = None
        threading.Thread(target=self._reader, args=(self.sock,), daemon=True).start()

    def _drop(self, e=None):
        if e is not None: self.stats["errors"] += 1; self.stats["last_error"] = f"{type(e).__name__}: {e}"[:200]
        try: self.sock.close()
        except Exception: pass
        self.sock = None; self.stats["connected"] = False; self.next_try = time.time() + 5

    def _reader(self, sock):
        sm = _pb()[0]; buf = b""
        sock.settimeout(1.0)
        while not self.stop and self.sock is sock:
            try: chunk = sock.recv(65536)
            except socket.timeout: continue
            except OSError: return
            if not chunk: return
            msgs, buf = read_frames(buf + chunk)
            for raw in msgs:
                m = sm.SapientMessage()
                try: m.ParseFromString(raw)
                except Exception: continue
                kind = m.WhichOneof("content")
                if kind == "registration_ack":
                    self.stats["registered"] = bool(m.registration_ack.acceptance)
                    if not m.registration_ack.acceptance:
                        self.stats["last_error"] = "registration rejected: " + "; ".join(m.registration_ack.ack_response_reason)[:180]
                elif kind == "alert_ack": self.stats["alert_acks"] += 1
                elif kind == "task":
                    try: self._send(task_reject(self.node_id, m.task.task_id)); self.stats["tasks_rejected"] += 1
                    except OSError: return

    def object_id(self, target_id):
        if target_id not in self.objects:
            if len(self.objects) > 5000: self.objects.clear()
            self.objects[target_id] = ulid()
        return self.objects[target_id]

    def send(self, recs):
        if self.sock is None: self.stats["dropped"] += len(recs); return
        for r in recs:
            oid = self.object_id(r["target_id"])
            m = detection_report(self.node_id, r, oid)
            if m is not None: self._send(m)
            a = r.get("alert")
            if a:                                               # one Alert per change of the alert's state, not per report
                st = alert_state(r)
                if self.alert_last.get(a["id"]) != st:
                    aid = self.alert_ids.setdefault(a["id"], ulid())
                    am = alert_message(self.node_id, r, aid, oid)
                    if am is not None: self._send(am); self.alert_last[a["id"]] = st; self.stats["alerts_sent"] += 1
        if len(self.alert_ids) > 5000: self.alert_ids.clear(); self.alert_last.clear()

    def run(self):
        import queue
        while not self.stop:
            now = time.time()
            if self.sock is None and now >= self.next_try:
                try: self._open()
                except Exception as e: self._drop(e)
            if self.sock is not None and now >= self.next_status:
                try: self._send(status_report(self.node_id, self.geo, self.first_status)); self.first_status = False
                except Exception as e: self._drop(e)
                self.next_status = now + self.interval
            try: recs = self.q.get(timeout=0.25)
            except queue.Empty: continue
            try: self.send(recs); self.stats["sent"] += len(recs) if self.sock is not None else 0
            except Exception as e: self._drop(e)

    def close(self):
        if self.sock is not None:
            try:
                m = status_report(self.node_id, self.geo); m.status_report.system = _pb()[6].StatusReport.SYSTEM_GOODBYE; self._send(m)
            except Exception: pass
            self._drop()
