"""An alert can be answered after the drone has gone and after a restart, and the console says how many are waiting."""
from mainship.alerts import AlertManager
from mainship.store import Store

def _alert(s, status="lost", decision=None): return s.insert("INSERT INTO alerts(opened_at,status,decision,label) VALUES('2027-01-20T09:00:00',?,?,'Drone')", (status, decision))

def test_answers_survive_a_restart(tmp_path):
    p = str(tmp_path / "m.db"); s = Store(p); a = _alert(s); _alert(s, "open"); _alert(s, "merged"); _alert(s, "lost", "confirm"); assert s.unchecked() == 1
    s = Store(p); m = AlertManager(s); assert not m.alerts                     # a new start: nothing in memory
    assert m.decide(a, "dismiss", "sam") and s.unchecked() == 0
    r = s.q("SELECT * FROM alerts WHERE id=?", (a,), one=True); assert (r["decision"], r["operator"]) == ("dismiss", "sam") and r["decided_at"]
    assert not m.decide(999, "confirm") and not m.decide(a, "maybe")

def test_the_history_page_can_answer():
    import os, mainship
    h = open(os.path.join(os.path.dirname(mainship.__file__), "web", "history.html"), encoding="utf-8").read()
    assert 'data-say="confirm"' in h and 'data-say="dismiss"' in h and "ROLE!=='viewer'" in h
