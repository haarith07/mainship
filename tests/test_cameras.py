"""Live cameras: newest frame, reconnect, ONVIF, adding to a site. Everything here is a stand-in served by the test itself."""
import http.server, os, socket, threading, time, types
import cv2, numpy as np, pytest, yaml
from mainship import cameras as C, camera_cli
from mainship.track import Tracker
from mainship.detect import Detection
from mainship.geometry import Camera
from mainship.engine import CameraWorker


class MjpegCam:
    """A network camera on 127.0.0.1: endless MJPEG at `fps`. cut() drops the picture, as when a cable is pulled."""
    def __init__(self, fps=25, frames=None):
        me = self; self.fps = fps; self.on = True
        self.frames = frames or [cv2.imencode(".jpg", np.full((120, 160, 3), 20 + i * 4, np.uint8))[1].tobytes() for i in range(50)]
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                if not me.on: self.send_error(503); return
                self.send_response(200); self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f"); self.end_headers()
                t0 = time.monotonic(); i = 0
                try:
                    while me.on:
                        j = me.frames[i % len(me.frames)]; i += 1
                        self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(j) + j + b"\r\n")
                        time.sleep(max(0, t0 + i / me.fps - time.monotonic()))
                except OSError: pass
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); self.s.daemon_threads = True
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.s.server_port}/v.mjpg"
    def close(self): self.on = False; self.s.shutdown(); self.s.server_close()

def wait(f, s=15):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if f(): return True
        time.sleep(0.05)
    return False

def test_what_counts_as_live():
    assert C.normalise("0") == 0 and C.is_live("0") and C.is_live(1) and C.is_live("rtsp://x/1") and not C.is_live("clip.mp4")
    assert C.hide_login("rtsp://u:p%40ss@10.0.0.2/1") == "rtsp://10.0.0.2/1"

def test_slow_detector_stays_live_and_camera_comes_back():
    cam = MjpegCam(); w = CameraWorker(Camera("a", (0, 0, 4), 0, 10, 60, 160, 120), cam.url, {"kind": "motion"}, "wall")
    import mainship.engine as E; orig = E.make_detector
    E.make_detector = lambda cfg: lambda frame: (time.sleep(0.3), [])[1]       # 3 frames/s against a 25 frames/s camera
    try:
        w.start(); assert wait(lambda: w.status.get("skipped", 0) > 20)
        assert w.status["delay_s"] < 0.8 and w.status["state"] == "live"       # not falling behind
        cam.on = False; assert wait(lambda: w.status["state"] == "no signal")
        assert w.is_alive(); cam.on = True
        assert wait(lambda: w.status["state"] == "live" and w.status["reconnects"] == 1)
    finally: E.make_detector = orig; w.stop = True; cam.close()

def test_track_survives_one_frame_a_second():
    tr = Tracker()
    for i in range(8): tr.update(i * 1.3, [Detection(100 + 45 * i, 100, 12, 8, .9)])
    assert len(tr.tracks) == 1 and len(next(iter(tr.tracks.values())).hist) == 8

def test_known_makes():
    assert C.stream_url("hikvision", "10.0.0.5", "admin", "a@b/c", 2) == "rtsp://admin:a%40b%2Fc@10.0.0.5:554/Streaming/Channels/201"
    with pytest.raises(ValueError): C.stream_url("nope", "10.0.0.5")

def _probe(ip, xaddr): return (f'<E xmlns="http://www.w3.org/2003/05/soap-envelope"><XAddrs>{xaddr}</XAddrs>'
    '<Scopes>onvif://www.onvif.org/name/Gate%20cam onvif://www.onvif.org/hardware/X1</Scopes></E>').encode()

def test_discovery_answers():
    assert C.parse_probe_match(_probe("", "http://10.0.0.5/onvif/device_service"), "10.0.0.5") == dict(
        host="10.0.0.5", xaddr="http://10.0.0.5/onvif/device_service", name="Gate cam", model="X1")
    assert C.parse_probe_match(_probe("", "http://evil.example/x"), "10.0.0.5") is None      # points somewhere else
    assert C.parse_probe_match(b'<!DOCTYPE a [<!ENTITY b "c">]><a/>', "10.0.0.5") is None and C.parse_probe_match(b"junk", "1.2.3.4") is None

class FakeOnvif:
    """Answers like an ONVIF camera with two streams; wants the right WS-Security digest."""
    def __init__(self, uri_host="127.0.0.1"):
        import base64, hashlib, re
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                b = self.rfile.read(int(self.headers["Content-Length"])).decode(); g = lambda t: (re.search(f"<{t}[^>]*>([^<]*)</{t}>", b) or [0, ""])[1]
                code = 200
                if "GetSystemDateAndTime" in b: r = ""
                elif g("Password") != base64.b64encode(hashlib.sha1(base64.b64decode(g("Nonce")) + g("Created").encode() + b"right").digest()).decode(): code, r = 400, "NotAuthorized"
                elif "GetCapabilities" in b: r = "<Media><XAddr>http://10.9.9.9/media</XAddr></Media>"      # a different machine: must not be followed
                elif "GetProfiles" in b: r = "".join(f'<Profiles token="{t}"><VideoEncoderConfiguration><Encoding>H264</Encoding><Width>{w}</Width><Height>{h}</Height></VideoEncoderConfiguration></Profiles>' for t, w, h in (("sub", 640, 360), ("main", 2560, 1440)))
                else: r = f"<Uri>rtsp://{uri_host}/{g('ProfileToken')}</Uri>"
                out = f"<Envelope>{r}</Envelope>".encode(); self.send_response(code); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.s.server_port}/onvif/device_service"

def test_onvif_streams():
    f = FakeOnvif(); st = C.stream_uris(f.url, "admin", "right")
    assert [s["profile"] for s in st] == ["main", "sub"] and st[0]["uri"] == "rtsp://127.0.0.1/main"
    with pytest.raises(C.CameraError, match="password"): C.stream_uris(f.url, "admin", "wrong")
    st = C.stream_uris(FakeOnvif("10.0.0.9:8554").url, "admin", "right")                         # names an old address: the login still goes to the camera we asked
    assert [x["uri"] for x in st] == ["rtsp://127.0.0.1:8554/main", "rtsp://127.0.0.1:8554/sub"]

def test_addresses_as_people_type_them():
    T = C.tidy_url
    assert T("rtsp://admin:p@ss/w#1?@192.168.1.20:554/live") == "rtsp://admin:p%40ss%2Fw%231%3F@192.168.1.20:554/live"
    assert T(" rtsp://admin:p%40ss@cam/a?b=1&c=2 ") == "rtsp://admin:p%40ss@cam/a?b=1&c=2"      # already escaped: left alone
    assert T("rtsp://192.168.1.20/live") == "rtsp://192.168.1.20/live" and T("0") == "0" and T("rtsps://10.0.0.2:7441/AbC?enableSrtp") == "rtsps://10.0.0.2:7441/AbC?enableSrtp"
    assert C.tidy_host("http://192.168.1.20/login.htm") == ("192.168.1.20", None) and C.tidy_host(" 192.168.1.20:8554 ") == ("192.168.1.20", 8554)
    g = C.guesses("h", 554, "u", "p@", 2); assert len(g) == len(set(g)) and "rtsp://u:p%40@h:554/Streaming/Channels/201" in g and "rtsp://u:p%40@h:554/Preview_02_main" in g

def test_every_make_in_the_list_has_an_address():
    html = open(os.path.join(os.path.dirname(C.__file__), "web", "cameras.html"), encoding="utf-8").read(); i = html.index('id="make"')
    makes = __import__("re").findall(r'<option value="([^"]+)"', html[i:html.index("</select>", i)]); assert sorted(makes) == sorted(C.PATHS)
    assert all(p.startswith("/") and "{" not in p for m in makes for p in C.make_paths(m))

def test_add_camera(tmp_path, capsys):
    p = tmp_path / "site.yaml"; p.write_text("name: t\ncameras:   # list\n  # first\n  - id: a\n    source: 0\n"); cam = MjpegCam()
    a = types.SimpleNamespace(config=str(p), url=cam.url, host=None, user="bob", make=None, channel=1, name="gate", onvif_url=None)
    try: assert camera_cli.add(a, password="s3cret!") == 0
    finally: cam.close()
    out = capsys.readouterr().out; assert "s3cret" not in out and "160x120" in out
    cs = yaml.safe_load(p.read_text())["cameras"]; assert [c["id"] for c in cs] == ["a", "gate"] and cs[1]["width"] == 160
    assert "# first" in p.read_text() and (os.name == "nt" or os.stat(p).st_mode & 0o077 == 0)
    with pytest.raises(ValueError): C.add_to_site(str(p), cs[1])

def test_add_to_empty_and_example_site(tmp_path):
    p = tmp_path / "s.yaml"; p.write_text("name: t\ncameras: []\n"); C.add_to_site(str(p), C.camera_entry("x", "rtsp://h/1", 1, 2))
    assert yaml.safe_load(p.read_text())["cameras"][0]["id"] == "x"
    ex = os.path.join(os.path.dirname(__file__), "..", "config", "example_site.yaml"); p.write_text(open(ex).read()); n = len(yaml.safe_load(p.read_text())["cameras"])
    C.add_to_site(str(p), C.camera_entry("x", 0, 1, 2)); assert len(yaml.safe_load(p.read_text())["cameras"]) == n + 1

def test_slow_computer_can_still_alert():
    """30 looks in 4 s never happen below 7.5 frames/s: v0.1 then held every alert on objects over 10 px for ever."""
    from mainship.track import analyse
    def run(conf, hits, interval=1.0, n=9):
        tr = Tracker()
        for i in range(n): tr.update(i * interval, [Detection(100 + 5 * i, 100, 20, 12, conf)] if hits(i) else [])
        return analyse(max(tr.tracks.values(), key=lambda k: len(k.hist)), tr.interval)
    a = run(.9, lambda i: True); assert a["confirmed"] and a["no_bird_check"]
    assert not run(.35, lambda i: True)["confirmed"]                          # not sure enough
    assert not run(.9, lambda i: i in (0, 2, 4, 8))["confirmed"]              # not steady enough
    assert not run(.9, lambda i: True, 1 / 30, 25)["confirmed"]               # normal frame rate: the bird check still decides

def test_looker_finds_motion_and_still_covers_everything():
    from mainship.look import Looker
    L = Looker(budget=3); f = np.full((2160, 3840, 3), 120, np.uint8); L.watch(f); assert len(L.T) > 20
    g = f.copy(); g[1500:1506, 3000:3008] = 30; L.watch(g); assert L.moving and L.due(0, [])
    p = L.pick(0, []); assert len(p) == 3 and any(x <= 3000 < x + w and y <= 1500 < y + h for x, y, w, h in p)
    seen = set(p)
    for i in range(1, 80): L.watch(g); p = L.pick(i, [(100, 100)]); seen |= set(p); assert p[0] == (0, 0, 640, 640)
    assert seen == set(L.T)                                                    # nothing is left unchecked for ever
    q = Looker(); q.watch(f); assert len(q.pick(0, [])) == 1; q.watch(f); assert not q.due(1, []) and q.due(3.1, [])

def test_everything_moving_still_leaves_a_place_for_quiet_parts():
    from mainship.look import Looker
    L = Looker(budget=3); L.watch(np.zeros((1080, 1920, 3), np.uint8)); seen = set()
    for i in range(20):
        L.moving = set(range(len(L.T) - 2)); p = L.pick(i, [(5, 5), (1900, 5)]); assert len(p) == 3; seen |= set(p)
    assert seen == set(L.T)

def test_turns_nobody_waits_for_ever():
    from mainship.look import Turns
    T = Turns(); got = {"a": 0, "b": 0, "c": 0}; stop = time.monotonic() + 1.5
    def go(k):
        while time.monotonic() < stop: T.take(3.0 if k == "a" else 1.0); time.sleep(0.02); got[k] += 1; T.give()
    th = [threading.Thread(target=go, args=(k,)) for k in got]; [x.start() for x in th]; [x.join() for x in th]
    assert min(got.values()) >= 3 and got["a"] >= got["b"]                       # slow test machines manage fewer, never none

def test_finds_a_video_port_when_onvif_is_off(monkeypatch):
    s = socket.create_server(("127.0.0.1", 0)); monkeypatch.setattr(C, "RTSP_PORTS", (s.getsockname()[1],)); monkeypatch.setattr(C, "my_addresses", lambda: [])
    try: assert C.video_ports(nets=["127.0.0.77"]) == ["127.0.0.1"] and C.video_ports(nets=["8.8.8.8"]) == []       # only ever on a private network
    finally: s.close()

def test_a_reolink_with_its_video_link_off_says_which_switch(monkeypatch):
    """Many new Reolinks come with RTSP and ONVIF off: only their own port answers."""
    from mainship import camera_cli
    s = socket.create_server(("127.0.0.1", 0)); own = s.getsockname()[1]; q = socket.create_server(("127.0.0.1", 0)); shut = q.getsockname()[1]; q.close()
    monkeypatch.setattr(C, "REOLINK_PORT", own); monkeypatch.setattr(C, "RTSP_PORTS", (shut,)); monkeypatch.setattr(C, "ONVIF_PORTS", ()); monkeypatch.setattr(C, "discover", lambda *a, **k: []); monkeypatch.setattr(C, "my_addresses", lambda: [])
    try:
        assert C.video_ports(nets=["127.0.0.77"], port=own) == ["127.0.0.1"] and C.video_ports(nets=["127.0.0.77"]) == []
        with pytest.raises(C.CameraError) as e: camera_cli.connect("127.0.0.1")
        assert "Server Settings" in str(e.value) and "RTSP" in str(e.value)
        with pytest.raises(C.CameraError) as e: camera_cli.connect(f"127.0.0.1:{shut}", make="reolink")
        assert "Server Settings" in str(e.value)
    finally: s.close()
    with pytest.raises(C.CameraError) as e: camera_cli.connect("127.0.0.1")
    assert "Reolink" not in str(e.value) and "nothing answers" in str(e.value)

def test_missing_webcam_says_so():
    with pytest.raises(C.CameraError, match="webcam"): camera_cli.connect(url="77")

def test_console_says_when_the_computer_cannot_keep_up():
    from mainship.engine import CameraWorker
    from mainship.geometry import Camera
    w = CameraWorker(Camera("a", (0, 0, 4), 0, 0, 60), "rtsp://x", {"kind": "motion"}, "wall")
    for _ in range(5): w._pace(0.8)
    assert w.status["behind"] is False
    for _ in range(12): w._pace(9.0)
    assert w.status["behind"] is True and w.status["look_s"] > 8
    assert "c.behind" in open(os.path.join(os.path.dirname(C.__file__), "web", "index.html"), encoding="utf-8").read()

def test_slow_computer_waits_longer_before_an_alert_is_lost(tmp_path):
    from mainship.engine import Engine
    p = tmp_path / "s.yaml"; p.write_text(f"site: {{name: s, lat: 0.0, lon: 0.0, alt: 0}}\nauth: false\ndb: {tmp_path / 'a.db'}\ndetector: {{kind: motion}}\ncameras:\n  - {{id: a, source: 'rtsp://127.0.0.1:9/a', pos: [0, 0, 4], azimuth: 0, elevation: 10, hfov: 80}}\n")
    e = Engine(str(p)); w = e.workers[0]; assert e._patience() == 0
    w.status.update(state="live", look_s=12.0); assert e._patience() == 36
    w.status.update(look_s=90.0); assert e._patience() == 60
    w.status.update(state="no signal"); assert e._patience() == 0
    e.alerts.alerts[1] = dict(status="open", target=99, decision=None); T = types.SimpleNamespace(last_t=0.0)        # last seen 20 s ago
    e.alerts.patience = 36; e.alerts.update(20.0, {99: T}, {}); assert e.alerts.alerts[1]["status"] == "open"
    e.alerts.patience = 0; e.alerts.update(20.0, {99: T}, {}); assert e.alerts.alerts[1]["status"] == "lost"

def test_a_frozen_camera_says_so_while_the_detector_is_busy():
    """Slow computer: the detector's thread can sit in one look for many seconds. The camera's state must not wait for it."""
    from mainship.engine import CameraWorker
    from mainship.geometry import Camera
    w = CameraWorker(Camera("a", (0, 0, 4), 0, 0, 60), "rtsp://x", {"kind": "motion"}, "wall"); w.status["state"] = "live"
    class Src:
        state = "no signal"
        def read(self, after=0, timeout=1.0): time.sleep(.02); return None
    threading.Thread(target=w._show, args=(Src(),), daemon=True).start(); time.sleep(.3); w.stop = True; assert w.status["state"] == "no signal"


def test_one_old_picture_does_not_count_as_back():
    """Real case: a frozen camera hands over one stored picture on every reconnect, and the console said "back" each time."""
    import time, numpy as np
    from mainship import cameras as C
    class Cap:
        def __init__(self, n): self.n = n
        def isOpened(self): return True
        def grab(self): self.n -= 1; time.sleep(.05); return self.n >= 0
        def retrieve(self): return True, np.zeros((8, 8, 3), np.uint8)
        def release(self): pass
    turns = iter([Cap(3), Cap(1), Cap(10 ** 6)]); s = C.LiveSource("x", opener=lambda *a: next(turns)); s.start()
    seen = []; t = time.monotonic()
    while time.monotonic() - t < 7: seen.append((s.reconnects, s.state)); time.sleep(.02)
    s.close(); assert (0, "live") in seen and (1, "live") not in seen and seen[-1] == (2, "live"), sorted(set(seen))
