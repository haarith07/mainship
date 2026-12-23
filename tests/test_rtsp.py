"""Real RTSP (H.264 over RTP) against our own stand-in camera: login, both transports, dropouts, freezes, clear reasons."""
import shutil, time, types
import pytest, yaml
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
