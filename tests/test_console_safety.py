"""The console against other web pages, oversized requests and people without the right role."""
import pytest, yaml, re
from starlette.testclient import TestClient
from mainship.engine import Engine
from mainship.server import create_app
from mainship.auth import add_user

@pytest.fixture
def app(tmp_path):
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="x", lat=53.0, lon=-2.0, alt=0), db=str(tmp_path / "t.db"), cameras=[], remote_id=dict(kind="http", key="k" * 24))))
    for n, r in (("boss", "admin"), ("op", "operator"), ("view", "viewer")): add_user(str(tmp_path / "users.yaml"), n, n + "-password-1", r)
    e = Engine(str(p)); return TestClient(create_app(e)), e
def login(c, u): c.cookies.clear(); assert c.post("/api/login", json=dict(username=u, password=u + "-password-1")).status_code == 200

def test_every_answer_is_dressed(app):
    c, e = app
    for u in ("/login", "/", "/api/state", "/nothing-here", "/healthz"):
        r = c.get(u); assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff", u
    assert "frame-ancestors 'none'" in c.get("/login").headers["content-security-policy"]
def test_another_site_cannot_change_anything(app):
    c, e = app; login(c, "boss")
    for o in ("https://evil.example", "http://testserver.evil.example", "null", "https://testserver:444"): assert c.delete("/api/setup/home", headers={"Origin": o}).status_code == 403, o
    assert c.delete("/api/setup/home", headers={"Origin": "http://testserver"}).status_code == 200 and c.delete("/api/setup/home").status_code == 200
def test_too_big_is_refused_before_it_is_read(app):
    c, e = app; assert c.post("/api/login", content=b"x" * (3 << 20)).status_code == 413 and c.post("/api/login", content=b"", headers={"Content-Length": "-5"}).status_code in (400, 413)
def test_a_receiver_with_its_key_still_gets_in(app):
    c, e = app; c.cookies.clear(); assert c.post("/api/remoteid", json=dict(id="A", lat=1, lon=1), headers={"x-mainship-key": "k" * 24}).status_code not in (401, 403)

def test_nothing_that_changes_anything_is_open_to_a_viewer(app):
    """Goes through every route there is, so a new one without a role fails here."""
    c, e = app; free = {"/api/login", "/api/logout"}; seen = 0
    for r in c.app.routes:
        for m in getattr(r, "methods", None) or ():
            if m in ("GET", "HEAD", "OPTIONS") or r.path in free: continue
            u = re.sub(r"\{[^}]+\}", "1", r.path); seen += 1
            c.cookies.clear(); assert c.request(m, u, json={}).status_code == 401, (m, u)
            login(c, "view"); s = c.request(m, u, json={}).status_code; assert s in (403, 422), (m, u, s)                      # 422: the body was looked at first, nothing ran
    assert seen > 10

def test_a_viewer_cannot_make_up_drone_signals(app):
    c, e = app; m = dict(id="FAKE", lat=1, lon=1); login(c, "view"); assert c.post("/api/remoteid", json=m).status_code == 403; login(c, "op"); assert c.post("/api/remoteid", json=m).status_code == 200
    k = {"x-mainship-key": "k" * 24}; c.cookies.clear(); assert c.post("/api/remoteid", content=b"{", headers=k).status_code == 400 and c.post("/api/remoteid", json=[1], headers=k).status_code == 400 and c.post("/api/remoteid", json=[m] * 1001, headers=k).status_code == 400
    assert c.post("/api/remoteid", json=m, headers={"x-mainship-key": "wrong"}).status_code == 401
def test_the_live_connection_refuses_other_sites(app):
    from starlette.websockets import WebSocketDisconnect
    c, e = app; login(c, "view"); e.state = dict(ok=1)
    with c.websocket_connect("/ws") as w: assert "ok" in w.receive_text()
    for u in ("/ws", "/ws/detections"):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(u, headers={"Origin": "https://evil.example"}) as w: w.receive_text()

def test_home_assistant_may_still_show_it_in_its_own_frame(tmp_path):
    from mainship import ingress as I
    P = {"X-Ingress-Path": "/api/hassio_ingress/aB3_dEf-9hIjKlMn", "Origin": "http://homeassistant.local:8123"}; c = TestClient(I.Ingress(create_app(Engine(I.site_file(str(tmp_path), "none.pth")))), client=("172.30.32.2", 1))
    r = c.get("/", headers=P); assert r.headers["x-frame-options"] == "SAMEORIGIN" and "frame-ancestors 'self'" in r.headers["content-security-policy"] and c.delete("/api/setup/home", headers=P).status_code == 200
    with c.websocket_connect("/ws", headers=P) as w: assert isinstance(w.receive_json(), dict)
