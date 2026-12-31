"""A shelter that looks like a drone must not alert; a drone that hovers, or takes off from the ground, must."""
import cv2, numpy as np
from mainship.still import Still, judge
from mainship.detect import Detection

def scene(x, y, tilt=0.0, seed=0, walker=None):
    g = np.full((360, 640), 150.0); g[250:] = 90; cv2.rectangle(g, (400, 180), (480, 250), 60, -1)
    if walker: cv2.rectangle(g, (walker, 60), (walker + 14, 130), 20, -1)
    c, s = np.cos(tilt), np.sin(tilt); arm = np.array([[-20, 0], [20, 0]]) @ np.array([[c, s], [-s, c]]) + [x, y]
    cv2.line(g, tuple(int(v * 16) for v in arm[0]), tuple(int(v * 16) for v in arm[1]), 30, 4, cv2.LINE_AA, 4); cv2.circle(g, (int(x * 16), int(y * 16)), 7 * 16, 20, -1, cv2.LINE_AA, 4)
    g += np.random.default_rng(seed).normal(0, 3, g.shape); return np.dstack([g] * 3).clip(0, 255).astype(np.uint8)
def look(S, i, x, y, w=44, h=18, dx=0, dy=0, found=True, tid=None, **k):
    f = scene(x, y, seed=i, **k); S.watch(i * .5, f)
    if not found: return None
    r = np.random.default_rng(i + 99).normal(0, .8, 2); return S.seen(i * .5, f, Detection(x + r[0] + dx, y + r[1] + dy, w, h, .7), tid)

def test_fixed_thing_is_recognised_and_released_when_it_moves():
    S = Still(); out = [look(S, i, 300, 100) for i in range(40)]; assert not any(out[:16]) and all(out[20:])
    assert not look(S, 40, 330, 90)                                                     # it takes off: judged as a drone at once

def test_someone_in_front_does_not_reset_it():
    S = Still(); out = [look(S, i, 300, 100, walker=292 if 25 <= i < 32 or 40 <= i < 46 else None) for i in range(70)]; assert all(out[20:])

def test_a_box_that_jumps_in_size_does_not_reset_it():
    S = Still(); out = [look(S, i, 300, 100, **(dict(w=90, h=40, dx=14, dy=8) if i % 7 > 3 else {})) for i in range(60)]; assert all(out[20:])

def test_found_late_is_known_at_once():
    S = Still(); [look(S, i, 300, 100, found=False) for i in range(30)]; assert look(S, 30, 300, 100)      # there all along, the detector only now says drone

def test_hovering_drone_is_never_fixed():
    for a in (3, 2, 1):
        S = Still(); assert not any(look(S, i, 300 + a * np.sin(i * .7), 100 + .7 * a * np.cos(i * .5), tilt=.04 * a * np.sin(i * 1.3)) for i in range(120))

def test_drone_arriving_at_an_empty_spot_and_in_front_of_scenery():
    for x, y in ((300, 100), (440, 215)):
        S = Still(); [look(S, i, 100, 60, found=False) for i in range(40)]; assert not any(look(S, 40 + i, x + i * .6, y) for i in range(14))

def test_a_drone_seen_flying_in_is_never_fixed_even_if_it_hangs_dead_still():
    S = Still(); assert not any(look(S, i, 200 + min(i, 20) * 5, 100, tid=7) for i in range(120))

def test_small_objects_are_left_alone():
    S = Still(); assert not any(look(S, i, 300, 100, w=18, h=9) for i in range(60))

def test_a_new_recording_starts_afresh():
    S = Still(); [look(S, i, 300, 100) for i in range(40)]; assert not look(S, 0, 300, 100) and len(S.old) == 1

def test_verdict():
    a = dict(pattern="hovering", confirmed=True); assert judge(dict(a), False)["confirmed"] and not judge(dict(a), True)["confirmed"]
    assert judge(dict(pattern="flapping (bird-like)", confirmed=False), True)["pattern"].startswith("flapping")

def test_a_parked_plane_does_not_alert_but_a_hovering_drone_does():
    """The whole camera worker: the detector says drone every time, surely, at 8 looks a second."""
    import types; from mainship.engine import CameraWorker
    for sway, alerts in ((0.0, False), (9.0, True)):
        w = CameraWorker(types.SimpleNamespace(id="gate", width=640, height=360), "none", dict(kind="none"), "wall")
        w._n = 0; w._tp = w._last_prev = 0.0; said = []
        for i in range(200):
            t = i / 8; x = 300 + sway * np.sin(i * .15); f = scene(x, 100, seed=i, tilt=.004 * sway * np.sin(i * .5)); r = np.random.default_rng(i).normal(0, .8, 2)
            w.t = t; w._process([Detection(x + r[0], 100 + r[1], 44, 18, .9)], f, t)
            a = next(iter(w.snapshot.values()))[2]; said.append(a["confirmed"] and (a["duration"] >= 10 or a["sure"]))
        assert any(said) == alerts
