"""Is this thing part of the scenery? On 21 hours of real security cameras, 12 of the 14 false alarms were a bus shelter and a planter.

A drone in the air drifts, tilts and turns its rotors, so the pixels where it is keep changing. A shelter's never do. So the camera remembers
what every PLACE looked like over the last 20 s, and an object is called fixed when its spot already looked exactly like this 8 s and more ago.
Remembering the place, not the tracked object, matters: someone walking past, or a box that changes size, starts a new object but not a new
place. A drone taking off is at a new place at once, and is judged as usual. And whatever was seen arriving is never called scenery."""
import cv2, numpy as np
from collections import deque

HOLD_S = 8.0          # compare with pictures at least this old
KEEP_S = 20.0         # and at most this old
STEP_S = 1.0          # one remembered picture a second (0.9 MB each at 1280 x 720)
MIN_PX = 12           # smaller objects show too little change to be sure: never called fixed
SMALL_PX = 24         # and between the two, stricter: a small drone changes fewer pixels than a big one
SMALL_SAME, SMALL_SHARE = 0.97, 0.9
SAME = 0.95           # measured at 8 s: fixed scenery 1.00, real drones 0.04-0.55
SHARE = 0.6           # of the older pictures must match: people and cars pass in front of the others. At 1/3 a drone swaying 1 px was called fixed
WIDE = 1280           # remembered no larger than this. Compared pixel on pixel: allowing even 1 px of shift also forgave gently hovering drones
FLEW = 1.0            # an object that has come from further away than its own size flew here: never fixed, however still it hangs now


class Still:
    def __init__(self): self.old = deque(); self.spots = []; self.came = {}; self._last = (None, None, 1.0)     # old: (t, grey picture); spots: places found fixed (t, x, y, size)

    def _grey(self, t, frame):
        if self._last[0] == t: return self._last[1:]
        k = min(1.0, WIDE / frame.shape[1]); g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self._last = (t, cv2.GaussianBlur(cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else g, (3, 3), 0), k); return self._last[1:]

    def watch(self, t, frame):
        """Every picture, whether or not anything was found in it."""
        if self.old and t < self.old[-1][0]: self.old.clear(); self.spots = []; self.came = {}                 # the clock went back: a new recording
        if self.old and t - self.old[-1][0] < STEP_S: return
        g, _ = self._grey(t, frame)
        if self.old and self.old[-1][1].shape != g.shape: self.old.clear()
        self.old.append((t, g))
        while t - self.old[0][0] > KEEP_S: self.old.popleft()

    def seen(self, t, frame, d, tid=None):
        """The detector says there is an object d here at time t. True when it is part of the scenery."""
        if tid is not None and self._flew(tid, t, d): return False
        old = [p for tt, p in self.old if t - tt >= HOLD_S]
        k = min(1.0, WIDE / frame.shape[1]); size = max(d.w, d.h) * k; x, y = d.x * k, d.y * k
        if size < MIN_PX or len(old) < 2: return False
        self.spots = [s for s in self.spots if t - s[0] < HOLD_S]
        g, _ = self._grey(t, frame); H, W = g.shape
        if old[0].shape != g.shape: return False
        x0, y0, x1, y1 = max(int(x - d.w * k / 2), 0), max(int(y - d.h * k / 2), 0), min(int(x + d.w * k / 2) + 1, W), min(int(y + d.h * k / 2) + 1, H)
        if x1 - x0 < 6 or y1 - y0 < 6: return False
        now = g[y0:y1, x0:x1]
        m = [float(cv2.matchTemplate(p[y0:y1, x0:x1], now, cv2.TM_CCOEFF_NORMED).max()) for p in old] if now.std() > 1 else [0.0]
        same, share = (SMALL_SAME, SMALL_SHARE) if size < SMALL_PX else (SAME, SHARE)
        if sum(v >= same for v in m) >= max(2, share * len(m)): self.spots.append((t, x, y, size)); return True
        # someone is in front of it right now: it was fixed a moment ago, and a box in the same place and of the same size is still it
        return any(np.hypot(x - a, y - b) < 0.25 * s and 0.6 < size / s < 1.6 for _, a, b, s in self.spots)

    def _flew(self, tid, t, d):
        c = self.came.setdefault(tid, dict(x=d.x, y=d.y, size=max(d.w, d.h), t=t, flew=False)); c["t"] = t
        c["flew"] |= bool(np.hypot(d.x - c["x"], d.y - c["y"]) > FLEW * max(c["size"], d.w, d.h))
        if len(self.came) > 50: self.came = {k: v for k, v in self.came.items() if t - v["t"] < 30}
        return c["flew"]


def judge(a, fixed):
    """Puts the answer into a track's verdict."""
    if fixed and not a["pattern"].startswith(("classifier", "flapping")): a.update(confirmed=False, pattern="fixed object (has not moved or changed)", fixed=True)
    return a
