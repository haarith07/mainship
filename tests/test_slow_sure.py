"""A slow computer (under about 1 look a second) can be sure of a drone too: before 27 Dec 2026 its rule needed 5 looks in 4 s, which it never has."""
from mainship.detect import Detection
from mainship.track import Tracker, analyse

def look(rate, conf=0.85, seconds=8, miss=(), step=20):
    tr = Tracker(); a = None
    for i in range(int(seconds * rate) + 1):
        d = [] if i in miss else [Detection(200 + step * i, 200 + 9 * (i % 3), 40, 18, conf, "drone", conf)]
        tr.update(i / rate, d)
        for T in tr.tracks.values():
            if d: a = analyse(T, tr.interval); a["at"] = i / rate
            if d and a.get("sure"): return a["at"]
    return None

def test_sure_at_one_look_a_second_and_slower():
    assert look(1.0) <= 5 and look(0.7) <= 7

def test_not_sure_when_the_detector_is_not():
    assert look(1.0, conf=0.6) is None and look(0.7, conf=0.6) is None

def test_nothing_changes_on_a_fast_computer():
    assert 3 <= look(5.0) <= 4.2
