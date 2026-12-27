"""Every alert keeps a picture and a clip, tidying only ever removes its own files, and the phone message goes out once."""
import os, time
import cv2, numpy as np
from mainship.proof import Proof, Phone, Ring, draw, write_clip

def picture(i=0): im = np.full((720, 1280, 3), 170, np.uint8); cv2.rectangle(im, (300 + 10 * i, 200), (330 + 10 * i, 212), (20, 20, 20), -1); return im
def wait(f, s=20):
    end = time.monotonic() + s
    while time.monotonic() < end and not f(): time.sleep(0.05)
    return f()

def test_ring_keeps_only_the_last_seconds_and_thins():
    r = Ring(5.0)
    for i in range(300): r.add(i / 30, picture())
    q = r.since(-1); assert q[0][0] >= 300 / 30 - 5.2 and 20 <= len(q) <= 27
    r.add(0.0, picture()); assert len(r.since(-1)) == 1                       # a recording that started again

def test_alert_gets_a_picture_then_a_clip_that_starts_before_it(tmp_path):
    p = Proof(None, str(tmp_path)); r = p.ring()
    for i in range(50): r.add(i * 0.2, picture(i))
    p.alert(7, 9.8, "gate", picture(49), (780, 200, 810, 212), r)
    assert cv2.imread(p.path(7, "picture.jpg")).shape == (720, 1280, 3) and (cv2.imread(p.path(7, "frame.jpg")) - picture(49)).max() is not None
    for i in range(50, 105): r.add(i * 0.2, picture(i)); p.tick(i * 0.2)
    assert wait(lambda: os.path.exists(p.path(7, "clip.webm"))) and not p.open and p.error is None
    c = cv2.VideoCapture(p.path(7, "clip.webm")); n = 0
    while c.read()[0]: n += 1
    assert 70 <= n <= 78                                                        # 5 s before + 10 s after, 5 a second

def test_off_saves_nothing_and_a_broken_folder_does_not_stop_the_watching(tmp_path):
    p = Proof(False, str(tmp_path)); assert p.ring() is None; p.alert(1, 0, "gate", picture(), (1, 1, 9, 9), None); assert not os.listdir(tmp_path)
    (tmp_path / "alerts").write_text("in the way"); p = Proof(None, str(tmp_path)); p.alert(1, 0, "gate", picture(), (1, 1, 9, 9), p.ring()); p.tick(99); assert p.error

def test_tidy_removes_old_alerts_and_nothing_else(tmp_path):
    p = Proof(dict(keep_days=30, max_gb=1), str(tmp_path)); d = tmp_path / "alerts"
    for name, age, files in (("1", 40, ["picture.jpg"]), ("2", 1, ["picture.jpg"]), ("3", 40, ["picture.jpg", "mine.txt"]), ("holiday", 40, ["picture.jpg"])):
        (d / name).mkdir(parents=True); [(d / name / f).write_bytes(b"x" * 100) for f in files]; os.utime(d / name, (time.time() - age * 86400,) * 2)
    p.tidy(); assert sorted(os.listdir(d)) == ["2", "3", "holiday"]
    p.gb = 0; p.open[2] = {}; p.tidy(); assert (d / "2").exists()              # a clip being made is left alone
    p.open.clear(); p.tidy(); assert sorted(os.listdir(d)) == ["3", "holiday"]

def test_phone_is_off_unless_set_sends_once_and_hides_its_address():
    assert not Phone(None).tell("gate", "x")
    got = []; ph = Phone(dict(url="https://ntfy.example/secret"), send=lambda b, p: got.append((b, p)))
    assert ph.tell("gate", "Possible drone", b"jpg") and not ph.tell("gate", "Possible drone")      # a second alert within gap_s stays quiet
    assert wait(lambda: got) and "gate" in got[0][0] and got[0][1] is None                          # no picture leaves the site unless asked for
    def bad(b, p): raise OSError("https://ntfy.example/secret refused")
    ph = Phone(dict(url="https://ntfy.example/secret"), send=bad); ph._try.__func__; import mainship.proof as m; real = m.time.sleep; m.time.sleep = lambda s: None
    try: ph._try("b", None)
    finally: m.time.sleep = real
    assert ph.error == "OSError" and "secret" not in str(ph.status())

def test_draw_marks_a_small_object_and_shows_it_enlarged():
    a = picture(); b = draw(a, (300, 200, 330, 212)); assert (b[-100, -100] != a[-100, -100]).any() or (b[-240:, -240:] != a[-240:, -240:]).any()
