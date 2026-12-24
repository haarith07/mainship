"""Draws a box that fits. The v0.1 detector is right about what it sees, but on small drones its box can be several times too big
(its training labels were). Inside that box, find the one small thing that stands out from its surroundings and box that instead.
Used for the picture and the reported box only: tracking and the alert rules still use the detector's own box."""
import cv2, numpy as np

def snug(frame, box, near=None):
    """frame: BGR picture; box: (x0, y0, x1, y1) from the detector; near: where the object was a moment ago.
    Returns (x0, y0, x1, y1), or None when nothing stands out clearly enough (then draw the detector's box)."""
    x0, y0, x1, y1 = (float(v) for v in box[:4]); w, h = x1 - x0, y1 - y0; H, W = frame.shape[:2]
    if max(w, h) < 0.15 * min(W, 640): return None                                            # small enough already: it fits, or as good as
    side = lambda lo, hi, end: (hi >= end - 2) - (lo <= 1)                                   # box cut off by the picture's edge: the object is nearer that edge
    sx, sy = side(x0, x1, W), side(y0, y1, H); known = near is not None
    c = near if known else ((x0 + x1) / 2 + 0.2 * sx * w, (y0 + y1) / 2 + 0.2 * sy * h)
    ex, ey = max(0.15 * w, 0.1 * h), max(0.15 * h, 0.1 * w)
    for part in (0.25, 0.4, 1.0):   # the object is usually near the middle, tree tops and roofs near the edge: look there first
        r = _find(frame, (max(x0 - ex, c[0] - part * w), max(y0 - ey, c[1] - part * h), min(x1 + ex, c[0] + part * w), min(y1 + ey, c[1] + part * h)), c, w, h, known)
        if r is not None: return r
    return None

def _find(frame, box, c, bw0, bh0, known, pad=0.2):
    H, W = frame.shape[:2]; x0, y0, x1, y1 = max(int(box[0]), 0), max(int(box[1]), 0), min(int(box[2] + 1), W), min(int(box[3] + 1), H)
    w, h = x1 - x0, y1 - y0
    if min(w, h) < 16: return None
    g = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    d = cv2.absdiff(g, cv2.medianBlur(g, min(max(int(0.35 * min(w, h)), 9), 151) | 1))      # what differs from the local background
    d = cv2.GaussianBlur(d, (3, 3), 0); s = d[::2, ::2]; noise = float(np.median(s)) + 1
    top = float(np.percentile(d, 99.9)); thr = max(10.0, 5 * noise, 0.3 * top)
    r = max(3, min(w, h) // 40) | 1                                                          # joins arms and rotors to the body
    n, lab, st, cen = cv2.connectedComponentsWithStats(cv2.dilate((d >= thr).astype(np.uint8), np.ones((r, r), np.uint8)), connectivity=8)
    best, score = None, 0.0
    for i in sorted(range(1, n), key=lambda i: -st[i, 4])[:40]:
        bx, by, bw, bh, area = (int(v) for v in st[i])
        if area < 9 or bw > 0.3 * max(bw0, bh0) or bh > 0.3 * max(bw0, bh0) or bw > 6 * bh or min(bx, by) == 0 or bx + bw == w or by + bh == h: continue     # too big, or cut off
        m = max(bw, bh, 6); a0, b0, a1, b1 = max(bx - m, 0), max(by - m, 0), min(bx + bw + m, w), min(by + bh + m, h)
        win, own = d[b0:b1, a0:a1], lab[b0:b1, a0:a1] == i; around = win[~own]
        if around.size < 20: continue
        clean = float(win[own].max()) / (float(np.percentile(around, 90)) + 4)                # a drone in the sky: calm all round. A tree top: not
        off = np.hypot((cen[i][0] + x0 - c[0]) / bw0, (cen[i][1] + y0 - c[1]) / bh0) * (6 if known else 2)
        v = clean * np.sqrt(min(area, 400) / 9) / (1 + off) ** 2
        if clean > 2.5 and v > score: best, score = (bx, by, bw, bh), v
    if best is None: return None
    bx, by, bw, bh = best; e = r // 2; q = max(2.0, pad * max(bw, bh))
    return (x0 + bx + e - q, y0 + by + e - q, x0 + bx + bw - e + q, y0 + by + bh - e + q)
