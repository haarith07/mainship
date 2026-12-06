"""mainship launch-zone estimator + simulator.
World: metres, x = east, y = north, z = up. Protected site at (0, 0).
Cameras report only angles (azimuth, elevation) to a drone — like a real optical sensor.
We triangulate, fit the drone's track, run it backwards and output a launch zone."""
import numpy as np

# per-type assumptions (simulation priors — tune with real data later)
TYPES = {
    #               speed m/s   alt m        launch dist km   visible km  turn prob  margin deg  label
    "delta_owa":    dict(v=(45, 55), alt=(80, 1500), d=(15, 60), R=6.0, turn=0.35, m=6,  label="Shahed-type"),
    "fpv_quad":     dict(v=(22, 33), alt=(8, 60),    d=(2, 10),  R=1.2, turn=0.15, m=8,  label="FPV (fibre)"),
    "quadcopter":   dict(v=(8, 16),  alt=(60, 250),  d=(1, 5),   R=1.6, turn=0.5,  m=20, label="Recon quad"),
    "fixed_wing_recon": dict(v=(25, 35), alt=(300, 1200), d=(8, 30), R=5.0, turn=0.5, m=20, label="Orlan-type"),
}
CAMS = np.array([[0, 0, 15]] + [[1500 * np.sin(a), 1500 * np.cos(a), 12] for a in np.radians([0, 90, 180, 270])], float)
SIGMA = np.radians(0.15)   # angular noise per measurement
DT = 0.2

def fly(kind, rng):
    """True trajectory from launch to the site. Returns (times, positions), launch point."""
    T = TYPES[kind]; v = rng.uniform(*T["v"]); alt = rng.uniform(*T["alt"])
    d = rng.uniform(*T["d"]) * 1000; brg = rng.uniform(0, 2 * np.pi)
    launch = np.array([d * np.sin(brg), d * np.cos(brg), 0.0])
    aim = rng.normal(0, 150, 2)                               # not aimed perfectly at the centre
    way = [launch[:2]]
    if rng.random() < T["turn"]:                              # one dog-leg somewhere before the site
        frac = rng.uniform(0.2, 0.85)
        mid = launch[:2] * (1 - frac) + aim * frac
        perp = np.array([-launch[1], launch[0]]) / d
        way.append(mid + perp * rng.normal(0, 0.35) * d * (1 - frac))
    way.append(aim)
    pts = [];
    for a, b in zip(way[:-1], way[1:]):
        L = np.linalg.norm(b - a); n = max(2, int(L / (v * DT)))
        pts.append(a + (b - a) * np.linspace(0, 1, n, endpoint=False)[:, None])
    P = np.concatenate(pts); climb = np.minimum(1, np.arange(len(P)) * v * DT / 2000)  # climbs over first 2 km
    P = np.column_stack([P, alt * climb])
    if kind == "quadcopter": P[:, :2] += np.column_stack([np.sin(np.arange(len(P)) * .01), np.cos(np.arange(len(P)) * .013)]) * 40
    fly.turned = len(way) > 2
    return np.arange(len(P)) * DT, P, launch

def observe(P, kind, rng):
    """Angles from each camera when the drone is within visible range and above the horizon."""
    R = TYPES[kind]["R"] * 1000; obs = []
    for i, p in enumerate(P):
        rays = []
        for c in CAMS:
            dvec = p - c; dist = np.linalg.norm(dvec)
            el = np.arcsin(dvec[2] / dist) if dist > 0 else 0
            if dist < R and el > np.radians(0.5) and rng.random() > 0.1:    # 10% dropped frames
                az = np.arctan2(dvec[0], dvec[1]) + rng.normal(0, SIGMA); el += rng.normal(0, SIGMA)
                rays.append((c, az, el))
        obs.append(rays)
    return obs

def triangulate(rays):
    """Least-squares point closest to all rays (needs 2+ cameras)."""
    A = np.zeros((3, 3)); b = np.zeros(3)
    for c, az, el in rays:
        d = np.array([np.cos(el) * np.sin(az), np.cos(el) * np.cos(az), np.sin(el)])
        M = np.eye(3) - np.outer(d, d); A += M; b += M @ c
    return np.linalg.solve(A, b)

def estimate(t, obs, kind, window=30.0):
    """Fit the first `window` seconds of the triangulated track, run it backwards → launch zone."""
    T = TYPES[kind]
    pts = [(ti, triangulate(r)) for ti, r in zip(t, obs) if len(r) >= 2]
    if len(pts) < 10: return None
    t0 = pts[0][0]; sel = [(ti - t0, p) for ti, p in pts if ti - t0 <= window]
    tt = np.array([s[0] for s in sel]); XY = np.array([s[1][:2] for s in sel])
    X = np.column_stack([np.ones_like(tt), tt])
    coef, res, *_ = np.linalg.lstsq(X, XY, rcond=None)
    p0, v = coef[0], coef[1]; speed = np.linalg.norm(v)
    resid = XY - X @ coef; s2 = (resid ** 2).sum() / max(len(tt) - 2, 1) / 2
    cov_v = s2 * np.linalg.inv(X.T @ X)[1, 1]
    sig_h = np.degrees(np.sqrt(cov_v) / max(speed, 1e-6))
    back = -v / max(speed, 1e-6)
    half = 2 * sig_h + T["m"]
    dmin, dmax = T["d"][0] * 1000, T["d"][1] * 1000
    likely = p0 + back * np.median([dmin, dmax])
    return dict(first_seen=p0, speed=speed, back=back, half_angle=half, dmin=dmin, dmax=dmax,
                likely=likely, heading_deg=float(np.degrees(np.arctan2(v[0], v[1])) % 360),
                alt=float(np.median([s[1][2] for s in sel])), n=len(sel))

def in_zone(e, launch):
    r = launch[:2] - e["first_seen"]; d = np.linalg.norm(r)
    ang = np.degrees(np.arccos(np.clip(r @ e["back"] / max(d, 1e-9), -1, 1)))
    return ang <= e["half_angle"] and d <= e["dmax"] + 1000, ang, d

def zone_polygon(e, n=24):
    a0 = np.arctan2(e["back"][0], e["back"][1]); h = np.radians(e["half_angle"])
    arc = lambda r: [e["first_seen"] + r * np.array([np.sin(a), np.cos(a)]) for a in np.linspace(a0 - h, a0 + h, n)]
    return np.array(arc(e["dmin"] * 0.0 + max(e["dmin"] - 2000, 500)) + arc(e["dmax"])[::-1])

def zone_area_km2(e):
    h = np.radians(e["half_angle"]); r0 = max(e["dmin"] - 2000, 500); r1 = e["dmax"]
    return h * (r1 ** 2 - r0 ** 2) / 1e6

def cross_track_km(e, launch):
    r = launch[:2] - e["first_seen"]; b = e["back"]; return abs(b[0] * r[1] - b[1] * r[0]) / 1000
