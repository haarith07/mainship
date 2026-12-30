"""Slow computers: fewer parts per look so looks stay frequent, a live picture that never waits for the detector, honest box colours."""
import time
import numpy as np
from mainship.detect import Detection
from mainship.engine import CameraWorker
from mainship.geometry import Camera
from mainship.look import Looker

def test_parts_adapt_to_the_computer():
    f = np.zeros((720, 1280, 3), np.uint8); k = Looker(4); k.watch(f); k.watch(f + 40)
    for _ in range(12): k.took(0.5 * (k.budget + 1), k.budget)            # half a second a pass: a slow laptop
    assert k.budget == 1
    seen, home = set(), 0
    for i in range(2 * len(k.T)):                                          # following something: it and the rest take turns
        k.watch(f + 40 * (i % 2)); p = k.pick(float(i), [(100, 100)]); assert len(p) == 1; seen.add(p[0]); home += p[0] == k.T[0]
    assert seen == set(k.T) and home >= len(k.T)
    for _ in range(20): k.took(0.02 * (k.budget + 1), k.budget)            # a fast one goes back to checking more
    assert k.budget == 4

class Src:
    state = "live"
    def __init__(self): self.n = 0
    def read(self, after=0, timeout=1.0): time.sleep(0.03); self.n += 1; return self.n, time.monotonic(), np.full((360, 640, 3), 90, np.uint8)

def test_picture_is_smooth_and_red_means_alert():
    import threading, cv2
    w = CameraWorker(Camera("a", (0, 0, 4), 0, 10, 60, 640, 360), 0, {"kind": "motion"}, "wall"); d = Detection(300, 180, 60, 40, .9, type="drone")
    a = dict(confirmed=True, type="drone", pattern="hovering"); w.snapshot = {7: (0.0, d, a, [(300, 180)])}
    threading.Thread(target=w._show, args=(Src(),), daemon=True).start(); got = set(); end = time.monotonic() + 1.5
    while time.monotonic() < end: w.watched = time.monotonic(); got.add(id(w.jpeg)) if w.jpeg else None; time.sleep(0.01)
    box = lambda: cv2.imdecode(np.frombuffer(w.jpeg, np.uint8), 1)[155:158, 300].max(0).astype(int)
    pics = []; end = time.monotonic() + 10.0                             # how fast depends on the machine; that they keep coming doesn't
    while time.monotonic() < end and len(pics) < 4:
        w.watched = time.monotonic()
        if w.jpeg and (not pics or pics[-1] is not w.jpeg): pics.append(w.jpeg)
        time.sleep(0.005)
    assert len(pics) >= 4, len(pics)                                       # no detector has run at all
    b, g, r = box(); assert g > 120 and r > 180                            # amber: possible drone, no alert yet
    w.alerting = {7}; time.sleep(0.4); w.stop = True; b, g, r = box(); assert r > 170 and g < 120
