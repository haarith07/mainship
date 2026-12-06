"""Camera calibration from landmarks.
You know where the camera is (measured). Click 2+ landmarks you also know the position of (a mast, a building
corner, a runway light) → solve where the camera points: azimuth, elevation, field of view, roll.
  1 landmark  → azimuth + elevation (hfov from the spec sheet, roll assumed 0)
  2 landmarks → + hfov + roll (exact)          3+ → least squares, and the residual tells you if a click is off."""
import numpy as np
from .geometry import Camera

def _residuals(cam, p, names, pts):
    for k, v in zip(names, p): setattr(cam, k, float(v))
    r = []
    for (u, v), w in pts:
        pr = cam.project(w)
        if pr is None: r += [1e4, 1e4]
        else: r += [pr[0] - u, pr[1] - v]
    return np.array(r)

def solve(cam: Camera, points, fix_hfov=None):
    """points: list of ((u, v) pixel, (x, y, z) world metres). Returns dict with the solved camera + errors."""
    if not points: raise ValueError("need at least one landmark")
    c = Camera(cam.id, cam.pos, cam.azimuth, cam.elevation, cam.hfov, cam.width, cam.height, 0.0)
    # initial guess: aim at the first landmark
    d = np.asarray(points[0][1], float) - np.asarray(c.pos, float)
    c.azimuth = float(np.degrees(np.arctan2(d[0], d[1])) % 360); c.elevation = float(np.degrees(np.arctan2(d[2], np.hypot(d[0], d[1]))))
    if fix_hfov: c.hfov = float(fix_hfov)
    names = ["azimuth", "elevation"] + ([] if (fix_hfov or len(points) < 2) else ["hfov", "roll"])
    p = np.array([getattr(c, k) for k in names], float); lam = 1e-2
    r = _residuals(c, p, names, points); cost = r @ r
    for _ in range(200):                                   # Levenberg–Marquardt, numeric Jacobian
        J = np.zeros((len(r), len(p)))
        for j in range(len(p)):
            dp = np.zeros_like(p); dp[j] = 1e-4
            J[:, j] = (_residuals(c, p + dp, names, points) - r) / 1e-4
        g = J.T @ r; Hm = J.T @ J
        step = np.linalg.solve(Hm + lam * np.diag(np.diag(Hm) + 1e-9), -g)
        pn = p + step
        if "hfov" in names: pn[names.index("hfov")] = np.clip(pn[names.index("hfov")], 1, 170)
        rn = _residuals(c, pn, names, points); cn = rn @ rn
        if cn < cost: p, r, cost, lam = pn, rn, cn, lam * 0.3
        else: lam *= 10; _residuals(c, p, names, points)
        if np.abs(step).max() < 1e-7: break
    _residuals(c, p, names, points)
    c.azimuth %= 360
    per = [float(np.hypot(r[2 * i], r[2 * i + 1])) for i in range(len(points))]
    rms = float(np.sqrt(np.mean(np.square(per))))
    deg_per_px = c.hfov / c.width
    return dict(camera=c, solved=names, residual_px=[round(x, 2) for x in per], rms_px=round(rms, 2),
                approx_error_deg=round(rms * deg_per_px, 3),
                error_m_at_1km=round(1000 * np.radians(rms * deg_per_px), 1),
                exact=len(points) * 2 == len(names))
