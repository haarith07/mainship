"""Home Assistant: the device appears by itself, says "unavailable" when mainship is gone, and leaves nothing private behind. Also run by hand
against a real Home Assistant 2026.12.4: discovery, alert, picture, broker restart, Home Assistant restart, crash, disconnect."""
import json, os, stat, threading, types
import pytest, yaml
from fastapi.testclient import TestClient
from mainship.auth import add_user
from mainship.engine import Engine
from mainship.home import Home, try_broker
from mainship.server import create_app

class Broker:
    """Stands in for paho's client and the broker behind it."""
    def __init__(self, cfg=None, will=None): self.kept = {}; self.log = []; self.will = will; self.subs = []; self.live = False
    def publish(self, topic, value, qos=0, retain=False):
        assert qos == 1 and retain; self.log.append(topic); self.kept[topic] = value; return types.SimpleNamespace(wait_for_publish=lambda t=None: None)
    def subscribe(self, t, qos=0): self.subs.append(t)
    def reconnect_delay_set(self, *a): pass
    def connect_async(self, *a, **k): pass
    def loop_start(self): pass
    def loop_stop(self): pass
    def disconnect(self): self.live = False
    def up(self, rc=0): self.live = True; self.on_connect(self, None, None, rc, None)
    def json(self, end): return json.loads(self[end])
    def __getitem__(self, end): return self.kept[min((k for k in self.kept if k.endswith(end)), key=len)]

W = lambda n, **s: types.SimpleNamespace(cam=types.SimpleNamespace(id=n), source=0, status=dict(state="live", **s))

@pytest.fixture
def e(tmp_path):
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="Farm", lat=42.123, lon=24.456, alt=160), db=str(tmp_path / "t.db"), clock="wall", detector=dict(kind="motion"), cameras=[])))
    add_user(str(tmp_path / "users.yaml"), "boss", "boss-password-1", "admin"); add_user(str(tmp_path / "users.yaml"), "op", "operator-pass-1", "operator")
    e = Engine(str(p)); e.workers = [W("Gate cam"), W("Yard")]; e.tried = []; e.made = []
    e.home = Home(e, make=lambda c, w: e.made.append(Broker(c, w)) or e.made[-1], trial=e.tried.append); e.home._run = lambda: None
    yield e; e.stop = True

def alert(e, cams):
    a = e.store.insert("INSERT INTO alerts(target_id,opened_t,opened_at,type,label,type_conf,status,cameras) VALUES(1,0,'2026-12-29T15:00:00','drone','Drone',0.9,'open',?)", (json.dumps(cams),))
    e.alerts.alerts[a] = dict(id=a, target=1, status="open", decision=None, opened_t=0); return a

def on(e): e.home.connect("homeassistant.local", 1883, "ha", "secret-pw"); b = e.made[-1]; b.up(); e.home.step(); return b

def test_appears_by_itself_and_keeps_secrets(e):
    assert e.home.status()["state"] == "off"; b = on(e); d = b.json("/config"); c = d["cmps"]
    assert set(c) == {"drone", "picture", "drone_gate_cam", "ok_gate_cam", "drone_yard", "ok_yard"} and d["dev"]["name"] == "mainship Farm"
    assert all(x["p"] in ("binary_sensor", "image") and x["unique_id"] for x in c.values()) and d["availability_topic"] == b.will and b["/status"] == "online"
    assert b["/drone"] == "OFF" and b["/camera/yard/ok"] == "ON" and b.log[0].endswith("/config") and b.log[-1].endswith("/status")
    told = json.dumps(b.kept) + json.dumps(e.home.status()); assert "secret-pw" not in told and "42.123" not in told and "24.456" not in told
    if os.name == "posix": assert stat.S_IMODE(os.stat(e.home.file).st_mode) == 0o600
    n = len(b.log); e.home.step(); assert len(b.log) == n                                  # nothing changed, nothing sent

def test_alert_picture_first_then_dismiss(e):
    b = on(e); a = alert(e, ["Yard"]); p = e.proof.path(a, "picture.jpg"); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(b"jpg"); b.log.clear(); e.home.step()
    assert b["/drone"] == "ON" and b["/camera/yard/drone"] == "ON" and b["/camera/gate_cam/drone"] == "OFF" and b.json("/drone/about")["cameras"] == ["Yard"] and b["/picture"] == b"jpg"
    i = {k.split("/", 2)[-1]: n for n, k in enumerate(b.log)}; assert i["picture"] < i["drone"] and i["drone/about"] < i["drone"]
    e.alerts.alerts[a]["decision"] = "dismiss"; e.home.step(); assert b["/drone"] == "OFF" == b["/camera/yard/drone"]

def test_a_camera_that_cannot_see(e):
    b = on(e); e.workers = [W("Gate cam", dark=True), W("Yard")]; e.workers[1].status["state"] = "no signal"; e.home.step(); assert b["/camera/gate_cam/ok"] == b["/camera/yard/ok"] == "OFF"

def test_cameras_come_and_go(e):
    b = on(e); sent = []; real = b.publish; b.publish = lambda t, v, **k: (sent.append((t, v)), real(t, v, **k))[1]
    e.workers = [W("Gate cam"), W("Back field")]; e.home.step(); C = [json.loads(v)["cmps"] for t, v in sent if t.endswith("/config")]
    assert C[0]["ok_yard"] == dict(p="binary_sensor") and "drone_back_field" in C[-1] and "ok_yard" not in C[-1]

def test_test_is_marked(e):
    with pytest.raises(ValueError): e.home.test()
    b = on(e); e.home.test(); e.home.step(); assert b["/drone"] == "ON" and b.json("/drone/about")["test"] is True; e.home.test_until = 0; e.home.step(); assert b["/drone"] == "OFF"

def test_home_assistant_restarts_and_lost_broker(e):
    b = on(e); n = len(b.log); b.on_message(b, None, types.SimpleNamespace(payload=b"online", retain=False)); e.home.step(); assert len(b.log) > n + 5
    b.on_disconnect(b); assert e.home.status()["state"] == "no connection"; n = len(b.log); e.home.step(); assert len(b.log) == n
    b.up(); e.home.step(); assert e.home.status()["state"] == "on" and len(b.log) > n + 5
    b.up(rc=5); assert e.home.status()["state"] == "refused"

def test_disconnect_leaves_nothing(e):
    b = on(e); e.home.disconnect(); assert b["/config"] == "" and not os.path.exists(e.home.file) and e.home.status()["state"] == "off"

def test_closing_never_waits_for_itself(e):
    """The client's thread reports the closed connection while disconnect() waits for that thread: it must not need a lock we hold."""
    b = on(e); done = []
    def stop(): k = threading.Thread(target=lambda: (b.on_disconnect(b), done.append(1)), daemon=True); k.start(); k.join(5)
    b.loop_stop = stop; e.home.disconnect(); assert done
    b = on(e); done.clear(); b.loop_stop = stop; e.home.connect("other.local"); assert done

def test_same_device_after_a_restart(e):
    b = on(e); h = Home(e, make=lambda c, w: Broker(c, w)); assert h.cfg["id"] == e.home.cfg["id"] and h.topic_config in b.kept

def test_bad_addresses(e):
    for bad in ("", "two words", "a/b"):
        with pytest.raises(ValueError): e.home.connect(bad)
    with pytest.raises(ValueError): e.home.connect("host", 70000)
    e.home.connect("mqtt://10.0.0.2:1884/"); assert e.tried[-1]["host"] == "10.0.0.2" and e.tried[-1]["port"] == 1884
    pytest.importorskip("paho.mqtt.client")
    with pytest.raises(ValueError, match="No answer"): try_broker(dict(host="127.0.0.1", port=9, id="x"), 1)

def test_console_is_for_admins(e):
    c = TestClient(create_app(e), base_url="https://testserver")
    assert c.get("/api/setup/home").status_code == 401
    c.post("/api/login", json=dict(username="op", password="operator-pass-1")); assert c.get("/api/setup/home").status_code == 403 and c.post("/api/setup/home", json=dict(host="x")).status_code == 403
    c = TestClient(create_app(e), base_url="https://testserver"); c.post("/api/login", json=dict(username="boss", password="boss-password-1"))
    assert c.get("/home").status_code == 200 and c.post("/api/setup/home", json=dict(host="two words")).status_code == 400
    r = c.post("/api/setup/home", json=dict(host="ha.local", username="ha", password="secret-pw")); assert r.status_code == 200 and "secret-pw" not in r.text
    assert c.delete("/api/setup/home").json()["state"] == "off"
