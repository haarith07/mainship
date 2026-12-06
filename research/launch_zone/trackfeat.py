"""mainship track analysis: turns a list of per-frame detections for one track into
motion features, a motion pattern and a confirmed type. No ML framework needed."""
import numpy as np

MIN_FRAMES = 8          # a track must persist this long before it can raise an alert
NAMES = ["quadcopter", "fpv_quad", "delta_owa", "x_wing_loiter", "fixed_wing_recon", "flying_wing"]

def smooth(x, k=5):
    if len(x) < k: return x.copy()
    pad = k // 2; xp = np.pad(x, ((pad, pad),) + ((0, 0),) * (x.ndim - 1), mode="edge")
    ker = np.ones(k) / k
    return np.stack([np.convolve(xp[:, i], ker, "valid") for i in range(x.shape[1])], 1) if x.ndim > 1 else np.convolve(xp, ker, "valid")

def analyse(track, fps):
    """track: list of dicts {f, x, y, w, h, cls, conf} (pixels, frame index)."""
    t = np.array([d["f"] for d in track], float) / fps
    c = np.array([[d["x"], d["y"]] for d in track], float)
    wh = np.array([[d["w"], d["h"]] for d in track], float)
    n = len(track); out = {"frames": n, "duration_s": round(float(t[-1] - t[0]), 2) if n > 1 else 0.0}
    # type: confidence-weighted vote across the whole track (one bad frame can't flip it)
    votes = np.zeros(len(NAMES))
    for d in track:
        if 0 <= d["cls"] < len(NAMES): votes[d["cls"]] += d["conf"]
    k = int(votes.argmax()); out["type"] = NAMES[k]
    out["type_conf"] = round(float(votes[k] / max(votes.sum(), 1e-9)), 2)
    out["det_conf"] = round(float(np.mean([d["conf"] for d in track])), 2)
    out["size_px"] = round(float(np.median(wh.max(1))), 1)
    if n < 3:
        out.update(speed_px_s=0, heading_deg=None, straightness=0, flap=0, pattern="too short", confirmed=False); return out
    cs = smooth(c); dt = max(t[-1] - t[0], 1e-6)
    path = np.linalg.norm(np.diff(cs, axis=0), axis=1).sum(); net = np.linalg.norm(cs[-1] - cs[0])
    out["speed_px_s"] = round(float(path / dt), 1)
    v = cs[-1] - cs[0]; out["heading_deg"] = round(float(np.degrees(np.arctan2(-v[1], v[0])) % 360), 1)  # 0 = right, 90 = up
    out["straightness"] = round(float(net / path), 2) if path > 1e-6 else 0.0
    # flapping: high-frequency wobble of the box shape relative to its own size (birds flap, drones don't)
    asp = wh[:, 0] / np.maximum(wh[:, 1], 1e-6)
    resid = asp - smooth(asp, 7)
    out["flap"] = round(float(np.std(resid) / max(np.mean(asp), 1e-6)), 3)
    # approach: is it getting bigger (coming towards the camera)?
    out["growth"] = round(float(np.polyfit(t, wh.max(1), 1)[0] / max(np.median(wh.max(1)), 1e-6)), 3) if n > 4 else 0.0
    rel = out["speed_px_s"] / max(out["size_px"], 1)          # speed in body-lengths per second
    if out["flap"] > 0.12: p = "flapping (bird-like)"
    elif rel < 0.3: p = "hovering"
    elif out["straightness"] > 0.85: p = "straight transit"
    elif out["straightness"] < 0.5: p = "erratic / manoeuvring"
    else: p = "curving"
    out["pattern"] = p
    out["approaching"] = out["growth"] > 0.15
    out["confirmed"] = n >= MIN_FRAMES and p != "flapping (bird-like)"
    return out

def alert_line(tid, a):
    if not a["confirmed"]: return None
    lab = a["type"].replace("_", " ")
    s = f"TRACK {tid} · {lab} · {int(a['type_conf']*100)}% · {a['pattern']}"
    if a["heading_deg"] is not None and a["pattern"] != "hovering": s += f" · heading {a['heading_deg']:.0f}° (image)"
    if a.get("approaching"): s += " · APPROACHING"
    return s
