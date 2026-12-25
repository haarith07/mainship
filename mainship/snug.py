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
    alone = None
    for part in (0.25, 0.4, 1.0, 1.6):   # the object is usually near the middle, tree tops and roofs near the edge: look there first
        k = 3 if part > 1 else 1         # 1.6: a close drone can stick out of the detector's box
        r, whole = _find(frame, (max(x0 - k * ex, c[0] - part * w), max(y0 - k * ey, c[1] - part * h), min(x1 + k * ex, c[0] + part * w), min(y1 + k * ey, c[1] + part * h)), c, w, h, known)
        if whole and part > 1 and (min(r[2], x1) - max(r[0], x0) < 0.5 * (r[2] - r[0]) or min(r[3], y1) - max(r[1], y0) < 0.2 * (r[3] - r[1])): continue     # beside the detector's box: something else
        if whole: return _join(frame, r, (x0 - 3 * ex, y0 - 3 * ey, x1 + 3 * ex, y1 + 3 * ey), w, h) if part < 1.6 else r
        if part <= 1: alone = alone or r  # it touches something bigger that runs out of this view: a close drone (a wider view shows all of it) or a treeline
    return _join(frame, alone, (x0 - 3 * ex, y0 - 3 * ey, x1 + 3 * ex, y1 + 3 * ey), w, h) if alone else None

def _find(frame, box, c, bw0, bh0, known, pad=0.2):
    H, W = frame.shape[:2]; x0, y0, x1, y1 = max(int(box[0]), 0), max(int(box[1]), 0), min(int(box[2] + 1), W), min(int(box[3] + 1), H)
    w, h = x1 - x0, y1 - y0
    if min(w, h) < 16: return None, False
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
    if best is None: return None, False
    e = r // 2
    def box(b, q): return (x0 + b[0] + e - q, y0 + b[1] + e - q, x0 + b[0] + b[2] - e + q, y0 + b[1] + b[3] - e + q)
    one = box(best, max(2.0, pad * max(best[2], best[3])))
    bx, by, bw, bh = g = _whole(best, st[1:n])
    if g == best: return one, True
    if min(bx, by) <= 0 or bx + bw >= w or by + bh >= h or bw * bh > 1.2 * bw0 * bh0: return one, False
    if not _calm(d, bx, by, bw, bh, top): return one, False
    return box(g, 2.0 if max(bw, bh) > 0.3 * max(bw0, bh0) else max(2.0, pad * max(bw, bh))), True

def _join(frame, one, view, bw0, bh0):
    """Found in a narrow view: is it a piece of something larger? Only a wide view shows a drone's plain body."""
    H, W = frame.shape[:2]; x0, y0, x1, y1 = max(int(view[0]), 0), max(int(view[1]), 0), min(int(view[2]), W), min(int(view[3]), H)
    g = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY); z = max(1, max(g.shape) // 240)
    if z > 1: g = cv2.resize(g, None, fx=1 / z, fy=1 / z, interpolation=cv2.INTER_AREA)
    h, w = g.shape; d = cv2.absdiff(g, cv2.medianBlur(g, max(9, min(int(0.7 * min(w, h)), 201)) | 1)); top = float(np.percentile(d, 99.9))
    n, _, st, _ = cv2.connectedComponentsWithStats((d >= max(10.0, 5 * (float(np.median(d)) + 1), 0.3 * top)).astype(np.uint8), connectivity=8)
    o = [(one[0] - x0) / z, (one[1] - y0) / z, (one[2] - one[0]) / z, (one[3] - one[1]) / z]
    bx, by, bw, bh = _whole(o, st[1:n], least=4, reach=0.35)     # a leg is tiny, the body next to it is not
    if min(bx, by) <= 0 or bx + bw >= w or by + bh >= h or bw * bh * z * z > 1.2 * bw0 * bh0 or bw * bh < 1.5 * o[2] * o[3] or not _calm(d, bx, by, bw, bh, top): return one
    return (x0 + bx * z - 2, y0 + by * z - 2, x0 + (bx + bw) * z + 2, y0 + (by + bh) * z + 2)

def _calm(d, bx, by, bw, bh, top):
    """Clear sky all round it? Trees are not."""
    h, w = d.shape; bx, by, bw, bh = int(bx), int(by), int(bw + 1), int(bh + 1); m = max(6, max(bw, bh) // 4)
    a0, b0, a1, b1 = max(bx - m, 0), max(by - m, 0), min(bx + bw + m, w), min(by + bh + m, h)
    ring = np.ones((b1 - b0, a1 - a0), bool); ring[max(by - b0, 0):by + bh - b0, max(bx - a0, 0):bx + bw - a0] = False
    return ring.sum() >= 20 and top >= 2.5 * (float(np.percentile(d[b0:b1, a0:a1][ring], 90)) + 4)

def _whole(b, parts, least=9, reach=0.0):
    """A close drone falls apart into motors, legs and camera. Join everything near enough to be the same object."""
    x0, y0, x1, y1 = b[0], b[1], b[0] + b[2], b[1] + b[3]; left = [tuple(int(v) for v in p[:5]) for p in parts if p[4] >= least]; grew = True
    while grew:
        grew = False; gap = 0.5 * max(x1 - x0, y1 - y0) + 2
        for p in list(left):
            if max(p[0] - x1, x0 - p[0] - p[2], p[1] - y1, y0 - p[1] - p[3]) <= max(gap, reach * max(p[2], p[3])):
                left.remove(p); q = (min(x0, p[0]), min(y0, p[1]), max(x1, p[0] + p[2]), max(y1, p[1] + p[3]))
                if q != (x0, y0, x1, y1): x0, y0, x1, y1 = q; grew = True
    return x0, y0, x1 - x0, y1 - y0
