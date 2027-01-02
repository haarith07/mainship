"""Outputs: the detection record, each sink, rate limiting, the API routes and the pre-flight check."""
import json, socket, threading, time, xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest, yaml
from mainship.geo import Site
from mainship.outputs import (SCHEMA, Outputs, Sink, JsonlSink, WebhookSink, MqttSink, CotSink, records, cot_xml, check_cfg)

SITE = Site(42.06, 24.9, 160)

def target(tid=7, kin=True, alert=None, rejected=False, live=True, typ="quadcopter"):
    x = dict(id=tid, live=live, cameras=["north", "east"], label="Quadcopter",
             verdict=dict(type=typ, type_conf=0.83, confirmed=True, rejected=rejected, known_aircraft=None))
    if kin: x["kin"] = dict(pos=[300.0, 400.0, 80.0], vel=[3.0, 4.0, 0.0], speed_kmh=18, heading=37, dist=500, alt=80)
    else: x["rays"] = [dict(cam="north", pos=[0, 120], az=31.2, el=4.5)]
    if alert: x["alert"] = alert
    return x

def state(*ts): return dict(t=12.5, site=dict(name="Test site"), targets=list(ts))

def test_record_with_position():
    [r] = records(state(target()), SITE, wall=0)
    assert r["schema"] == SCHEMA and r["target_id"] == 7 and r["type"] == "quadcopter" and r["confirmed"]
    assert r["time"] == "1970-01-01T00:00:00.000Z" and r["site"] == "Test site"
    p = r["position"]; assert p["x_m"] == 300 and p["dist_m"] == 500
    assert abs(p["lat"] - 42.06) < 0.01 and p["lat"] > 42.06 and p["lon"] > 24.9 and p["alt_m"] == 240
    assert r["velocity"]["heading_deg"] == 37 and r["bearings"] is None
    json.dumps(r)                                            # plain JSON

def test_record_bearing_only_and_filters():
    recs = records(state(target(1, kin=False), target(2, rejected=True), target(3, live=False)), SITE)
    assert [r["target_id"] for r in recs] == [1]
    assert recs[0]["position"] is None and recs[0]["bearings"] == [dict(camera="north", azimuth_deg=31.2, elevation_deg=4.5)]

def test_record_without_site_gps():
    [r] = records(state(target()), None)
    assert "lat" not in r["position"] and r["position"]["y_m"] == 400

def test_cot_event_is_valid_and_never_hostile():
    [r] = records(state(target(alert=dict(id=3, status="open", decision=None))), SITE)
    ev = ET.fromstring(cot_xml(r))
    assert ev.tag == "event" and ev.get("type") == "a-u-A-M-H-Q"            # unknown affiliation, rotary UAV
    assert ev.get("type").split("-")[1] == "u"
    pt = ev.find("point"); assert abs(float(pt.get("lat")) - r["position"]["lat"]) < 1e-9
    assert ev.find("detail/track").get("course") == "37" and "alert 3 open" in ev.find("detail/remarks").text
    [b] = records(state(target(kin=False)), SITE); assert cot_xml(b) is None      # no 3D fix -> nothing to place on a map

class Capture(Sink):
    def __init__(self): super().__init__({}); self.got = []
    def send(self, recs): self.got.append(recs)

def test_rate_limit_and_alert_changes_go_at_once():
    cap = Capture(); out = Outputs([], SITE, sinks=[(cap, 1.0)])
    out.publish(state(target()), wall=100.0)
    out.publish(state(target()), wall=100.3)                                   # too soon: not sent
    out.publish(state(target(alert=dict(id=1, status="open"))), wall=100.5)    # alert opened: sent at once
    out.publish(state(target(alert=dict(id=1, status="open"))), wall=101.6)    # interval passed: sent
    time.sleep(0.8); out.close()
    assert [len(x) for x in cap.got] == [1, 1, 1]
    assert cap.got[1][0]["alert"]["status"] == "open"

def test_full_queue_drops_oldest():
    s = Capture(); s.q.maxsize = 2
    for i in range(4): s.put([dict(target_id=i)])
    assert s.stats["dropped"] == 2 and [s.q.get_nowait()[0]["target_id"] for _ in range(2)] == [2, 3]

def test_failing_output_never_raises():
    class Boom(Sink):
        def send(self, recs): raise OSError("broker down")
    b = Boom({}); out = Outputs([], SITE, sinks=[(b, 0)])
    out.publish(state(target())); time.sleep(0.8); out.close()
    assert b.stats["errors"] == 1 and "broker down" in b.stats["last_error"]

def test_jsonl(tmp_path):
    p = tmp_path / "d.jsonl"; out = Outputs([dict(kind="jsonl", path=str(p), interval_s=0)], SITE)
    out.publish(state(target(1), target(2))); time.sleep(0.8); out.close()
    lines = [json.loads(l) for l in p.read_text().splitlines()]
    assert [l["target_id"] for l in lines] == [1, 2] and all(l["schema"] == SCHEMA for l in lines)

def test_webhook():
    got = []
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.headers["x-token"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(204); self.end_headers()
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    out = Outputs([dict(kind="webhook", url=f"http://127.0.0.1:{srv.server_port}/in", headers={"x-token": "abc"})], SITE)
    out.publish(state(target())); time.sleep(1.0); out.close(); srv.shutdown()
    assert got and got[0][0] == "abc" and got[0][1][0]["target_id"] == 7

def test_mqtt_topics():
    class FakeClient:
        def __init__(self): self.pub = []
        def publish(self, topic, payload, qos=0, retain=False): self.pub.append((topic, json.loads(payload), retain))
    c = FakeClient(); s = MqttSink(dict(topic="mainship/test-site/"), client=c)
    s.send(records(state(target(alert=dict(id=4, status="open"))), SITE))
    assert [t for t, _, _ in c.pub] == ["mainship/test-site/detections/7", "mainship/test-site/alerts/4"]
    assert c.pub[1][2] is True                                                 # alert topic is retained

def test_cot_udp():
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); rx.bind(("127.0.0.1", 0)); rx.settimeout(3)
    s = CotSink(dict(host="127.0.0.1", port=rx.getsockname()[1]))
    s.send(records(state(target(), target(9, kin=False)), SITE))
    ev = ET.fromstring(rx.recv(65535).decode()); assert ev.get("uid") == "mainship-Test_site-7"
    rx.settimeout(0.3)
    with pytest.raises(socket.timeout): rx.recv(65535)                           # bearing-only target: nothing sent
    rx.close(); s.close()

def test_check_cfg():
    assert check_cfg(dict(kind="jsonl", path="x")) == [] and check_cfg(dict(kind="cot")) == []
    assert "needs `url`" in check_cfg(dict(kind="webhook"))[0] and "unknown output kind" in check_cfg(dict(kind="kafka"))[0]
    with pytest.raises(ValueError): Outputs([dict(kind="webhook")])

def test_api_detections_with_key(tmp_path):
    from fastapi.testclient import TestClient
    from mainship.engine import Engine
    from mainship.server import create_app
    from mainship.auth import add_user
    cfg = dict(site=dict(name="t", lat=42.06, lon=24.9, alt=160), db=str(tmp_path / "t.db"), outputs_key="k" * 24,
               cameras=[dict(id="c1", source="none.mp4", pos=[0, 0, 10], azimuth=10, elevation=2, hfov=40)])
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(cfg)); add_user(str(tmp_path / "users.yaml"), "op", "operator-pass-1", "operator")
    eng = Engine(str(p)); eng.outputs.publish(state(target())); c = TestClient(create_app(eng))
    assert c.get("/api/detections").status_code == 401
    assert c.get("/api/detections", headers={"x-mainship-key": "wrong"}).status_code == 401
    r = c.get("/api/detections", headers={"x-mainship-key": "k" * 24}).json()
    assert r["schema"] == SCHEMA and r["records"][0]["target_id"] == 7
    assert c.get("/api/state", headers={"x-mainship-key": "k" * 24}).status_code == 401     # the key only opens detections
    with c.websocket_connect(f"/ws/detections?key={'k' * 24}") as ws: assert json.loads(ws.receive_text())[0]["target_id"] == 7

def test_preflight_reports_outputs(tmp_path):
    from mainship.check import run_checks
    cfg = dict(site=dict(name="t"), auth=False, cameras=[dict(id="c1", source="none.mp4", pos=[0, 0, 10], azimuth=0, elevation=0, hfov=40)],
               outputs=[dict(kind="cot"), dict(kind="webhook", url="http://x/y"), dict(kind="kafka")])
    p = tmp_path / "s.yaml"; p.write_text(yaml.safe_dump(cfg))
    res = {(r[1], r[0]) for r in run_checks(str(p), load_models=False, cam_timeout=0.1)}
    names = {n for n, _ in res}
    assert "output cot" in names and "output webhook" in names and "output kafka" in names
    assert ("output cot", "FAIL") in res and ("output kafka", "FAIL") in res and ("output webhook", "WARN") in res

def test_records_match_published_schema():
    jsonschema = pytest.importorskip("jsonschema")
    import os
    sch = json.load(open(os.path.join(os.path.dirname(__file__), "..", "docs", "detection.schema.json")))
    for r in records(state(target(alert=dict(id=1, status="open", decision="confirm")), target(2, kin=False)), SITE):
        jsonschema.validate(r, sch)

def test_cot_uid_is_safe_and_only_confirmed_by_default():
    r = records(dict(t=1, site=dict(name="Test range: baseline (synthetic)"), targets=[target()]), SITE)[0]
    assert ET.fromstring(cot_xml(r)).get("uid") == "mainship-Test_range_baseline_synthetic_-7"
    cap = Capture(); cap.only_confirmed = True; out = Outputs([], SITE, sinks=[(cap, 0)])
    unconf = target(5); unconf["verdict"]["confirmed"] = False
    out.publish(state(unconf, target(6))); time.sleep(0.8); out.close()
    assert [r["target_id"] for r in cap.got[0]] == [6]
    o = Outputs([dict(kind="cot", host="127.0.0.1", port=9), dict(kind="jsonl", path="/dev/null")], SITE)
    assert [s.only_confirmed for s, _ in o.sinks] == [True, False]; o.close()

class Flaky(Sink):
    """A server that is down until told otherwise."""
    KEEP = True; WAIT_S = (0.1, 0.2)
    def __init__(self): super().__init__({}); self.up = False; self.got = []
    def send(self, recs):
        if not self.up: raise OSError("no route to host")
        self.got += recs

def _wait(f, s=6.0):
    end = time.time() + s
    while time.time() < end and not f(): time.sleep(0.05)
    return f()

def test_an_alert_waits_for_a_server_that_is_down():
    k = Flaky(); out = Outputs([], SITE, sinks=[(k, 0)])
    out.publish(state(target()), wall=100.0); out.publish(state(target(alert=dict(id=4, status="open"))), wall=101.0)
    out.publish(state(target(alert=dict(id=4, status="open"))), wall=103.0)
    assert _wait(lambda: k.stats["errors"] >= 4) and k.stats["waiting"] == 1 and k.stats["last_error"]
    k.up = True; assert _wait(lambda: k.got); out.close()
    assert [r["alert"]["id"] for r in k.got] == [4] and k.got[0]["time"].startswith("1970-01-01T00:01:41")        # once, with the time it happened
    assert k.stats["waiting"] == 0 and k.stats["last_error"] is None                # and it no longer says "down"

def test_an_alert_ruled_out_meanwhile_does_not_wake_anybody():
    k = Flaky(); out = Outputs([], SITE, sinks=[(k, 0)])
    out.publish(state(target(alert=dict(id=4, status="open"))), wall=100.0); assert _wait(lambda: k.stats.get("waiting"))
    out.publish(state(target(alert=dict(id=4, status="open", decision="dismiss"))), wall=101.0); assert _wait(lambda: ("dismiss" in [x[2] for x in k.held]))
    k.up = True; assert _wait(lambda: k.got); out.close()
    assert [r["alert"]["decision"] for r in k.got] == ["dismiss"]

def test_alerts_survive_a_full_queue():
    k = Flaky(); k.q.maxsize = 1
    k.put([dict(target_id=1, alert=dict(id=9, status="open"))]); k.put([dict(target_id=2, alert=None)]); k.put([dict(target_id=3, alert=None)])
    assert list(k.held) == [(9, "open", None)]

def _hook(up):
    got = []
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if up[0]: got.extend(b)
            self.send_response(204 if up[0] else 503); self.end_headers()
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start(); return srv, got

def test_a_waiting_alert_survives_a_restart(tmp_path):
    up = [False]; srv, got = _hook(up); cfg = [dict(kind="webhook", url=f"http://127.0.0.1:{srv.server_port}/in")]
    out = Outputs(cfg, SITE, folder=str(tmp_path)); out.publish(state(target(alert=dict(id=4, status="open"))))
    assert _wait(lambda: out.status()[0].get("waiting") == 1); f, = tmp_path.glob(".waiting-*.json"); out.close(); del out         # the power goes
    other = Outputs([dict(kind="webhook", url=f"http://127.0.0.1:{srv.server_port}/elsewhere")], SITE, folder=str(tmp_path))
    assert not other.sinks[0][0].held; other.close()                                # a changed address doesn't get another one's alerts
    up[0] = True; again = Outputs(cfg, SITE, folder=str(tmp_path)); assert _wait(lambda: got) and [r["alert"]["id"] for r in got] == [4]
    assert _wait(lambda: not f.exists()); again.close(); srv.shutdown()

def test_a_ruined_waiting_file_stops_nothing(tmp_path):
    k = Flaky(); p = tmp_path / "w.json"
    for bad in ('[[1, {"al', '[[1, {"alert": null}]]', "7"): p.write_text(bad); k.remember(str(p)); assert k.held == {}

def test_setting_the_clock_back_does_not_silence_the_outputs(monkeypatch):
    k = Flaky(); k.up = True; out = Outputs([], SITE, sinks=[(k, 0.1)]); real = time.time
    out.publish(state(target())); monkeypatch.setattr("mainship.outputs.time.time", lambda: real() - 3600); time.sleep(0.2)
    out.publish(state(target())); assert _wait(lambda: len(k.got) == 2); out.close()
