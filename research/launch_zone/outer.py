"""Does an outer ring of sensor posts fix the dog-leg problem?
Same simulator; we only change which cameras exist."""
import numpy as np, json
import origin
from origin import TYPES, fly, observe, estimate, in_zone, zone_area_km2

INNER = origin.CAMS.copy()
def ring(r_km, n, z=12):
    a = np.radians(np.arange(n) * 360 / n)
    return np.column_stack([r_km * 1000 * np.sin(a), r_km * 1000 * np.cos(a), np.full(n, z)])
LAYOUTS = {
    "site only (5 cams)": INNER,
    "+ 8 posts at 6 km": np.vstack([INNER, ring(6, 8)]),
    "+ 8 at 6 km + 12 at 14 km": np.vstack([INNER, ring(6, 8), ring(14, 12)]),
}
rng = np.random.default_rng(21); N = 150; out = {}
for name, cams in LAYOUTS.items():
    origin.CAMS = cams; out[name] = {}
    for kind in ("delta_owa", "fixed_wing_recon"):
        hit, hit_turn, area = [], [], []
        for _ in range(N):
            t, P, L = fly(kind, rng); turned = fly.turned
            e = estimate(t, observe(P, kind, rng), kind)
            if e is None: continue
            ok = in_zone(e, L)[0]; hit.append(ok); area.append(zone_area_km2(e))
            if turned: hit_turn.append(ok)
        out[name][TYPES[kind]["label"]] = dict(in_zone=f"{100*np.mean(hit):.0f}%", turned_drones=f"{100*np.mean(hit_turn):.0f}%", zone_km2=round(float(np.median(area))))
    print(name, out[name])
json.dump(out, open("outer_results.json", "w"), indent=1)
