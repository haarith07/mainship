"""Detectors. All return a list of Detection in frame pixels.
- RFDETRDetector: the trained mainship detector on RF-DETR (Apache 2.0) — default for anything shipped.
- YoloDetector: same tiled pipeline on Ultralytics YOLO (AGPL-3.0) — research / comparison only.
- MotionDetector: model-free fallback for FIXED cameras (background subtraction). Finds small moving
  things against the sky; it cannot name a type. Honest label: 'unknown'."""
import math, threading, time
from dataclasses import dataclass, field
import numpy as np
import cv2

@dataclass
class Detection:
    x: float; y: float; w: float; h: float          # centre + size, pixels
    conf: float
    type: str = "unknown"                             # drone type name, 'unknown', or 'not_drone'
    type_conf: float = 0.0
    fit: tuple = None                                 # the box that fits the object, for drawing and reports (mainship/snug.py)
    def xyxy(self): return (self.x - self.w / 2, self.y - self.h / 2, self.x + self.w / 2, self.y + self.h / 2)
    def shown(self): return self.fit or self.xyxy()

# ---------- tiling + merge (shared) ----------
def tiles(W, H, t=640, overlap=0.2):
    step = int(t * (1 - overlap)); xs = list(range(0, max(W - t, 0) + 1, step)); ys = list(range(0, max(H - t, 0) + 1, step))
    if xs[-1] + t < W: xs.append(W - t)
    if ys[-1] + t < H: ys.append(H - t)
    return [(x, y, min(t, W), min(t, H)) for y in ys for x in xs]

def iou(a, b):
    x0, y0 = np.maximum(a[:2], b[:, :2]).T; x1, y1 = np.minimum(a[2:4], b[:, 2:4]).T
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    ar = (a[2] - a[0]) * (a[3] - a[1]); br = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (ar + br - inter + 1e-9)

def nms(boxes, thr=0.45):
    if len(boxes) == 0: return boxes
    b = boxes[np.argsort(-boxes[:, 4])]; keep = []
    while len(b):
        a = b[0]; keep.append(a)
        if len(b) == 1: break
        r = b[1:]; ov = iou(a, r)
        ix0, iy0 = np.maximum(a[0], r[:, 0]), np.maximum(a[1], r[:, 1]); ix1, iy1 = np.minimum(a[2], r[:, 2]), np.minimum(a[3], r[:, 3])
        inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
        small = np.minimum((a[2] - a[0]) * (a[3] - a[1]), (r[:, 2] - r[:, 0]) * (r[:, 3] - r[:, 1]))
        b = r[(ov < thr) & (inter / (small + 1e-9) < 0.6)]     # 0.8 let two boxes of different size through for one close drone: two tracks
    return np.array(keep)

def seams(boxes, parts, near=4):
    """A big object lying across the edge of a part gets one box per half, meeting exactly at that edge. Make them one box again."""
    if len(boxes) < 2 or not parts: return boxes
    E = [sorted({v for x, _, w, _ in parts for v in (x, x + w)}), sorted({v for _, y, _, h in parts for v in (y, y + h)})]
    B = [np.array(b, float) for b in boxes]; again = True
    while again:
        again = False
        for i, a in enumerate(B):
            for j, b in enumerate(B):
                if i == j: continue
                for ax in (0, 1):                                                              # side by side, then one above the other
                    o = 1 - ax; over = min(a[2 + o], b[2 + o]) - max(a[o], b[o])
                    if abs(a[2 + ax] - b[ax]) > near or over < 0.5 * min(a[2 + o] - a[o], b[2 + o] - b[o]): continue
                    if not any(abs(e - a[2 + ax]) <= near and abs(e - b[ax]) <= near for e in E[ax]): continue
                    k = a if a[4] >= b[4] else b; m = k.copy(); m[:2] = np.minimum(a[:2], b[:2]); m[2:4] = np.maximum(a[2:4], b[2:4])
                    B = [q for n, q in enumerate(B) if n not in (i, j)] + [m]; again = True; break
                if again: break
            if again: break
    def half(a):                                                # stops at a part's edge, and a surer box across that edge covers most of it
        for ax in (0, 1):
            for side in (ax, ax + 2):
                e = min(E[ax], key=lambda e: abs(e - a[side]))
                if abs(e - a[side]) > near: continue
                for b in B:
                    if b is a or b[4] < a[4] or not b[ax] + near < e < b[ax + 2] - near: continue
                    over = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
                    if over > 0.4 * (a[2] - a[0]) * (a[3] - a[1]): return True
        return False
    return np.array([b for b in B if not half(b)])

def crop(frame, b, out=96):
    H, W = frame.shape[:2]; cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2; s = max(b[2] - b[0], b[3] - b[1]) * 2 + 8
    x0, y0, x1, y1 = int(cx - s / 2), int(cy - s / 2), int(cx + s / 2), int(cy + s / 2)
    pad = np.zeros((max(y1 - y0, 1), max(x1 - x0, 1), 3), frame.dtype)
    sx0, sy0, sx1, sy1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
    if sx1 > sx0 and sy1 > sy0: pad[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = frame[sy0:sy1, sx0:sx1]
    return cv2.resize(pad, (out, out), interpolation=cv2.INTER_LINEAR)

class Detector:
    name = "base"
    def __call__(self, frame): raise NotImplementedError

class TiledDetector(Detector):
    """Shared logic: overlapping tiles + one full-frame pass -> merged boxes -> optional type classifier.
    Backends only implement _predict(images) -> list of (N,5) arrays [x0,y0,x1,y1,conf] per image (BGR in)."""
    def __init__(self, cls_path=None, imgsz=640, conf=0.15, tiled=True):
        self.imgsz, self.conf, self.tiled = imgsz, conf, tiled
        self.cls = None; self.cnames = None; self.cls_kind = None
        if cls_path and str(cls_path).endswith(".onnx"):   # type classifier, ONNX (permissive, shipped)
            from .typecls import TypeClassifier
            self.cls = TypeClassifier(cls_path); self.cnames = self.cls.classes; self.cls_kind = "onnx"
        elif cls_path:                                      # legacy Ultralytics classifier (AGPL, research only)
            from ultralytics import YOLO
            self.cls = YOLO(cls_path); self.cnames = [self.cls.names[i] for i in sorted(self.cls.names)]; self.cls_kind = "yolo"
    def _predict(self, images): raise NotImplementedError
    def _classify(self, crops):
        if self.cls_kind == "onnx": return list(self.cls.predict(crops))
        return [r.probs.data.cpu().numpy() for r in self.cls.predict(crops, imgsz=96, verbose=False)]
    def _boxes(self, frame, only=None):
        """only: check these tiles (see look.py) instead of all of them. The whole frame is always checked too."""
        H, W = frame.shape[:2]; T = (tiles(W, H, self.imgsz) if only is None else list(only)) if self.tiled else []
        T = [q for q in T if q != (0, 0, W, H)]            # a tile that IS the whole frame was checked twice
        crops = [frame[y:y + h, x:x + w] for x, y, w, h in T] + [frame]
        out = []
        for (x, y, w, h), b in zip(T + [(0, 0, W, H)], self._predict(crops)):
            if len(b) == 0: continue
            b = np.array(b, float).reshape(-1, 5); b[:, [0, 2]] += x; b[:, [1, 3]] += y
            out.append(b)
        return seams(nms(np.concatenate(out)), T) if out else np.zeros((0, 5))
    def __call__(self, frame, only=None):
        boxes = self._boxes(frame, only); dets = []
        probs = self._classify([crop(frame, b) for b in boxes]) if (self.cls and len(boxes)) else [None] * len(boxes)
        for b, p in zip(boxes, probs):
            d = Detection((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, b[2] - b[0], b[3] - b[1], float(b[4]), "drone", float(b[4]))
            if p is not None:
                k = int(p.argmax()); d.type, d.type_conf = self.cnames[k], float(p[k])
            dets.append(d)
        return dets

class YoloDetector(TiledDetector):
    """Ultralytics YOLO backend. NOTE: AGPL-3.0 — research only; ship RFDETRDetector to customers."""
    name = "yolo"
    def __init__(self, det_path, cls_path=None, imgsz=640, conf=0.15, tiled=True):
        super().__init__(cls_path, imgsz, conf, tiled)
        from ultralytics import YOLO
        self.det = YOLO(det_path)
    def _predict(self, images):
        out = []
        for r in self.det.predict(images, imgsz=self.imgsz, conf=self.conf, verbose=False):
            out.append(np.column_stack([r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy()]) if r.boxes is not None and len(r.boxes) else np.zeros((0, 5)))
        return out

TYPE_MIN_PX = 12
# Blobs this big or bigger are confirmed by the trained detector on the WHOLE frame at its own scale, not on a blown-up
# zoom window. Real video (Halmstad held-out clips, v0.1 detector): zoom checks on everything -> 31/38 drone clips and
# 24/56 bird/plane/helicopter clips called drone; the same model on full frames -> 37/38 and 3/56. The zoom exists for
# specks too small for a full-frame pass (synthetic range: the far Shahed-type is 2-3 px).
FULL_FRAME_MIN_PX = 16      # same bar as track.TYPE_MIN_SIZE_PX
SPOT_SKIP_MAX_PX = 96       # motion blobs this big or bigger are cloud/terrain, never hide a dark point (see _covers)
RFDETR_SIZES = ("nano", "small", "medium", "large")   # the Apache-2.0 sizes only

def runs_on():
    """One line for the start window: what the detector runs on, and whether that is a slow choice."""
    try: import torch
    except ImportError: return "running without the trained detector"
    if torch.cuda.is_available(): return f"running on the graphics card: {torch.cuda.get_device_name(0)}"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available(): return "running on Apple graphics"
    import shutil
    return "running on the processor" + (": there is an NVIDIA card, but this PyTorch can't use it" if shutil.which("nvidia-smi") else ", without a graphics card") + ". Slower: check that each camera gets 1 look/s or more"

def load_rfdetr(weights=None, size="medium"):
    """RF-DETR (Apache 2.0). weights=None -> COCO-pretrained. Reads num_classes from a fine-tuned checkpoint."""
    if size not in RFDETR_SIZES: raise ValueError(f"size must be one of {RFDETR_SIZES} (the Apache-2.0 sizes)")
    import rfdetr
    cls = getattr(rfdetr, "RFDETR" + size.capitalize())
    if not weights: return cls()
    try:                                    # rfdetr >= 1.7: model class + classes read from our own checkpoint
        from rfdetr.detr import RFDETR
        return RFDETR.from_checkpoint(weights, trust_checkpoint=True)
    except (ImportError, AttributeError, TypeError):
        pass
    kw = {}
    try:
        import torch
        args = torch.load(weights, map_location="cpu", weights_only=False).get("args")
        n = getattr(args, "num_classes", None) if args is not None else None
        if n: kw["num_classes"] = int(n)
    except Exception:
        pass
    return cls(pretrain_weights=weights, **kw)

def fast_copy(det):
    """rfdetr's prediction-only copy of the model (made for Apple and other chips), if it is there and gives the same answers."""
    try:
        fast = det.inference(compile=False); from PIL import Image
        im = Image.fromarray(cv2.resize(np.random.default_rng(0).integers(0, 255, (18, 32, 3), np.uint8), (640, 360), interpolation=cv2.INTER_CUBIC))
        a, b = (sorted(np.asarray(m.predict([im, im], threshold=0.01)[1].confidence, float).tolist(), reverse=True)[:20] for m in (det, fast))
        if len(a) == len(b) and np.allclose(a, b, atol=0.02): return fast
    except Exception: pass                                     # older rfdetr, or something this chip can't do: the plain model works everywhere
    return det

class RFDETRDetector(TiledDetector):
    """RF-DETR backend — the commercial-safe default (Apache 2.0, no copyleft)."""
    name = "rfdetr"
    def __init__(self, det_path, size="medium", cls_path=None, imgsz=640, conf=0.15, tiled=True, batch=8):
        super().__init__(cls_path, imgsz, conf, tiled)
        self.det = load_rfdetr(det_path, size); self.batch = batch; self.fast = fast_copy(self.det)
    def _predict(self, images):
        from PIL import Image
        pil = [Image.fromarray(np.ascontiguousarray(i[..., ::-1])) for i in images]   # BGR -> RGB
        out = []
        for k in range(0, len(pil), self.batch):
            r = getattr(self, "fast", self.det).predict(pil[k:k + self.batch], threshold=self.conf)
            for d in (r if isinstance(r, list) else [r]):
                out.append(np.column_stack([np.asarray(d.xyxy, float).reshape(-1, 4), np.asarray(d.confidence, float).reshape(-1)]) if len(d) else np.zeros((0, 5)))
        return out

def window(frame, x, y, s):
    """s x s pixels centred on (x, y), zero-padded at the frame edge."""
    H, W = frame.shape[:2]; x0, y0 = int(round(x - s / 2)), int(round(y - s / 2))
    out = np.zeros((s, s, 3), frame.dtype)
    sx0, sy0, sx1, sy1 = max(x0, 0), max(y0, 0), min(x0 + s, W), min(y0 + s, H)
    if sx1 > sx0 and sy1 > sy0: out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = frame[sy0:sy1, sx0:sx1]
    return out

class BatchedPredict:
    """One trained model shared by many cameras: requests that arrive within `wait` s are run as ONE forward pass.
    Each camera thread calls predict(wins, threshold, shape) and blocks until its own results are back. With 8-12
    cameras each asking for 1-2 zoomed windows per frame, this turns 8-24 small model calls into one batch, which is
    what a GPU is fast at (and stops the camera threads fighting over the model). Measured: tools/bench_batch.py."""
    def __init__(self, det, wait=0.004, max_batch=32):
        import queue
        self.det, self.wait, self.max_batch = det, wait, max_batch
        self.q = queue.Queue(); self.calls = 0; self.items = 0; self.clients = 0   # clients: cameras using it
        threading.Thread(target=self._loop, daemon=True).start()
    def predict(self, wins, threshold=0.3, shape=None):
        ev = threading.Event(); box = {}
        self.q.put((list(wins), threshold, shape, ev, box)); ev.wait()
        if "err" in box: raise box["err"]
        return box["out"]
    def _loop(self):
        import queue
        while True:
            reqs = [self.q.get()]; n = len(reqs[0][0]); t_end = time.monotonic() + self.wait
            while n < self.max_batch and len(reqs) < self.clients:       # every camera already in: go now
                try: r = self.q.get(timeout=max(0.0, t_end - time.monotonic()))
                except queue.Empty: break
                reqs.append(r); n += len(r[0])
            groups = {}
            for r in reqs: groups.setdefault((r[1], r[2]), []).append(r)        # same threshold + input size run together
            for (thr, shape), rs in groups.items():
                try:
                    allw = [w for r in rs for w in r[0]]
                    kw = dict(threshold=thr, **({"shape": shape} if shape else {}))
                    out = self.det.predict(allw, **kw); out = out if isinstance(out, list) else [out]
                    self.calls += 1; self.items += len(allw); k = 0
                    for r in rs: r[4]["out"] = out[k:k + len(r[0])]; k += len(r[0])
                except Exception as e:
                    for r in rs: r[4]["err"] = e
                for r in rs: r[3].set()

class HybridDetector(Detector):
    """Motion finds, the trained detector confirms.
    The motion detector sees 1-2 px specks the trained model misses; the trained model knows a drone from cloud, noise
    and shake, which the motion detector can't. Every motion blob that persists `persist` frames gets a zoomed-in check:
    a `win` px window around it is blown up to `shape` px and run through the trained detector (a 3 px drone becomes
    ~16 px, the sizes it was trained on). Verdicts are remembered per blob and follow it as it moves:
      - confirmed -> type 'drone' (or the type classifier's answer); sticky while the blob is seen
      - not confirmed / not checked yet -> 'not_drone', so the track can't alert (track.py: not_drone > 0.5 blocks)
      - rejected blobs are re-checked every `recheck` frames (a far drone may confirm once it is closer)
    At most `max_checks` windows per frame, so a cluttered sky costs a bounded amount of compute."""
    name = "hybrid"
    def __init__(self, det_path, size="medium", cls_path=None, conf=0.3, win=48, shape=256, persist=3, recheck=20,
                 max_checks=2, motion=None, rf=None, keep_yes=150, spots=True, spot_thresh=8.0, spot_max=20,
                 spot_conf=0.3, spot_confirms=3, zoom_px=None):
        # spot_conf: det_rfdetr_v4 zoomed checks on the test range score the far inbound drone at a median 0.23-0.26;
        # det_rfdetr_v01 scores rendered specks lower still, so the shipped site file sets conf/spot_conf 0.2 for it
        # in hard_weather (0.43-0.48 calm) and random sky windows at <= 0.13. Wrong cross-camera pairings that a low
        # bar lets through are stopped at the alert stage (alerts.path_ok), so this stays at 0.3 with 3 confirmations.
        self.motion = MotionDetector(**(motion or {}))
        self.rf = rf or RFDETRDetector(det_path, size, cls_path, conf=conf, tiled=False)
        self.conf, self.win, self.shape = conf, win, shape
        self.persist, self.recheck, self.max_checks = persist, recheck, max_checks
        self.keep_yes = keep_yes; self.mem = []; self.n = 0; self.checks = 0
        self.spots, self.spot_thresh, self.spot_max = spots, spot_thresh, spot_max
        self.spot_conf, self.spot_confirms = spot_conf, spot_confirms
        # zoom_px: blow a blob up to about this many px, never more (None = always a `win` px window -> `shape` px, so a
        # 10 px bird became a 53 px blur the detector called a drone). Under test on real video, see the README (Limits of v0.1).
        self.zoom_px = zoom_px
    def check(self, frame, dets):
        """Zoomed trained-detector check for each det -> list of (confirmed, type, type_conf)."""
        from PIL import Image
        out = [None] * len(dets)
        big = [i for i, d in enumerate(dets) if max(d.w, d.h) >= FULL_FRAME_MIN_PX and not getattr(d, "_spot", False)]
        if big:
            pred = getattr(self.rf, "batcher", None) or self.rf.det
            p = pred.predict([Image.fromarray(np.ascontiguousarray(frame[..., ::-1]))], threshold=self.conf); p = p[0] if isinstance(p, list) else p
            boxes = np.asarray(p.xyxy, float).reshape(-1, 4) if len(p) else np.zeros((0, 4))
            for i in big:
                d = dets[i]; x0, y0, x1, y1 = d.xyxy()
                # the drone box must BE this blob (overlap >= 0.2 of the smaller of the two), not merely lie inside a big
                # cloud blob: with "box centre within the blob" a cloud edge took a drone's box (test range, hard_weather)
                ok = False
                if len(boxes):
                    iw = np.clip(np.minimum(boxes[:, 2], x1) - np.maximum(boxes[:, 0], x0), 0, None)
                    ih = np.clip(np.minimum(boxes[:, 3], y1) - np.maximum(boxes[:, 1], y0), 0, None)
                    small = np.minimum((boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1]), max(d.w * d.h, 1.0))
                    ok = bool(((iw * ih) / np.maximum(small, 1e-6) >= 0.2).any())
                typ, tc = "drone", d.conf
                if ok and self.rf.cls is not None:
                    pr = self.rf._classify([crop(frame, d.xyxy())])[0]; k = int(pr.argmax()); typ, tc = self.rf.cnames[k], float(pr[k])
                out[i] = (ok, typ, tc)
        small = [i for i in range(len(dets)) if out[i] is None]
        res = self._zoom_check(frame, [dets[i] for i in small])
        for i, r in zip(small, res): out[i] = r
        self.checks += len(dets)
        return out
    def _zoom_check(self, frame, dets):
        from PIL import Image
        if not dets: return []
        wins, sizes = [], []
        for d in dets:
            sz = max(d.w, d.h); s = int(max(self.win, 4 * sz, sz * self.shape / self.zoom_px if self.zoom_px else 0)); sizes.append(s)
            wins.append(Image.fromarray(np.ascontiguousarray(window(frame, d.x, d.y, s)[..., ::-1])))
        pred = getattr(self.rf, "batcher", None) or self.rf.det           # shared cross-camera batcher when there is one
        r = pred.predict(wins, threshold=self.conf, shape=(self.shape, self.shape)); r = r if isinstance(r, list) else [r]
        out = []
        for d, s, p in zip(dets, sizes, r):
            ok = False
            if len(p):
                b = np.asarray(p.xyxy, float).reshape(-1, 4); c = (b[:, :2] + b[:, 2:]) / 2
                if getattr(d, "_spot", False):            # motion-free points: stricter bar (empty sky must not pass)
                    keep = np.asarray(p.confidence, float).reshape(-1) >= self.spot_conf; b, c = b[keep], c[keep]
                ok = bool(len(c)) and bool((np.abs(c - s / 2).max(1) <= s / 4).any())     # a drone box at the blob, not elsewhere in the window
            typ, tc = "drone", d.conf
            # the type classifier only judges blobs it can see: below TYPE_MIN_PX it answered 'not_drone' on a third
            # of confirmed swarm quads (6 px, test range) and vetoed real drones; there the detector's yes stands.
            if ok and self.rf.cls is not None and max(d.w, d.h) >= TYPE_MIN_PX:
                pr = self.rf._classify([crop(frame, d.xyxy())])[0]; k = int(pr.argmax()); typ, tc = self.rf.cnames[k], float(pr[k])
            out.append((ok, typ, tc))
        return out
    @staticmethod
    def _covers(d, cx, cy):
        """Is the point (cx, cy) already looked at through motion blob d? Small blobs: within max(6, size) px of it (the
        point is that blob). Drone-sized big blobs (< SPOT_SKIP_MAX_PX): only inside their box. Bigger blobs are cloud
        or terrain motion, and a radius of their full size hid the far drone: test range, hard_weather, cam1 12-20 s:
        150-700 px cloud blobs 85-360 px away suppressed the Shahed-type speck in 81 of 121 frames (found in 34), so it
        never collected its confirmations and the alert was lost at ~18 s."""
        s = max(d.w, d.h)
        if s < FULL_FRAME_MIN_PX: return math.hypot(cx - d.x, cy - d.y) <= max(6.0, s)
        if s >= SPOT_SKIP_MAX_PX: return False
        return abs(cx - d.x) <= d.w / 2 + 2 and abs(cy - d.y) <= d.h / 2 + 2
    def find_spots(self, frame, skip):
        """Small dark points that stand out from the sky around them (morphological black-hat), strongest first.
        Motion can't see a drone flying straight at the camera: it barely moves in the image, so background
        subtraction absorbs it. Found on the test range (hard_weather): the inbound Shahed-type, 2-3 px, was invisible
        to motion from 5 s to 20 s in all three cameras, while a black-hat finds it in ~98% of frames (cam1, >= 8)."""
        g = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32), (3, 3), 0)
        bh = cv2.morphologyEx(g, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)) - g
        # dilate before grouping: one small drone (body + rotors) must give ONE point, not two a few px apart — a second
        # unconfirmed point outvoted the confirmed one in its own track (test range, hard_weather: hovering quad)
        mask = cv2.dilate((bh >= self.spot_thresh).astype(np.uint8), np.ones((5, 5), np.uint8))
        n, lab, st, cen = cv2.connectedComponentsWithStats(mask, 8)
        # big dark shapes (hills, buildings, masts): a point next to one is a corner of it, not a drone. Found on the
        # test range (birds_only): ridge-line corners were confirmed as drones -> 9 false alarms.
        closed = cv2.morphologyEx(g, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        # (60 grey levels: a hill is ~80+ darker than the sky around it; plain sky next to bright cloud is ~30 darker
        #  than the local mean and must NOT count — with 25, almost every point near cloud, the drone included, was lost)
        big_dark = cv2.erode(closed, np.ones((15, 15), np.uint8)) < cv2.blur(g, (61, 61)) - 60
        out = []
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if a > 80: continue
            cx, cy = cen[i]
            if big_dark[int(cy), int(cx)]: continue
            if any(self._covers(d, cx, cy) for d in skip): continue
            out.append((float(bh[y:y + h, x:x + w].max()), Detection(cx, cy, max(w, 2), max(h, 2), 0.2, "unknown", 0.0)))
        out.sort(key=lambda z: -z[0])
        for _, d in out[:self.spot_max]: d._spot = True
        return [d for _, d in out[:self.spot_max]]
    def __call__(self, frame):
        self.n += 1; dets = self.motion(frame); todo = []
        if self.spots: dets = dets + self.find_spots(frame, dets)
        for e in self.mem: e["hit"] = False
        # one-to-one, nearest first: each remembered blob takes its closest detection. Greedy per-detection matching let
        # a cloud point "steal" a confirmed drone's record and drag it away (test range, hard_weather: the hovering quad
        # lost its verdict at ~6 s and its alert was auto-rejected).
        pairs = sorted((math.hypot(d.x - e["x"], d.y - e["y"]), i, j) for i, d in enumerate(dets) for j, e in enumerate(self.mem)
                       if math.hypot(d.x - e["x"], d.y - e["y"]) <= max(8.0, 2 * min(max(d.w, d.h), e.get("sz", 1e9))))
        # (8 px: a drone 500 m out at 20 m/s moves ~3 px per frame at 15 fps; with 20 px a confirmed record jumped to
        #  cloud clutter whenever the drone flickered out for a frame; the radius uses the SMALLER of the two sizes, or a
        #  big cloud blob swallowing a 4 px quad pulled its record 29 px away)
        own = {}; taken = set()
        for dist, i, j in pairs:
            if i in own or j in taken: continue
            own[i] = j; taken.add(j)
        for i, d in enumerate(dets):
            if i in own:
                e = self.mem[own[i]]; e["seen"] += 1; e.update(x=d.x, y=d.y, last=self.n, hit=True, sz=max(d.w, d.h))
            else:
                # a fragment next to a confirmed drone shares its verdict but does not move its record
                frag = next((self.mem[j] for _, ii, j in pairs if ii == i and self.mem[j]["state"] == "yes"), None)
                if frag is not None: d._mem = frag; continue
                e = dict(state="new", seen=1, checked=-10**9, typ="drone", tc=0.0, x=d.x, y=d.y, last=self.n, hit=True, sz=max(d.w, d.h))
                self.mem.append(e)
            d._mem = e
            due = e["state"] == "new" or (e["state"] == "no" and self.n - e["checked"] >= self.recheck)
            if due and e["seen"] >= self.persist: todo.append(d)
        # who gets the few checks per frame: points already confirmed once (to finish their confirmations), then the
        # most persistent (a drone stays put across frames, cloud clutter flickers). Test range, hard_weather: with
        # "new first" the 2 checks/frame went to fresh clutter and the far drone waited until 15-25 s per camera.
        todo.sort(key=lambda d: (-min(d._mem.get("hits", 0), 1), -d._mem["seen"], d._mem["state"] != "new", -d.conf))
        todo = todo[:self.max_checks]
        if todo:
            for d, (ok, typ, tc) in zip(todo, self.check(frame, todo)):
                e = d._mem; e["checked"] = self.n
                if ok and getattr(d, "_spot", False) and e["state"] != "yes":
                    e["hits"] = e.get("hits", 0) + 1
                    if e["hits"] < self.spot_confirms:             # confirmed once: check again a few frames later
                        e.update(state="no", checked=self.n - self.recheck + 5); continue
                if ok: e.update(state="yes", typ=typ, tc=tc)
                elif e["state"] != "yes": e["state"] = "no"
        # a confirmed blob is remembered for `keep_yes` frames: a hovering drone fades into the motion background and
        # reappears in the same place (test range, baseline: the hovering quad's alert was auto-rejected without this)
        self.mem = [e for e in self.mem if self.n - e["last"] <= (self.keep_yes if e["state"] == "yes" else 15)]
        out = []
        for d in dets:
            e = d._mem; del d._mem
            spot = getattr(d, "_spot", False)
            if spot: del d._spot
            if e["state"] == "yes": d.type, d.type_conf = e["typ"], e["tc"]
            elif spot: continue          # unconfirmed points never reach tracking (dozens per frame in cloud)
            else: d.type, d.type_conf = "not_drone", 0.0
            out.append(d)
        return out

class MotionDetector(Detector):
    """Background subtraction for a fixed camera. Good against sky; weak against moving trees/water.
    Hardened for real masts (tuned on the synthetic test range, tools/scenarios.py `hard_weather`: clouds drifting 6 px/s,
    1.2 px camera shake, sensor noise σ4):
      - stabilize: phase-correlation removes whole-frame shake before background subtraction
        (without it: ~400 detections/frame and the tracker/fusion stall);
      - only when a frame is busy (> 25 blobs): blobs must stand out from their surroundings (min_contrast; soft cloud
        edges don't) and at most max_dets are kept, so a pathological scene can never stall the pipeline. Calm frames
        are untouched, because the contrast filter also drops faint 1-2 px drones (measured: swarm/birds_only regress)."""
    name = "motion"
    def __init__(self, min_area=2, max_area=20000, warmup=15, thresh=18, stabilize=True, min_contrast=8, max_dets=40):
        self.bg = cv2.createBackgroundSubtractorMOG2(history=300, varThreshold=thresh, detectShadows=False)
        self.n = 0; self.min_area, self.max_area, self.warmup = min_area, max_area, warmup
        self.stabilize, self.min_contrast, self.max_dets = stabilize, min_contrast, max_dets
        self.busy = 25              # blobs/frame above which the scene counts as busy (calm range scenes: median 4, p90 7)
        self.ref = None; self.win = None; self.dead = 0.25   # half-res px (= 0.5 px full-res)
        # Stabilising shifts the frame and fills the uncovered strip by copying edge pixels; that strip flickers as the
        # camera shakes. Blobs inside it are ignored. Found on the test range (hard_weather): edge blobs at x=8 (cam3)
        # and x=1175 (cam2) were paired into a smooth "drone" 6.6 km out -> the last false alarm.
        self.edge = 0.0                                      # recent max shift, full-res px (decays)
    def _align(self, frame):
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY); sm = cv2.resize(g, (g.shape[1] // 2, g.shape[0] // 2)).astype(np.float32)
        if self.ref is None:
            self.ref = sm; self.win = cv2.createHanningWindow(sm.shape[::-1], cv2.CV_32F); return frame
        (dx, dy), resp = cv2.phaseCorrelate(self.ref, sm, self.win)
        if resp < 0.05 or abs(dx) > 20 or abs(dy) > 20: return frame          # no confident estimate: leave as is
        self.edge = max(0.97 * self.edge, 2 * max(abs(dx), abs(dy)))
        if abs(dx) < self.dead and abs(dy) < self.dead: return frame          # steady: resampling would only add noise
        M = np.float32([[1, 0, -2 * dx], [0, 1, -2 * dy]])
        out = cv2.warpAffine(frame, M, (frame.shape[1], frame.shape[0]), borderMode=cv2.BORDER_REPLICATE)
        al = cv2.warpAffine(sm, np.float32([[1, 0, -dx], [0, 1, -dy]]), sm.shape[::-1], borderMode=cv2.BORDER_REPLICATE)
        self.ref = 0.9 * self.ref + 0.1 * al                                    # slow reference: follows lighting, not shake
        return out
    def __call__(self, frame):
        self.n += 1
        if self.stabilize: frame = self._align(frame)
        g = cv2.GaussianBlur(frame, (3, 3), 0)
        m = self.bg.apply(g, learningRate=-1 if self.n > self.warmup else 0.2)
        if self.n <= self.warmup: return []
        m = cv2.dilate(m, np.ones((3, 3), np.uint8), 1)
        n, lab, st, cen = cv2.connectedComponentsWithStats((m > 0).astype(np.uint8), 8)
        gray = cv2.cvtColor(g, cv2.COLOR_BGR2GRAY).astype(np.int16)
        local = cv2.blur(gray, (31, 31)) if self.min_contrast else None
        out = []; H, W = m.shape[:2]; mg = int(np.ceil(self.edge)) + 4 if self.edge > self.dead else 0
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if not (self.min_area <= a <= self.max_area): continue
            if mg and (x < mg or y < mg or x + w > W - mg or y + h > H - mg): continue     # stabiliser's edge strip
            if w > 6 * h + 6 or h > 6 * w + 6: continue           # long streaks: cables, birds-in-line, noise
            c = int(np.abs(gray[y:y + h, x:x + w] - local[y:y + h, x:x + w]).max()) if local is not None else 255
            out.append((c, Detection(x + w / 2, y + h / 2, w, h, min(1.0, 0.3 + a / 200), "unknown", 0.0)))
        if len(out) <= self.busy: return [d for _, d in out]       # calm scene: keep everything (faint 1-2 px drones matter)
        out = [z for z in out if z[0] >= self.min_contrast]        # busy scene: drop soft edges (cloud, haze), keep the strongest
        out.sort(key=lambda z: -z[0])
        return [d for _, d in out[:self.max_dets]]
