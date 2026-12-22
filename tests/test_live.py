"""Live cameras that drop out, and computers too slow for the wing-beat check. The camera is a stand-in on 127.0.0.1."""
import http.server, threading, time
import cv2, numpy as np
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

def test_dropped_camera_comes_back():
    cam = MjpegCam(); w = CameraWorker(Camera("a", (0, 0, 4), 0, 10, 60, 160, 120), cam.url, {"kind": "motion"}, "wall")
    try:
        w.start(); assert wait(lambda: w.status["state"] == "live" and w.status["fps"] > 0)
        cam.on = False; assert wait(lambda: w.status["state"] == "no signal")
        cam.on = True; assert wait(lambda: w.status["state"] == "live" and w.status["reconnects"] >= 1) and w.is_alive()
    finally: w.stop = True; cam.close()

def test_track_survives_one_frame_a_second():
    tr = Tracker()
    for i in range(8): tr.update(i * 1.3, [Detection(100 + 45 * i, 100, 12, 8, .9)])
    assert len(tr.tracks) == 1 and len(next(iter(tr.tracks.values())).hist) == 8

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
