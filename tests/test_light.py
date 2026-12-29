"""A camera that can't see says so and raises nothing; a dim but usable one is left alone."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.detect import Detection
from mainship.light import Light

def pic(level, glare=0, seed=0):
    f = np.clip(np.random.default_rng(seed).normal(level, 2, (540, 960, 3)), 0, 255).astype(np.uint8)
    if glare: f[200:260, 600:760] = glare
    return f

def test_the_dark_webcam_is_dark_after_ten_seconds():
    L = Light(); got = [L.look(t, pic(4, 113)) for t in range(14)]; assert got[:10] == [False] * 10 and got[-1]

def test_dusk_night_vision_and_a_hand_over_the_lens_are_not():
    for level in (19, 35, 90): L = Light(); assert not any(L.look(t, pic(level)) for t in range(40))
    L = Light(); assert not any(L.look(t, pic(3 if 5 <= t < 12 else 90)) for t in range(40))
    L = Light(); assert not any(L.look(t, np.vstack([pic(3)[:300], pic(150)[300:]])) for t in range(40))      # a black sky over a lit yard

def test_light_comes_back():
    L = Light(); [L.look(t, pic(4)) for t in range(15)]; assert L.dark; got = [L.look(t, pic(60)) for t in range(15, 22)]; assert not got[-1]

def worker():
    from mainship.engine import CameraWorker; from mainship.geometry import Camera
    w = CameraWorker(Camera("c", (0, 0, 3), 0, 0, 60, 960, 540), "x", dict(kind="motion"), "video"); w._n = 0; w._tp = w._last_prev = 0.0; return w

def test_no_alert_from_a_dark_camera_and_its_status_says_why():
    def play(level):
        w = worker(); late = False
        for i in range(200):
            t = i / 10; w._process([Detection(100 + 3 * i, 200 + 5 * np.sin(i / 4), 30, 14, 0.9, "drone")], pic(level, seed=i % 5), t)
            if t > 12: late |= any(a["confirmed"] for _, _, a, _ in w.snapshot.values())
        return late, w.status.get("dark")
    assert play(90) == (True, False) and play(4) == (False, True)

def test_cloud_is_told(tmp_path):
    from types import SimpleNamespace as N
    from mainship.cloud import Cloud
    from mainship.store import Store
    e = N(dir=str(tmp_path), store=Store(":memory:"), workers=[N(cam=N(id="a"), source=0, status=dict(state="live", dark=True)), N(cam=N(id="b"), source=0, status=dict(state="live"))])
    assert Cloud(e, lambda *a: (0, {})).beat()["cameras"] == [dict(id="a", ok=False, why="dark"), dict(id="b", ok=True)]
