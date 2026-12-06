import numpy as np
from mainship.geometry import Camera
from mainship.calibrate import solve
from mainship.geo import Site

TRUE = Camera("c", (10, -20, 12), 52.3, 4.1, 23.5, 1920, 1080, 1.7)
LMK = [(900, 1400, 40), (1600, 900, 25), (1250, 1700, 90), (700, 2100, 15)]

def obs(noise=0.0, n=4, rng=np.random.default_rng(3)):
    out = []
    for w in LMK[:n]:
        u, v, _ = TRUE.project(w); out.append(((u + rng.normal(0, noise), v + rng.normal(0, noise)), w))
    return out

def test_two_landmarks_exact():
    s = solve(Camera("c", TRUE.pos, 0, 0, 40, 1920, 1080), obs(0, 2))
    c = s["camera"]
    assert abs(c.azimuth - 52.3) < 1e-3 and abs(c.elevation - 4.1) < 1e-3 and abs(c.hfov - 23.5) < 1e-3 and abs(c.roll - 1.7) < 1e-3

def test_four_noisy_landmarks():
    s = solve(Camera("c", TRUE.pos, 0, 0, 40, 1920, 1080), obs(1.0, 4)); c = s["camera"]
    assert abs(c.azimuth - 52.3) < 0.05 and abs(c.elevation - 4.1) < 0.05 and abs(c.hfov - 23.5) < 0.1
    assert s["rms_px"] < 2.5 and s["error_m_at_1km"] < 1.0

def test_one_landmark_with_known_hfov():
    t = Camera("c", (0, 0, 10), 120, 3, 30, 1280, 720); w = (1500, -870, 60); u, v, _ = t.project(w)
    c = solve(Camera("c", (0, 0, 10), 0, 0, 30, 1280, 720), [((u, v), w)], fix_hfov=30)["camera"]
    assert abs(c.azimuth - 120) < 1e-3 and abs(c.elevation - 3) < 1e-3

def test_geo_roundtrip():
    s = Site(42.0679, 24.8508, 160); x, y, z = s.to_xyz(42.0779, 24.8708, 260)
    assert abs(y - 1110) < 3 and abs(x - 1653) < 5 and z == 100
    la, lo, al = s.to_lla(x, y, z); assert abs(la - 42.0779) < 1e-9 and abs(lo - 24.8708) < 1e-9
