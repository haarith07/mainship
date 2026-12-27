import os, sys, json
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.store import Store
from tools import trial_report as R

S = datetime(2027, 1, 20, 9); E = S + timedelta(days=5); iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S")

def site(tmp_path, alerts, hours=120.0):
    db = str(tmp_path / "s.db"); st = Store(db)
    for at, dec in alerts: st.insert("INSERT INTO alerts(opened_at,decision,cameras,status) VALUES(?,?,?,?)", (iso(at), dec, json.dumps(["yard"]), "open"))
    left, i = hours, 0
    while left > 0: st.insert("INSERT INTO watched VALUES(?,?,?)", ((S + timedelta(hours=i)).strftime("%Y-%m-%dT%H"), "yard", 3600 * min(1, left))); left -= 1; i += 1
    return db

flights = [(S + timedelta(hours=h), S + timedelta(hours=h, minutes=2), f"flight {h}") for h in (1, 2, 3, 4, 5)]
got = lambda marks: [m[3] for m in marks]

def test_a_good_trial_passes(tmp_path):
    db = site(tmp_path, [(f[0] + timedelta(seconds=4), "confirm") for f in flights[:4]] + [(S + timedelta(hours=30), "dismiss"), (S + timedelta(hours=40), "confirm")])
    m = R.measure(db, S, E, ["yard"], flights); assert (m["false"], m["real"], m["unchecked"], round(m["hours"])) == (1, 1, 0, 120)
    assert got(R.judge(m)) == ["pass"] * 4

def test_unchecked_or_short_is_never_a_pass(tmp_path):
    m = R.measure(site(tmp_path, [(S + timedelta(hours=30), None)]), S, E, ["yard"]); assert got(R.judge(m))[:3] == ["open"] * 3
    (tmp_path / "b").mkdir(); m = R.measure(site(tmp_path / "b", [], hours=5), S, S + timedelta(hours=5), ["yard"]); assert got(R.judge(m))[0] == "open"

def test_too_many_false_alerts_and_missed_flights(tmp_path):
    m = R.measure(site(tmp_path, [(S + timedelta(hours=10 + i), "dismiss") for i in range(15)]), S, E, ["yard"], flights); assert got(R.judge(m))[:2] == ["miss", "miss"]
    assert m["per10"] == 1.25

def test_a_dismissed_alert_does_not_catch_a_flight_and_still_counts(tmp_path):
    m = R.measure(site(tmp_path, [(flights[0][0] + timedelta(seconds=3), "dismiss")]), S, E, ["yard"], flights); assert m["flights"][0]["seconds"] is None and m["false"] == 1

def test_page_escapes_names_and_the_command_runs(tmp_path, capsys):
    db = site(tmp_path, []); (tmp_path / "f.csv").write_text("start,end,note\n2027-01-20T10:00:00,2027-01-20T10:02:00,<b>yard</b>\n"); out = str(tmp_path / "r.html")
    R.main(["--db", db, "--site", "<script>x", "--start", "2027-01-20T09:00", "--end", "2027-01-25T09:00", "--cameras", "yard", "--flights", str(tmp_path / "f.csv"), "--out", out])
    h = open(out, encoding="utf-8").read(); assert "<script>" not in h and "<b>yard" not in h and "Can&" not in h[:300]; assert "written" in capsys.readouterr().out

def test_hours_add_up(tmp_path):
    st = Store(str(tmp_path / "h.db")); st.watched(["a", "b"], 60); st.watched(["a"], 60)
    r = {x["camera"]: x["seconds"] for x in st.q("SELECT camera, SUM(seconds) seconds FROM watched GROUP BY camera")}; assert r == {"a": 120.0, "b": 60.0}


def test_a_tester_only_needs_the_site_name(tmp_path, capsys):
    import time
    from mainship.store import Store
    from tools import trial_report as R
    db = str(tmp_path / "m.db"); s = Store(db); s.watched(["yard", "gate"], 60); out = str(tmp_path / "r.html")
    R.main(["--db", db, "--site", "Hill Farm", "--out", out]); page = open(out, encoding="utf-8").read()
    assert "Hill Farm" in page and "gate, yard" in page and "Passed" not in capsys.readouterr().out


def test_an_empty_log_says_what_to_do(tmp_path):
    import pytest
    from mainship.store import Store
    from tools import trial_report as R
    db = str(tmp_path / "m.db"); Store(db)
    with pytest.raises(SystemExit, match="watch a camera"): R.main(["--db", db, "--site", "x"])
