import numpy as np, json
from origin import TYPES, fly, observe, estimate, in_zone, zone_area_km2, cross_track_km
rng = np.random.default_rng(7); N = 200; rows = {}
for kind in TYPES:
    hit = []; hit_straight = []; ct = []; area = []; herr = []; seen = 0
    for _ in range(N):
        t, P, L = fly(kind, rng)
        turned = len(P) and False
        obs = observe(P, kind, rng); e = estimate(t, obs, kind)
        if e is None: continue
        seen += 1
        ok, ang, d = in_zone(e, L); hit.append(ok)
        if not fly.turned: hit_straight.append(ok); ct.append(cross_track_km(e, L)); area.append(zone_area_km2(e))
        # true heading of the leg the drone was on when first seen
        i0 = next(i for i, r in enumerate(obs) if len(r) >= 2)
        tv = P[min(i0 + 20, len(P) - 1), :2] - P[i0, :2]
        th = np.degrees(np.arctan2(tv[0], tv[1])) % 360
        herr.append(abs((e["heading_deg"] - th + 180) % 360 - 180))
    rows[kind] = dict(label=TYPES[kind]["label"], tracked=f"{seen}/{N}",
        heading_err_deg=round(float(np.median(herr)), 2),
        launch_in_zone=f"{100*np.mean(hit):.0f}%", in_zone_if_no_turn=f"{100*np.mean(hit_straight):.0f}%",
        cross_track_km_median=round(float(np.median(ct)), 2),
        zone_km2_median=round(float(np.median(area)), 1))
    print(kind, rows[kind])
json.dump(rows, open("origin_results.json", "w"), indent=1)
