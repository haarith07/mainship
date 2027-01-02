"""Milestone XProtect and SAPIENT (BSI Flex 335 v2.0) outputs."""
import json, socket, struct, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import pytest
from mainship.geo import Site
from mainship.outputs import Outputs, MilestoneSink, milestone_xml, records, check_cfg

pytest.importorskip("google.protobuf")
from mainship import sapient as S                                   # noqa: E402
from mainship.sapient_pb import sapient_message_pb2 as sm           # noqa: E402

SITE = Site(42.06, 24.9, 160)
XSD = Path(__file__).parent / "fixtures" / "milestone_AnalyticsEvent.xsd"
BOX = dict(camera="north", left=0.41, top=0.30, right=0.43, bottom=0.315, confidence=0.94)


def target(tid=7, kin=True, alert=None, typ="quadcopter", confirmed=True):
    x = dict(id=tid, live=True, cameras=["north", "east"], label="Quadcopter", boxes=[BOX, dict(BOX, camera="east")],
             verdict=dict(type=typ, type_conf=0.83, confirmed=confirmed, rejected=False, known_aircraft=None))
    if kin: x["kin"] = dict(pos=[300.0, 400.0, 80.0], vel=[3.0, 4.0, 0.0], speed_kmh=18, heading=37, dist=500, alt=80)
    else: x["rays"] = [dict(cam="north", pos=[0, 120], az=31.2, el=4.5)]
    if alert: x["alert"] = alert
    return x


def state(*ts): return dict(t=12.5, site=dict(name="Test site"), targets=list(ts))


OPEN = dict(id=3, status="open", decision=None)

# ---------- Milestone XProtect ----------

def test_milestone_xml_matches_milestones_schema():
    etree = pytest.importorskip("lxml.etree")
    xsd = etree.XMLSchema(etree.parse(str(XSD)))
    [r] = records(state(target(alert=OPEN)), SITE)
    for src in ("10.0.0.5", "10.0.0.5:8080,1", {"guid": "068680AB-5350-4AC7-A47E-652300B16252"}):
        doc = etree.fromstring(milestone_xml(r, src, camera="north").encode())
        assert xsd.validate(doc), xsd.error_log
    ns = {"m": "urn:milestone-systems"}
    doc = etree.fromstring(milestone_xml(r, "10.0.0.5", "Drone alert", camera="north").encode())
    assert doc.findtext("m:EventHeader/m:Message", namespaces=ns) == "Drone alert"
    assert doc.findtext("m:EventHeader/m:Source/m:Name", namespaces=ns) == "10.0.0.5"
    assert len(doc.findall("m:ObjectList/m:Object", ns)) == 1                    # only that camera's box
    assert doc.findtext("m:ObjectList/m:Object/m:BoundingBox/m:Left", namespaces=ns) == "0.41"


class _Rec(BaseHTTPRequestHandler):
    got = []; reply = b""
    def do_POST(self):
        _Rec.got.append((self.path, self.headers["Content-Type"], self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200); self.send_header("Content-Length", str(len(_Rec.reply))); self.end_headers(); self.wfile.write(_Rec.reply)
    def log_message(self, *a): pass


def test_milestone_sends_once_per_alert_and_camera():
    srv = HTTPServer(("127.0.0.1", 0), _Rec); threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Rec.got = []; _Rec.reply = b""
    s = MilestoneSink(dict(host="127.0.0.1", port=srv.server_port, cameras={"north": "10.0.0.5", "east": "10.0.0.6"}))
    [r] = records(state(target(alert=OPEN)), SITE)
    [plain] = records(state(target()), SITE)
    s.send([plain]); assert _Rec.got == []                                     # no alert, no event
    s.send([r]); s.send([r])                                                    # repeats are not re-sent
    assert len(_Rec.got) == 2 and all(p == "/" and ct == "text/xml" for p, ct, _ in _Rec.got)
    assert b"<Name>10.0.0.5</Name>" in _Rec.got[0][2] and b"<Name>10.0.0.6</Name>" in _Rec.got[1][2]
    _Rec.reply = b"Warning: Device not known"
    [r2] = records(state(target(8, alert=dict(OPEN, id=4))), SITE)
    with pytest.raises(RuntimeError, match="doesn't know the camera '10.0.0.5'"): s.send([r2])
    [r3] = records(state(target(9, alert=dict(OPEN, id=5, decision="dismiss"))), SITE)
    n = len(_Rec.got); s.send([r3]); assert len(_Rec.got) == n                 # dismissed by an operator: nothing to alarm
    srv.shutdown()


def test_milestone_keeps_an_alert_xprotect_could_not_place():
    """XProtect says 200 OK with a warning when no alarm can come of an event. It must not count as delivered (found 2 Jan 2027)."""
    srv = HTTPServer(("127.0.0.1", 0), _Rec); threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Rec.got = []; _Rec.reply = b"Warning: Event message not known"
    s = MilestoneSink(dict(host="127.0.0.1", port=srv.server_port, cameras={"north": "10.0.0.5", "east": "10.0.0.6"})); s.RETRY_S = 1.0; s.WAIT_S = (0.2, 0.2); s.wait = 0.2
    until = lambda f: next((True for _ in range(100) if f() or time.sleep(0.05)), False)
    s.start(); [r] = records(state(target(alert=OPEN)), SITE)
    s.put([r]); assert until(lambda: s.stats.get("waiting") == 1)
    assert "no analytics event named 'mainship drone alert'" in s.stats["last_error"] and s.stats["events"] == 0
    for _ in range(5): s.put([r]); time.sleep(0.02)
    assert len(_Rec.got) == 2                                                  # one per camera: not again with every look, XProtect logs each one
    _Rec.reply = b""                                                           # somebody adds the event in the Management Client
    assert until(lambda: s.stats["events"] == 2 and s.stats.get("waiting") == 0) and s.stats["last_error"] is None
    s.put([r]); time.sleep(0.3); assert len(_Rec.got) == 4                     # and then it is over
    s.stop = True; srv.shutdown()


def test_milestone_unmapped_camera_is_reported_not_sent():
    s = MilestoneSink(dict(host="127.0.0.1", port=1, cameras={}), conn=lambda: pytest.fail("must not connect"))
    [r] = records(state(target(alert=OPEN)), SITE)
    s.send([r]); assert "not in the milestone output's `cameras` map" in s.stats["last_error"]


def test_check_cfg_new_kinds():
    assert check_cfg(dict(kind="milestone")) == ["milestone output needs `host`"]
    assert check_cfg(dict(kind="sapient", host="h")) == ["sapient output needs `port`"]
    assert check_cfg(dict(kind="sapient", host="h", port=5020)) == []

# ---------- SAPIENT ----------

def test_ulid_and_node_id():
    u = S.ulid(0); assert len(u) == 26 and u.startswith("0000000000")
    a, b = S.ulid(), S.ulid(); assert a != b and a[:8] == b[:8]
    assert S.node_uuid("Test site") == S.node_uuid("Test site") != S.node_uuid("Other")


def test_messages_pass_the_mandatory_field_rules():
    n = S.node_uuid("Test site")
    for m in (S.registration(n), S.status_report(n, SITE, first=True), S.task_reject(n, S.ulid())):
        assert S.validate(m) == [], m.WhichOneof("content")
    assert m.task_ack.task_status == m.task_ack.TASK_STATUS_REJECTED
    r = S.registration(n).registration
    assert r.icd_version == "BSI Flex 335 v2.0" and r.mode_definition[0].task.concurrent_tasks == 0
    bad = sm.SapientMessage(node_id="not-a-uuid"); bad.detection_report.report_id = "x"
    errs = S.validate(bad)
    assert "timestamp is mandatory" in errs and "node_id is not a UUID" in errs and "detection_report.report_id is not a ULID" in errs
    assert any("location_oneof" in e for e in errs)


def test_detection_report_mapping():
    n = S.node_uuid("Test site")
    [r] = records(state(target(alert=OPEN)), SITE)
    d = S.detection_report(n, r, S.ulid()).detection_report
    assert abs(d.location.y - r["position"]["lat"]) < 1e-9 and abs(d.location.x - r["position"]["lon"]) < 1e-9   # x = lon, y = lat
    assert d.location.coordinate_system == 1 and d.location.datum == 1 and d.location.z == r["position"]["alt_m"]
    assert abs(d.detection_confidence - 0.94) < 1e-6 and d.enu_velocity.north_rate == 4.0
    assert d.classification[0].type == "Air Vehicle" and d.classification[0].sub_class[0].type == "UAV Rotary Wing"
    [r] = records(state(target(kin=False, typ="delta_owa")), SITE)
    m = S.detection_report(n, r, S.ulid()); d = m.detection_report
    assert S.validate(m) == [] and d.WhichOneof("location_oneof") == "range_bearing"
    assert abs(d.range_bearing.azimuth - 31.2) < 1e-9 and d.range_bearing.datum == 1
    assert d.classification[0].sub_class[0].type == "UAV Fixed Wing"
    [r] = records(state(target(kin=False, confirmed=False)), SITE)
    assert len(S.detection_report(n, r, S.ulid()).detection_report.classification) == 0     # unconfirmed: no class claimed
    r = dict(r, bearings=None); assert S.detection_report(n, r, S.ulid()) is None


class FakeFusionNode:
    """Accepts one SAPIENT connection, acks the registration, sends one task, and keeps every message it gets."""
    def __init__(self):
        self.srv = socket.socket(); self.srv.bind(("127.0.0.1", 0)); self.srv.listen(1); self.port = self.srv.getsockname()[1]
        self.msgs = []; threading.Thread(target=self.run, daemon=True).start()
    def run(self):
        c, _ = self.srv.accept(); buf = b""; c.settimeout(5); tasked = False
        while True:
            try: chunk = c.recv(65536)
            except OSError: return
            if not chunk: return
            frames, buf = S.read_frames(buf + chunk)
            for raw in frames:
                m = sm.SapientMessage(); m.ParseFromString(raw); self.msgs.append(m)
                if m.WhichOneof("content") == "registration" and not tasked:
                    ack = S.message("00000000-0000-0000-0000-000000000001"); ack.registration_ack.acceptance = True
                    t = S.message("00000000-0000-0000-0000-000000000001"); t.task.task_id = S.ulid(); t.task.control = 1
                    c.sendall(S.frame(ack) + S.frame(t)); tasked = True
    def kinds(self): return [m.WhichOneof("content") for m in self.msgs]


def test_sapient_session_end_to_end():
    fn = FakeFusionNode()
    out = Outputs([dict(kind="sapient", host="127.0.0.1", port=fn.port, status_interval_s=0.3)], SITE, site_name="Test site")
    sink = out.sinks[0][0]
    for i in range(40):
        if sink.stats["registered"]: break
        time.sleep(0.05)
    out.publish(state(target(alert=OPEN), target(9, confirmed=False)), wall=100)    # unconfirmed one is not sent by default
    for i in range(40):
        if "detection_report" in fn.kinds() and sink.stats["tasks_rejected"]: break
        time.sleep(0.05)
    time.sleep(0.4)
    k = fn.kinds()
    assert k[0] == "registration" and "status_report" in k and k.count("detection_report") == 1 and "task_ack" in k
    assert sink.stats["registered"] is True and sink.stats["connected"] and sink.stats["errors"] == 0
    assert all(S.validate(m) == [] for m in fn.msgs)
    assert {m.node_id for m in fn.msgs} == {S.node_uuid("Test site")}
    dr = next(m for m in fn.msgs if m.WhichOneof("content") == "detection_report").detection_report
    out.publish(state(target(alert=OPEN)), wall=102)
    for i in range(40):
        if fn.kinds().count("detection_report") == 2: break
        time.sleep(0.05)
    drs = [m.detection_report for m in fn.msgs if m.WhichOneof("content") == "detection_report"]
    assert len(drs) == 2 and drs[1].object_id == dr.object_id and drs[1].report_id != dr.report_id   # same object, new report
    out.close()
    assert [s["kind"] for s in out.status()] == ["sapient"]


def test_sapient_down_never_blocks():
    out = Outputs([dict(kind="sapient", host="127.0.0.1", port=1)], SITE, site_name="x")
    t0 = time.time(); out.publish(state(target(alert=OPEN)), wall=1); assert time.time() - t0 < 0.1
    for _ in range(80):                                            # Windows takes 2 s to refuse a connection
        st = out.status()[0]
        if st["errors"]: break
        time.sleep(0.05)
    assert st["connected"] is False and st["errors"] >= 1
    out.close()


def test_frame_round_trip():
    m = S.status_report(S.node_uuid("x"), SITE)
    b = S.frame(m); assert struct.unpack("<I", b[:4])[0] == len(b) - 4
    frames, rest = S.read_frames(b + b + b[:3]); assert len(frames) == 2 and rest == b[:3]

# ---------- ONVIF metadata over RTSP ----------
import hashlib, xml.etree.ElementTree as ET                          # noqa: E402
from mainship.onvif import OnvifSink, frame_xml, rtp_packets, sdp   # noqa: E402

TT = "{http://www.onvif.org/ver10/schema}"


def test_onvif_frame_coordinates_and_class():
    [r] = records(state(target(alert=OPEN)), SITE)
    doc = ET.fromstring(frame_xml([r], "north", 0))
    f = doc.find(f"{TT}VideoAnalytics/{TT}Frame"); assert f.get("Source") == "north" and f.get("UtcTime").startswith("1970")
    o = f.find(f"{TT}Object"); assert o.get("ObjectId") == "7"
    bb = o.find(f"{TT}Appearance/{TT}Shape/{TT}BoundingBox").attrib
    assert float(bb["left"]) == pytest.approx(-0.18) and float(bb["right"]) == pytest.approx(-0.14)
    assert float(bb["top"]) == pytest.approx(0.4) and float(bb["bottom"]) == pytest.approx(0.37)   # y up: top > bottom
    assert o.find(f"{TT}Appearance/{TT}Class/{TT}Type").text == "Drone"
    assert float(o.find(f"{TT}Appearance/{TT}GeoLocation").get("lat")) == pytest.approx(r["position"]["lat"])
    [u] = records(state(target(confirmed=False)), SITE)
    assert ET.fromstring(frame_xml([u], "north")).find(f".//{TT}Class") is None             # not judged a drone: no class
    assert ET.fromstring(frame_xml([r], "west")).find(f".//{TT}Object") is None              # another camera: empty frame


def test_onvif_rtp_split_and_marker():
    xml = "<x>" + "a" * 3000 + "</x>"
    pk, nxt = rtp_packets(xml, 65535, 1234, 99)
    assert len(pk) == 3 and nxt == 65538
    assert [p[1] & 0x80 for p in pk] == [0, 0, 0x80] and all(p[1] & 0x7F == 107 for p in pk)
    assert struct.unpack("!H", pk[1][2:4])[0] == 0 and b"".join(p[12:] for p in pk) == xml.encode()
    assert "vnd.onvif.metadata/90000" in sdp("north")


def _rtsp(sock, method, url, cseq, extra=""):
    sock.sendall(f"{method} {url} RTSP/1.0\r\nCSeq: {cseq}\r\n{extra}\r\n".encode())
    buf = b""
    while b"\r\n\r\n" not in buf: buf += sock.recv(4096)
    head, rest = buf.split(b"\r\n\r\n", 1)
    h = dict(l.split(": ", 1) for l in head.decode().split("\r\n")[1:])
    n = int(h.get("Content-Length", 0))
    while len(rest) < n: rest += sock.recv(4096)
    return head.decode().split("\r\n")[0], h, rest[:n].decode(), rest[n:]


def test_onvif_rtsp_session_with_digest_login():
    sink = OnvifSink(dict(port=0, username="vms", password="pw-123", bind="127.0.0.1", services=False), cameras=["north", "east"]); sink.start()
    url = f"rtsp://127.0.0.1:{sink.port}/mainship/north"
    c = socket.create_connection(("127.0.0.1", sink.port), timeout=5)
    line, h, _, _ = _rtsp(c, "DESCRIBE", url, 1)
    assert "401" in line and 'nonce="' in h["WWW-Authenticate"]
    nonce = h["WWW-Authenticate"].split('nonce="')[1].split('"')[0]
    def auth(m, u, pw="pw-123"):
        md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
        resp = md5(f"{md5('vms:mainship:' + pw)}:{nonce}:{md5(m + ':' + u)}")
        return f'Authorization: Digest username="vms", realm="mainship", nonce="{nonce}", uri="{u}", response="{resp}"\r\n'
    assert "401" in _rtsp(c, "DESCRIBE", url, 2, auth("DESCRIBE", url, "wrong"))[0]
    line, h, body, _ = _rtsp(c, "DESCRIBE", url, 3, auth("DESCRIBE", url))
    assert "200" in line and "vnd.onvif.metadata" in body
    assert "404" in _rtsp(c, "DESCRIBE", url.replace("north", "nope"), 4, auth("DESCRIBE", url.replace("north", "nope")))[0]
    line, h, _, _ = _rtsp(c, "SETUP", url + "/track1", 5, auth("SETUP", url + "/track1") + "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n")
    assert "200" in line and "interleaved=0-1" in h["Transport"]
    sid = h["Session"].split(";")[0]
    line, _, _, rest = _rtsp(c, "PLAY", url, 6, auth("PLAY", url) + f"Session: {sid}\r\n")
    assert "200" in line
    [r] = records(state(target(alert=OPEN)), SITE)
    for _ in range(3): sink.put([r]); time.sleep(0.15)
    buf = rest; docs = []; t0 = time.time(); cur = b""
    while len(docs) < 2 and time.time() - t0 < 5:
        while len(buf) < 4 or len(buf) < 4 + struct.unpack("!H", buf[2:4])[0]: buf += c.recv(65536)
        assert buf[0:1] == b"$" and buf[1] == 0
        n = struct.unpack("!H", buf[2:4])[0]; pkt = buf[4:4 + n]; buf = buf[4 + n:]
        cur += pkt[12:]
        if pkt[1] & 0x80: docs.append(cur); cur = b""
    assert len(docs) >= 2
    o = ET.fromstring(docs[0]).find(f".//{TT}Object"); assert o.get("ObjectId") == "7"
    assert sink.stats["clients"] == 1 and sink.stats["frames"] >= 2
    c.close(); sink.close()


def test_outputs_feed_onvif_every_cycle():
    out = Outputs([dict(kind="onvif", port=0, bind="127.0.0.1", services=False, allow_no_login=True)], SITE, cameras=["north"])
    s = out.sinks[0][0]; got = []; s.send = lambda recs: got.append(recs)
    for w in (1.0, 1.1, 1.2): out.publish(state(target()), wall=w)                  # no rate limit for video metadata
    out.publish(state(), wall=1.3)                                                     # and empty frames too
    for _ in range(40):
        if len(got) == 4: break
        time.sleep(0.05)
    assert [len(g) for g in got] == [1, 1, 1, 0]
    out.close()

# ---------- ONVIF device / Media2 services ----------
import base64, os, urllib.request                                      # noqa: E402
from datetime import datetime, timezone                                 # noqa: E402
from mainship.onvif_services import S12, TDS, TR2, WSSE, WSU          # noqa: E402


def soap(url, op_xml, user="vms", pw="pw-123456"):
    sec = ""
    if user:
        n = os.urandom(16); c = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        dg = base64.b64encode(hashlib.sha1(n + c.encode() + pw.encode()).digest()).decode()
        sec = (f'<wsse:Security xmlns:wsse="{WSSE}" xmlns:wsu="{WSU}"><wsse:UsernameToken><wsse:Username>{user}</wsse:Username>'
               f'<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{dg}</wsse:Password>'
               f'<wsse:Nonce>{base64.b64encode(n).decode()}</wsse:Nonce><wsu:Created>{c}</wsu:Created></wsse:UsernameToken></wsse:Security>')
    body = f'<s:Envelope xmlns:s="{S12}" xmlns:tds="{TDS}" xmlns:tr2="{TR2}"><s:Header>{sec}</s:Header><s:Body>{op_xml}</s:Body></s:Envelope>'
    req = urllib.request.Request(url, body.encode(), {"Content-Type": "application/soap+xml"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r: return r.status, ET.fromstring(r.read())
    except urllib.error.HTTPError as e: return e.code, ET.fromstring(e.read())


def test_onvif_device_and_media2_services():
    sink = OnvifSink(dict(port=0, http_port=0, bind="127.0.0.1", advertise_host="127.0.0.1", discovery=False,
                          username="vms", password="pw-123456"), cameras=["north", "east"], site_name="Test site")
    dev, med = sink.services.xaddr("device_service"), sink.services.xaddr("media2_service")
    TDSn, TR2n, TTn = "{%s}" % TDS, "{%s}" % TR2, TT
    code, r = soap(dev, "<tds:GetSystemDateAndTime/>", user=None); assert code == 200        # allowed without login
    code, r = soap(dev, "<tds:GetDeviceInformation/>", user=None); assert code == 400 and "NotAuthorized" in ET.tostring(r).decode()
    code, r = soap(dev, "<tds:GetDeviceInformation/>", pw="wrong"); assert code == 400
    code, r = soap(dev, "<tds:GetDeviceInformation/>"); assert code == 200 and r.find(f".//{TDSn}Model").text == "mainship"
    code, r = soap(dev, "<tds:GetServices><tds:IncludeCapability>false</tds:IncludeCapability></tds:GetServices>")
    assert [s.findtext(f"{TDSn}Namespace") for s in r.iter(f"{TDSn}Service")] == [TDS, TR2, "http://www.onvif.org/ver10/events/wsdl", "http://www.onvif.org/ver20/analytics/wsdl"]
    code, r = soap(dev, "<tds:GetScopes/>"); assert "onvif://www.onvif.org/Profile/M" in [x.text for x in r.iter(f"{TTn}ScopeItem")]
    code, r = soap(med, "<tr2:GetProfiles><tr2:Type>All</tr2:Type></tr2:GetProfiles>")
    assert [p.get("token") for p in r.iter(f"{TR2n}Profiles")] == ["mainship_north", "mainship_east"]
    code, r = soap(med, "<tr2:GetStreamUri><tr2:Protocol>RtspUnicast</tr2:Protocol><tr2:ProfileToken>mainship_east</tr2:ProfileToken></tr2:GetStreamUri>")
    assert r.find(f".//{TR2n}Uri").text == f"rtsp://127.0.0.1:{sink.port}/mainship/east"
    code, r = soap(med, "<tr2:GetStreamUri><tr2:Protocol>RtspUnicast</tr2:Protocol><tr2:ProfileToken>x</tr2:ProfileToken></tr2:GetStreamUri>")
    assert code == 400 and "NoProfile" in ET.tostring(r).decode()
    code, r = soap(dev, '<tds:SetSystemFactoryDefault><tds:FactoryDefault>Hard</tds:FactoryDefault></tds:SetSystemFactoryDefault>')
    assert code == 400 and "ActionNotSupported" in ET.tostring(r).decode()               # nothing can be changed
    sink.close()


def test_ws_discovery_probe_match():
    from mainship.onvif_services import OnvifServices
    s = OnvifServices(dict(http_port=0, bind="127.0.0.1", advertise_host="10.0.0.9", discovery=False), ["north"], 8554, "Test site")
    probe = lambda types: (f'<s:Envelope xmlns:s="{S12}" xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
                           f'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
                           f'<s:Header><a:MessageID>uuid:abc</a:MessageID></s:Header><s:Body><d:Probe>{types}</d:Probe></s:Body></s:Envelope>').encode()
    m = s.probe_match(probe("<d:Types>dn:NetworkVideoTransmitter</d:Types>"))
    assert m and "<a:RelatesTo>uuid:abc</a:RelatesTo>" in m and f"http://10.0.0.9:{s.http_port}/onvif/device_service" in m
    assert "Profile/M" in m and s.probe_match(probe("")) is not None
    assert s.probe_match(probe("<d:Types>dn:Printer</d:Types>")) is None and s.probe_match(b"junk") is None
    s.close()


def test_onvif_alert_events_pullpoint():
    sink = OnvifSink(dict(port=0, http_port=0, bind="127.0.0.1", advertise_host="127.0.0.1", discovery=False,
                          username="vms", password="pw-123456"), cameras=["north", "east"], site_name="T")
    ev_url = sink.services.xaddr("event_service")
    TEVn, WSNTn = "{http://www.onvif.org/ver10/events/wsdl}", "{http://docs.oasis-open.org/wsn/b-2}"
    rec = lambda status, decision=None: dict(target_id=7, cameras=["north", "east"], type="quadcopter", type_confidence=0.9,
                                             confirmed=True, boxes=[], position=None, alert=dict(id=3, status=status, decision=decision))
    tev = 'xmlns:tev="http://www.onvif.org/ver10/events/wsdl"'
    sink.send([rec("open")])                                                 # already open when the VMS subscribes
    code, r = soap(ev_url, f"<tev:CreatePullPointSubscription {tev}><tev:InitialTerminationTime>PT30S</tev:InitialTerminationTime></tev:CreatePullPointSubscription>")
    assert code == 200
    addr = r.find(f".//{{http://www.w3.org/2005/08/addressing}}Address").text
    pull = f"<tev:PullMessages {tev}><tev:Timeout>PT1S</tev:Timeout><tev:MessageLimit>10</tev:MessageLimit></tev:PullMessages>"
    def msgs(r):
        out = []
        for n in r.iter(f"{WSNTn}NotificationMessage"):
            m = n.find(f".//{TT}Message"); d = {i.get("Name"): i.get("Value") for i in m.iter(f"{TT}SimpleItem")}
            out.append((n.findtext(f"{WSNTn}Topic"), m.get("PropertyOperation"), d["VideoSource"], d["State"]))
        return out
    got = msgs(soap(addr, pull)[1])
    assert sorted(got) == [("tns1:RuleEngine/mainship/DroneAlert", "Initialized", c, "true") for c in ("east", "north")]
    sink.send([rec("open")]); assert msgs(soap(addr, pull)[1]) == []                    # no change, no event
    sink.send([rec("open", "dismiss")])                                               # operator dismissed it
    assert sorted(m[2:] for m in msgs(soap(addr, pull)[1])) == [("east", "false"), ("north", "false")]
    doc = ET.fromstring(frame_xml([], "north", events=[dict(alert=3, camera="north", state=True, target=7, t=0)]))
    assert doc.find(f"{TT}Event/{WSNTn}NotificationMessage") is not None                # also in the metadata stream
    code, r = soap(addr, '<wsnt:Unsubscribe xmlns:wsnt="http://docs.oasis-open.org/wsn/b-2"/>'); assert code == 200
    code, r = soap(addr, pull); assert code == 400 and "ResourceUnknownFault" in ET.tostring(r).decode()
    code, r = soap(ev_url, f"<tev:GetEventProperties {tev}/>"); assert code == 200 and b"DroneAlert" in ET.tostring(r)
    sink.close()


def test_onvif_events_do_not_flicker():
    sink = OnvifSink(dict(port=0, bind="127.0.0.1", services=False, event_hold_s=3, allow_no_login=True), cameras=["north", "east"])
    rec = lambda cams, status="open": dict(target_id=7, cameras=cams, type="quadcopter", type_confidence=0.9, alert=dict(id=3, status=status))
    assert len(sink.alert_events([rec(["north", "east"])], now=0)) == 2
    assert sink.alert_events([rec(["north"])], now=1) == []                     # east dropped out for a moment
    assert sink.alert_events([rec(["north", "east"])], now=1.5) == []           # and is back: no off/on
    assert sink.alert_events([rec(["north"])], now=2) == []
    [e] = sink.alert_events([rec(["north"])], now=5.1); assert (e["camera"], e["state"]) == ("east", False)   # gone 3 s+
    [e] = sink.alert_events([rec(["north"], "lost")], now=5.2); assert (e["camera"], e["state"]) == ("north", False)  # closed: at once
    sink.close()


def test_onvif_analytics_service_read_only():
    sink = OnvifSink(dict(port=0, http_port=0, bind="127.0.0.1", advertise_host="127.0.0.1", discovery=False,
                          username="vms", password="pw-123456"), cameras=["north"], site_name="T")
    an, med = sink.services.xaddr("analytics_service"), sink.services.xaddr("media2_service")
    tan = 'xmlns:tan="http://www.onvif.org/ver20/analytics/wsdl"'
    TANn = "{http://www.onvif.org/ver20/analytics/wsdl}"
    q = lambda op: soap(an, f"<tan:{op} {tan}><tan:ConfigurationToken>analytics_north</tan:ConfigurationToken></tan:{op}>")
    code, r = q("GetRules"); assert code == 200 and r.find(f".//{TANn}Rule").get("Name") == "DroneAlert"
    code, r = q("GetAnalyticsModules"); assert r.find(f".//{TANn}AnalyticsModule").get("Type") == "ms:DroneDetector"
    code, r = q("GetSupportedRules"); assert r.findtext(f".//{TT}ParentTopic") == "tns1:RuleEngine/mainship/DroneAlert"
    code, r = soap(an, f"<tan:GetSupportedMetadata {tan}/>"); assert r.find(f".//{TANn}SampleFrame/{TT}Object") is not None
    code, r = soap(an, f"<tan:GetRules {tan}><tan:ConfigurationToken>nope</tan:ConfigurationToken></tan:GetRules>"); assert code == 400
    code, r = soap(an, f'<tan:CreateRules {tan}><tan:ConfigurationToken>analytics_north</tan:ConfigurationToken></tan:CreateRules>')
    assert code == 400 and "ActionNotSupported" in ET.tostring(r).decode()
    code, r = soap(med, "<tr2:GetProfiles/>")
    assert r.find(f".//{{{TR2}}}Configurations/{{{TR2}}}Analytics").get("token") == "analytics_north"
    sink.close()


def test_sapient_alert_lifecycle():
    n = S.node_uuid("Test site")
    sink = S.SapientSink(dict(host="x", port=1), SITE, "Test site", connect=lambda: None)
    sent = []; sink.sock = object(); sink._send = sent.append
    def rec(status, decision=None):
        [r] = records(state(target(alert=dict(id=3, status=status, decision=decision))), SITE); return r
    for r in (rec("open"), rec("open"), rec("open", "confirm"), rec("lost", "confirm"), rec("lost", "confirm")): sink.send([r])
    alerts = [m.alert for m in sent if m.WhichOneof("content") == "alert"]
    assert [a.status for a in alerts] == [1, 2, 5]                 # ACTIVE, ACKNOWLEDGE, CLEAR; no repeats
    assert len({a.alert_id for a in alerts}) == 1 and all(S.validate(m) == [] for m in sent)
    dr = next(m.detection_report for m in sent if m.WhichOneof("content") == "detection_report")
    assert alerts[0].associated_detection[0].object_id == dr.object_id and alerts[0].location.y == dr.location.y
    [r] = records(state(target(4, alert=dict(id=9, status="open"))), SITE); sink.send([r])
    [r] = records(state(target(4, alert=dict(id=9, status="lost"))), SITE); sink.send([r])
    assert [m.alert.status for m in sent if m.WhichOneof("content") == "alert"][-2:] == [1, 5]   # ACTIVE, CLEAR


def test_onvif_needs_a_login_and_rejects_replays():
    with pytest.raises(ValueError): OnvifSink(dict(port=0, bind="127.0.0.1", services=False), cameras=["north"])
    assert check_cfg(dict(kind="onvif")) == ["onvif output needs `username`", "onvif output needs `password`"]
    assert check_cfg(dict(kind="onvif", allow_no_login=True)) == []
    sink = OnvifSink(dict(port=0, http_port=0, bind="127.0.0.1", advertise_host="127.0.0.1", discovery=False,
                          username="vms", password="pw-123456"), cameras=["north"], site_name="T")
    url = sink.services.xaddr("device_service")
    n = os.urandom(16); c = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    dg = base64.b64encode(hashlib.sha1(n + c.encode() + b"pw-123456").digest()).decode()
    body = (f'<s:Envelope xmlns:s="{S12}" xmlns:tds="{TDS}"><s:Header><wsse:Security xmlns:wsse="{WSSE}" xmlns:wsu="{WSU}">'
            f'<wsse:UsernameToken><wsse:Username>vms</wsse:Username><wsse:Password Type="x#PasswordDigest">{dg}</wsse:Password>'
            f'<wsse:Nonce>{base64.b64encode(n).decode()}</wsse:Nonce><wsu:Created>{c}</wsu:Created></wsse:UsernameToken></wsse:Security>'
            f'</s:Header><s:Body><tds:GetDeviceInformation/></s:Body></s:Envelope>').encode()
    codes = []
    for _ in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, {"Content-Type": "application/soap+xml"}), timeout=5) as r: codes.append(r.status)
        except urllib.error.HTTPError as e: codes.append(e.code)
    assert codes == [200, 400]                                   # the same signed request a second time is refused
    sink.close()


def test_test_outputs_record_is_marked(tmp_path):
    import yaml
    from mainship.testout import test_record, run
    from mainship.outputs import cot_xml
    cfg = dict(site=dict(name="S", lat=42.06, lon=24.9), cameras=[dict(id="north")],
               outputs=[dict(kind="jsonl", path=str(tmp_path / "o.jsonl")), dict(kind="sapient", host="h", port=1)])
    r = test_record(cfg, SITE)
    assert r["test"] is True and r["type"] == "test" and r["label"].startswith("TEST") and "lat" in r["position"]
    x = cot_xml(dict(r, target_id="TEST")); assert 'callsign="MAINSHIP TEST"' in x and "TEST - not a real detection" in x
    assert "TEST - not a real detection" in milestone_xml(r, "10.0.0.5")
    p = tmp_path / "s.yaml"; p.write_text(yaml.safe_dump(cfg))
    assert run(str(p)) == 0                                         # sapient is opt-in, so only the file is written
    assert json.loads((tmp_path / "o.jsonl").read_text())["test"] is True
