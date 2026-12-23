"""One-command site setup, model hash check and /healthz."""
import os, sys, yaml
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from setup_site import setup
from mainship.check import _manifest, OK, FAIL, WARN

def test_setup_makes_site_and_admin(tmp_path):
    site = setup(str(tmp_path / "s"), "ops", "long-password-123", models_dir=str(tmp_path / "m"))
    cfg = yaml.safe_load(open(site))
    assert "CHANGE-ME" not in cfg["remote_id"]["key"] and len(cfg["remote_id"]["key"]) >= 30
    assert cfg["detector"]["det"].endswith("m/det_rfdetr_v01_final.pth")
    assert cfg["cameras"] == [] and "outputs" not in cfg and "flight_data" not in cfg and "remote_id" in cfg     # nothing made up is contacted
    from mainship.cameras import add_to_site, camera_entry; from mainship.engine import Engine
    add_to_site(site, camera_entry("gate", "rtsp://10.0.0.5/1", 640, 480)); assert [c.id for c in Engine(site).cams] == ["gate"]
    u = yaml.safe_load(open(tmp_path / "s" / "users.yaml"))["users"]["ops"]
    assert u["role"] == "admin" and u.get("totp")

def test_model_manifest(tmp_path):
    p = tmp_path / "det.pth"; p.write_bytes(b"weights")
    import hashlib; h = hashlib.sha256(b"weights").hexdigest()
    (tmp_path / "MANIFEST.sha256").write_text(f"{h}  det.pth\n")
    assert _manifest([str(p)])[0][0] == OK
    p.write_bytes(b"weightz"); assert _manifest([str(p)])[0][0] == FAIL
    q = tmp_path / "other.pth"; q.write_bytes(b"x"); assert _manifest([str(q)])[0][0] == WARN

def test_healthz_open_without_login(tmp_path):
    from fastapi.testclient import TestClient
    from mainship.server import create_app
    class W:
        def __init__(s, st): s.status = dict(state=st); s.cam = type("C", (), {"id": "c"})()
    class E:
        cfg = {}; dir = str(tmp_path); state = {}
        def __init__(s, st): s.workers = [W(st)]
    r = TestClient(create_app(E("live"))).get("/healthz")              # login is on (auth not false) and still open
    assert r.status_code == 200 and r.json()["ok"] is True
    r = TestClient(create_app(E("no signal"))).get("/healthz")
    assert r.status_code == 503 and r.json()["cameras_down"] == 1
    assert TestClient(create_app(E("live"))).get("/api/state").status_code == 401     # everything else still needs a login
