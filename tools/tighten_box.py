"""Tighten a loose detector box onto the dark object inside it (sky background): black-hat on the box region, the
strongest blob nearest the box centre plus nearby fragments (rotors/arms). Returns the input box when nothing clear is found.
Why: v0.1 boxes on the Halmstad drone clips are 4-6x too big (its auto-labels came from v7 boxes, which were loose),
so auto-labels and classifier crops made from them must be tightened first."""
import numpy as np, cv2
def tighten(fr, box, pad=4):
    """Tight box around the dark object inside the detector's (loose) box: black-hat on the box region, the strongest
    connected blob nearest the box centre. Returns the original box if nothing clear is found."""
    H, W = fr.shape[:2]; x0, y0, x1, y1 = [int(round(v)) for v in box[:4]]
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
    if x1 - x0 < 6 or y1 - y0 < 6: return box
    g = cv2.GaussianBlur(cv2.cvtColor(fr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(np.float32), (3, 3), 0)
    k = max(7, int(0.25 * min(x1 - x0, y1 - y0)) | 1)
    bh = cv2.morphologyEx(g, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)) - g
    thr = max(12.0, np.percentile(bh, 99.0) * 0.5)
    m = cv2.dilate((bh >= thr).astype(np.uint8), np.ones((3, 3), np.uint8))
    n, lab, st, cen = cv2.connectedComponentsWithStats(m, 8)
    if n <= 1: return box
    cx, cy = (x1 - x0) / 2, (y1 - y0) / 2
    best = max(range(1, n), key=lambda i: st[i, 4] * bh[lab == i].max() / (1 + np.hypot(cen[i][0] - cx, cen[i][1] - cy) / max(x1 - x0, 1) * 4))
    # merge blobs close to the best one (rotors/arms split from the body)
    bx, by, bw, bh_ = st[best, :4]; sel = [best]
    for i in range(1, n):
        if i != best and abs(cen[i][0] - (bx + bw / 2)) < 1.5 * max(bw, bh_, 8) and abs(cen[i][1] - (by + bh_ / 2)) < 1.5 * max(bw, bh_, 8): sel.append(i)
    xs = [st[i, 0] for i in sel]; ys = [st[i, 1] for i in sel]; xe = [st[i, 0] + st[i, 2] for i in sel]; ye = [st[i, 1] + st[i, 3] for i in sel]
    out = np.array([x0 + min(xs) - pad, y0 + min(ys) - pad, x0 + max(xe) + pad, y0 + max(ye) + pad, box[4]], float)
    return out
