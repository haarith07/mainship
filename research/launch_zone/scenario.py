"""Builds one simulated incident for the mainship console (scenario.json)."""
import numpy as np, json
import origin
from origin import TYPES, CAMS, fly, observe, estimate, triangulate, zone_polygon, DT

rng = np.random.default_rng(3)
def pick(kind, want_turn=False, bearing=None, tries=400):
    for _ in range(tries):
        t, P, L = fly(kind, rng)
        if fly.turned != want_turn: continue
        if bearing is not None:
            b = np.degrees(np.arctan2(L[0], L[1])) % 360
            if abs((b - bearing + 180) % 360 - 180) > 20: continue
        obs = observe(P, kind, rng)
        if estimate(t, obs, kind) is not None: return t, P, L, obs
    raise RuntimeError(kind)

def build(kind, start, bearing, conf_range, tid):
    t, P, L, obs = pick(kind, bearing=bearing)
    idx = [i for i, r in enumerate(obs) if len(r) >= 2]
    i0 = idx[0]; pts = []; snaps = []
    for k, i in enumerate(idx):
        if k % 2: continue                       # ~2.5 Hz
        p = triangulate(obs[i]); rel = (t[i] - t[i0])
        pts.append([round(start + rel, 2), round(p[0]), round(p[1]), round(p[2])])
    for s in np.arange(4, (t[idx[-1]] - t[i0]) + 0.01, 2.0):
        sub = [obs[i] if t[i] - t[i0] <= s else [] for i in range(len(obs))]
        e = estimate(t, sub, kind)
        if e is None: continue
        cur = triangulate(obs[max(i for i in idx if t[i] - t[i0] <= s)])
        dist = float(np.linalg.norm(cur[:2])); closing = float(-(cur[:2] @ -e["back"]) / max(dist, 1))
        frac = min(1, s / 40); conf = conf_range[0] + (conf_range[1] - conf_range[0]) * frac
        snaps.append(dict(t=round(start + s, 1), heading=round(e["heading_deg"]), speed=round(e["speed"] * 3.6),
            alt=round(float(cur[2])), dist=round(dist), eta=round(dist / e["speed"]) if e["speed"] > 3 else None,
            conf=round(conf, 2), half=round(e["half_angle"], 1),
            zone=[[round(x), round(y)] for x, y in zone_polygon(e, 16)],
            likely=[round(e["likely"][0]), round(e["likely"][1])],
            dmin=round(e["dmin"] / 1000, 1), dmax=round(e["dmax"] / 1000, 1),
            back_brg=round(float(np.degrees(np.arctan2(e["back"][0], e["back"][1])) % 360))))
    return dict(id=tid, kind=kind, label=TYPES[kind]["label"], start=start, end=pts[-1][0], pts=pts, snaps=snaps,
                launch=[round(L[0]), round(L[1])])

def bird(tid, start, dur, centre):
    pts = []; c = np.array(centre, float); v = rng.normal(0, 1, 2); v = v / np.linalg.norm(v) * 9
    for k in range(int(dur * 2.5)):
        tt = k / 2.5; p = c + v * tt + np.array([np.sin(tt * 1.3), np.cos(tt * 0.9)]) * 25
        pts.append([round(start + tt, 2), round(p[0]), round(p[1]), round(40 + 10 * np.sin(tt))])
    return dict(id=tid, kind="bird", label="Bird-like target", start=start, end=pts[-1][0], pts=pts, snaps=[], rejected_at=start + 3)

tracks = [
    build("quadcopter", 0, 20, (0.62, 0.88), 1),
    build("delta_owa", 8, 95, (0.58, 0.93), 2),
    bird(3, 14, 22, (-600, 400)),
    build("fpv_quad", 46, 225, (0.55, 0.86), 4),
    bird(5, 70, 18, (500, -700)),
]
dur = max(tr["end"] for tr in tracks) + 4
json.dump(dict(duration=round(dur, 1), cams=[[round(c[0]), round(c[1])] for c in CAMS], tracks=tracks),
          open("scenario.json", "w"), separators=(",", ":"))
for tr in tracks: print(tr["id"], tr["kind"], tr["start"], tr["end"], len(tr["pts"]), len(tr["snaps"]))
print("duration", dur)
