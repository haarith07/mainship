"""The drawn box fits the object; cameras can be removed from the console."""
import os, cv2, numpy as np, yaml
from mainship.snug import snug

def sky(w=640, h=512):
    g = np.linspace(150, 205, h)[:, None] * np.ones((1, w)); g = g + np.random.default_rng(1).normal(0, 1.5, (h, w))
    im = np.dstack([g + 20, g, g - 20]).clip(0, 255).astype(np.uint8); cv2.rectangle(im, (0, 420), (w, h), (40, 70, 60), -1); return im

def test_loose_box_is_fitted():
    for colour in ((30, 30, 30), (250, 250, 250)):                       # dark and white drones
        im = sky(); cv2.rectangle(im, (300, 200), (322, 210), colour, -1)
        b = snug(im, (180, 60, 450, 340)); assert b and abs((b[0] + b[2]) / 2 - 311) < 4 and abs((b[1] + b[3]) / 2 - 205) < 4 and 20 < b[2] - b[0] < 45

def test_close_drone_is_boxed_whole():
    """Real case: a hovering Phantom, 120 px wide. The box used to shrink onto one motor or leg."""
    im = sky(); W = (245, 245, 245); D = (40, 40, 40)
    cv2.rectangle(im, (300, 185), (350, 205), W, -1)                                           # body
    for x in (268, 374): cv2.rectangle(im, (x, 176), (x + 10, 196), D, -1); cv2.line(im, (x + 5, 192), (325, 195), W, 5)      # motors on arms
    for x in (305, 340): cv2.line(im, (x, 212), (x - 4, 236), W, 4)                             # legs
    cv2.rectangle(im, (320, 212), (331, 222), D, -1)                                           # camera
    for box in ((255, 170, 392, 242), (120, 90, 420, 225)):                                    # one that fits, one far too big that cuts the legs off
        b = snug(im, box); assert b is None or (b[0] < 275 and b[2] > 375 and b[3] > 228), b
    assert snug(im, (120, 90, 420, 225)) is not None
    im = sky(); cv2.ellipse(im, (320, 200), (50, 26), 0, 0, 360, W, -1); cv2.rectangle(im, (326, 238), (334, 243), D, -1)       # a body, and one small loose piece under it
    b = snug(im, (120, 90, 430, 235)); assert b and b[2] - b[0] > 80, b

def test_part_of_a_close_drone_is_not_taken_for_the_drone():
    """Real case: a black drone against sunset clouds. The box shrank onto a small bright gap in it."""
    r = np.random.default_rng(1); c = cv2.GaussianBlur(r.normal(0, 1, (512, 640)).astype(np.float32), (0, 0), 22); c = 165 + 26 * c / c.std(); D = (22, 22, 24)
    for gap in (8, 22):
        im = np.dstack([c - 25, c, c + 20]).clip(0, 255).astype(np.uint8); cv2.ellipse(im, (320, 250), (70, 30), 0, 0, 360, D, -1); cv2.rectangle(im, (205, 238), (435, 256), D, -1)      # body, arms
        for x in (205, 418): cv2.rectangle(im, (x, 222), (x + 18, 280), D, -1)                  # motors and legs
        cv2.rectangle(im, (300, 258), (300 + gap, 260 + gap // 2), (200, 225, 245), -1); b = snug(im, (200, 220, 440, 284)); assert b and b[2] - b[0] > 200 and b[3] - b[1] > 45, b

def test_dark_drone_against_a_broken_sunset_sky_is_boxed_whole():
    """Real case: small bright clouds on a blue sky, a red light on the drone. The box shrank onto the light."""
    for seed in range(4):
        r = np.random.default_rng(seed); im = np.dstack([np.full((512, 640), v, np.uint8) for v in (170, 125, 85)])
        for _ in range(260): cv2.ellipse(im, (int(r.integers(0, 640)), int(r.integers(0, 512))), (int(r.integers(8, 24)), int(r.integers(5, 10))), 0, 0, 360, (150, 190, 225), -1)
        D = (38, 30, 26); cv2.ellipse(im, (320, 250), (46, 24), 0, 0, 360, D, -1); cv2.rectangle(im, (215, 236), (425, 247), D, -1)
        for x in (215, 412): cv2.rectangle(im, (x, 230), (x + 13, 282), D, -1)
        cv2.rectangle(im, (314, 258), (326, 263), (40, 40, 235), -1); b = snug(im, (200, 215, 440, 292)); assert b is None or b[2] - b[0] > 190, (seed, b)

def test_far_drone_in_a_loose_box_with_trees_is_still_fitted():
    im = sky(); r = np.random.default_rng(5)
    for x in range(0, 640, 5): cv2.line(im, (x, 420), (x, 385 + int(r.integers(0, 25))), (int(r.integers(20, 90)),) * 3, 2)          # treeline, on past both sides of the box
    cv2.rectangle(im, (300, 250), (318, 258), (30, 30, 30), -1); b = snug(im, (150, 90, 470, 440)); assert b and b[2] - b[0] < 50 and abs((b[0] + b[2]) / 2 - 309) < 5, b

def test_two_boxes_on_one_drone_make_one_track():
    from mainship.engine import CameraWorker; from mainship.detect import Detection
    im = sky(); cv2.rectangle(im, (300, 200), (322, 210), (30, 30, 30), -1); cv2.rectangle(im, (500, 100), (520, 109), (30, 30, 30), -1)
    a, b, c = Detection(315, 200, 270, 200, .9), Detection(311, 205, 28, 16, .4), Detection(510, 104, 26, 15, .5)
    out = CameraWorker._fitted([b, a, c], im); assert len(out) == 2 and c in out and max(d.conf for d in out) == .9     # same drone twice -> once; the other drone stays

def test_unclear_or_already_tight_is_left_alone():
    im = sky(); assert snug(im, (180, 60, 450, 340)) is None             # nothing in there
    cv2.rectangle(im, (300, 200), (340, 220), (30, 30, 30), -1); assert snug(im, (296, 196, 344, 224)) is None

def test_box_follows_between_looks_and_alert_rules_keep_the_detectors_box():
    from mainship.engine import CameraWorker; from mainship.geometry import Camera; from mainship.detect import Detection
    cam = Camera("a", (0, 0, 4), 0, 10, 80, 640, 512); w = CameraWorker(cam, "x", dict(kind="rfdetr", det="none"), "wall"); w._n = 0; w._tp = w._last_prev = 0
    im = sky(); cv2.rectangle(im, (300, 200), (322, 210), (30, 30, 30), -1); d = Detection(315, 200, 270, 280, 0.9); w._process([d], im, 1.0)
    assert (d.w, d.h) == (270, 280) and d.shown()[2] - d.shown()[0] < 45
    w.watched = __import__('time').monotonic(); im2 = sky(); cv2.rectangle(im2, (340, 230), (362, 240), (30, 30, 30), -1); b = w._where(1, d, im2); assert abs((b[0] + b[2]) / 2 - 351) < 4
    assert w._where(1, d, sky()) == b                                    # lost for a moment: stay put, don't jump back to the big box

SITE = """# my notes stay
site: {name: s, lat: 0.0, lon: 0.0, alt: 0}
clock: wall
auth: false
detector: {kind: motion}
db: %s

# the cameras
cameras:
  - id: one
    source: rtsp://u:p@127.0.0.1:9/a   # by the door
    pos: [0, 0, 4]
    azimuth: 0
    elevation: 10
    hfov: 80
  # about the second one
  - {id: two, source: "rtsp://127.0.0.1:9/b", pos: [0, 0, 4], azimuth: 0, elevation: 10, hfov: 80}
"""
def test_remove_camera(tmp_path):
    from fastapi.testclient import TestClient
    from mainship.engine import Engine; from mainship.server import create_app; from mainship.cameras import add_to_site, camera_entry
    p = tmp_path / "site.yaml"; p.write_text(SITE % (tmp_path / "x.db")); (tmp_path / "calibration.yaml").write_text("one: {azimuth: 90}\n")
    e = Engine(str(p)); c = TestClient(create_app(e)); gone = e.workers[0]
    assert c.delete("/api/setup/cameras/nope").status_code == 404
    assert c.delete("/api/setup/cameras/one").status_code == 200 and gone.stop and [w.cam.id for w in e.workers] == ["two"]
    t = p.read_text(); assert "my notes stay" in t and "about the second one" in t and "u:p@" not in t
    assert "one" not in (yaml.safe_load((tmp_path / "calibration.yaml").read_text()) or {})
    assert c.delete("/api/setup/cameras/two").status_code == 200 and yaml.safe_load(p.read_text())["cameras"] == []
    add_to_site(str(p), camera_entry("one", "rtsp://10.0.0.5/1", 640, 480)); assert [x.id for x in Engine(str(p)).cams] == ["one"]
    if os.name == "posix": assert p.stat().st_mode & 0o77 == 0

def test_only_admins_remove(tmp_path):
    from fastapi.testclient import TestClient
    from mainship.engine import Engine; from mainship.server import create_app; from mainship.auth import add_user
    p = tmp_path / "site.yaml"; p.write_text((SITE % (tmp_path / "x.db")).replace("auth: false", "auth: {users: users.yaml}"))
    add_user(str(tmp_path / "users.yaml"), "op", "long-password-123", "operator"); c = TestClient(create_app(Engine(str(p))))
    assert c.delete("/api/setup/cameras/one").status_code == 401
    assert c.post("/api/login", json=dict(username="op", password="long-password-123")).status_code == 200
    assert c.delete("/api/setup/cameras/one").status_code == 403

def test_something_else_where_the_drone_was_gets_no_box():
    """A slow computer, 2 Jan 2027: the drone had moved on, a bright leaf was where it had been, and the box jumped onto the leaf."""
    import types, time
    from mainship.engine import CameraWorker
    from mainship.detect import Detection
    f = np.full((720, 1280, 3), 30, "uint8"); f[402:414, 634:644] = 235; d = Detection(640, 400, 120, 50, .9, "drone", .9)
    me = types.SimpleNamespace(_snug=True, last_frame=None, watched=time.monotonic(), _marks={}); look = lambda ago: CameraWorker._where(me, 1, d, f, time.monotonic() - ago)
    assert look(5) is None and look(.1) is not None and look(.1)[2] - look(.1)[0] > 60 and not me._marks

def test_a_flat_box_already_fits_a_drone_seen_from_the_side():
    rng = np.random.default_rng(3); f = cv2.GaussianBlur(rng.integers(20, 110, (400, 800, 3), np.uint8), (5, 5), 0)          # leaves behind it
    cv2.rectangle(f, (300, 196), (480, 200), (150, 150, 150), -1); cv2.rectangle(f, (370, 190), (410, 222), (190, 190, 190), -1); cv2.rectangle(f, (300, 190), (316, 206), (250, 250, 250), -1)
    b = snug(f, (292, 184, 488, 230)); assert b is None or b[2] - b[0] > 120
