"""mainship inside Home Assistant: every address in every page gets Home Assistant's path, and nobody else gets in."""
import asyncio, glob, io, json, os, re, stat
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from mainship import ingress as I
from mainship.engine import Engine
from mainship.server import create_app, WEB

P = "/api/hassio_ingress/aB3_dEf-9hIjKlMn"; HA = {"X-Ingress-Path": P}

@pytest.fixture
def app(tmp_path):
    s = I.site_file(str(tmp_path), "none.pth"); return create_app(Engine(s))

def test_every_address_in_every_page_is_covered():
    for p in glob.glob(os.path.join(WEB, "*.html")):
        page = open(p, "rb").read(); out = I.put_path(page, P); left = [m for m in re.findall(rb"""["'`=]/[a-z][\w/.$%{}-]*""", out) if not m[1:].startswith(P.encode())]
        assert not left, (p, left); assert out.count(P.encode()) == len(I.LINK.findall(page)) > 0
        assert b"location.host+'" not in out or b"location.host+'" + P.encode() + b"/ws'" in out
        assert not re.search(rb"""(href|src)=["']/["']""", out)

def test_pages_get_the_path_and_data_does_not(app):
    c = TestClient(I.Ingress(app), client=("172.30.32.2", 1)); r = c.get("/", headers={**HA, "If-None-Match": '"x"'}); r2 = c.get("/", headers={**HA, "If-None-Match": r.headers.get("etag", "")})
    assert r.status_code == r2.status_code == 200 and f"fetch('{P}/api/me')" in r.text and "etag" not in r.headers and r.headers["cache-control"] == "no-store"
    assert c.get("/api/me", headers=HA).json() == dict(name="local", role="admin", auth=False, local_only=False, in_home=True)
    for p in ("/cameras", "/history", "/home", "/frigate", "/phone"): assert P in c.get(p, headers=HA).text
    with c.websocket_connect("/ws", headers=HA) as w: assert isinstance(w.receive_json(), dict)

def test_a_made_up_path_is_never_put_in_a_page(app):
    c = TestClient(I.Ingress(app), client=("172.30.32.2", 1))
    for bad in ('"><script>alert(1)</script>', "//evil.example", "/api/hassio_ingress/a b"): assert bad not in c.get("/", headers={"X-Ingress-Path": bad}).text

def test_nobody_else_gets_in(app):
    c = TestClient(I.Ingress(app), client=("192.168.1.50", 1)); assert c.get("/", headers=HA).status_code == 403 and c.get("/api/state").status_code == 403 and c.post("/api/setup/cameras", json={"name": "x"}).status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws") as w: w.receive_json()

def test_home_assistants_broker_is_used_by_itself(tmp_path):
    seen = []; ans = {"result": "ok", "data": {"addon": "core_mosquitto", "host": "core-mosquitto", "port": 1883, "ssl": False, "username": "addons", "password": "s3cret"}}
    def ask(r, timeout): seen.append(r); return io.BytesIO(json.dumps(ans).encode())
    b = I.broker("tok", ask); assert seen[0].full_url == "http://supervisor/services/mqtt" and seen[0].get_header("Authorization") == "Bearer tok"
    say = I.use_broker(str(tmp_path), b); p = tmp_path / "home.json"; d = json.load(open(p)); assert d["host"] == "core-mosquitto" and "s3cret" not in say and (os.name == "nt" or stat.S_IMODE(os.stat(p).st_mode) == 0o600)
    I.use_broker(str(tmp_path), dict(b, password="new")); e = json.load(open(p)); assert e["password"] == "new" and e["id"] == d["id"]        # the same device after an update
    from mainship.home import Home
    class E: dir = str(tmp_path); workers = []
    assert Home(E()).cfg["id"] == d["id"]

def test_without_a_broker_or_with_your_own(tmp_path):
    def down(r, timeout): raise OSError
    assert I.broker("tok", down) is None and I.broker("") is None and I.broker("t", lambda r, timeout: io.BytesIO(b'{"result":"error"}')) is None
    assert "Mosquitto" in I.use_broker(str(tmp_path), None) and not (tmp_path / "home.json").exists()
    json.dump(dict(host="10.0.0.9", id="abc"), open(tmp_path / "home.json", "w")); assert "by hand" in I.use_broker(str(tmp_path), dict(host="core-mosquitto")) and json.load(open(tmp_path / "home.json"))["host"] == "10.0.0.9"

def test_the_apps_files_agree():
    import yaml; from mainship import __version__
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); c = yaml.safe_load(open(os.path.join(root, "home_assistant", "app", "config.yaml"), encoding="utf-8")); d = open(os.path.join(root, "home_assistant", "app", "Dockerfile"), encoding="utf-8").read()
    assert c["ingress"] and c["ingress_port"] == I.PORT and c["services"] == ["mqtt:want"] and c["arch"] == ["amd64"] and "image" not in c
    assert "ports" not in c and not c.get("host_network") and str(c["version"]) in open(os.path.join(root, "home_assistant", "app", "CHANGELOG.md"), encoding="utf-8").read() and "mainship.ingress" in d and f"ARG BUILD_VERSION={c['version']}\n" in d and re.search(r"^ARG REF=[0-9a-f]{40}$", d, re.M)
    assert yaml.safe_load(open(os.path.join(root, "repository.yaml"), encoding="utf-8"))["name"]
