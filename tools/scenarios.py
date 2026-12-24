"""Virtual test range: scripted scenarios rendered as multi-camera video with ground truth.
Each scenario = objects (drones, birds, aircraft) with 3D flight paths + which ones broadcast Remote ID / ADS-B
+ what the system is expected to do. `build(name, out)` writes cam*.mp4, truth.json, feeds and site.yaml;
tools/test_range.py runs the full mainship pipeline on it and scores it.

    python tools/scenarios.py --list
    python tools/scenarios.py swarm --out data/range/swarm
"""
import argparse, json, math, os, sys
from dataclasses import dataclass, field
from typing import Callable, Optional
import numpy as np, cv2, yaml
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.geometry import Camera
from mainship.synth.models import BUILDERS, COLOURS, bird, NEGATIVES
from mainship.geo import Site
from mainship.synth.render import render

FPS, W, H = 15, 1280, 720
SITE = Site(42.0600, 24.9000, 160.0)      # fictional site origin; only used to turn positions into GPS for the feeds
SPAN = {"delta_owa": 2.5, "quadcopter": 0.9, "fpv_quad": 0.35, "fixed_wing_recon": 3.0, "x_wing_loiter": 1.2, "flying_wing": 2.0,
        "bird": 1.1, "light_aircraft": 11.0, "helicopter": 11.0, "airliner": 36.0}
DRONES = set(BUILDERS)

@dataclass
class Obj:
    name: str                                   # unique id in truth.json, e.g. "quad_1"
    kind: str                                   # mesh: a drone type, "bird", or a NEGATIVES key (aircraft)
    path: Callable[[float], tuple]              # t -> (position xyz m, velocity xyz m/s)
    rid: Optional[str] = None                   # Remote ID serial if it broadcasts
    pilot: tuple = (0.0, 0.0)                   # Remote ID operator position (site metres)
    adsb: Optional[str] = None                  # ADS-B callsign if it broadcasts
    colour: int = 0
    @property
    def role(self): return "drone" if self.kind in DRONES else ("bird" if self.kind == "bird" else "aircraft")

@dataclass
class Scenario:
    name: str
    about: str
    objects: list
    dur: int = 40
    cams: tuple = (("cam1", (-300, -300, 12)), ("cam2", (150, -400, 10)), ("cam3", (-500, 100, 10)))
    aim: tuple = ()                             # object names the cameras frame (default: all drones)
    checks: dict = field(default_factory=dict)  # extra expectations, see test_range.py
    weather: dict = field(default_factory=dict) # cloud_drift px/s, shake px (camera vibration), noise (sensor σ), contrast (0-1, 1 = backlit default)

# ---------------- path helpers ----------------
def inbound(bearing_deg, start_m, speed, alt, t_offset=0.0):
    """Straight run at the site origin from `start_m` metres out on `bearing_deg` (0 = north = +y)."""
    d = np.array([math.sin(math.radians(bearing_deg)), math.cos(math.radians(bearing_deg))])
    def f(t):
        r = start_m - speed * (t + t_offset); p = d * r
        return np.array([p[0], p[1], alt]), np.array([-d[0] * speed, -d[1] * speed, 0.0])
    return f

def crossing(centre, heading_deg, speed, alt, t_mid):
    c = np.array(centre, float); d = np.array([math.sin(math.radians(heading_deg)), math.cos(math.radians(heading_deg))])
    def f(t):
        p = c + d * speed * (t - t_mid); return np.array([p[0], p[1], alt]), np.array([d[0] * speed, d[1] * speed, 0.0])
    return f

def circling(centre, radius, alt, rate=0.35, phase=0.0):
    def f(t):
        a = t * rate + phase
        return (np.array([centre[0] + radius * math.cos(a), centre[1] + radius * math.sin(a), alt + 2 * math.sin(t + phase)]),
                np.array([-math.sin(a), math.cos(a), 0.0]))
    return f

# ---------------- the scenario library ----------------
def _baseline():
    def quad(t):    # recon quad: drifts in, hovers 15 s, moves on
        if t < 12: p = np.array([260 + 4 * t, 420 - 3 * t, 60.0])
        elif t < 27: p = np.array([308 + 1.0 * math.sin(t), 384 + 1.0 * math.cos(t * .7), 60.0])
        else: p = np.array([308 - 5 * (t - 27), 384 + 3 * (t - 27), 60.0])
        return p, np.array([1.0, 0, 0])
    def delta(t):   # Shahed-type from the north-east, straight at the site at 50 m/s
        d = np.array([0.68, 0.73]); p = d * (3600 - 50 * t)
        return np.array([p[0], p[1], 230.0]), np.array([-d[0] * 50, -d[1] * 50, 0.0])
    def plane(t):
        c = np.array([3200 * math.sin(math.radians(40)), 3200 * math.cos(math.radians(40))]); d = np.array([0.766, -0.643])
        p = c + d * 45 * (t - 25); return np.array([p[0], p[1], 450.0]), np.array([d[0] * 45, d[1] * 45, 0.0])
    return Scenario("baseline", "Shahed-type inbound (silent), recon quad hovering (Remote ID), bird near cam1, light aircraft (ADS-B).",
                    [Obj("delta_owa", "delta_owa", delta, colour=1), Obj("quadcopter", "quadcopter", quad, rid="1581F5FKD229400QX", pilot=(-900.0, 700.0), colour=2),
                     Obj("bird", "bird", circling((-200, -180), 15, 28)), Obj("aircraft", "light_aircraft", plane, adsb="LZ-PLV ")],
                    checks={"launch_bearing": {"delta_owa": 43}})

def _swarm():
    objs = [Obj(f"quad_{i}", "quadcopter", inbound(b, 520, 8, 60 + 10 * i, 0), colour=i % 3) for i, b in enumerate((30, 50, 70))]
    objs.append(Obj("owa_1", "delta_owa", inbound(45, 3400, 50, 220)))
    return Scenario("swarm", "Three silent quads converging from 030°/050°/070° (500 m out) plus a Shahed-type inbound on 045°.", objs,
                    checks={"launch_bearing": {"quad_0": 30, "quad_1": 50, "quad_2": 70, "owa_1": 45}})

def _birds_only():
    objs = [Obj(f"bird_{i}", "bird", circling((-220 + 25 * i, -200 + 10 * i), 12 + 3 * i, 25 + 4 * i, 0.3 + 0.05 * i, i)) for i in range(4)]
    objs.append(Obj("aircraft", "light_aircraft", crossing((1800, 2400), 125, 45, 450, 20), adsb="LZ-BRD "))
    return Scenario("birds_only", "Four birds circling close to the cameras and a light aircraft with ADS-B. No drones: zero alerts expected.",
                    objs, aim=("bird_0", "bird_3", "aircraft"))

def _busy_sky():
    objs = [Obj("airliner", "airliner", crossing((2500, 4200), 250, 120, 1500, 20), adsb="FBU4512"),
            Obj("heli", "helicopter", crossing((1500, 1800), 300, 35, 300, 20), adsb="LZ-HEL "),
            Obj("recon", "fixed_wing_recon", inbound(45, 2200, 30, 180))]
    return Scenario("busy_sky", "Airliner and helicopter (both ADS-B) plus one silent fixed-wing recon drone. Exactly one alert expected.",
                    objs, aim=("recon", "heli"), checks={"launch_bearing": {"recon": 45}})

def _long_range():
    return Scenario("long_range", "Shahed-type from 5 km. Measures how far out the first alert fires (no pass/fail on range).",
                    [Obj("owa_far", "delta_owa", inbound(40, 5000, 50, 250))], dur=60, checks={"launch_bearing": {"owa_far": 40}})

def _hard_weather():
    b = _baseline()
    return Scenario("hard_weather", "Baseline objects, but clouds drift across the frame, the cameras vibrate on their masts and the sensor is noisier. "
                    "A stress test for the model-free motion detector.", b.objects, checks=b.checks,
                    weather=dict(cloud_drift=6.0, shake=1.2, noise=4.0, contrast=0.8))

SCENARIOS = {s.name: s for s in (_baseline(), _swarm(), _birds_only(), _busy_sky(), _long_range(), _hard_weather())}

# ---------------- rendering ----------------
def sky(seed, drift_w=0):
    """drift_w > 0: clouds are rendered on a wider strip (W + drift_w) so they can scroll; returns (gradient+ground, clouds alpha)."""
    r = np.random.default_rng(seed); t = np.linspace(0, 1, H)[:, None, None]
    img = np.array([200, 150, 95], np.float32) * (1 - t) + np.array([232, 212, 185], np.float32) * t   # BGR: blue top → pale
    small = r.random((9, 16 + 16 * drift_w // W)).astype(np.float32); cl = cv2.resize(small, (W + drift_w, H), interpolation=cv2.INTER_CUBIC)
    cl = np.clip((cl - 0.55) * 2.5, 0, 1)[..., None] * 0.7
    hz = int(H * 0.86); edge = (cv2.resize(r.random((1, 40)).astype(np.float32), (W, 1))[0] * 30).astype(int)
    ground = np.zeros((H, W), bool)
    for x in range(W): ground[hz - edge[x]:, x] = True
    if not drift_w:
        img = img * (1 - cl) + 240 * cl; img[ground] = (35, 52, 40); return img
    return img, cl, ground

def sky_at(parts, t, drift):
    img, cl, ground = parts; off = int(round(t * drift)) % (cl.shape[1] - W)
    c = cl[:, off:off + W]; out = img * (1 - c) + 240 * c; out[ground] = (35, 52, 40); return out

def aim_cameras(sc):
    names = set(sc.aim) or {o.name for o in sc.objects if o.role == "drone"}
    samples = [o.path(t)[0] for o in sc.objects if o.name in names for t in np.arange(0, sc.dur, 1.0)]
    cams = []
    for cid, pos in sc.cams:
        pos = np.array(pos, float)
        az = [math.degrees(math.atan2(*(p - pos)[:2])) % 360 for p in samples]
        if max(az) - min(az) > 180: az = [a - 360 if a > 180 else a for a in az]
        el = [math.degrees(math.atan2((p - pos)[2], math.hypot(*(p - pos)[:2]))) for p in samples]
        lo, hi = min(az), max(az); hfov = min(max(20.0, hi - lo + 8), 100.0)
        cams.append(Camera(cid, tuple(pos.tolist()), round(((lo + hi) / 2) % 360, 1), round((min(el) + max(el)) / 2, 1), round(hfov, 1), W, H))
    return cams

def mesh_for(o):
    if o.kind in BUILDERS: return BUILDERS[o.kind](COLOURS[o.kind][o.colour % len(COLOURS[o.kind])])
    return NEGATIVES[o.kind]((0.85, 0.85, 0.85))

def build(name, out, verbose=True):
    sc = SCENARIOS[name]; os.makedirs(out, exist_ok=True)
    cams = aim_cameras(sc); meshes = {o.name: mesh_for(o) for o in sc.objects if o.kind != "bird"}
    cache = {}; truth = {o.name: [] for o in sc.objects}; sizes = {(c.id, o.name): [] for c in cams for o in sc.objects}
    writers = {c.id: cv2.VideoWriter(f"{out}/{c.id}.mp4", cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H)) for c in cams}
    wx = sc.weather; drift = wx.get("cloud_drift", 0.0)
    bgs = {c.id: sky(i, int(drift * sc.dur) + 64 if drift else 0) for i, c in enumerate(cams)}; rng = np.random.default_rng(0)
    for f in range(FPS * sc.dur):
        t = f / FPS; frames = {c.id: (sky_at(bgs[c.id], t, drift) if drift else bgs[c.id].copy()) for c in cams}
        for o in sc.objects:
            p, v = o.path(t); truth[o.name].append([round(t, 3)] + [round(float(x), 2) for x in p])
            yaw = math.degrees(math.atan2(v[1], v[0]))
            flap = round(35 * math.sin(2 * math.pi * 4 * t) / 12) * 12 if o.kind == "bird" else 0
            for c in cams:
                pr = c.project(p)
                if pr is None: continue
                u, vv, z = pr; s = SPAN[o.kind] * c.f / z
                if not (-20 < u < W + 20 and -20 < vv < H + 20): continue
                sizes[(c.id, o.name)].append(s)
                dc = np.array(c.pos) - p; dc /= np.linalg.norm(dc)
                va, ve = math.degrees(math.atan2(dc[1], dc[0])), math.degrees(math.asin(dc[2]))
                key = (o.name if o.kind != "bird" else "bird", round(yaw / 15), round(va / 15), round(ve / 10), flap)
                if key not in cache:
                    mesh = bird((0.22, 0.2, 0.18), flap) if o.kind == "bird" else meshes[o.name]
                    cache[key] = render(mesh, (yaw, 0, 0), ve, va, size=96, ambient=0.3)
                spr = cache[key]; ys, xs = np.nonzero(spr[..., 3] > 10)
                spr = spr[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
                sc_ = max(s, 1.6) / max(spr.shape[:2]); sw, sh = max(1, round(spr.shape[1] * sc_)), max(1, round(spr.shape[0] * sc_))
                spr = cv2.resize(spr, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32)
                x0, y0 = int(round(u - sw / 2)), int(round(vv - sh / 2)); img = frames[c.id]
                ix0, iy0, ix1, iy1 = max(x0, 0), max(y0, 0), min(x0 + sw, W), min(y0 + sh, H)
                if ix1 <= ix0 or iy1 <= iy0: continue
                sp = spr[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0]; al = sp[..., 3:] / 255 * 0.92
                k = 0.55 + 0.45 * (1 - wx.get("contrast", 1.0))      # backlit: darker than sky; lower contrast = closer to sky tone
                img[iy0:iy1, ix0:ix1] = img[iy0:iy1, ix0:ix1] * (1 - al) + sp[..., [2, 1, 0]] * k * al
        for c in cams:
            fr = frames[c.id]
            if wx.get("shake"):                                  # mast vibration: whole frame jitters by a sub-pixel-to-pixel amount
                dx, dy = rng.normal(0, wx["shake"], 2)
                fr = cv2.warpAffine(fr, np.float32([[1, 0, dx], [0, 1, dy]]), (W, H), borderMode=cv2.BORDER_REFLECT)
            fr = fr + rng.normal(0, wx.get("noise", 1.5), fr.shape)
            writers[c.id].write(np.clip(fr, 0, 255).astype(np.uint8))
    for w in writers.values(): w.release()
    write_feeds(sc, out)
    meta = dict(fps=FPS, scenario=sc.name, about=sc.about, dur=sc.dur, cams=[c.__dict__ for c in cams], truth=truth,
                objects={o.name: dict(kind=o.kind, role=o.role, rid=o.rid, pilot=list(o.pilot) if o.rid else None, adsb=(o.adsb or "").strip() or None)
                         for o in sc.objects}, checks=sc.checks)
    json.dump(meta, open(f"{out}/truth.json", "w", encoding="utf-8"))
    cfg = dict(site=dict(name=f"Test range: {sc.name} (synthetic)", lat=SITE.lat, lon=SITE.lon, alt=SITE.alt), clock="video", loop=True, db=f"{out}/mainship.db",
               auth=False,   # synthetic test range only
               flight_data=dict(kind="replay", path="adsb.jsonl", loop_period=sc.dur + 2.0), remote_id=dict(kind="replay", path="remoteid.jsonl", loop_period=sc.dur + 2.0),
               detector=dict(kind="motion", min_area=2, max_area=5000, warmup=10, thresh=14),
               cameras=[dict(id=c.id, source=f"{out}/{c.id}.mp4", pos=list(c.pos), azimuth=c.azimuth, elevation=c.elevation, hfov=c.hfov, width=W, height=H) for c in cams])
    yaml.safe_dump(cfg, open(f"{out}/site.yaml", "w", encoding="utf-8"), sort_keys=False)
    if verbose:
        for (cid, n), s in sizes.items():
            print(f"{cid} {n:11s} " + (f"visible {len(s)/FPS:4.1f}s  size {min(s):5.1f}–{max(s):5.1f}px" if s else "NOT VISIBLE"))
    return sizes

def write_feeds(sc, out):
    rng2 = np.random.default_rng(7)
    with open(f"{out}/adsb.jsonl", "w", encoding="utf-8") as f:            # ADS-B: ~1 message/s per aircraft
        for t in np.arange(0, sc.dur, 1.0):
            for k, o in enumerate(x for x in sc.objects if x.adsb):
                p, v = o.path(t); lat, lon, alt = SITE.to_lla(*p)
                f.write(json.dumps(dict(t=round(float(t), 2), hex=f"4ca9f{k + 1}", flight=o.adsb, lat=lat, lon=lon, alt_m=alt,
                                        gs_ms=round(float(np.hypot(v[0], v[1])), 1), track=round(math.degrees(math.atan2(v[0], v[1])) % 360, 1))) + "\n")
    with open(f"{out}/remoteid.jsonl", "w", encoding="utf-8") as f:        # Remote ID, GPS noise ~5 m
        for t in np.arange(0.5, sc.dur, 1.0):
            for o in (x for x in sc.objects if x.rid):
                olat, olon, _ = SITE.to_lla(*o.pilot, 0)
                p, _ = o.path(t); p = p + np.append(rng2.normal(0, 4, 2), rng2.normal(0, 3))
                lat, lon, alt = SITE.to_lla(*p)
                f.write(json.dumps(dict(t=round(float(t), 2), serial=o.rid, ua_type="helicopter_or_multirotor", lat=lat, lon=lon, alt_geo=alt,
                                        operator_latitude=olat, operator_longitude=olon)) + "\n")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("name", nargs="?"); ap.add_argument("--out"); ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list or not a.name:
        for s in SCENARIOS.values(): print(f"{s.name:12s} {s.about}")
    else: build(a.name, a.out or f"data/range/{a.name}")
