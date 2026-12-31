"""The Test page: set up right? fly with one button, one-page report, starts by itself."""
import plistlib, types, yaml, pytest
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from mainship import trial
from mainship.autostart import Starter
from mainship.engine import Engine
from mainship.server import create_app

NOW = datetime(2027, 1, 20, 14, 0, 0)
@pytest.fixture
def site(tmp_path):
    p = tmp_path / "s.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="Hill <b>Farm"), auth=False, local_only=True, db=str(tmp_path / "a.db"), cameras=[]))); e = Engine(str(p))
    t = types.SimpleNamespace(v=NOW); T = trial.Trial(e, now=lambda: t.v); e.workers = [types.SimpleNamespace(cam=types.SimpleNamespace(id="yard"), status=dict(state="live", look_s=.5))]; return e, T, t
def alert(e, at, decision=None): e.store.insert("INSERT INTO alerts(target_id,opened_at,status,cameras,decision) VALUES(1,?,'lost','[\"yard\"]',?)", (at.isoformat(), decision))
def hours(e, at, s=3600): e.store.insert("INSERT INTO watched VALUES(?,?,?)", (at.strftime("%Y-%m-%dT%H"), "yard", s))

def test_a_flight_is_caught_or_missed_without_a_file(site):
    e, T, t = site; hours(e, NOW); assert T.status()["flying"] is None
    T.begin(); t.v += timedelta(seconds=30); alert(e, NOW + timedelta(seconds=4)); s = T.status(); assert s["flying"]["seconds"] == 30 and not s["flights"]
    with pytest.raises(ValueError): T.begin()
    T.finish("  over\n the yard "); t.v += timedelta(minutes=5); T.begin(); t.v += timedelta(seconds=20); T.finish(); f = T.status()["flights"]
    assert [x["seconds"] for x in f] == [None, 4.0] and f[1]["note"] == "over the yard" and T.status()["checks"][-1]["say"] == "2 of 5"
    T.forget(f[0]["id"]); assert len(T.status()["flights"]) == 1; h = T.report("Hill <b>Farm"); assert "Hill &lt;b&gt;Farm" in h and "4 s" in h and "1 of 1" in h
    with pytest.raises(ValueError): T.finish()

def test_mainship_was_quicker_than_the_button(site):
    e, T, t = site; hours(e, NOW); t.v += timedelta(minutes=5); alert(e, t.v - timedelta(seconds=3)); T.begin(); t.v += timedelta(seconds=9); T.finish(); assert T.status()["flights"][0]["seconds"] == 0
    t.v += timedelta(minutes=3); T.begin(); t.v += timedelta(seconds=9); T.finish(); assert T.status()["flights"][0]["seconds"] is None

def test_a_flight_from_earlier(site):
    e, T, t = site; hours(e, NOW); t.v += timedelta(minutes=20); alert(e, NOW + timedelta(minutes=5, seconds=7)); T.add("2027-01-20T14:05", 30, "alone"); f = T.status()["flights"][0]; assert f["seconds"] == 7 and f["note"] == "alone"
    for at, s in (("2027-01-20T14:30", 30), ("soon", 30), ("2027-01-20T14:05", 0), ("2027-01-20T14:05", 9999), ("2027-01-20T14:05+00:00", 30)):
        with pytest.raises(ValueError): T.add(at, s)

def test_a_forgotten_flight_ends_by_itself(site):
    e, T, t = site; hours(e, NOW); T.begin(); t.v += timedelta(hours=5); assert T.status()["flying"] is None and T._all()[0]["end"] == (NOW + timedelta(seconds=trial.LONGEST_S)).isoformat()

def test_the_list_says_what_is_wrong(site):
    e, T, t = site; C = lambda: {c["name"]: c for c in T.status()["checks"]}; assert C()["Cameras"]["ok"] and C()["Speed"]["ok"] and C()["Speed"]["say"] == "2 looks a second" and T.report("x") is None
    e.workers[0].status.update(look_s=3.2); assert not C()["Speed"]["ok"] and "3.2 seconds" in C()["Speed"]["say"]
    e.workers[0].status.update(state="no signal"); assert not C()["Cameras"]["ok"]; e.workers = []; assert C()["Cameras"]["say"] == "No camera yet"; alert(e, NOW); assert not C()["Alerts answered"]["ok"]

@pytest.mark.parametrize("system, end", [("darwin", ".plist"), ("win", "mainship.cmd"), ("linux", ".desktop")])
def test_starts_by_itself_and_stops_doing_so(tmp_path, system, end):
    d = tmp_path / "my mainship"; d.mkdir(); s = Starter(str(d), str(tmp_path / "home"), system); assert not s.on() and s.set(True) and s.on() and s.file.endswith(end); b = open(s.file, "rb").read(); go = d / ("mainship.bat" if system == "win" else "mainship.command")
    assert go.exists() and "start.py" in go.read_text() and str(go).encode() in b
    if system == "darwin": assert plistlib.loads(b)["ProgramArguments"] == ["/usr/bin/open", "-a", "Terminal", str(go)]
    go.write_text("mine"); s.set(True); assert go.read_text() == "mine"; assert s.set(False) is False and not s.on() and go.exists(); s.set(False)          # the installer's own starter is never touched

def test_page_and_buttons(site, tmp_path, monkeypatch):
    e, *_ = site; monkeypatch.setattr("mainship.autostart.Starter.__init__.__defaults__", (str(tmp_path / "app"), str(tmp_path / "home"), "linux")); (tmp_path / "app").mkdir()
    c = TestClient(create_app(e), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5)); assert c.get("/trial").status_code == 200 and 'href="/trial"' in c.get("/").text and c.get("/api/trial/report").status_code == 404
    assert c.post("/api/trial/flight", json=dict(do="start")).json()["flying"] and c.post("/api/trial/flight", json=dict(do="start")).status_code == 400 and c.post("/api/trial/flight", json=dict(do="dance")).status_code == 400
    assert c.post("/api/trial/flight", json=dict(do="stop", note="x")).json()["flying"] is None; on = lambda j: next(x["ok"] for x in j["checks"] if x.get("act")); assert on(c.post("/api/trial/autostart", json=dict(on=True)).json()) and not on(c.post("/api/trial/autostart", json=dict(on=False)).json())
    hours(e, datetime.now()); r = c.get("/api/trial/report?save=1"); assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and "script" not in r.text
