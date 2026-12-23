"""Multi-camera fusion: camera tracks → world targets.
Two tracks from different cameras are the same object if their rays (nearly) cross in front of both
cameras, above ground, consistently. A fused target gets a 3D position, speed, heading and a launch zone."""
import numpy as np
from .geometry import closest_approach, triangulate, ray_angles
from .priors import prior

MAX_SPEED = 120.0   # m/s; fastest thing we expect (one-way attack drones ~50, jets would be labelled by flight data)

class Target:
    def __init__(self, tid): self.id = tid; self.members = set(); self.hist = []   # hist: (t, xyz)
    def kinematics(self, window=10.0):
        if len(self.hist) < 3: return None
        t = np.array([h[0] for h in self.hist]); P = np.array([h[1] for h in self.hist])
        m = t >= t[-1] - window; t, P = t[m], P[m]
        if len(t) < 3 or t[-1] - t[0] < 0.5: return None
        X = np.column_stack([np.ones_like(t), t - t[0]])
        coef, *_ = np.linalg.lstsq(X, P, rcond=None); v = coef[1]
        sp = float(np.linalg.norm(v[:2]))
        return dict(pos=P[-1].tolist(), vel=v.tolist(), speed_kmh=round(sp * 3.6), alt=round(float(np.median(P[:, 2]))),
                    heading=round(float(np.degrees(np.arctan2(v[0], v[1])) % 360)) if sp > 1 else None,
                    dist=round(float(np.linalg.norm(P[-1][:2]))))
    def launch_zone(self, typ, window=20.0):
        """Fit the EARLIEST part of the track and run it backwards (see mainship_core/origin.py for the evaluation)."""
        if len(self.hist) < 5: return None
        t = np.array([h[0] for h in self.hist]); P = np.array([h[1] for h in self.hist])[:, :2]
        m = t <= t[0] + window; t, P = t[m], P[m]
        if t[-1] - t[0] < 2: return None
        X = np.column_stack([np.ones_like(t), t - t[0]]); coef, *_ = np.linalg.lstsq(X, P, rcond=None)
        p0, v = coef[0], coef[1]; sp = np.linalg.norm(v)
        if sp < 3: return None          # hovering: no direction to run back along
        back = -v / sp; pr = prior(typ)
        res = P - X @ coef; s2 = (res ** 2).sum() / max(len(t) - 2, 1) / 2
        sig = np.degrees(np.sqrt(s2 * np.linalg.inv(X.T @ X)[1, 1]) / sp)
        half = 2 * sig + pr["margin"]; a0 = np.arctan2(back[0], back[1]); h = np.radians(half)
        r0, r1 = max(pr["d"][0] * 1000 - 2000, 500), pr["d"][1] * 1000
        arc = lambda r: [(p0 + r * np.array([np.sin(a), np.cos(a)])).round().tolist() for a in np.linspace(a0 - h, a0 + h, 16)]
        return dict(bearing=round(float(np.degrees(a0) % 360)), dmin_km=pr["d"][0], dmax_km=pr["d"][1], half_angle=round(float(half), 1),
                    polygon=arc(r0) + arc(r1)[::-1])

class Fuser:
    def __init__(self, cams, max_gap=25.0, max_range=20000):
        self.cams = {c.id: c for c in cams}; self.targets = {}; self._next = 1
        self.max_gap, self.max_range = max_gap, max_range
        self.member_of = {}          # (cam, track) → target id

    def rays(self, cam_tracks):
        out = {}
        for cid, tracks in cam_tracks.items():
            cam = self.cams[cid]
            for tid, (t, det) in tracks.items():
                out[(cid, tid)] = (t, np.asarray(cam.pos, float), cam.pixel_to_ray(det.x, det.y))
        return out

    def _ok(self, a, b):
        (_, c1, d1), (_, c2, d2) = a, b
        r = closest_approach(c1, d1, c2, d2)
        if r is None: return None
        p, gap, t1, t2 = r
        if t1 <= 0 or t2 <= 0 or p[2] < 0 or max(t1, t2) > self.max_range: return None
        if gap > max(self.max_gap, 0.01 * min(t1, t2)): return None
        return p, gap

    def _score(self, R, ks):
        """Normalised worst pairwise gap for a candidate group, or None if any pair disagrees."""
        worst = 0.0
        if not all(getattr(self.cams[k[0]], "placed", True) for k in ks): return None      # position unknown: no 3D
        for i in range(len(ks)):
            for j in range(i + 1, len(ks)):
                r = self._ok(R[ks[i]], R[ks[j]])
                if r is None: return None
                p, gap = r; rng = np.linalg.norm(p - R[ks[i]][1])
                worst = max(worst, gap / max(self.max_gap, 0.01 * rng))
        return worst

    def update(self, t, cam_tracks):
        """cam_tracks: {cam_id: {track_id: (t, Detection)}}. Associates across cameras, updates targets."""
        import itertools
        R = self.rays(cam_tracks); keys = list(R)
        per_cam = [[k for k in keys if k[0] == cid] for cid in cam_tracks]
        cand = []
        if len(per_cam) <= 4:
            for combo in itertools.product(*[[None] + ks for ks in per_cam]):
                ks = [k for k in combo if k is not None]
                if len(ks) < 2: continue
                sc = self._score(R, ks)
                if sc is None: continue
                prev = {self.member_of.get(k) for k in ks}
                if len(prev) == 1 and None not in prev: sc -= 0.5          # stickiness: same group as last time
                cand.append((-len(ks), sc, ks))
        else:
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    if a[0] != b[0]:
                        sc = self._score(R, [a, b])
                        if sc is not None: cand.append((-2, sc, [a, b]))
        groups, used = {}, set()
        for _, sc, ks in sorted(cand, key=lambda x: (x[0], x[1])):
            if any(k in used for k in ks): continue
            prev = [self.member_of.get(k) for k in ks if self.member_of.get(k) in self.targets]
            tid = max(set(prev), key=prev.count) if prev else None
            if tid is None or tid in groups: tid = self._new()
            groups[tid] = set(ks); used.update(ks)
        # leftovers: join a fused target whose last position lies on this ray, else bearing-only
        for k in keys:
            if k in used: continue
            _, c, d = R[k]; tid = None
            for gid, ks in groups.items():
                T = self.targets[gid]
                if not getattr(self.cams[k[0]], "placed", True): break
                if not T.hist or any(m[0] == k[0] for m in ks): continue
                p = T.hist[-1][1]; v = p - c; along = v @ d
                if along > 0 and np.linalg.norm(v - along * d) < max(self.max_gap, 0.01 * along): tid = gid; break
            if tid is None:
                tid = self.member_of.get(k)
                if tid is None or tid not in self.targets or tid in groups: tid = self._new()
            groups.setdefault(tid, set()).add(k); used.add(k)
        for k in [k for k, v in self.member_of.items() if k not in used]: pass
        # identity sanity: a target can't teleport. If the new 3D fix implies > MAX_SPEED, it's a different object.
        for tid in list(groups):
            ks = groups[tid]; T = self.targets[tid]
            if len({k[0] for k in ks}) < 2 or not T.hist: continue
            p = triangulate([(R[k][1], R[k][2]) for k in ks]); tl, pl = T.hist[-1]
            if np.linalg.norm(p - pl) > MAX_SPEED * max(t - tl, 0.2) + 50:
                old = {k for k in ks if self.member_of.get(k) == tid}; fresh = ks - old
                if old and fresh:
                    # A camera track that already belongs to this target was paired with a newcomer, and the pair
                    # lands somewhere this target can't have flown to: the pairing is wrong, not the target.
                    # Keep the established track on its target (bearing-only this step) and let the newcomer stand
                    # alone. Found on the test range (birds_only): cam1 bird fragment + cam3 aircraft -> ghost alert.
                    groups[tid] = old
                    for k in fresh:
                        nid = self._new(); groups[nid] = {k}
                else:
                    nid = self._new(); groups[nid] = groups.pop(tid)
        for tid, ks in groups.items():
            T = self.targets[tid]; T.members |= ks
            if T.first_t is None: T.first_t = t
            for k in ks: self.member_of[k] = tid
            if len({k[0] for k in ks}) >= 2:
                p = triangulate([(R[k][1], R[k][2]) for k in ks])
                if p[2] >= 0: T.hist.append((t, p))
            T.bearing_only = len({k[0] for k in ks}) < 2
            T.current = ks; T.last_t = t; T.rays = {k: R[k][2] for k in ks}; T.ray_from = {k: R[k][1] for k in ks if getattr(self.cams[k[0]], "placed", True)}
        return groups

    def _new(self):
        tid = self._next; self._next += 1; self.targets[tid] = Target(tid); self.targets[tid].first_t = None; return tid
