"""One bad box is not wings, and a person's answer is never overruled. Real v0.1 boxes of a drone in front of trees, 10 looks a second: in look 25 the
model drew one box round two drones, and until 2 Jan 2027 that closed the alert as "beating its wings like a bird"."""
import types, numpy as np
from mainship.track import Tracker, analyse
from mainship.detect import Detection
from mainship.alerts import AlertManager
from mainship.store import Store
REAL = [[800, 414, 235, 73, 0.9], [796, 408, 247, 77, 0.89], [775, 402, 273, 79, 0.91], [761, 395, 222, 74, 0.91], [735, 388, 276, 78, 0.91], [730, 380, 246, 74, 0.88], [687, 371, 223, 74, 0.89], [659, 367, 245, 88, 0.83], [648, 361, 253, 80, 0.88], [629, 363, 263, 74, 0.83], [638, 359, 274, 88, 0.87], [642, 360, 239, 77, 0.88], [653, 357, 276, 74, 0.86], [658, 352, 246, 80, 0.91], [686, 355, 267, 78, 0.89], [683, 355, 259, 76, 0.88], [718, 351, 266, 80, 0.86], [736, 353, 252, 82, 0.91], [768, 346, 253, 79, 0.9], [782, 346, 272, 73, 0.9], [795, 341, 257, 75, 0.87], [813, 344, 277, 82, 0.87], [822, 336, 276, 71, 0.91], [811, 337, 240, 69, 0.87], [803, 374, 238, 158, 0.56], [788, 331, 266, 76, 0.89], [759, 335, 262, 73, 0.88], [728, 336, 236, 70, 0.91], [685, 340, 237, 70, 0.92], [681, 346, 245, 75, 0.92], [639, 352, 224, 67, 0.9], [624, 357, 250, 67, 0.92], [612, 361, 211, 68, 0.91], [618, 365, 228, 70, 0.91], [618, 369, 233, 63, 0.91], [610, 370, 223, 66, 0.91], [636, 372, 226, 64, 0.91], [641, 374, 221, 60, 0.9], [660, 377, 204, 62, 0.93], [678, 380, 233, 64, 0.89], [707, 383, 212, 59, 0.89], [708, 384, 226, 61, 0.91], [735, 390, 221, 67, 0.89], [745, 394, 211, 64, 0.86], [745, 396, 210, 64, 0.88], [765, 396, 208, 64, 0.87], [751, 397, 209, 64, 0.87], [744, 400, 208, 59, 0.89]]

def follow(boxes, fps=10):
    tr = Tracker(); tr.interval = 1 / fps; out = []
    for i, (x, y, w, h, p) in enumerate(boxes):
        tr.update(i / fps, [Detection(x, y, w, h, p, "drone", p)]); T = max(tr.tracks.values(), key=lambda k: len(k.hist)); out.append(analyse(T, 1 / fps))
    return out
def test_one_bad_box_is_not_wings():
    a = follow(REAL); assert len(a) == 48 and not [x for x in a if x["pattern"].startswith("flapping")] and a[-1]["confirmed"]
def test_steady_wings_are_still_wings():
    for hz in (2, 3, 4):
        b = [(200 + 3 * i, 200, 40 * (1 + .35 * np.sin(2 * np.pi * hz * i / 10 + .4)), 20, .6) for i in range(45)]; assert follow(b)[-1]["pattern"].startswith("flapping"), hz
def test_wings_with_a_bad_box_too_are_still_wings():
    b = [[200 + 3 * i, 200, 40 * (1 + .35 * np.sin(2 * np.pi * 3 * i / 10 + .4)), 20, .6] for i in range(45)]; b[30][2] *= 2; assert follow(b)[-1]["pattern"].startswith("flapping")

def run(tmp_path, answer):
    m = AlertManager(Store(str(tmp_path / f"{answer}.db"))); T = types.SimpleNamespace(id=1, current={("yard", 1)}, last_t=0, first_t=.01, bearing_only=True, hist=[], rays={}, ray_from={})
    look = lambda t, **k: (setattr(T, "last_t", t), m.update(t, {1: T}, {("yard", 1): dict(dict(size_px=80, not_drone=0, pattern="hovering", confirmed=True, duration=20, type="drone", type_conf=.9, n=50, moved=2), **k)}))
    for i in range(30): look(i * .2)
    (aid, a), = m.alerts.items(); assert a["status"] == "open"
    if answer: m.decide(aid, answer, "guard")
    for i in range(30, 70): look(i * .2, pattern="flapping (bird-like)", confirmed=False)
    return T.verdict, m.alerts[aid]["status"]
def test_a_persons_yes_is_never_overruled(tmp_path):
    v, s = run(tmp_path, "confirm"); assert s == "open" and not v["rejected"]
def test_without_an_answer_a_bird_is_still_closed(tmp_path):
    v, s = run(tmp_path, None); assert s == "auto_rejected" and v["rejected"]
