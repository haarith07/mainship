"""Frigate: a stand-in that behaves as Frigate's own source does (login token, https with its own certificate, manual events). Checked by hand
against the request model and box code of Frigate's source, 29 Dec 2026."""
import http.server, json, os, ssl, stat, subprocess, threading, time, types
import pytest, yaml
from fastapi.testclient import TestClient
from mainship.auth import add_user
from mainship.engine import Engine
from mainship.frigate import Api, Frigate, offered, pin, tidy
from mainship.server import create_app

CONF = dict(cameras=dict(yard=dict(enabled=True, live=dict(streams={})), gate=dict(live=dict(streams=dict(Main="gate_hd"))), barn=dict(), old=dict(enabled=False)),
            go2rtc=dict(streams=dict(yard=["rtsp://cam/1"], gate_hd=["rtsp://cam/2"]), rtsp=dict(username="u@x", password="p/w")))

class Fake:
    def __init__(self, login=None, tls=None):
        me = self; self.events = {}; self.calls = []; self.down = False; self.login = login; self.token = "a.b.0"; self.late = 0
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def say(self, code, body, **h):
                b = json.dumps(body).encode(); self.send_response(code); [self.send_header(k.replace("_", "-"), v) for k, v in h.items()]; self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def go(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"); me.calls.append((self.command, self.path, body)); p = self.path.split("/")[2:]
                if me.down: return self.say(502, {})
                if p == ["login"]:
                    if (body["user"], body["password"]) != me.login: return self.say(401, {})
                    return self.say(200, {}, Set_Cookie=f"frigate_token={me.token}; HttpOnly; Path=/")
                if me.login and self.headers.get("Authorization") != "Bearer " + me.token: return self.say(401, {}, location="/login")
                if p == ["config"]: return self.say(200, CONF)
                if p[0] == "events" and p[-1] == "create":
                    if p[1] not in CONF["cameras"]: return self.say(404, {})
                    e = f"{time.time()}-abc{len(me.events)}"; me.events[e] = dict(camera=p[1], label=p[2], ended=False, **body); return self.say(200, dict(success=True, event_id=e))
                if p[0] == "events" and p[-1] == "end":
                    if me.late or p[1] not in me.events: me.late = max(0, me.late - 1); return self.say(404, {})
                    me.events[p[1]]["ended"] = True; return self.say(200, dict(success=True))
                self.say(404, {})
            do_GET = do_POST = do_PUT = go
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        if tls: c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); c.load_cert_chain(*tls); self.s.socket = c.wrap_socket(self.s.socket, server_side=True)
        self.url = f"http{'s' if tls else ''}://127.0.0.1:{self.s.server_port}"; threading.Thread(target=self.s.serve_forever, daemon=True).start()

@pytest.fixture
def e(tmp_path):
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="Farm"), db=str(tmp_path / "t.db"), clock="wall", detector=dict(kind="motion"), cameras=[])))
    add_user(str(tmp_path / "users.yaml"), "boss", "boss-password-1", "admin"); add_user(str(tmp_path / "users.yaml"), "op", "operator-pass-1", "operator")
    e = Engine(str(p)); e.frigate.start = lambda: None; e.added = []
    def add(entry, by=None): e.added.append(entry); c = types.SimpleNamespace(id=entry["id"]); e.cams.append(c); e.workers = e.workers + [types.SimpleNamespace(cam=c, status={})]
    e.add_camera = add; yield e; e.stop = True

PLAY = lambda host, url: (url, 1920, 1080, 15.0)
def alert(e, cams, box=True):
    a = e.store.insert("INSERT INTO alerts(target_id,opened_t,opened_at,type,label,type_conf,status,cameras) VALUES(1,0,'2026-12-29T15:00:00','drone','Drone',0.87,'open',?)", (json.dumps(cams),))
    e.alerts.alerts[a] = dict(id=a, target=1, status="open", decision=None, opened_t=0)
    e.state = dict(targets=[dict(id=1, alert=dict(id=a), boxes=[dict(camera=c, left=.4, top=.2, right=.5, bottom=.26) for c in cams] if box else [])]); return a

def test_addresses():
    assert tidy("192.168.1.10:5000") == "http://192.168.1.10:5000" and tidy("frigate.local") == "http://frigate.local:5000" and tidy("10.0.0.2:8971/") == "https://10.0.0.2:8971"
    for bad in ("", "two words", "http://u:p@host", "ftp://x", "host:99999"):
        with pytest.raises(ValueError): tidy(bad)

def test_which_cameras_can_be_used(): assert offered(CONF) == [dict(name="yard", stream="yard"), dict(name="gate", stream="gate_hd"), dict(name="barn", stream=None)]

def test_add_through_the_restream(e):
    f = Fake(); assert [c["added"] for c in e.frigate.connect(f.url)] == [False] * 3
    r = e.frigate.add("gate", play=PLAY); assert r["id"] == "gate" and e.added[0]["source"] == "rtsp://u%40x:p%2Fw@127.0.0.1:8554/gate_hd"
    with pytest.raises(ValueError, match="already"): e.frigate.add("gate", play=PLAY)
    with pytest.raises(ValueError, match="go2rtc"): e.frigate.add("barn", play=PLAY)
    with pytest.raises(ValueError): e.frigate.add("nope", play=PLAY)
    e.cams.append(types.SimpleNamespace(id="yard")); assert e.frigate.add("yard", play=PLAY)["id"] == "yard_2"           # its own camera called yard stays
    assert Frigate(e).cfg["cameras"] == dict(gate="gate", yard_2="yard"); e.frigate.forget("gate"); assert "gate" not in Frigate(e).cfg["cameras"]

def test_a_drone_goes_on_the_timeline_and_ends(e):
    f = Fake(); e.frigate.connect(f.url); e.frigate.add("yard", play=PLAY); a = alert(e, ["yard", "other"]); e.frigate.step(); e.frigate.step()
    (x,) = f.events.values(); assert (x["camera"], x["label"], x["score"], x["duration"], x["include_recording"]) == ("yard", "drone", .87, None, True) and "sub_label" not in x
    assert x["draw"]["boxes"][0]["box"] == [.4, .2, .1, .06] and not x["ended"] and e.frigate.status()["sent"] == 1
    e.alerts.alerts[a]["status"] = "lost"; e.frigate.step(); assert x["ended"] and e.frigate.cfg["open"] == {}

def test_dismiss_ends_it_and_other_cameras_stay_out(e):
    f = Fake(); e.frigate.connect(f.url); e.frigate.add("yard", play=PLAY); alert(e, ["other"]); e.frigate.step(); assert not f.events
    a = alert(e, ["yard"], box=False); e.frigate.step(); (x,) = f.events.values(); assert x["draw"] == {}; e.alerts.alerts[a]["decision"] = "dismiss"; e.frigate.step(); assert x["ended"]

def test_ends_what_a_crash_left_open(e):
    f = Fake(); e.frigate.connect(f.url); e.frigate.add("yard", play=PLAY); alert(e, ["yard"]); e.frigate.step(); e.alerts.alerts.clear(); g = Frigate(e); g.step(); assert all(x["ended"] for x in f.events.values())

def test_event_not_written_down_yet(e):
    f = Fake(); e.frigate.connect(f.url); e.frigate.add("yard", play=PLAY); a = alert(e, ["yard"]); e.frigate.step(); f.late = 2; e.alerts.alerts[a]["status"] = "lost"
    e.frigate.step(); assert e.frigate.cfg["open"]; e.frigate.step(); e.frigate.step(); assert all(x["ended"] for x in f.events.values()) and not e.frigate.cfg["open"]

def test_frigate_goes_away_and_comes_back(e):
    f = Fake(); e.frigate.connect(f.url); e.frigate.add("yard", play=PLAY); f.down = True; alert(e, ["yard"]); assert e.frigate.step() == 15.0 and e.frigate.status()["state"] == "no connection"
    f.down = False; e.frigate.step(); assert len(f.events) == 1 and e.frigate.status()["state"] == "on"

def test_login_and_a_session_that_ran_out(e):
    f = Fake(login=("admin", "pw-1"))
    for u, p in (("admin", "wrong"), ("", "")):
        with pytest.raises(ValueError, match="login"): e.frigate.connect(f.url, u, p)
    assert not os.path.exists(e.frigate.file); e.frigate.connect(f.url, "admin", "pw-1"); f.token = "a.b.1"; assert e.frigate.cameras()
    assert "pw-1" not in json.dumps(e.frigate.status())
    if os.name == "posix": assert stat.S_IMODE(os.stat(e.frigate.file).st_mode) == 0o600

def test_not_frigate_or_nobody(e):
    with pytest.raises(ValueError, match="No answer"): e.frigate.connect("127.0.0.1:9")

@pytest.mark.skipif(os.system("openssl version > /dev/null 2>&1") != 0, reason="needs openssl")
def test_its_own_certificate_is_remembered(e, tmp_path):
    def cert(n): k, c = str(tmp_path / f"{n}.key"), str(tmp_path / f"{n}.crt"); subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", k, "-out", c, "-days", "9", "-subj", "/CN=FRIGATE DEFAULT CERT"], check=True, capture_output=True); return c, k
    f = Fake(tls=cert("a")); e.frigate.connect(f.url); assert e.frigate.cfg["cert"] and e.frigate.cameras()
    g = Fake(tls=cert("b")); other = Api(dict(e.frigate.cfg, url=g.url))
    with pytest.raises(OSError): other("GET", "/config")                       # somebody else's certificate at that address

def test_console(e):
    f = Fake(); c = TestClient(create_app(e), base_url="https://testserver"); assert c.get("/api/setup/frigate").status_code == 401
    c.post("/api/login", json=dict(username="op", password="operator-pass-1")); assert c.get("/api/setup/frigate").status_code == 403 and c.post("/api/setup/frigate", json=dict(url=f.url)).status_code == 403
    c = TestClient(create_app(e), base_url="https://testserver"); c.post("/api/login", json=dict(username="boss", password="boss-password-1")); assert c.get("/frigate").status_code == 200
    assert c.post("/api/setup/frigate", json=dict(url="two words")).status_code == 400 and c.get("/api/setup/frigate/cameras").status_code == 400
    r = c.post("/api/setup/frigate", json=dict(url=f.url)); assert r.status_code == 200 and len(r.json()["found"]) == 3 and "p/w" not in r.text
    assert c.post("/api/setup/frigate", json=dict(camera="barn")).status_code == 400 and c.delete("/api/setup/frigate").json()["state"] == "off"
