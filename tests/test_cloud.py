"""mainship Cloud: nothing is sent until a key is there, alerts survive a lost connection, and nothing private leaves."""
import json, os, stat, time, types
import cv2, numpy as np, pytest, yaml
from fastapi.testclient import TestClient
from mainship.auth import add_user
from mainship.cloud import Cloud, base
from mainship.engine import Engine
from mainship.server import create_app

KEY = "msk_" + "a" * 32

class Web:
    """Stands in for mainship.co."""
    def __init__(self): self.code = 200; self.got = []
    def __call__(self, key, what, body): self.got.append((key, what, json.loads(json.dumps(body)))); return self.code, dict(ok=True, name="Farm")
    def alerts(self): return [a for _, w, b in self.got if w == "alerts" for a in b["alerts"]]

@pytest.fixture
def e(tmp_path):
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="t", lat=42.123, lon=24.456, alt=160), db=str(tmp_path / "t.db"), clock="wall", detector=dict(kind="motion"), cameras=[])))
    add_user(str(tmp_path / "users.yaml"), "boss", "boss-password-1", "admin"); add_user(str(tmp_path / "users.yaml"), "op", "operator-pass-1", "operator")
    e = Engine(str(p)); e.web = Web(); e.cloud.send = e.web; yield e; e.stop = True

def alert(e, status="open", at=None, cams=("gate",)):
    t = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(at or time.time()))
    return e.store.insert("INSERT INTO alerts(target_id,opened_t,opened_at,type,label,type_conf,status,cameras) VALUES(1,0,?,'drone','Drone',0.9,?,?)", (t, status, json.dumps(cams)))

def test_off_until_a_key(e): alert(e); assert e.cloud.step() > 60 and e.web.got == [] and e.cloud.status()["state"] == "off"

def test_key_is_tried_first_and_kept_private(e):
    for code, word in ((401, "known"), (402, "plan"), (0, "internet")):
        e.web.code = code
        with pytest.raises(ValueError, match=word): e.cloud.connect(KEY)
        assert not os.path.exists(e.cloud.file)
    with pytest.raises(ValueError): e.cloud.connect("hello")
    e.web.code = 200; e.cloud.connect(" " + KEY + "\n"); assert e.cloud.status()["name"] == "Farm" and KEY not in json.dumps(e.cloud.status())
    if os.name == "posix": assert stat.S_IMODE(os.stat(e.cloud.file).st_mode) == 0o600
    assert Cloud(e, e.web).cfg["key"] == KEY                      # still there after a restart
    e.cloud.disconnect(); assert not os.path.exists(e.cloud.file) and e.cloud.status()["state"] == "off"

def test_new_alert_then_its_changes_once_each(e):
    alert(e); e.cloud.connect(KEY); a = alert(e)                  # the first one is from before the key: it stays here
    e.cloud.step(); e.cloud.step(); assert [x["ref"].split("-")[0] for x in e.web.alerts()] == [str(a)]
    x = e.web.alerts()[0]; assert abs(x["opened_at"] - time.time()) < 5 and x["cameras"] == ["gate"] and x["test"] is False and "picture" not in x
    e.store.q("UPDATE alerts SET status='lost', decision='dismiss' WHERE id=?", (a,)); e.cloud.step(); e.cloud.step()
    assert [(y["status"], y["decision"]) for y in e.web.alerts()] == [("open", None), ("lost", "dismiss")] and len({y["ref"] for y in e.web.alerts()}) == 1

def test_lost_connection_keeps_alerts(e):
    e.cloud.connect(KEY); alert(e); e.web.code = 0; assert e.cloud.step() == 15.0 and e.cloud.status()["state"] == "no connection"
    e.web.got.clear(); e.web.code = 200; alert(e, at=time.time() - 9 * 86400); e.cloud.step(); assert len(e.web.alerts()) == 1 and e.cloud.status()["state"] == "on"

def test_a_big_backlog_is_sent_in_small_parts(e):
    e.cloud.connect(KEY); [alert(e) for _ in range(19)]
    for _ in range(4): e.cloud.step()
    assert len({a["ref"] for a in e.web.alerts()}) == 19 == len(e.web.alerts()) and max(len(b["alerts"]) for _, w, b in e.web.got if w == "alerts") <= 8

def test_ended_plan_and_removed_key(e):
    e.cloud.connect(KEY); alert(e)
    for code, s in ((402, "no plan"), (401, "bad key")): e.web.code = code; assert e.cloud.step() == 300.0 and e.cloud.status()["state"] == s

def test_picture_only_when_asked_and_after_it_is_saved(e):
    e.cloud.connect(KEY); e.cloud.pictures(True); a = alert(e); e.cloud.step(); assert e.web.alerts() == []       # being saved
    os.makedirs(os.path.dirname(e.proof.path(a, "x"))); cv2.imwrite(e.proof.path(a, "picture.jpg"), np.random.default_rng(0).integers(0, 255, (2160, 3840, 3), np.uint8))
    e.cloud.step(); assert 1000 < len(e.web.alerts()[0]["picture"]) < 340_000

def test_recorded_video_is_a_test(e):
    e.workers = [types.SimpleNamespace(cam=types.SimpleNamespace(id="gate"), source="clip.mp4", status=dict(state="live")), types.SimpleNamespace(cam=types.SimpleNamespace(id="yard"), source="rtsp://u:pw@10.0.0.9/s", status=dict(state="no signal"))]
    e.cloud.connect(KEY); alert(e); alert(e, cams=("yard",)); e.cloud.step(); assert {a["cameras"][0]: a["test"] for a in e.web.alerts()} == dict(gate=True, yard=False)
    assert e.web.got[0][2]["cameras"] == [dict(id="gate", ok=True), dict(id="yard", ok=False)]
    said = json.dumps([b for _, _, b in e.web.got]); assert not any(s in said for s in ("pw@", "10.0.0.9", "42.123", "24.456"))
    e.workers = []

def test_only_https(monkeypatch):
    for bad in ("http://mainship.co", "http://localhost.evil.com/x", "ftp://x"):
        monkeypatch.setenv("MAINSHIP_CLOUD_URL", bad)
        with pytest.raises(ValueError): base()

def test_console_page_is_for_the_admin(e):
    c = TestClient(create_app(e)); on = lambda u, p: c.post("/api/login", json=dict(username=u, password=p))
    assert c.get("/api/setup/cloud").status_code == 401; on("op", "operator-pass-1"); assert c.get("/phone").status_code == c.post("/api/setup/cloud", json=dict(key=KEY)).status_code == 403
    on("boss", "boss-password-1"); assert c.get("/phone").status_code == 200 and c.post("/api/setup/cloud", json=dict(key="x")).status_code == 400
    r = c.post("/api/setup/cloud", json=dict(key=KEY)); assert r.json()["state"] == "on" and KEY not in r.text
    assert c.post("/api/setup/cloud", json=dict(pictures=True)).json()["pictures"] and c.post("/api/setup/cloud", json=dict(test=True)).status_code == 200 and e.web.alerts()[-1]["test"]
    assert c.delete("/api/setup/cloud").json()["state"] == "off"
