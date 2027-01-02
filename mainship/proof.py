"""Proof of every alert: a picture and a short clip (before and after), kept next to the site file, and an optional phone message.

  proof: {before_s: 5, after_s: 10, keep_days: 30, max_gb: 2}      # on by default; `proof: false` turns it off
  phone: {url: "https://ntfy.sh/<a long random name>", picture: false, gap_s: 30}     # off unless set: this one leaves the site

Files: alerts/<id>/picture.jpg (box drawn), frame.jpg (as the camera sent it, so a wrong alert can teach the next model), clip.webm.
Only files are ever deleted here. The alert, and what the operator decided, stay in the database."""
import os, shutil, threading, time, urllib.request
from collections import deque
import cv2
import numpy as np

EVERY_S, WIDTH = 0.2, 960          # 5 pictures/s, 960 px wide: 5 s of them is about 2-3 MB of memory per camera

class Ring:
    """The last few seconds of one camera, as small JPEGs."""
    def __init__(self, keep_s=5.0):
        self.keep, self.q, self.lock, self.last = keep_s, deque(), threading.Lock(), -1e9
    def add(self, t, frame):
        if t < self.last: self.last = -1e9; self.clear()       # a recording that started again
        if t - self.last < EVERY_S - 1e-3: return
        self.last = t; k = min(1.0, WIDTH / frame.shape[1])
        small = cv2.resize(frame, (int(frame.shape[1] * k) // 2 * 2, int(frame.shape[0] * k) // 2 * 2), interpolation=cv2.INTER_AREA)
        ok, b = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok: return
        with self.lock:
            self.q.append((t, b.tobytes()))
            while self.q and self.q[0][0] < t - self.keep: self.q.popleft()
    def since(self, t):
        with self.lock: return [x for x in self.q if x[0] > t]
    def clear(self):
        with self.lock: self.q.clear()

def draw(frame, box, text="possible drone"):
    """The picture an operator sees: the whole view, the box, and the object enlarged in a corner when it is small."""
    im = frame.copy(); H, W = im.shape[:2]; x0, y0, x1, y1 = (int(v) for v in box); u = max(1, round(W / 960))
    side = int(max(x1 - x0, y1 - y0, 16) * 2.2); cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    if side < min(H, W) / 4:
        a, b = min(max(cx - side // 2, 0), W - side), min(max(cy - side // 2, 0), H - side); n = min(H, W) // 3
        zoom = cv2.resize(im[b:b + side, a:a + side], (n, n), interpolation=cv2.INTER_CUBIC)
        X = 0 if cx > W / 2 else W - n; Y = 0 if cy > H / 2 else H - n         # the corner furthest from the object
        im[Y:Y + n, X:X + n] = zoom; cv2.rectangle(im, (X, Y), (X + n - 1, Y + n - 1), (236, 236, 236), u)
    cv2.rectangle(im, (x0 - 4 * u, y0 - 4 * u), (x1 + 4 * u, y1 + 4 * u), (82, 82, 224), 2 * u)
    cv2.putText(im, text, (max(2, x0 - 4 * u), max(16 * u, y0 - 9 * u)), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * u, (82, 82, 224), 2 * u, cv2.LINE_AA)
    return im

def write_clip(path, shots):
    """VP8 in WebM: free of patents and licences, inside every OpenCV wheel, plays in the browser. Returns False when it can't be written."""
    if len(shots) < 2: return False
    first = cv2.imdecode(np.frombuffer(shots[0][1], np.uint8), 1); h, w = first.shape[:2]
    fps = min(30.0, max(1.0, (len(shots) - 1) / max(shots[-1][0] - shots[0][0], 0.1))); part = path[:-5] + ".part.webm"
    out = cv2.VideoWriter(part, cv2.VideoWriter_fourcc(*"VP80"), fps, (w, h))
    if not out.isOpened(): return False
    for _, b in shots:
        im = cv2.imdecode(np.frombuffer(b, np.uint8), 1)
        out.write(im if im.shape[:2] == (h, w) else cv2.resize(im, (w, h)))
    out.release()
    if not os.path.exists(part) or os.path.getsize(part) < 200: return False
    os.replace(part, path); return True


class Phone:
    """One message per alert to an ntfy address (free app, no account, can be run on site). Never holds up the watching."""
    def __init__(self, cfg, send=None):
        self.cfg = cfg if isinstance(cfg, dict) and cfg.get("url") else None; self.last = -1e9; self.error = None; self.sent = 0; self._send = send or self._post
        if self.cfg and not str(self.cfg["url"]).startswith(("https://", "http://")): raise ValueError("phone: url must start with https:// (or http:// for a server on site)")
    def tell(self, camera, label, picture=None, alert=True):
        """alert=False: news about mainship itself. It always goes, and never holds back the next alert."""
        if not self.cfg or alert and time.monotonic() - self.last < float(self.cfg.get("gap_s", 30)): return False
        if alert: self.last = time.monotonic()
        body = f"{label}{' seen by ' + camera if camera else ''} at {time.strftime('%H:%M:%S')}. Check the console."
        pic = picture if self.cfg.get("picture") else None
        threading.Thread(target=self._try, args=(body, pic), daemon=True).start(); return True
    def _try(self, body, pic):
        for wait in (0, 2, 8):
            time.sleep(wait)
            try: self._send(body, pic); self.sent += 1; self.error = None; return
            except Exception as e: self.error = type(e).__name__        # the address is a secret: never put it in a log
    def _post(self, body, pic):
        head = {"Title": "mainship: possible drone", "Priority": "high", "Tags": "rotating_light"}
        if self.cfg.get("token"): head["Authorization"] = f"Bearer {self.cfg['token']}"
        if pic: head.update({"Message": body.encode("ascii", "replace").decode(), "Filename": "alert.jpg"})
        req = urllib.request.Request(str(self.cfg["url"]), data=pic or body.encode(), method="PUT" if pic else "POST", headers=head)
        with urllib.request.urlopen(req, timeout=10) as r: r.read()
    def status(self): return dict(on=bool(self.cfg), sent=self.sent, error=self.error)

class Proof:
    def __init__(self, cfg, site_dir, phone=None):
        cfg = {} if cfg is None or cfg is True else cfg
        self.on = cfg is not False; c = cfg or {}
        self.before, self.after = float(c.get("before_s", 5)), float(c.get("after_s", 10)); self.days, self.gb = float(c.get("keep_days", 30)), float(c.get("max_gb", 2))
        self.dir = os.path.join(site_dir, c.get("dir", "alerts")); self.phone = Phone(phone); self.open = {}; self.done = set(); self.tidied = -1e9; self.error = None
    def path(self, aid, name): return os.path.join(self.dir, str(int(aid)), name)
    def ring(self): return Ring(self.before) if self.on else None

    def alert(self, aid, t, camera, frame, box, ring, label="Possible drone"):
        """A new alert. Saves the picture now; the clip follows once `after_s` has passed."""
        if aid in self.done: return
        self.done.add(aid); jpg = None
        if frame is not None:
            ok, b = cv2.imencode(".jpg", draw(frame, box, label.lower()) if box else frame, [cv2.IMWRITE_JPEG_QUALITY, 88]); jpg = b.tobytes() if ok else None
        if camera != "Sample": self.phone.tell(camera, label, jpg)                     # the sample clip (sample.py) never rings a phone
        if not self.on or jpg is None: return
        try:
            os.makedirs(os.path.dirname(self.path(aid, "x")), exist_ok=True)
            if os.path.exists(self.path(aid, "clip.webm")): os.remove(self.path(aid, "clip.webm"))        # left by an earlier database with the same numbers
            with open(self.path(aid, "picture.jpg"), "wb") as f: f.write(jpg)
            cv2.imwrite(self.path(aid, "frame.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        except OSError as e: self.error = e.strerror or type(e).__name__; return      # a full disk must never stop the watching
        if ring is not None: self.open[aid] = dict(end=t + self.after, ring=ring, shots=ring.since(-1e18))

    def tick(self, t):
        """Called by the engine's loop: collects the seconds after the alert, writes finished clips in the background, tidies once an hour."""
        for aid, o in list(self.open.items()):
            o["shots"] += o["ring"].since(o["shots"][-1][0] if o["shots"] else -1e18)
            if t >= o["end"]:
                del self.open[aid]; threading.Thread(target=self._clip, args=(aid, o["shots"]), daemon=True).start()
        if self.on and time.monotonic() - self.tidied > 3600: self.tidied = time.monotonic(); threading.Thread(target=self.tidy, daemon=True).start()
    def _clip(self, aid, shots):
        try:
            if not write_clip(self.path(aid, "clip.webm"), shots): self.error = "clip not written"
        except Exception as e: self.error = type(e).__name__
    def tidy(self, now=None):
        """Oldest first, past `keep_days` or over `max_gb`. Only folders this class made: a number, holding only its own files."""
        now = now or time.time(); got = []
        for d in os.listdir(self.dir) if os.path.isdir(self.dir) else []:
            p = os.path.join(self.dir, d)
            if not d.isdigit() or os.path.islink(p) or not os.path.isdir(p) or not set(os.listdir(p)) <= {"picture.jpg", "frame.jpg", "clip.webm", "clip.part.webm"}: continue
            got.append((os.path.getmtime(p), sum(os.path.getsize(os.path.join(p, f)) for f in os.listdir(p)), p, int(d)))
        total = sum(g[1] for g in got)
        for at, size, p, aid in sorted(got):
            if aid in self.open or (now - at < self.days * 86400 and total <= self.gb * 1e9): continue
            shutil.rmtree(p, ignore_errors=True); total -= size
