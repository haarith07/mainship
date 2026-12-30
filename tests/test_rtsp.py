"""Real RTSP (H.264 over RTP) against our own stand-in camera: login, both transports, dropouts, freezes, clear reasons."""
import shutil, time, types
import numpy as np, pytest, yaml
from mainship import cameras as C, camera_cli as L
from fake_rtsp import RtspCam, h264
from test_cameras import wait

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg to make the test video")
PW = "p@ss:w/ rd#1"

@pytest.fixture(scope="module")
def frames(): return h264(None, seconds=3)

@pytest.mark.parametrize("kw", [dict(), dict(user="admin", password=PW), dict(tcp=False)])
def test_plays(frames, kw):
    c = RtspCam(frames, **kw)
    try: w, h, fps = L.probe(C.with_login(c.url, kw.get("user"), kw.get("password")))
    finally: c.close()
    assert (w, h) == (640, 360) and 10 < fps < 20                              # it really sends 15

def test_h265():
    """What many newer cameras send by default."""
    if "libx265" not in __import__("subprocess").run(["ffmpeg", "-v", "quiet", "-encoders"], capture_output=True, text=True).stdout: pytest.skip("no H.265 encoder here")
    c = RtspCam(h264(None, seconds=3, hevc=True), hevc=True)
    try: w, h, fps = L.probe(c.url)
    finally: c.close()
    assert (w, h) == (640, 360) and 10 < fps < 20

def test_cut_and_frozen_cameras_come_back(frames):
    c = RtspCam(frames, user="a", password=PW); s = C.LiveSource(C.with_login(c.url, "a", PW)); s.start()
    try:
        assert wait(lambda: s.state == "live"); c.cut(); assert wait(lambda: s.state == "no signal", 5)
        c.back(); assert wait(lambda: s.state == "live") and s.reconnects == 1
        c.freeze(); t = time.monotonic(); assert wait(lambda: s.state == "no signal", 8) and time.monotonic() - t < 7
        c.back(); assert wait(lambda: s.state == "live", 25)
    finally: s.close(); c.close()

def test_reasons(frames):
    c = RtspCam(frames, user="admin", password=PW); u = c.url
    try:
        assert C.rtsp_reason(C.with_login(u, "admin", PW)) == ""
        assert "wrong user name or password" in C.rtsp_reason(C.with_login(u, "admin", "nope"))
        assert "wants a user name" in C.rtsp_reason(u)
        assert "not at this stream address" in C.rtsp_reason(C.with_login(u.replace("/live", "/other"), "admin", PW))
        with pytest.raises(C.CameraError, match="wrong user name"): L.connect(url=u, user="admin", password="nope")
    finally: c.close()
    assert "closed" in C.rtsp_reason(u)

def test_added_from_the_command_line(frames, tmp_path, capsys):
    p = tmp_path / "s.yaml"; p.write_text("cameras: []\n"); c = RtspCam(frames, user="admin", password=PW)
    a = types.SimpleNamespace(config=str(p), url=c.url, host=None, user="admin", make=None, channel=1, name="gate", onvif_url=None)
    try: assert L.add(a, password=PW) == 0
    finally: c.close()
    out = capsys.readouterr(); assert "p@ss" not in out.out + out.err and "p%40ss" not in out.out + out.err
    assert yaml.safe_load(p.read_text())["cameras"][0]["width"] == 640

@pytest.mark.parametrize("make,path", [("hikvision", "/Streaming/Channels/101"), ("dahua", "/cam/realmonitor?channel=1&subtype=0"), ("reolink, older", "/h264Preview_01_main"), ("reolink, newer", "/Preview_01_main"),
                                       ("tapo", "/stream1"), ("axis", "/axis-media/media.amp"), ("uniview", "/unicast/c1/s0/live"), ("hanwha", "/profile2/media.smp"), ("no-name", "/11"),
                                       ("uniview camera", "/media/video1"), ("milesight", "/main"), ("i-pro", "/MediaInput/stream_1"), ("mobotix", "/stream/profile0"), ("avigilon", "/defaultPrimary?streamType=u")])
def test_found_without_naming_the_make(frames, make, path):
    c = RtspCam(frames, user="admin", password=PW, path=path)
    try:
        src, w, h, fps = L.connect(host=f"127.0.0.1:{c.port}", user="admin", password=PW); assert (w, h) == (640, 360) and src.endswith(path)
        n = c.logins_refused
        with pytest.raises(C.CameraError, match="wrong user name"): L.connect(host=f"127.0.0.1:{c.port}", user="admin", password="nope")
        assert c.logins_refused - n <= 2                      # the first question without a login, and ONE wrong password: never locks the account
    finally: c.close()

def test_recorder_channel_and_unknown_camera(frames):
    c = RtspCam(frames, path="/Streaming/Channels/301")
    try:
        assert L.connect(host=f"127.0.0.1:{c.port}", channel=3)[0].endswith("/301")
        with pytest.raises(C.CameraError, match="doesn't use a stream address"): L.connect(host=f"127.0.0.1:{c.port}", channel=2)
    finally: c.close()

@pytest.mark.parametrize("make,path,channel", [("uniview", "/media/video1", 1), ("uniview", "/unicast/c1/s0/live", 1), ("reolink", "/Preview_01_main", 1), ("hanwha", "/2/profile2/media.smp", 3), ("vigi", "/live/2/1/avm", 2)])
def test_a_named_make_tries_all_its_addresses(frames, make, path, channel):
    """Uniview cameras and Uniview recorders differ: choosing the make used to try the recorder's address only."""
    c = RtspCam(frames, user="admin", password=PW, path=path)
    try:
        assert L.connect(host=f"127.0.0.1:{c.port}", make=make, channel=channel, user="admin", password=PW)[0].endswith(path)
        n = c.logins_refused
        with pytest.raises(C.CameraError, match="wrong user name"): L.connect(host=f"127.0.0.1:{c.port}", make=make, channel=channel, user="admin", password="nope")
        assert c.logins_refused - n <= 2                      # never enough to lock the account
    finally: c.close()

def test_channel_two_never_shows_channel_one(frames):
    """An address without a channel in it always plays the first camera."""
    c = RtspCam(frames, path="/stream1")
    try:
        assert L.connect(host=f"127.0.0.1:{c.port}")[0].endswith("/stream1")
        with pytest.raises(C.CameraError, match="doesn't use a stream address"): L.connect(host=f"127.0.0.1:{c.port}", channel=2)
        with pytest.raises(C.CameraError, match="no address for channel 2"): L.connect(host=f"127.0.0.1:{c.port}", make="tapo", channel=2)
    finally: c.close()

MD5, SHA, BASIC = 'Digest realm="cam", nonce="n0nce"', 'Digest realm="cam", algorithm=SHA-256, nonce="n0nce"', 'Basic realm="cam"'
@pytest.mark.parametrize("offer", [(MD5, SHA), (SHA, MD5), (MD5, BASIC), (SHA,)])
def test_cameras_that_offer_several_logins(frames, offer):
    c = RtspCam(frames, user="admin", password=PW, offer=offer)
    try:
        src = L.connect(url=c.url, user="admin", password=PW)[0]; assert "127.0.0.1:%d" % c.port in src        # the camera's own address is saved, not the door's
        with pytest.raises(C.CameraError, match="wrong user name"): L.connect(url=c.url, user="admin", password="nope")
    finally: c.close()

def test_newer_login_keeps_playing_and_comes_back(frames):
    c = RtspCam(frames, user="admin", password=PW, offer=(SHA,)); s = C.LiveSource(C.with_login(c.url, "admin", PW), max_wait=1.0); s.start()
    try:
        assert wait(lambda: s.frames > 40); c.cut(); assert wait(lambda: s.state == "no signal"); n = s.frames; c.back(); assert wait(lambda: s.frames > n + 20)
    finally: s.close(); c.close()

def test_pasted_address_with_an_awkward_password(frames):
    pw = "p@ss/w#1?&%:x"; c = RtspCam(frames, user="admin", password=pw)
    try: assert L.connect(url=c.url.replace("://", f"://admin:{pw}@"))[1] == 640
    finally: c.close()

def _watch(cam, secs, **kw):
    s = C.LiveSource(cam.url, **kw); s.start(); n = 0; shapes = set(); t = time.time()
    while time.time() - t < secs:
        g = s.read(after=n, timeout=1.0)
        if g: n = g[0]; shapes.add(g[2].shape[:2])
    st = s.state; s.close(); cam.close(); return n, shapes, st, s.reconnects

def test_a_camera_with_sound(frames):
    n, shapes, st, re = _watch(RtspCam(frames, audio=True), 5); assert n > 20 and st == "live" and re == 0

def test_picture_size_changes_and_lost_packets(frames):
    small = h264(None, seconds=1, size="320x180"); n, shapes, st, re = _watch(RtspCam(frames + small, lose=.01), 8); assert n > 20 and st == "live"

def test_only_pictures_somebody_wants_are_unpacked():
    """A 30-a-second camera nobody is waiting for costs little, and a reader still gets a fresh picture at once."""
    class Cap:
        got = 0; i = 0
        def isOpened(self): return True
        def grab(self): time.sleep(1 / 60); self.i += 1; return True
        def retrieve(self): Cap.got += 1; return True, np.zeros((4, 4, 3), np.uint8)
        def release(self): pass
    s = C.LiveSource("x", opener=lambda *a: Cap()); s.start(); time.sleep(1.5); idle = Cap.got; assert 5 < idle < 40
    n = 0; t = time.monotonic()
    for _ in range(20): n, at, _f = s.read(after=n, timeout=1.0); assert time.monotonic() - at < 0.5
    assert time.monotonic() - t < 5; s.close()      # 0.4 s here; a borrowed Mac took 2.3
