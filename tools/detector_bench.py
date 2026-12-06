"""Frame-level detector benchmark on test-range scenarios: motion detector vs trained detector.
    python tools/detector_bench.py hard_weather baseline --frames 40 --rfdetr models/det_rfdetr.pth
For sampled frames of every camera, projects the ground truth into the image and counts, per detector:
  drone recall       = visible drones that got a box
  non-drone hits     = boxes on birds / aircraft (the later stages must reject these)
  clutter / frame    = boxes on nothing at all (clouds, noise, shake)
SYNTHETIC scenes. The motion detector sees every frame (it needs history); the trained detector only the sampled ones."""
import argparse, json, os, sys, time
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.geometry import Camera
from mainship.detect import MotionDetector
from tools.scenarios import SPAN

def truth_in_frame(meta, cam, f):
    out = []
    for name, rows in meta["truth"].items():
        t, x, y, z = rows[min(f, len(rows) - 1)]
        pr = cam.project(np.array([x, y, z]))
        if pr is None: continue
        u, v, d = pr
        if not (0 <= u < cam.width and 0 <= v < cam.height): continue
        o = meta["objects"][name]; s = SPAN[o["kind"]] * cam.f / d
        out.append(dict(name=name, role=o["role"], u=u, v=v, size=s))
    return out

def match(dets, objs):
    used = set(); res = {"drone_seen": 0, "drone_hit": 0, "other_hit": 0, "clutter": 0, "by_size": []}
    for o in objs:
        if o["role"] == "drone": res["drone_seen"] += 1
    for d in dets:
        best = None
        for i, o in enumerate(objs):
            r = max(8.0, 0.75 * max(o["size"], d.w, d.h))
            dist = np.hypot(d.x - o["u"], d.y - o["v"])
            if dist <= r and (best is None or dist < best[0]): best = (dist, i)
        if best is None: res["clutter"] += 1; continue
        i = best[1]
        if i in used: continue
        used.add(i)
        if objs[i]["role"] == "drone": res["drone_hit"] += 1
        else: res["other_hit"] += 1
    for i, o in enumerate(objs):
        if o["role"] == "drone": res["by_size"].append((o["size"], i in used))
    return res

def bench(d, n_frames, rf, hybrid=False):
    meta = json.load(open(f"{d}/truth.json")); cams = [Camera(**{k: c[k] for k in ("id", "pos", "azimuth", "elevation", "hfov", "width", "height", "roll") if k in c}) for c in meta["cams"]]
    total = {}; t_rf = 0.0; n_rf = 0; t_hy = [0.0]; n_fr = 0; n_chk = 0
    for cam in cams:
        cap = cv2.VideoCapture(f"{d}/{cam.id}.mp4"); N = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        sample = set(np.linspace(20, N - 1, n_frames).astype(int).tolist())
        md = MotionDetector(min_area=2, max_area=5000, warmup=10, thresh=14)
        hy = None
        if hybrid:
            from mainship.detect import HybridDetector
            hy = HybridDetector(None, rf=rf, conf=rf.conf, motion=dict(min_area=2, max_area=5000, warmup=10, thresh=14))
        for f in range(N):
            ok, fr = cap.read()
            if not ok: break
            mdets = md(fr)
            hdets = None
            if hy is not None:
                t0 = time.time(); hdets = [x for x in hy(fr) if x.type != "not_drone"]; t_hy[0] += time.time() - t0
            if f not in sample: continue
            objs = truth_in_frame(meta, cam, f)
            runs = (("motion", mdets),) + ((("hybrid", hdets),) if hy is not None else ((("trained", None),) if rf else ()))
            for name, dets in runs:
                if dets is None:
                    t0 = time.time(); dets = rf(fr); t_rf += time.time() - t0; n_rf += 1
                r = match(dets, objs); acc = total.setdefault(name, {"frames": 0, "drone_seen": 0, "drone_hit": 0, "other_hit": 0, "clutter": 0, "by_size": []})
                acc["frames"] += 1
                for k in ("drone_seen", "drone_hit", "other_hit", "clutter"): acc[k] += r[k]
                acc["by_size"] += r["by_size"]
        if hy is not None:
            n_fr += f + 1; n_chk += hy.checks
            print(f"  {meta['scenario']} {cam.id}: {f + 1} frames, {hy.checks} checks, {t_hy[0]:.0f} s so far", flush=True)
    if hybrid: total["hybrid"]["s_per_frame_cpu"] = round(t_hy[0] / max(n_fr, 1), 3); total["hybrid"]["checks_per_frame"] = round(n_chk / max(n_fr, 1), 3)
    for name, a in total.items():
        s = np.array([x for x, _ in a["by_size"]]); h = np.array([y for _, y in a["by_size"]], bool)
        a["recall"] = round(a["drone_hit"] / max(a["drone_seen"], 1), 3)
        a["recall_lt3px"] = round(float(h[s < 3].mean()), 3) if (s < 3).any() else None
        a["recall_ge3px"] = round(float(h[s >= 3].mean()), 3) if (s >= 3).any() else None
        a["clutter_per_frame"] = round(a["clutter"] / a["frames"], 2); a.pop("by_size")
    if n_rf and "trained" in total: total["trained"]["s_per_frame_cpu"] = round(t_rf / n_rf, 2)
    return meta["scenario"], total

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("names", nargs="+"); ap.add_argument("--frames", type=int, default=40)
    ap.add_argument("--rfdetr", default=None); ap.add_argument("--size", default="medium"); ap.add_argument("--conf", type=float, default=0.3)
    ap.add_argument("--hybrid", action="store_true", help="bench the hybrid (motion + zoomed RF-DETR check) instead of the tiled trained detector")
    a = ap.parse_args(); rf = None
    if a.rfdetr:
        import warnings; warnings.filterwarnings("ignore")
        from mainship.detect import RFDETRDetector
        rf = RFDETRDetector(a.rfdetr, a.size, None, imgsz=640, conf=a.conf, tiled=not a.hybrid)
    out = {}
    for n in a.names:
        sc, res = bench(f"data/range/{n}", a.frames, rf, a.hybrid); out[sc] = res
        print(sc, json.dumps(res, indent=1), flush=True)
    json.dump(out, open("data/range/detector_bench" + ("_hybrid" if a.hybrid else "") + ".json", "w"), indent=1)
