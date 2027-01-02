"""Whatever breaks, mainship goes on watching or says that it isn't. A program that has quietly died looks exactly like a quiet sky."""
import os, sqlite3, time, types, numpy as np, pytest, yaml
from starlette.testclient import TestClient
from mainship import engine as E
from mainship.detect import Detection
from mainship.server import create_app
from mainship.store import Store

def wait(f, s=20):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if f(): return True
        time.sleep(0.05)
    return False
class Cam:
    """A camera that always works, 10 pictures a second, without needing ffmpeg."""
    state, reconnects = "live", 0
    def __init__(self, url): self.t0 = time.monotonic()
    def start(self): pass
    def close(self): pass
    def read(self, after=0, timeout=1.0):
        end = time.monotonic() + timeout
        while True:
            n = int((time.monotonic() - self.t0) * 10) + 1
            if n > after: return n, time.monotonic(), np.full((180, 320, 3), 120, "uint8")
            if time.monotonic() >= end: return None
            time.sleep(0.01)
class Det:
    """Finds a drone that crosses the picture, until it is told to break."""
    def __init__(self): self.bad = None; self.t0 = time.monotonic(); self.n = 0
    def __call__(self, f, *a, **k):
        self.n += 1
        if self.bad == "hang": time.sleep(60)
        if self.bad: raise self.bad
        t = time.monotonic() - self.t0; return [Detection(60 + 12 * (t % 40), 100 + 5 * np.sin(t), 40, 20, .9, "drone", .9)]
@pytest.fixture
def site(tmp_path, monkeypatch):
    d = Det(); monkeypatch.setattr(E, "make_detector", lambda cfg: d); monkeypatch.setattr(E, "LiveSource", Cam); p = tmp_path / "site.yaml"
    p.write_text(yaml.safe_dump(dict(site=dict(name="x", lat=53.0, lon=-2.0, alt=0), db=str(tmp_path / "t.db"), auth=False, local_only=True, cameras=[dict(id="yard", source="rtsp://127.0.0.1/yard", pos=[0, 0, 5], azimuth=0, elevation=10, hfov=60, width=320, height=180)], detector=dict(kind="x"))))
    e = E.Engine(str(p)).start(); c = TestClient(create_app(e), client=("127.0.0.1", 5), base_url="http://127.0.0.1"); assert wait(lambda: e.workers[0].status.get("state") == "live" and d.n > 3)
    yield types.SimpleNamespace(e=e, d=d, w=e.workers[0], c=c); e.stop = True; e.workers[0].stop = True

def test_a_failing_detector_is_never_shown_as_live_and_comes_back(site):
    site.d.bad = RuntimeError("CUDA out of memory. Tried to allocate 2 GiB"); assert wait(lambda: site.w.status["state"] == "error"); time.sleep(1); s = site.c.get("/api/state").json()["cameras"][0]
    assert s["state"] == "error" and "graphics card is out of memory" in s["why"] and site.c.get("/healthz").status_code == 503
    site.d.bad = None; assert wait(lambda: site.w.status["state"] == "live") and "why" not in site.w.status and site.w.is_alive()
def test_one_bad_look_is_not_a_drama(site):
    n = site.d.n; site.d.bad = ValueError("odd picture"); assert wait(lambda: site.d.n > n); site.d.bad = None; assert wait(lambda: site.w.fails == 0) and site.w.status["state"] == "live"
def test_a_detector_that_hangs_is_noticed(site, monkeypatch):
    monkeypatch.setattr(E, "STUCK_S", 2); site.w.status["look_s"] = 0; site.d.bad = "hang"; assert wait(lambda: site.w.status["state"] == "error", 15) and "stopped answering" in site.w.status["why"]
def test_the_alerts_survive_errors_and_say_so(site, monkeypatch):
    real = site.e.fuser.update; told = []; monkeypatch.setattr(site.e.proof.phone, "tell", lambda *a, **k: told.append(a[1]))
    site.e.fuser.update = lambda *a: 1 / 0; assert wait(lambda: any(x["what"] == "loop" for x in site.c.get("/api/state").json()["trouble"])) and site.c.get("/healthz").status_code == 503 and len(told) == 1 and "Alerts are not working" in told[0]
    assert wait(lambda: site.e.view()["trouble"] == [] and site.c.get("/healthz").status_code == 200), "it starts the tracking afresh and recovers by itself"; assert real
def test_a_side_job_that_fails_costs_no_alert(site, monkeypatch):
    monkeypatch.setattr(site.e.outputs, "publish", lambda st: 1 / 0); assert wait(lambda: site.e.view()["trouble"]) and "other systems" in site.e.view()["trouble"][0]["text"]
    assert wait(lambda: site.e.store.q("SELECT COUNT(*) n FROM alerts", one=True)["n"] >= 1, 25)
def test_a_hung_loop_is_seen_from_outside(site):
    site.e.beat = time.monotonic() - 60; site.e.fuser.update = lambda *a: time.sleep(4); time.sleep(.5); site.e.beat = time.monotonic() - 60; assert "stopped" in site.e.view()["trouble"][-1]["text"]

def full(s): n = s.db.execute("PRAGMA page_count").fetchone()[0]; s.db.execute(f"PRAGMA max_page_count={n}")
def test_alerts_still_open_on_a_full_disk_and_nothing_is_lost(site):
    s = site.e.store; told = []; site.e.proof.phone.tell = lambda *a, **k: told.append(a[1]); full(s); big = "x" * 900
    for i in range(30): s.event(None, "note", None, i=i, text=big)
    assert s.trouble == "The disk is full" and s.file is not None and wait(lambda: any("disk is full" in x["text"] for x in site.c.get("/api/state").json()["trouble"])) and any("disk is full" in t for t in told)
    aid = s.insert("INSERT INTO alerts(opened_at,status,cameras) VALUES('2027-01-02T01:00:00','open','[]')", ()); s.file.execute("PRAGMA max_page_count=1000000"); site.e.mended = 0
    assert wait(lambda: s.file is None) and wait(lambda: not site.e.view()["trouble"]); disk = sqlite3.connect(site.e.cfg["db"]); assert disk.execute("SELECT COUNT(*) FROM events WHERE kind='note'").fetchone()[0] == 30 and disk.execute("SELECT status FROM alerts WHERE id=?", (aid,)).fetchone()

def test_the_disk_is_not_half_written_when_it_is_still_full(tmp_path):
    p = str(tmp_path / "t.db"); s = Store(p); s.event(None, "first"); full(s)
    for i in range(40): s.event(None, "note", None, text="y" * 900)
    assert s.trouble and not s.mend() and s.trouble; d = sqlite3.connect(p); assert d.execute("PRAGMA quick_check").fetchone()[0] == "ok" and d.execute("SELECT COUNT(*) FROM events WHERE kind='first'").fetchone()[0] == 1
@pytest.mark.parametrize("how", ["garbage", "middle"])
def test_a_ruined_log_is_put_aside_not_deleted(tmp_path, how):
    p = str(tmp_path / "t.db"); s = Store(p)
    for i in range(300): s.event(None, "note", None, text="z" * 400)
    s.db.close(); b = open(p, "rb").read(); open(p, "wb").write(b"not a log" * 500 if how == "garbage" else b[:len(b) // 3] + b"\xff" * (len(b) // 3) + b[2 * (len(b) // 3):])
    with pytest.raises(sqlite3.DatabaseError): Store(p)                                       # a check on somebody's log never moves it
    s = Store(p, heal=True); assert s.put_aside and os.path.exists(s.put_aside) and s.q("SELECT kind FROM events")[0]["kind"] == "log_restarted"
