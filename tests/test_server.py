"""API: login, roles, calibration, Remote ID ingest. Uses a tiny config with one dummy camera (engine not started)."""
import json, yaml
import pytest
from fastapi.testclient import TestClient
from mainship.engine import Engine
from mainship.server import create_app
from mainship.auth import add_user
from mainship.geometry import Camera

@pytest.fixture
def client(tmp_path):
    cfg = dict(site=dict(name="t", lat=42.06, lon=24.9, alt=160), db=str(tmp_path / "t.db"), remote_id=dict(kind="http", key="k123"),
               cameras=[dict(id="c1", source="none.mp4", pos=[0, 0, 10], azimuth=10, elevation=2, hfov=40, width=1280, height=720)])
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(cfg))
    add_user(str(tmp_path / "users.yaml"), "op", "operator-pass-1", "operator"); add_user(str(tmp_path / "users.yaml"), "view", "viewer-pass-1", "viewer")
    eng = Engine(str(p)); return TestClient(create_app(eng)), eng, tmp_path

def login(c, u, p): return c.post("/api/login", json=dict(username=u, password=p))

def test_login_required(client):
    c, _, _ = client
    assert c.get("/api/state").status_code == 401
    assert c.get("/", follow_redirects=False).headers["location"] == "/login"
    assert login(c, "op", "wrong").status_code == 401
    assert login(c, "op", "operator-pass-1").status_code == 200 and c.get("/api/state").status_code == 200
    assert c.get("/api/me").json()["role"] == "operator"

def test_viewer_cannot_decide_or_calibrate(client):
    c, _, _ = client; login(c, "view", "viewer-pass-1")
    assert c.post("/api/alerts/1/decision", json=dict(decision="confirm")).status_code == 403
    assert c.post("/api/calibration/c1/apply", json=dict(azimuth=1, elevation=1, hfov=30)).status_code == 403

def test_calibration_solve_and_apply(client):
    c, eng, tmp = client; login(c, "op", "operator-pass-1")
    truth = Camera("c1", (0, 0, 10), 33.0, 4.0, 25.0, 1280, 720, 0.8); pts = []
    for w in [(800, 1500, 60), (1300, 1700, 20), (1000, 2200, 150)]:
        u, v, _ = truth.project(w); pts.append(dict(u=u, v=v, x=w[0], y=w[1], z=w[2]))
    r = c.post("/api/calibration/c1/solve", json=dict(points=pts)).json()
    assert abs(r["azimuth"] - 33) < 0.01 and abs(r["hfov"] - 25) < 0.01 and r["rms_px"] < 0.1
    assert c.post("/api/calibration/c1/apply", json={k: r[k] for k in ("azimuth", "elevation", "hfov", "roll")}).status_code == 200
    assert abs(eng.cams[0].azimuth - 33) < 0.01
    assert abs(yaml.safe_load(open(tmp / "calibration.yaml"))["c1"]["hfov"] - 25) < 0.01      # survives restart
    assert abs(Engine(str(tmp / "site.yaml")).cams[0].azimuth - 33) < 0.01

def test_remote_id_ingest_with_receiver_key(client):
    c, eng, _ = client
    m = dict(serial="ABC123", lat=42.061, lon=24.901, alt_geo=250)
    assert c.post("/api/remoteid", json=m).status_code == 401                                # no login, no key
    assert c.post("/api/remoteid", json=[m, m], headers={"x-mainship-key": "k123"}).json()["accepted"] == 2
    assert eng.rid.store.items["ABC123"]["y"] > 100

def test_login_lockout_http(client, monkeypatch):
    import time as _t; monkeypatch.setattr(_t, "sleep", lambda s: None)
    c, _, _ = client
    for _ in range(5): assert login(c, "op", "wrong").status_code == 401
    assert login(c, "op", "operator-pass-1").status_code == 429

def test_rid_bridge_end_to_end(client, monkeypatch):
    """tools/rid_bridge.py: nested receiver JSON lines -> flattened -> POSTed with the key -> in the Remote ID store."""
    import io, urllib.request
    from tools import rid_bridge
    c, eng, _ = client
    def fake_urlopen(req, timeout=3):                       # route the bridge's HTTP POST into the test client
        r = c.post("/api/remoteid", content=req.data, headers=dict(req.header_items()))
        return io.BytesIO(r.content)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    lines = ['boot: receiver v1.2',                                       # junk is skipped
             json.dumps({"mac": "aa:bb", "basic_id": "DJI-XYZ", "location": {"latitude": 42.061, "longitude": 24.9, "geodetic_altitude": 200},
                         "operator": {"operator_latitude": 42.065, "operator_longitude": 24.89}}),
             '{"broken json']
    sent, failed = rid_bridge.run(iter(lines * 2), "http://console", "k123", every=0)
    assert sent == 2 and failed == 0
    rec = eng.rid.store.items["DJI-XYZ"]; assert rec["y"] > 100 and rec["operator"][1] > 500

def test_rid_bridge_parse():
    from tools.rid_bridge import parse
    assert parse('[{"id": 1, "lat": 1, "lon": 2}, {"id": 2, "pos": {"lat": 3, "lon": 4}}]')[1] == {"id": 2, "lat": 3, "lon": 4}
    assert parse("") == [] and parse("hello") == [] and parse('{"a":') == []

def test_no_receiver_key_in_the_site_file_lets_nobody_in(client):
    c, e = client[0], client[1]; e.cfg["remote_id"] = dict(kind="http"); c.cookies.clear()
    assert c.post("/api/remoteid", json=dict(id="A", lat=42.06, lon=24.9)).status_code == 401
