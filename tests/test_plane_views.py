"""A bird close to one camera and a known plane in another camera's line of sight can cross by chance. That "object" must not alert (found on a Mac, 27 Dec 2026)."""
from types import SimpleNamespace as NS
import numpy as np
from mainship.alerts import AlertManager
from mainship.store import Store
from mainship.feeds import annotate


def a(confirmed=True, duration=4.0, size=8, sure=False): return dict(confirmed=confirmed, duration=duration, size_px=size, not_drone=0.0, pattern="straight transit", type="unknown", type_conf=.5, n=30, sure=sure)


def play(views, planes, bearing_only=False, s=6):
    """-> number of alerts for one object that moves steadily for some seconds"""
    st = Store(":memory:"); am = AlertManager(st); T = NS(id=1, bearing_only=bearing_only, current=set(views), first_t=1.0, last_t=1.0, hist=[], rays={}, plane_views=set(planes), aircraft=None, remote_id=None)
    for i in range(int(s * 5)):
        t = 1 + i / 5; T.last_t = t; T.hist.append((t, np.array([10.0 * t, 500.0, 100.0]))); am.update(t, {1: T}, views)
    return len(st.q("SELECT * FROM alerts"))


def test_a_view_of_a_known_plane_does_not_vouch():
    assert play({("cam1", 1): a(), ("cam2", 1): a()}, []) == 1                                         # two cameras on one unknown thing: alert
    assert play({("cam1", 1): a(False, .4), ("cam2", 1): a()}, [("cam2", 1)]) == 0                     # only the plane's view was convinced
    assert play({("cam1", 1): a(), ("cam2", 1): a()}, [("cam2", 1)]) == 0                              # one camera left, not followed long enough yet


def test_a_drone_in_front_of_a_plane_still_alerts():
    assert play({("cam1", 1): a(duration=12.0), ("cam2", 1): a()}, [("cam2", 1)]) == 1                 # one camera, long enough
    assert play({("cam1", 1): a(sure=True), ("cam2", 1): a()}, [("cam2", 1)]) == 1                     # one camera, sure of it
    assert play({("cam1", 1): a(), ("cam2", 1): a(), ("cam3", 1): a()}, [("cam2", 1)]) == 1            # two others still see it


def test_annotate_finds_the_view_that_points_at_the_plane():
    cam = lambda x: NS(pos=np.array([x, 0.0, 0.0]), placed=True); cams = {"cam1": cam(0.0), "cam2": cam(400.0)}; plane = np.array([400.0, 3000.0, 1000.0]); unit = lambda v: v / np.linalg.norm(v)
    T = NS(current={("cam1", 1), ("cam2", 1)}, rays={("cam1", 1): unit(np.array([300.0, 500.0, 120.0])), ("cam2", 1): unit(plane - cams["cam2"].pos)}, last_t=1.0, bearing_only=False, hist=[(1.0, np.array([300.0, 500.0, 120.0]))])
    flights = NS(current=lambda t: [dict(id="4ca9f1", callsign="LZ-PLV", x=400.0, y=3000.0, z=1000.0, t=t)])
    annotate({1: T}, 1.0, cams, flights); assert T.plane_views == {("cam2", 1)} and T.aircraft is None


def test_a_settled_bird_does_not_alert_when_its_best_view_ends():
    """20 s of wing beats in the nearest camera, then that camera loses it and only the far views are left (found with other camera noise, 28 Dec 2026)."""
    st = Store(":memory:"); am = AlertManager(st); T = NS(id=1, bearing_only=False, current=set(), first_t=1.0, last_t=1.0, hist=[], rays={}, aircraft=None, remote_id=None); opened = []
    near = dict(a(False, 20, 13), pattern="flapping (bird-like)", not_drone=.9)
    for i in range(100):
        t = 1 + i / 5; T.last_t = t; T.hist.append((t, np.array([10.0 * t, 500.0, 100.0]))); V = {("cam2", 1): a(), ("cam3", 1): a()}
        if t < 11: V[("cam1", 1)] = near
        T.current = set(V); am.update(t, {1: T}, V)
        if st.q("SELECT * FROM alerts"): opened.append(t)
    assert 15.5 < opened[0] < 17                                        # not at once; but if nothing says bird any more for 5 s, it alerts after all


def test_two_flickers_that_never_moved_wait_like_a_single_camera():
    """Blocks of compressed video at the horizon, in two cameras at once, on a real Mac (28 Dec 2026)."""
    still = lambda **k: dict(a(**k), moved=.2); V = lambda **k: {("cam2", 1): still(**k), ("cam3", 1): still(**k)}
    assert play(V(duration=2.3), []) == 0
    assert play(V(duration=12.0), []) == 1                                                             # still there after 10 s: a hovering drone does that
    assert play({k: dict(v, type="drone") for k, v in V(duration=2.3).items()}, []) == 1               # the detector says drone
    assert play({("cam2", 1): still(), ("cam3", 1): dict(a(), moved=3.0)}, []) == 1                    # one camera saw it move
