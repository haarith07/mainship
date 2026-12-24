"""The top bar and the empty list must say what the picture says."""
import types, numpy as np
from mainship.engine import Engine

def state(alert=None, seen=True, confirmed=True, rejected=False):
    T = types.SimpleNamespace(id=1, last_t=5.0, bearing_only=True, hist=[], current={("gate", 7): 1}, verdict=dict(type="unknown", confirmed=False, rejected=rejected, pattern="hovering"))
    e = Engine.__new__(Engine); e.workers = []; e.fuser = types.SimpleNamespace(targets={1: T}); e.analyses = {("gate", 7): dict(confirmed=confirmed)} if seen else {}
    e.alerts = types.SimpleNamespace(by_target={1: 3} if alert else {}, alerts={3: dict(id=3, target=1, **alert)} if alert else {}); e.air = []; e.rids = []; e.flights = e.rid = None; e.site = {}
    return e._state(5.0, {})

def test_an_open_alert_counts_while_the_drone_is_out_of_sight():
    assert state(dict(status="open", decision=None), seen=False)["counts"]["alerts"] == 1
    assert state(dict(status="open", decision="confirm"))["counts"]["alerts"] == 1
    assert state(dict(status="open", decision="dismiss"))["counts"]["alerts"] == 0 and state(dict(status="lost", decision=None))["counts"]["alerts"] == 0

def test_a_possible_drone_is_mentioned_before_it_alerts():
    assert state()["targets"][0]["possible"]
    for k in (dict(confirmed=False), dict(rejected=True), dict(alert=dict(status="open", decision=None))): assert "possible" not in state(**k)["targets"][0]
