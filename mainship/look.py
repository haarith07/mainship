"""Where to look, and which camera goes next, when the computer can't check every part of every frame.

Looker (one per camera) picks the parts of the picture worth a full detector pass:
  1. parts with an object being followed;
  2. the part that has gone unchecked longest, so a drone that hovers or flies straight in is still found;
  3. parts where something moved, then the rest.
Turns (one per detector) shares it out fairly: a camera following something goes ahead, but nobody waits for ever."""
import threading, time
import cv2, numpy as np
from .detect import tiles


class Looker:
    def __init__(self, budget=4, tile=640, idle_s=3.0, thresh=14, min_px=6, target_s=0.35):
        self.most, self.target_s, self.pass_s, self.turn = max(2, int(budget)), target_s, None, 0
        self.budget, self.tile, self.idle_s, self.thresh, self.min_px = max(2, int(budget)), tile, idle_s, thresh, min_px
        self.bg = None; self.last = {}; self.last_look = -1e9; self.moving = set(); self.T = []

    def watch(self, frame):
        """Cheap (a few ms): which tiles changed since the last call. Call it on every frame, looked at or not."""
        g = cv2.blur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (3, 3)); H, W = g.shape
        if self.bg is None or self.bg.shape != g.shape:
            self.bg = g; self.T = tiles(W, H, self.tile); self.last = {}; self.moving = set(); return
        m = cv2.threshold(cv2.absdiff(g, self.bg), self.thresh, 1, cv2.THRESH_BINARY)[1]; self.bg = g
        for i, (x, y, w, h) in enumerate(self.T):
            if cv2.countNonZero(m[y:y + h, x:x + w]) >= self.min_px: self.moving.add(i)

    def took(self, seconds, parts):
        """How long a look at the whole frame + `parts` parts took: check fewer parts per look on a slow computer, so looks stay frequent."""
        one = seconds / (parts + 1); self.pass_s = one if self.pass_s is None else 0.7 * self.pass_s + 0.3 * one
        self.budget = min(self.most, max(1, int(self.target_s / self.pass_s) - 1))

    def due(self, t, tracks):
        """Is this frame worth the detector? Yes if something moves or is followed, else every idle_s seconds."""
        return bool(tracks) or bool(self.moving) or t - self.last_look >= self.idle_s

    def pick(self, t, tracks):
        """Tiles to check now: [(x, y, w, h)]. tracks: [(x, y)] where followed objects should be."""
        self.last_look = t; age = lambda i: self.last.get(i, -1e9)
        def home(x, y):                                       # the one tile where the object sits furthest from the edge
            ins = [(min(x - a, a + w - x, y - b, b + h - y), i) for i, (a, b, w, h) in enumerate(self.T)]
            return max(ins)[1] if ins else None
        budget = self.budget if tracks or self.moving else 1   # quiet picture: just the next part in turn
        out = list(dict.fromkeys(i for i in (home(x, y) for x, y in tracks) if i is not None))
        out = sorted(out, key=age)[:max(budget - 1, 1)]
        if budget == 1 and out:                               # room for one part: the followed object and the rest take turns
            self.turn += 1; out = out if self.turn % 2 else []
        rest = sorted((i for i in range(len(self.T)) if i not in out), key=age)
        if rest and not (budget == 1 and out): out.append(rest.pop(0))                      # one place always goes to the part unchecked longest
        rest.sort(key=lambda i: i not in self.moving)         # then what moves, then the rest (stable: still oldest first)
        out += rest[:max(budget - len(out), 0)]
        for i in out: self.last[i] = t
        self.moving -= set(out)
        return [self.T[i] for i in out]


class Turns:
    """Lock with a queue: longest wait first, times a weight (following something 3, moving 1, quiet 0.2)."""
    def __init__(self): self.c = threading.Condition(); self.busy = False; self.q = {}; self.n = 0
    def _next(self): now = time.monotonic(); return max(self.q, key=lambda k: (now - self.q[k][0]) * self.q[k][1])
    def take(self, weight=1.0):
        with self.c:
            self.n += 1; me = self.n; self.q[me] = (time.monotonic() - 1e-3, weight)
            while self.busy or self._next() != me: self.c.wait(0.05)
            del self.q[me]; self.busy = True
    def give(self):
        with self.c: self.busy = False; self.c.notify_all()
