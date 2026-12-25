"""Alert rules on hand-made targets (no video)."""
from types import SimpleNamespace as NS
import numpy as np
from mainship.alerts import AlertManager
from mainship.store import Store

def _an(): return dict(size_px=8, not_drone=0.0, pattern="steady", confirmed=True, duration=5.0, type="quadcopter", type_conf=0.8, n=10)

def _target(tid, t0, pos, cam, rid=None):
    T = NS(id=tid, first_t=t0 + 0.01, last_t=t0, current={(cam, tid)}, bearing_only=False, hist=[], rays={}, ray_from={},
           remote_id=rid, rid_state="broadcasting" if rid else None, kinematics=lambda: None)
    return T

def _step(am, targets, t, pos):
    for T in targets.values():
        if T.last_t >= t - 0.3:
            T.last_t = t; T.hist.append((t, np.array(pos[T.id], float)))
    am.update(t, targets, {k: _an() for T in targets.values() for k in T.current})

def test_same_remote_id_serial_folds_second_alert_into_first():
    am = AlertManager(Store(":memory:")); rid = dict(id="1581F5FKD229400QX", operator=[-900, 700])
    A = _target(1, 0.0, None, "cam1", rid); targets = {1: A}
    t = 0.0
    while t < 3: t = round(t + 0.2, 1); _step(am, targets, t, {1: (100, 400, 50)})
    assert [a["status"] for a in am.alerts.values()] == ["open"]
    t = 15.0; am.update(t, targets, {})                       # A gone for 12 s: its alert is lost
    assert am.alerts[1]["status"] == "lost"
    B = _target(2, t, None, "cam2", rid); targets[2] = B        # re-found 900 m away from where A was (no 3D merge)
    while t < 18: t = round(t + 0.2, 1); _step(am, targets, t, {2: (1000, 400, 50)})
    st = {i: a["status"] for i, a in am.alerts.items()}
    assert st == {1: "open", 2: "merged"} and am.alerts[1]["target"] == 2
    kinds = [e["kind"] for e in am.store.q("SELECT kind FROM events")]
    assert "alert_merged" in kinds

def test_different_serials_stay_two_alerts():
    am = AlertManager(Store(":memory:"))
    A = _target(1, 0.0, None, "cam1", dict(id="AAA")); B = _target(2, 0.0, None, "cam2", dict(id="BBB")); targets = {1: A, 2: B}
    t = 0.0
    while t < 3: t = round(t + 0.2, 1); _step(am, targets, t, {1: (100, 400, 50), 2: (900, 400, 50)})
    assert sorted(a["status"] for a in am.alerts.values()) == ["open", "open"]

def test_serial_merge_reopens_system_auto_rejection():
    am = AlertManager(Store(":memory:")); rid = dict(id="SER1")
    A = _target(1, 0.0, None, "cam1", rid); targets = {1: A}; t = 0.0
    while t < 3: t = round(t + 0.2, 1); _step(am, targets, t, {1: (100, 400, 50)})
    am.alerts[1]["status"] = "auto_rejected"                  # the system's own call, no operator decision
    B = _target(2, t, None, "cam2", rid); targets[2] = B
    while t < 6: t = round(t + 0.2, 1); _step(am, targets, t, {1: (100, 400, 50), 2: (1000, 400, 50)})
    assert am.alerts[1]["status"] == "open" and am.alerts[2]["status"] == "merged"

def test_alert_follows_live_piece_when_its_target_ends():
    am = AlertManager(Store(":memory:")); rid = dict(id="SER2")
    A = _target(1, 0.0, None, "cam1", rid); targets = {1: A}; t = 0.0
    while t < 3: t = round(t + 0.2, 1); _step(am, targets, t, {1: (100, 400, 50)})
    B = _target(2, t, None, "cam2", rid); targets[2] = B
    while t < 6: t = round(t + 0.2, 1); _step(am, targets, t, {1: (100, 400, 50), 2: (1000, 400, 50)})
    assert am.alerts[1]["target"] == 1                        # A still seen: the alert stays on it
    A.last_t = -99                                            # A ends; B goes on
    while t < 20: t = round(t + 0.2, 1); _step(am, targets, t, {2: (1000, 400, 50)})
    assert am.alerts[1]["target"] == 2 and am.alerts[1]["status"] == "open"

def test_single_camera_alerts_early_only_when_sure():
    for sure, want in ((True, 1), (False, 0)):
        am = AlertManager(Store(":memory:")); T = _target(1, 0.0, None, "cam1"); T.bearing_only = True
        for k in range(1, 25): T.last_t = k * 0.2; am.update(k * 0.2, {1: T}, {("cam1", 1): dict(_an(), sure=sure)})
        assert len(am.alerts) == want
