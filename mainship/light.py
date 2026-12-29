"""Too dark to see? A normal camera in the dark gives a nearly black picture with a few bright smudges, and the detector then finds "drones" in the
smudges: on 28 Dec 2026 a webcam in a dark car raised 25 alerts in 5 minutes. A camera that can't see must say so, not guess and not look as if it is
watching. So while the picture is this dark its objects raise no alert, and the console (and mainship Cloud) says "too dark to see".

Night-vision cameras are not affected: they light the scene, and their pictures are grey, not black."""
import cv2, numpy as np

MIDDLE, BRIGHT = 10, 70       # dark = half the picture is below 10 of 255 AND nine tenths below 70. That webcam: 3 to 5, and 46 to 63.
CLEAR = 15                    # and light again above this, so dusk doesn't flicker. The darkest of our real drone clips: 19
AFTER_S, BACK_S = 10.0, 3.0   # someone walking past the lens is not night


class Light:
    def __init__(self): self.dark = False; self.since = None; self._next = -1e9; self._t = -1e9
    def look(self, t, frame):
        """Every picture; it only measures one a second. -> True while the camera can't see"""
        if t < self._t: self.since = None; self._next = -1e9          # the clock went back: a new recording
        self._t = t
        if t < self._next: return self.dark
        self._next = t + 1.0; g = cv2.cvtColor(cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        m, b = float(np.median(g)), float(np.percentile(g, 90)); other = (m > CLEAR or b > BRIGHT * 1.3) if self.dark else (m < MIDDLE and b < BRIGHT)
        if not other: self.since = None
        elif self.since is None: self.since = t
        elif t - self.since >= (BACK_S if self.dark else AFTER_S): self.dark = not self.dark; self.since = None
        return self.dark


def judge(a, dark):
    """Puts the answer into a track's verdict."""
    if dark: a.update(confirmed=False, sure=False, pattern="too dark to see", dark=True)
    return a
