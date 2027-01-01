"""Single-camera tracking + behaviour analysis.
A track must persist CONFIRM_S seconds (and not look like a bird / be voted not_drone) before it can alert."""
import math
from collections import Counter
import numpy as np

CONFIRM_S = 1.5        # seconds of continuous track before an alert is allowed
MAX_MISS_S = 1.0       # how long a track survives without detections
FLAP_THRESHOLD = 0.15  # see analyse(); tune on real footage
FLAP_WINDOW_S = 4.0
SIZE_JUMP = 0.6         # log of the area: no box between one size and 1.8 times that = two kinds of box, see _one_size
FLAP_MIN_SAMPLES = 30
WILD_BOXES = 0.1       # share of looks whose box may be far off without it counting as wings
TYPE_MIN_SIZE_PX = 12   # type votes only from blobs at least this big. Measured (test range, det_rfdetr_v4 + cls_types):
                        # far drones are 5-7 px, and there the classifier answers 'fixed_wing_recon' for everything
                        # (swarm: 2854/2854 votes, quads included, median prob 0.84) -> 'Orlan-type' on every far drone.
                        # Below this size the honest answer is "drone, type unknown".
SLOW_MIN_LOOKS = 5       # frame rate too low for the wing-beat check (< 30 looks in 4 s): alert without it, but only on this
SLOW_MIN_CONF = 0.5     # many looks, this mean confidence, and found in most frames. Marked no_bird_check, never hidden.
SURE_S = 3.0            # one camera may alert this early (instead of alerts.BEARING_ONLY_CONFIRM_S) when it is sure: mean confidence
SURE_CONF = 0.75        # and share of looks that found it over the last 4 s. Measured 25 Dec 2026, v0.1, full frame, held-out clips: first
SURE_FOUND = 0.8        # alert 10 s -> 3 s (4 s at 5 looks/s) on 16/16 drone clips; birds 0/17, planes 0/19, helicopters 0/19, scenes without
                        # a drone 2/44 before and after. Same result for 0.65-0.8; at 0.6 scenes went to 4/44, with no bar 5/44.
SURE_MOVED = 0.3        # and it has moved by 0.3 of its own size: the fixed-object check (still.py) needs 8 s, a parked thing must not beat it.
SURE_LOOKS = 5          # looks it is judged on at least. Below 1.25 looks/s they take longer than 4 s: before 27 Dec 2026 a slow computer could never be sure.
FLAP_MIN_SIZE_PX = 10   # below this, blob-shape noise looks like wing-beats (measured: 6-7 px drones scored 0.15-0.17)

class Track:
    def __init__(self, tid): self.id = tid; self.hist = []     # list of (t, Detection)
    @property
    def last_t(self): return self.hist[-1][0]
    @property
    def last(self): return self.hist[-1][1]
    def predict(self, t):
        if len(self.hist) < 2: return self.last.x, self.last.y
        (t0, a), (t1, b) = self.hist[-2], self.hist[-1]; dt = max(t1 - t0, 1e-3)
        return b.x + (b.x - a.x) / dt * (t - t1), b.y + (b.y - a.y) / dt * (t - t1)

class Tracker:
    """Constant-velocity prediction + greedy nearest-neighbour association, gated by object size."""
    def __init__(self): self.tracks = {}; self._next = 1; self.interval = 0.0; self._last_t = None
    @property
    def max_miss(self):
        """A computer that only manages a frame every second or two must not lose the track between frames."""
        return max(MAX_MISS_S, 3 * self.interval)
    def update(self, t, dets):
        if self._last_t is not None and t > self._last_t:       # smoothed time between looked-at frames
            dt = min(t - self._last_t, 5.0); self.interval = dt if not self.interval else 0.7 * self.interval + 0.3 * dt
        self._last_t = t
        wide = min(4.0, max(1.0, self.interval / 0.25))         # slower than 4 frames/s: the object moves further between looks
        live = [tr for tr in self.tracks.values() if t - tr.last_t <= self.max_miss]
        pairs = []
        for di, d in enumerate(dets):
            for tr in live:
                px, py = tr.predict(t); dist = math.hypot(d.x - px, d.y - py)
                if dist < wide * max(30, 3 * max(tr.last.w, tr.last.h)): pairs.append((dist, di, tr.id))
        ud, ut = set(), set()
        for dist, di, tid in sorted(pairs):
            if di in ud or tid in ut: continue
            ud.add(di); ut.add(tid); self.tracks[tid].hist.append((t, dets[di]))
        for di, d in enumerate(dets):
            if di not in ud:
                tr = Track(self._next); self._next += 1; tr.hist.append((t, d)); self.tracks[tr.id] = tr
        # forget long-dead tracks
        for tid in [k for k, tr in self.tracks.items() if t - tr.last_t > 30]: del self.tracks[tid]
    def live(self, t): return [tr for tr in self.tracks.values() if t - tr.last_t <= self.max_miss]

def _smooth(x, k=5):
    if len(x) < k: return x.copy()
    xp = np.pad(x, ((k // 2, k // 2), (0, 0)), mode="edge")
    return np.stack([np.convolve(xp[:, i], np.ones(k) / k, "valid") for i in range(x.shape[1])], 1)

def _one_size(area):
    """The detector sometimes switches between a box that fits and one several times too big around the same object (close drones, v0.1).
    That jump is the detector's doing, not wings: put both groups on one scale. Wing-beats have every size in between, so no gap: left alone."""
    s = np.sort(np.log(np.maximum(area, 1e-6)))
    gaps = np.diff(s); k = int(gaps.argmax())
    if gaps[k] < SIZE_JUMP: return area
    big = np.log(np.maximum(area, 1e-6)) > (s[k] + s[k + 1]) / 2
    out = area.astype(float).copy()
    for m in (big, ~big): out[m] /= np.median(area[m])
    return out

def _beat(resid):
    """How much the area wobbles all the time, in the same units as a plain standard deviation. The odd wild box is left out: on 2 Jan 2027 one box in 112,
    drawn round two drones at once, read as wings for 4 s and closed the alert of a real drone 200 px wide. Wings beat in every look, so they stay."""
    a = np.sort(np.abs(resid - np.mean(resid)))[:max(1, int(round(len(resid) * (1 - WILD_BOXES))))]; return float(np.sqrt(np.mean(a ** 2)))

def analyse(tr, interval=0.0):
    """Behaviour + type verdict for one track. interval: seconds between the frames this camera really gets looked at."""
    t = np.array([h[0] for h in tr.hist]); D = [h[1] for h in tr.hist]
    c = np.array([[d.x, d.y] for d in D]); wh = np.array([[d.w, d.h] for d in D])
    dur = float(t[-1] - t[0]); n = len(D)
    votes = Counter(); probs = {}
    for d in D:
        if d.type not in ("unknown", "not_drone", "drone") and max(d.w, d.h) >= TYPE_MIN_SIZE_PX:
            votes[d.type] += d.type_conf * d.conf; probs.setdefault(d.type, []).append(d.type_conf)
    # not_drone share over the last FLAP_WINDOW_S only: a far drone the hybrid detector couldn't confirm at first
    # (labelled not_drone) must be able to alert soon after it IS confirmed, not after its early history is outvoted.
    nd = float(np.mean([d.type == "not_drone" for tt, d in zip(t, D) if tt >= t[-1] - FLAP_WINDOW_S]))
    if votes:
        # shown to the operator as the type's confidence: the classifier's own mean probability for the winning type,
        # times its share of the votes (was the vote share alone, which read "100%" whenever all votes agreed)
        typ, v = votes.most_common(1)[0]; type_conf = (v / sum(votes.values())) * float(np.mean(probs[typ]))
    else:
        typ = "drone" if any(d.type not in ("unknown", "not_drone") for d in D) else "unknown"; type_conf = float(np.mean([d.conf for d in D]))
    size = float(np.median(wh.max(1)))
    out = dict(track=tr.id, n=n, duration=round(dur, 2), type=typ, type_conf=round(float(type_conf), 2),
               not_drone=round(nd, 2), size_px=round(size, 1), pattern="new", confirmed=False, flap=0.0)
    if n < 4 or dur < 0.2: return out
    cs = _smooth(c); path = np.linalg.norm(np.diff(cs, axis=0), axis=1).sum(); net = np.linalg.norm(cs[-1] - cs[0])
    speed = path / max(dur, 1e-6); straight = net / path if path > 1e-6 else 0
    # wing-beat: fast wobble of the blob's AREA around its own trend (measured best of several cues on the
    # synthetic site). Only meaningful once the object is >= FLAP_MIN_SIZE_PX.
    # Judged on the last FLAP_WINDOW_S seconds, and only with enough samples — short tracks are too noisy.
    recent = t >= t[-1] - FLAP_WINDOW_S
    area = (wh[:, 0] * wh[:, 1])[recent]
    flap = 0.0
    if size >= FLAP_MIN_SIZE_PX and len(area) >= FLAP_MIN_SAMPLES:
        area = _one_size(area); resid = area - _smooth(area[:, None], 7)[:, 0]
        flap = _beat(resid) / max(float(np.mean(area)), 1e-6)
    rel = speed / max(size, 1)
    if nd > 0.5: p = "classifier: not a drone"
    elif flap > FLAP_THRESHOLD: p = "flapping (bird-like)"
    elif rel < 0.3: p = "hovering"
    elif straight > 0.85: p = "straight transit"
    elif straight < 0.5: p = "erratic / manoeuvring"
    else: p = "curving"
    out.update(pattern=p, flap=round(flap, 3), speed_px_s=round(float(speed), 1), straightness=round(float(straight), 2))
    # big enough to show wing-beats but not enough samples yet → hold the alert until the bird check has run
    bird_pending = size >= FLAP_MIN_SIZE_PX and int(recent.sum()) < FLAP_MIN_SAMPLES
    # Below ~7.5 frames/s those 30 looks never come. Holding the alert then means never alerting at all (that is what
    # v0.1 did, silently), so on a slow computer steady, confident detections stand in for the wing-beat check.
    if bird_pending and interval * FLAP_MIN_SAMPLES > FLAP_WINDOW_S and dur >= FLAP_WINDOW_S:
        found = int(recent.sum()) / max(1.0, FLAP_WINDOW_S / interval)
        if n >= SLOW_MIN_LOOKS and found >= 0.6 and float(np.mean([d.conf for d in D[-10:]])) >= SLOW_MIN_CONF:
            bird_pending = False; out["no_bird_check"] = True; out["pattern"] = p + " (too few frames for wing-beat check)"
    if bird_pending and p not in ("classifier: not a drone",): out["pattern"] = p + " (bird check…)"
    out["confirmed"] = dur >= CONFIRM_S and nd <= 0.5 and not p.startswith("flapping") and not bird_pending
    moved = float(np.linalg.norm(np.percentile(c, 90, axis=0) - np.percentile(c, 10, axis=0))) / max(size, 1)      # ignores single jumps of the box
    out["moved"] = round(moved, 2)                             # in its own sizes, over its whole life
    k = int(recent.sum()); found = k / max(1.0, min(dur, FLAP_WINDOW_S) / max(interval, 1e-3)) if interval else 1.0
    if interval * SURE_LOOKS > FLAP_WINDOW_S and n >= SURE_LOOKS:            # slow computer: 4 s never holds enough looks, so judge the last few however long they took
        k = SURE_LOOKS; found = k / max(1.0, float(t[-1] - t[-k]) / interval + 1)
    out["sure"] = bool(out["confirmed"] and dur >= SURE_S and k >= SURE_LOOKS and found >= SURE_FOUND and moved >= SURE_MOVED and float(np.mean([d.conf for d in D[-k:]])) >= SURE_CONF)
    return out
