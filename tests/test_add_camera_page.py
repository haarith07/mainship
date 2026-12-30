"""Adding a camera from the console: who may, what is refused, and that a camera with no position can't do harm."""
import types, numpy as np, pytest, yaml
from fastapi.testclient import TestClient
from mainship import feeds
from mainship.auth import add_user
from mainship.detect import Detection
from mainship.engine import Engine
from mainship.fusion import Fuser
from mainship.geometry import Camera
from mainship.server import create_app
from test_cameras import MjpegCam, wait

@pytest.fixture
def app(tmp_path):
    p = tmp_path / "site.yaml"
    p.write_text(yaml.safe_dump(dict(site=dict(name="t", lat=42.0, lon=24.0, alt=160), db=str(tmp_path / "t.db"), clock="wall", detector=dict(kind="motion"), cameras=[]), sort_keys=False))
    add_user(str(tmp_path / "users.yaml"), "boss", "boss-password-1", "admin"); add_user(str(tmp_path / "users.yaml"), "op", "operator-pass-1", "operator")
    e = Engine(str(p)); c = TestClient(create_app(e)); yield c, e, p
    e.stop = True
    for w in e.workers: w.stop = True

def login(c, u, p): assert c.post("/api/login", json=dict(username=u, password=p)).status_code == 200

def test_admin_only(app):
    c, _, _ = app; assert c.get("/api/setup/cameras").status_code == 401
    login(c, "op", "operator-pass-1")
    assert c.get("/api/setup/cameras").status_code == c.get("/cameras").status_code == 403
    assert c.post("/api/setup/cameras", json=dict(name="a", url="0")).status_code == 403

def test_bad_input_refused(app):
    c, e, _ = app; login(c, "boss", "boss-password-1"); assert c.get("/cameras").status_code == 200
    for b in (dict(name="a<b", url="0"), dict(name="a", url="/etc/passwd"), dict(name="a", url="file:///etc/passwd"), dict(name="a", url="concat:x|y"),
              dict(name="a"), dict(name="a", host="1.2.3.4/x@y"), dict(name="a", url="http://127.0.0.1:9/x", lat=42.0)):
        assert c.post("/api/setup/cameras", json=b).status_code == 400, b
    r = c.post("/api/setup/cameras", json=dict(name="a", url="http://127.0.0.1:9/x", username="u", password="s3cret!"))
    assert r.status_code == 400 and "s3cret" not in r.text and not e.workers

def test_added_camera_runs_at_once(app):
    c, e, p = app; login(c, "boss", "boss-password-1"); cam = MjpegCam()
    try:
        r = c.post("/api/setup/cameras", json=dict(name="gate", url=cam.url, username="u", password="s3cret!"))
        assert r.status_code == 200 and r.json()["placed"] is False and "s3cret" not in r.text
        assert wait(lambda: e.workers[0].status["state"] == "live" and e.workers[0].jpeg is not None)
        assert c.get("/api/cameras/gate.jpg").status_code == 200
        assert c.post("/api/setup/cameras", json=dict(name="gate", url=cam.url)).status_code == 400
        r = c.post("/api/setup/cameras", json=dict(name="mast", url=cam.url, lat=42.001, lon=24.0, azimuth=370, height=6)); assert r.json()["placed"]
        m = yaml.safe_load(p.read_text())["cameras"][1]; assert abs(m["pos"][1] - 111) < 2 and m["pos"][2] == 6 and m["azimuth"] == 10 and "placed" not in m
        for x in ("/api/events", "/api/state"): assert "s3cret" not in c.get(x).text
        Engine(str(p))                                                           # and the saved file loads again
    finally: cam.close()

def test_unplaced_cameras_never_make_3d_or_match_aircraft():
    cs = [Camera(i, (0, 0, 4), 0, 10, 60, 640, 512) for i in "ab"]
    for x in cs: x.placed = False
    f = Fuser(cs); d = Detection(320, 256, 20, 12, .9)
    for i in range(10): f.update(i * .2, {"a": {1: (i * .2, d)}, "b": {1: (i * .2, d)}})
    assert len(f.targets) == 2 and all(T.bearing_only and not T.hist and not T.ray_from for T in f.targets.values())
    ray = cs[0].pixel_to_ray(320, 256); q = np.array([0, 0, 4]) + 3000 * ray
    ac = types.SimpleNamespace(current=lambda t: [dict(id="x", callsign="BA1", x=q[0], y=q[1], z=q[2], vx=0, vy=0, vz=0, t=t)])
    feeds.annotate(f.targets, 1.8, f.cams, ac); assert all(T.aircraft is None for T in f.targets.values())
    for x in cs: x.placed = True
    g = Fuser(cs[:1]); g.update(1.8, {"a": {1: (1.8, d)}}); feeds.annotate(g.targets, 1.8, g.cams, ac)
    assert next(iter(g.targets.values())).aircraft                               # the same aircraft IS matched once the camera is placed

def test_a_blocked_search_does_not_stop_you(app, monkeypatch):
    """macOS refuses the search until Terminal may use the local network: typing the address must still work, and nothing may crash."""
    from mainship import cameras
    def no(*a, **k): raise OSError(65, "No route to host")
    monkeypatch.setattr(cameras, "discover", no); monkeypatch.setattr(cameras, "video_ports", lambda *a, port=None, **k: ["10.0.0.7"] + ["10.0.0.9"] * bool(port))
    c, _, _ = app
    login(c, "boss", "boss-password-1"); assert [x["host"] for x in c.get("/api/setup/cameras").json()["found"]] == ["10.0.0.7", "10.0.0.9"]
    monkeypatch.setattr(cameras, "video_ports", lambda *a, **k: []); r = c.get("/api/setup/cameras"); assert r.status_code == 503 and "type the camera" in r.json()["detail"]
    monkeypatch.setattr(cameras, "open_ports", lambda *a, **k: []); r = c.post("/api/setup/cameras", json=dict(name="a", host="10.0.0.8")); assert r.status_code == 400 and "nothing answers" in r.json()["detail"]

def test_the_page_names_the_switch_for_a_quiet_reolink(app, monkeypatch):
    from mainship import cameras
    monkeypatch.setattr(cameras, "discover", lambda *a, **k: []); monkeypatch.setattr(cameras, "video_ports", lambda *a, port=None, **k: ["10.0.0.9"] if port == cameras.REOLINK_PORT else [])
    c, _, _ = app; login(c, "boss", "boss-password-1"); f = c.get("/api/setup/cameras").json()["found"]; assert len(f) == 1 and f[0]["host"] == "10.0.0.9" and "Server Settings" in f[0]["fix"]

def test_same_camera_twice_is_refused(app):
    c, e, _ = app; login(c, "boss", "boss-password-1"); cam = MjpegCam()
    try:
        url = cam.url; assert c.post("/api/setup/cameras", json=dict(name="gate", url=url)).status_code == 200
        r = c.post("/api/setup/cameras", json=dict(name="gate2", url=url)); assert r.status_code == 400 and "already added, as gate" in r.text and len(e.workers) == 1
    finally: cam.close()
