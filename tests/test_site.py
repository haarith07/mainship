"""End-to-end on the synthetic 3-camera site (needs: python tools/make_test_site.py --out data/demo). ~40 s.
Scenario: Shahed-type inbound (no Remote ID), recon quad hovering (broadcasts Remote ID), bird close to cam1,
light aircraft crossing high (broadcasts ADS-B)."""
import json, os
import numpy as np, pytest
from mainship.engine import run_offline

D = "data/demo"
pytestmark = pytest.mark.skipif(not os.path.exists(f"{D}/site.yaml"), reason="run tools/make_test_site.py first")

def test_demo_site_end_to_end():
    truth = {k: np.array(v) for k, v in json.load(open(f"{D}/truth.json"))["truth"].items()}
    fuser, am, _, store = run_offline(f"{D}/site.yaml")
    found = {}
    for tg in fuser.targets.values():
        if len(tg.hist) < 50: continue
        pts = np.array([[t, *p] for t, p in tg.hist])
        for k, arr in truth.items():
            err = np.median([np.linalg.norm(arr[np.argmin(abs(arr[:, 0] - r[0])), 1:] - r[1:]) for r in pts])
            if err < 15: found[k] = (tg, err)
    assert set(found) >= {"delta_owa", "quadcopter", "aircraft"}, found.keys()
    alerts = {a["target_id"]: a["status"] for a in store.q("SELECT target_id, status FROM alerts")}
    assert alerts[found["delta_owa"][0].id] == "open"
    assert alerts[found["quadcopter"][0].id] == "open"
    # the bird circles close to cam1 only: it must be recognised and must never hold an open alert
    birds = [T for T in fuser.targets.values() if getattr(T, "verdict", {}).get("rejected")]
    assert birds and all(T.verdict["pattern"].startswith("flapping") for T in birds)
    assert sum(1 for s in alerts.values() if s == "open") == 2           # exactly the two drones, no false alarms
    assert len(alerts) == 2                                              # nothing else ever alerted (plane, bird, ghosts)
    # flight data: the plane is labelled and never alerts
    plane = found["aircraft"][0]
    assert plane.aircraft and plane.aircraft["callsign"] == "LZ-PLV" and plane.id not in alerts
    # Remote ID: the quad broadcasts (serial + pilot position), the Shahed-type is silent
    quad, shahed = found["quadcopter"][0], found["delta_owa"][0]
    assert quad.rid_state == "broadcasting" and quad.remote_id["id"] == "1581F5FKD229400QX" and quad.remote_id["operator"] == [-900, 700]
    assert shahed.rid_state == "silent"
    z = found["delta_owa"][0].launch_zone("delta_owa")
    assert z and abs((z["bearing"] - 43 + 180) % 360 - 180) < 5          # true approach bearing ≈ 043°
    assert am.decide(next(iter(am.alerts)), "confirm", "test", "unit test")
