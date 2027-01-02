"""The running system: one worker thread per camera + a fusion loop."""
import traceback, os, threading, time
import numpy as np, cv2, yaml
from .geometry import Camera, ray_angles
from .detect import MotionDetector
from .still import Still, judge
from .track import Tracker, analyse, FLAP_MIN_SAMPLES, FLAP_WINDOW_S
from .fusion import Fuser
from .alerts import AlertManager
from .store import Store
from .priors import prior
from .proof import Proof
from .cloud import Cloud
from .frigate import Frigate
from .home import Home
from .geo import site_from_cfg
from . import keep, feeds
from .outputs import Outputs
from .look import Looker, Turns
from . import light
from .cameras import LiveSource, is_live, normalise, add_to_site, remove_from_site
from .snug import snug

def load_cameras(cfg, cfg_dir):
    """Cameras from the site file, with any saved calibration applied on top."""
    cams = [Camera(c["id"], tuple(c["pos"]), c["azimuth"], c["elevation"], c["hfov"], c.get("width", 1280), c.get("height", 720), c.get("roll", 0.0))
            for c in cfg["cameras"]]
    for cam, c in zip(cams, cfg["cameras"]): cam.placed = bool(c.get("placed", True))
    cal_path = os.path.join(cfg_dir, cfg.get("calibration", "calibration.yaml"))
    if os.path.exists(cal_path):
        try: cal = yaml.safe_load(open(cal_path, encoding="utf-8")) or {}
        except (yaml.YAMLError, UnicodeDecodeError): cal = None
        if not isinstance(cal, dict): print(f"{os.path.basename(cal_path)} can't be read: the cameras' places come from the site file. Put them on the map again.", flush=True); cal = {}
        for c in cams:
            for k, v in (cal.get(c.id) or {}).items():
                if k in ("azimuth", "elevation", "hfov", "roll"): setattr(c, k, float(v))
    return cams, cal_path

def make_feeds(cfg, cfg_dir, clock):
    site = site_from_cfg(cfg); fl = rid = None
    rel = lambda c: dict(c, path=os.path.join(cfg_dir, c["path"])) if "path" in c else c
    if site and cfg.get("flight_data"): fl = feeds.FlightData(rel(cfg["flight_data"]), site, clock)
    if site and cfg.get("remote_id"): rid = feeds.RemoteID(rel(cfg["remote_id"]), site, clock)
    return site, fl, rid

_SHARED = {}; _SHARED_LOCK = threading.Lock()

class OneAtATime:
    """A detector several camera threads share: one frame at a time."""
    def __init__(self, det): self.det = det; self.turns = Turns()
    def __call__(self, frame, only=None, weight=1.0, latest=None):
        """latest: called once it is our turn, returns (frame, only) - so the wait doesn't make the picture old."""
        self.turns.take(weight)
        try:
            if latest is not None: frame, only = latest()
            t = time.monotonic(); r = self.det(frame, only); self.took = time.monotonic() - t; return r
        finally: self.turns.give()

def find_model(p, site_dir):
    """A model path in a site file: as written, or next to the site file, or this copy of mainship's own models/ folder (Docker mounts it there)."""
    if not p or os.path.isabs(p): return p
    own = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models", os.path.basename(p))
    return next((c for c in (p, os.path.join(site_dir, p), own) if os.path.exists(c)), p)

def find_db(p, site_dir):
    """A bare file name lives next to the site file (in Docker that folder is kept, the program folder is not), unless it is already here."""
    return p if os.path.dirname(p) or p == ":memory:" or os.path.exists(p) else os.path.join(site_dir, p)

def find_models(cfg, site_dir):
    for d in [cfg.get("detector")] + [c.get("detector") for c in cfg.get("cameras") or []]:
        for k in ("det", "cls"):
            if d and d.get(k): d[k] = find_model(d[k], site_dir)
    return cfg

def make_detector(cfg):
    kind = cfg.get("kind", "motion")
    if kind == "rfdetr":
        from .detect import RFDETRDetector     # one copy of the model for all cameras with the same settings, used in turn
        key = ("rfdetr", cfg["det"], cfg.get("size", "medium"), cfg.get("cls"), cfg.get("imgsz", 640), cfg.get("conf", 0.15), cfg.get("tiled", True))
        with _SHARED_LOCK:
            if key not in _SHARED: _SHARED[key] = OneAtATime(RFDETRDetector(*key[1:]))
            return _SHARED[key]
    if kind == "hybrid":                # motion finds, trained detector confirms (one shared model for all cameras)
        from .detect import HybridDetector, RFDETRDetector
        key = (cfg["det"], cfg.get("size", "medium"), cfg.get("cls"), cfg.get("conf", 0.3))
        if key not in _SHARED:
            _SHARED[key] = RFDETRDetector(cfg["det"], key[1], key[2], conf=key[3], tiled=False)
            # all cameras' zoomed checks share one forward pass (detect.BatchedPredict). 'auto' = only on a GPU.
            # Measured (tools/bench_batch.py, det_rfdetr_v01, 2 checks per camera-frame at 256 px): Tesla T4 1.14x /
            # 2.34x / 2.91x / 2.98x at 1 / 4 / 8 / 12 cameras (143.9 vs 48.3 checks/s at 12); 2-core CPU 0.8-1.0x.
            b = cfg.get("batch", "auto")
            if b == "auto":
                try: import torch; b = torch.cuda.is_available()
                except Exception: b = False
            if b:
                from .detect import BatchedPredict
                _SHARED[key].batcher = BatchedPredict(_SHARED[key].det, cfg.get("batch_wait", 0.004))
        mo = {k: v for k, v in cfg.items() if k in ("min_area", "max_area", "warmup", "thresh")}
        hy = {k: v for k, v in cfg.items() if k in ("win", "shape", "persist", "recheck", "max_checks", "spots", "spot_thresh", "spot_max", "spot_conf", "spot_confirms", "zoom_px")}
        b = getattr(_SHARED[key], "batcher", None)
        if b is not None: b.clients += 1
        return HybridDetector(None, conf=key[3], motion=mo, rf=_SHARED[key], **hy)
    if kind == "yolo":
        from .detect import YoloDetector
        return YoloDetector(cfg["det"], cfg.get("cls"), cfg.get("imgsz", 640), cfg.get("conf", 0.15), cfg.get("tiled", True))
    return MotionDetector(**{k: v for k, v in cfg.items() if k in ("min_area", "max_area", "warmup", "thresh")})

BEHIND_S = 3.0; STALE_S = 0.7
STUCK_S = 60.0          # no finished look for this long, with pictures coming in: the detector hangs

class CameraWorker(threading.Thread):
    def __init__(self, cam, source, det_cfg, clock, loop=False, every=1, speed=1.0):
        super().__init__(daemon=True)
        # speed < 1 plays FILE sources in slow motion (wall clock) so a slow CPU-only machine still processes every
        # frame; with clock: video, tracking runs on the video's own time. For demos and recordings, not live sites.
        self.cam, self.source, self.det_cfg, self.clock, self.loop, self.every = cam, source, det_cfg, clock, loop, every
        self.speed = float(speed)
        self.tracker = Tracker(); self.still = Still(); self.fixed = {}; self.lock = threading.Lock(); self.snapshot = {}; self.jpeg = None; self.last_frame = None; self.alerting = set(); self.watched = 0.0; self._took = None; self._own_picture = False
        self.status = dict(state="starting", fps=0.0, dets=0); self.stop = False; self.t = 0.0; self.ring = None; self.light = light.Light(); self.looked = (0.0, None)      # ring: the last seconds, for an alert's clip; looked: the picture the last look was at
        self._snug = det_cfg.get("kind") == "rfdetr"; self._marks = {}

    trouble = None; fails = 0; beat = None                     # what is wrong with the detector, in words; errors in a row; when it last finished a look
    def _is(self, state):
        """The one place that says how this camera is doing. A picture is not enough: with the detector down nobody is watching, so it must never read "live"."""
        if self.trouble is None and state == "live" and self.beat and time.monotonic() - self.beat > max(STUCK_S, 10 * (self.status.get("look_s") or 0)): self.trouble = "the detector has stopped answering: restart mainship"
        if self.trouble: self.status.update(state="error", why=self.trouble)
        else:
            if self.status.get("state") == "error": self.status.pop("why", None)
            self.status["state"] = state
    def _stumbled(self, e):
        """One bad look must never end the watching. Three in a row and the console says this camera isn't being watched, until a look works again."""
        self.fails += 1; self.beat = time.monotonic(); text = "the graphics card is out of memory" if "out of memory" in str(e).lower() else f"the detector keeps failing ({type(e).__name__})"
        if self.fails in (1, 3) or self.fails % 500 == 0: print(f"{time.strftime('%H:%M:%S')} camera {self.cam.id}: look failed, {type(e).__name__}: {e}", flush=True)
        if self.fails >= 3: self.trouble = text + ", trying again"; self._is("error")
        with self.lock: self.snapshot = {}
        time.sleep(min(5.0, 0.2 * self.fails))
    def _worked(self):
        if self.trouble: print(f"{time.strftime('%H:%M:%S')} camera {self.cam.id}: watching again", flush=True)
        self.fails = 0; self.trouble = None; self.beat = time.monotonic()

    def run(self):
        self.source = normalise(self.source)
        try: det = make_detector(self.det_cfg)
        except Exception as e:                                 # never look like it is watching when it can't
            gone = isinstance(e, FileNotFoundError); self.status.update(state="error", why="model file missing" if gone else "the detector did not start")
            print(f"camera {self.cam.id} is NOT being watched: " + (f"no model at {self.det_cfg.get('det')} (get it with: python tools/get_model.py)" if gone else f"{type(e).__name__}: {e}"), flush=True); return
        self._n = 0; self._tp = time.monotonic(); self._last_prev = 0
        try: self._run_live(det) if is_live(self.source) else self._run_file(det)
        except Exception as e:                                 # nothing above caught it: say so, the picture thread would go on showing "live"
            traceback.print_exc(); self.trouble = f"this camera's detector stopped ({type(e).__name__}): restart mainship"; self._is("error")

    def _run_live(self, det):
        """Newest frame only; a lost camera is retried for as long as mainship runs."""
        src = LiveSource(self.source); src.start(); n = 0; said = None
        look = self._looker(det); self._own_picture = True; threading.Thread(target=self._show, args=(src,), daemon=True).start()
        while not self.stop:
            got = src.read(after=n, timeout=1.0)
            if src.state != said and src.state != "starting":             # one plain line when a camera goes or comes back
                if src.state != "live": print(f"{time.strftime('%H:%M:%S')} camera {self.cam.id}: no signal, trying again until it is back", flush=True)
                elif said is not None: print(f"{time.strftime('%H:%M:%S')} camera {self.cam.id}: back", flush=True)
                said = src.state
            self._is(src.state); self.status["reconnects"] = src.reconnects
            if got is None:
                self.t = time.monotonic(); self.beat = self.beat and self.t       # keep the clock moving so old tracks expire
                if src.state != "live": self.status.update(fps=0.0, dets=0)
                with self.lock: self.snapshot = {}
                continue
            if n: self.status["skipped"] = self.status.get("skipped", 0) + got[0] - n - 1
            began = time.monotonic(); n, t, frame = got; self.t = t                      # t = when the frame arrived, not when we got round to it
            try:
                if look is None: self._process(det(frame), frame, t)
                else:
                    look.watch(frame); self.still.watch(t, frame); near = self._followed(t)
                    if not look.due(t, near):
                        self.last_frame = frame; self.status["dark"] = self.light.look(t, frame)                    # nothing moves, nothing followed: leave the detector to others
                        self.status["delay_s"] = 0.0; self.beat = time.monotonic(); continue
                    looked = []
                    def latest():
                        nonlocal n, t, frame
                        new = src.read(after=n, timeout=0)
                        if new is not None: self.status["skipped"] = self.status.get("skipped", 0) + new[0] - n - 1; n, t, frame = new; look.watch(frame)
                        parts = look.pick(t, self._followed(t)); looked.append(len(parts)); return frame, parts
                    dets = det(frame, weight=3.0 if near else 1.0 if look.moving else 0.2, latest=latest); self.t = t; look.took(det.took, looked[0])
                    self._process(dets, frame, t)
                self.status["delay_s"] = round(time.monotonic() - t, 2); self._pace(time.monotonic() - began)
                self._worked()
            except Exception as e: self._stumbled(e)
        src.close()

    def _pace(self, took):
        """How long this camera has to wait for a look when it wants one (waiting for its turn, then the look). Past BEHIND_S a drone can cross
        the picture between two looks, and the console has to say so."""
        self._took = took if self._took is None else 0.7 * self._took + 0.3 * took
        self.status["look_s"] = round(self._took, 1); self.status["behind"] = self._took > BEHIND_S

    def _looker(self, det):
        """`look:` in the detector settings: all | smart | auto (smart unless there is a GPU). `look_tiles`: parts per look."""
        mode = self.det_cfg.get("look", "auto")
        if not isinstance(det, OneAtATime) or not self.det_cfg.get("tiled", True): return None
        if mode == "auto":
            try: import torch; mode = "all" if torch.cuda.is_available() else "smart"
            except Exception: mode = "smart"
        return Looker(self.det_cfg.get("look_tiles", 4), self.det_cfg.get("imgsz", 640), self.det_cfg.get("idle_s", 3.0)) if mode == "smart" else None

    def _followed(self, t):
        W, H = self.cam.width, self.cam.height; out = []
        for tr in self.tracker.live(t):
            x, y = tr.predict(t) if t - tr.last_t < 2 * max(self.tracker.interval, 0.2) else (tr.last.x, tr.last.y)
            out.append((min(max(x, 0), W), min(max(y, 0), H)))
        return out

    def _run_file(self, det):
        offset = 0.0
        while not self.stop:
            cap = cv2.VideoCapture(self.source)
            if not cap.isOpened(): self.status["state"] = "no signal"; time.sleep(2); continue
            fps = cap.get(cv2.CAP_PROP_FPS) or 15
            i = 0; t0 = time.monotonic(); self.status["state"] = "live"
            while not self.stop:
                ok, frame = cap.read()
                if not ok: break
                i += 1
                due = t0 + i / (fps * self.speed) - time.monotonic()      # play in real time so every camera stays on the same clock
                if due > 0: time.sleep(due)
                elif due < -1.0 / fps: self.status["dropped"] = self.status.get("dropped", 0) + 1; continue   # behind: drop, stay in sync
                t = offset + i / fps if self.clock == "video" else time.monotonic()
                self.t = t
                if (i - 1) % self.every: continue
                try: self._process(det(frame), frame, t); self._worked(); self._is("live")
                except Exception as e: self._stumbled(e)
            cap.release()
            if not self.loop: self.status["state"] = "ended"; break
            offset = self.t + 2.0; self.tracker = Tracker(); self.still = Still(); self.fixed = {}

    def _process(self, dets, frame, t):
        if frame.shape[1] != self.cam.width or frame.shape[0] != self.cam.height:
            self.cam.width, self.cam.height = frame.shape[1], frame.shape[0]
        self.last_frame = frame; self.still.watch(t, frame); dark = self.status["dark"] = self.light.look(t, frame)
        if self._snug: dets = self._fitted(dets, frame)
        self.tracker.update(t, dets); self._n += 1
        snap = {}
        for tr in self.tracker.live(t):
            if t - tr.last_t > max(0.4, 1.5 * self.tracker.interval): continue
            if tr.last_t == t: self.fixed[tr.id] = self.still.seen(t, frame, tr.last, tr.id)
            snap[tr.id] = (tr.last_t, tr.last, light.judge(judge(analyse(tr, self.tracker.interval), self.fixed.get(tr.id, False)), dark), [(round((b[0] + b[2]) / 2), round((b[1] + b[3]) / 2)) for b in (h[1].shown() for h in tr.hist[-40:])])
        live = {tr.id for tr in self.tracker.live(t)}; self.fixed = {k: v for k, v in self.fixed.items() if k in live}
        with self.lock: self.snapshot = snap; self.looked = (t, frame)
        if self.ring is not None and not self._own_picture: self.ring.add(t, frame)
        self.status.update(dets=len(dets), slow=self.tracker.interval * FLAP_MIN_SAMPLES > FLAP_WINDOW_S); now = time.monotonic()
        if now - self._tp > 1: self.status["fps"] = round(self._n / (now - self._tp), 1); self._n = 0; self._tp = now
        if not self._own_picture and now - self._last_prev > 0.25: self._preview(frame, snap); self._last_prev = now

    @staticmethod
    def _fitted(dets, frame):
        """Fit every box to its object. Two boxes that fit the same object are one object (a close drone got two tracks)."""
        area = lambda b: (b[2] - b[0]) * (b[3] - b[1]); out = []
        for d in dets: d.fit = snug(frame, d.xyxy())
        for d in sorted(dets, key=lambda d: -area(d.shown())):               # biggest first: a box round half the drone goes into the one round all of it
            b = d.shown(); same = None
            for o in out:
                a = o.shown(); over = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
                if over > 0.6 * area(b) and (o.fit or d.fit is None): same = o; break       # o never fitted: maybe a loose box round two things
            if same is None: out.append(d)
            elif d.conf > same.conf: same.conf = d.conf
        return out

    def _show(self, src):
        """The console's live picture: drawn from the camera itself, so it stays smooth however slow the detector is."""
        n = 0
        while not self.stop:
            got = src.read(after=n, timeout=1.0); self._is(src.state)       # here too: the detector's thread can be busy for many seconds on a slow computer
            if got is None: continue
            n = got[0]
            if self.ring is not None: self.ring.add(got[1], got[2])
            with self.lock: snap = dict(self.snapshot)
            try: self._preview(got[2], snap)
            except Exception as e: print(f"camera {self.cam.id}: picture not drawn, {type(e).__name__}", flush=True); time.sleep(1)
            time.sleep(0.08 if time.monotonic() - self.watched < 3 else 0.5)

    def _where(self, tid, d, frame, seen=None):
        """The box to draw on this picture. It is newer than the last look, so find the object again: the box stays on it between looks."""
        if not self._snug or frame is self.last_frame or time.monotonic() - self.watched > 3: return d.shown()      # nobody is looking: don't search for it
        b = snug(frame, d.xyxy()); now = time.monotonic(); w = d.shown(); alike = lambda p, q: 0.5 <= (p + 1) / (q + 1) <= 2.0
        if b and not (alike(b[2] - b[0], w[2] - w[0]) and alike(b[3] - b[1], w[3] - w[1])): b = None       # a bright leaf where the drone was is not the drone
        if b: self._marks[tid] = (now, b); self._marks = {i: m for i, m in self._marks.items() if now - m[0] < 2}; return b
        m = self._marks.get(tid)
        if m and now - m[0] < 1: return m[1]
        return d.shown() if seen is None or now - seen < STALE_S else None                      # looked long ago and not found again: no box is better than a box beside it

    def _preview(self, frame, snap):
        # red = an open alert, amber = looks like a drone but not long enough yet, thin grey = still checking or ruled out
        W = min(1280, frame.shape[1]); k = W / frame.shape[1]; z = W / 640       # the main screen shows this large; never bigger than the camera's own picture
        im = frame.copy() if k == 1 else cv2.resize(frame, (W, int(frame.shape[0] * k)), interpolation=cv2.INTER_AREA)
        for tid, (seen, d, a, trail) in snap.items():
            red = tid in self.alerting; amber = not red and a["confirmed"]; p = a["pattern"].split(" (")[0]
            col = (82, 82, 224) if red else (58, 163, 232) if amber else (170, 170, 170); w = max(1, round((1.6 if red or amber else .7) * z))
            text = f"DRONE {a['type'] if a['type'] not in ('unknown', 'drone', 'not_drone') else ''}".strip() if red else "possible drone" if amber else \
                   "bird" if p.startswith("flapping") else p[12:] if p.startswith("classifier: ") else "too dark" if a.get("dark") else "checking"
            if red and len(trail) > 1 and self.tracker.interval < 0.25: cv2.polylines(im, [(np.array(trail) * k).astype(np.int32)], False, col, max(1, round(z * .7)), cv2.LINE_AA)
            at = self._where(tid, d, frame, seen)
            if at is None:
                if red or amber: cv2.putText(im, text, (round(10 * z), round(24 * z)), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * z, col, round(z), cv2.LINE_AA)
                continue
            x0, y0, x1, y1 = (int(v * k) for v in at); cv2.rectangle(im, (x0 - 4, y0 - 4), (x1 + 4, y1 + 4), col, w)
            if text != "checking" or len(snap) < 4: cv2.putText(im, text, (max(2, x0 - 4), max(round(14 * z), y0 - 9)), cv2.FONT_HERSHEY_SIMPLEX, (.5 if red or amber else .36) * z, col, max(1, round((1 if red or amber else .5) * z)), cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok: self.jpeg = buf.tobytes()

class Engine:
    def __init__(self, cfg_path):
        cfg = yaml.safe_load(open(cfg_path, encoding="utf-8")); self.cfg_path = cfg_path; self.dir = os.path.dirname(os.path.abspath(cfg_path)); self.cfg = find_models(cfg, self.dir)
        self.site = cfg.get("site", {"name": "site"})
        self.cams, self.cal_path = load_cameras(cfg, self.dir)
        self._t = 0.0; self.geo, self.flights, self.rid = make_feeds(cfg, self.dir, lambda: self._t)
        self.proof = Proof(cfg.get("proof"), self.dir, cfg.get("phone"))
        self.store = Store(find_db(cfg.get("db", "mainship.db"), self.dir), heal=True)
        self.workers = [self._worker(cam, c) for cam, c in zip(self.cams, cfg["cameras"])]
        self.fuser = Fuser(self.cams); self.alerts = AlertManager(self.store)
        self.state = {}; self.lock = threading.Lock(); self.stop = False; self.analyses = {}; self.air = []; self.rids = []
        self.outputs = Outputs(cfg.get("outputs"), self.geo, site_name=self.site.get("name"),
                               cameras=[c["id"] for c in cfg.get("cameras", [])], folder=self.dir)   # MQTT, webhook, CoT/TAK, VMS, SAPIENT (mainship/outputs.py)
        self.cloud = Cloud(self)                                                 # phone alerts through mainship.co, off without a key (mainship/cloud.py)
        self.home = Home(self)                                                   # a "Drone" sensor in Home Assistant, off until a broker is set (mainship/home.py)
        self.frigate = Frigate(self)                                             # its cameras, and drones on its timeline, off until its address is set (mainship/frigate.py)

    def _worker(self, cam, c):
        cfg = self.cfg
        w = CameraWorker(cam, c["source"], c.get("detector", cfg.get("detector", {})), cfg.get("clock", "video"), c.get("loop", cfg.get("loop", False)), c.get("every", 1), c.get("speed", cfg.get("playback_speed", 1.0))); w.ring = self.proof.ring(); return w

    def add_camera(self, entry, by="operator"):
        """Save a camera to the site file and start watching it now, without a restart."""
        add_to_site(self.cfg_path, entry)
        cam = load_cameras(dict(self.cfg, cameras=[entry]), self.dir)[0][0]; w = self._worker(cam, entry)
        self.cfg["cameras"] = (self.cfg.get("cameras") or []) + [entry]
        self.fuser.cams[cam.id] = cam; self.cams.append(cam); self.workers = self.workers + [w]      # new list: the loop may be reading the old one
        self.store.event(self._t, "camera_added", None, camera=cam.id, by=by)
        w.start(); return cam

    def remove_camera(self, cid, by="operator"):
        """Stop watching a camera and take it out of the site file. Past alerts stay in the history."""
        w = next(w for w in self.workers if w.cam.id == cid)
        remove_from_site(self.cfg_path, cid); w.stop = True; self.frigate.forget(cid)
        self.workers = [x for x in self.workers if x is not w]; self.cams[:] = [c for c in self.cams if c.id != cid]    # the fuser may still be on its last tracks
        self.cfg["cameras"] = [c for c in self.cfg.get("cameras") or [] if c.get("id") != cid]
        cal = (yaml.safe_load(open(self.cal_path, encoding="utf-8")) or {}) if os.path.exists(self.cal_path) else {}
        if cal.pop(cid, None):                                 # a new camera with this name must not get the old one's aim
            keep.write(self.cal_path, yaml.safe_dump(cal))
        self.store.event(self._t, "camera_removed", None, camera=cid, by=by)

    def apply_calibration(self, cid, params, by="operator"):
        cam = next(c for c in self.cams if c.id == cid)
        for k in ("azimuth", "elevation", "hfov", "roll"):
            if k in params: setattr(cam, k, float(params[k]))
        cal = (yaml.safe_load(open(self.cal_path, encoding="utf-8")) or {}) if os.path.exists(self.cal_path) else {}
        cal[cid] = {k: round(float(getattr(cam, k)), 4) for k in ("azimuth", "elevation", "hfov", "roll")}
        keep.write(self.cal_path, yaml.safe_dump(cal))
        self.store.event(self._t, "calibration_applied", None, camera=cid, by=by, **cal[cid])
        return cal[cid]

    def start(self):
        for w in self.workers: w.start()
        threading.Thread(target=self._warm, daemon=True).start()
        threading.Thread(target=self._loop, daemon=True).start(); self.cloud.start(); self.home.start(); self.frigate.start(); return self

    def _warm(self):
        """Loads the shared model now, so the first camera somebody adds is watched at once instead of after a minute of nothing."""
        d = self.cfg.get("detector") or {}
        if d.get("kind") != "rfdetr": return
        try: make_detector(d)
        except Exception: pass                                  # the camera's own thread says what is wrong, on screen

    trouble = {}; beat = None; fails = 0; counted = 0.0; mended = 0.0
    def _loop(self):
        """Never ends because of an error. An alert program that has quietly died looks exactly like a quiet sky, so whatever fails is said on the console."""
        self.trouble = {}; self.counted = time.monotonic()
        if getattr(self.store, "put_aside", None): self._hurt("log", f"The log could not be read and was put aside ({os.path.basename(self.store.put_aside)}). A new one was started.", tell=False)
        while not self.stop:
            time.sleep(0.2)
            try: self._turn(); self.fails = 0; self.beat = time.monotonic(); self._well("loop")
            except Exception as e:
                self.fails += 1
                if self.fails in (1, 5) or self.fails % 1500 == 0: traceback.print_exc()
                if self.fails == 5: self._hurt("loop", f"Alerts are not working ({type(e).__name__}). Restart mainship.")
                if self.fails % 25 == 0: self.fuser = Fuser(self.cams)      # start the tracking afresh: one impossible object must not block everything after it
    def _hurt(self, k, text, tell=True):
        if self.trouble.get(k) == text: return
        self.trouble = {**self.trouble, k: text}; print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)
        if tell: self._try("phone", lambda: self.proof.phone.tell("", "Mainship needs you: " + text.rstrip("."), alert=False))
    def _well(self, k):
        if k in self.trouble: self.trouble = {a: b for a, b in self.trouble.items() if a != k}
    def _try(self, k, f):
        """The steps the alerts can do without: an error there costs that step, not the alert."""
        try: f(); self._well(k)
        except Exception as e:
            if k not in self.trouble: traceback.print_exc()
            self.trouble = {**self.trouble, k: f"{k} failed ({type(e).__name__})"}
    def view(self):
        """What the console shows: the last state, and what is wrong with mainship itself. Stays honest when the loop hangs."""
        with self.lock: s = dict(self.state or {})
        bad = dict(self.trouble)
        if self.beat and time.monotonic() - self.beat > 15 and "loop" not in bad: bad["loop"] = "Alerts have stopped. Restart mainship."
        s["trouble"] = [dict(what=k, text=v) for k, v in bad.items()]; return s
    def _turn(self):
        if time.monotonic() - self.mended >= 20:
            self.mended = time.monotonic()
            if self.store.mend(): self._well("disk"); print(f"{time.strftime('%H:%M:%S')} the disk works again: the log is safely on it", flush=True)
        if self.store.trouble: self._hurt("disk", self.store.trouble + ". Alerts still work, but the history is lost if mainship closes before there is room.")
        if time.monotonic() - self.counted >= 60:                # hours watched, a minute at a time; more than 2 min late = the computer slept, not watched
            gone, self.counted = time.monotonic() - self.counted, time.monotonic()
            self.store.watched([w.cam.id for w in self.workers if is_live(w.source) and w.status.get("state") == "live"], gone if gone < 120 else 60)
        t = max((w.t for w in self.workers), default=time.monotonic())      # no camera left: the clock still runs, so old objects go
        cam_tracks, analyses = {}, {}
        for w in self.workers:
            with w.lock: snap = dict(w.snapshot)
            cam_tracks[w.cam.id] = {}
            for tid, (lt, d, a, _) in snap.items():
                if a["n"] < 3 or t - lt > max(0.5, 2.5 * w.tracker.interval): continue   # slow computer: frames come further apart
                cam_tracks[w.cam.id][tid] = (lt, d); analyses[(w.cam.id, tid)] = a
        self._t = t
        self.fuser.update(t, cam_tracks); self.analyses = analyses
        self._try("aircraft and ID signals", lambda: self._annotate(t))
        self.alerts.patience = self._patience(); self.alerts.update(t, self.fuser.targets, analyses)
        self._try("saving pictures", lambda: self._prove(t))
        for T in self.fuser.targets.values():
            if T.hist and T.hist[-1][0] == t: self.store.point(T.id, t, T.hist[-1][1])
        hot = {k for T in self.fuser.targets.values() if self.alerts.alerts.get(self.alerts.by_target.get(T.id), {}).get("status") == "open" for k in T.current}
        for w in self.workers: w.alerting = {tid for cam, tid in hot if cam == w.cam.id}
        st = self._state(t, cam_tracks); st["outputs"] = self.outputs.status(); st["phone"] = self.proof.phone.status(); st["proof"] = self.proof.on
        with self.lock: self.state = st
        self._try("sending to other systems", lambda: self.outputs.publish(st))

    def _annotate(self, t): self.air, self.rids = feeds.annotate(self.fuser.targets, t, self.fuser.cams, self.flights, self.rid)

    def _patience(self):
        """Slow computer: seconds without a look are not seconds without the drone. Three missed looks before it counts as gone, a minute at most."""
        return min(60.0, 3 * max((w.status.get("look_s") or 0.0 for w in self.workers if w.status.get("state") == "live"), default=0.0))

    def _prove(self, t):
        """Every alert that has just opened gets its picture and clip, from the camera that sees it biggest."""
        for aid, a in list(self.alerts.alerts.items()):
            T = self.fuser.targets.get(a["target"])
            if aid in self.proof.done or a["status"] != "open" or T is None: continue
            best = None
            for cid, tid in T.current:
                w = next((w for w in self.workers if w.cam.id == cid), None)
                if w is None: continue
                with w.lock: d = w.snapshot.get(tid); at, frame = w.looked
                if d and frame is not None and (best is None or d[1].w * d[1].h > best[2].w * best[2].h): best = (w, frame, d[1])
            if best: w, frame, d = best; self.proof.alert(aid, w.t, w.cam.id, frame, d.xyxy(), w.ring, "Possible drone")
        self.proof.tick(t)

    def _state(self, t, cam_tracks):
        targets = []
        for T in self.fuser.targets.values():
            if not hasattr(T, "verdict") or t - T.last_t > max(6, self._patience()): continue
            v = T.verdict; item = dict(id=T.id, verdict=v, live=t - T.last_t < 0.5, cameras=sorted({k[0] for k in T.current}),
                                       label=prior(v["type"])["label"])
            if not T.bearing_only and T.hist:
                item["kin"] = T.kinematics(); item["trail"] = [[round(p[0]), round(p[1])] for _, p in T.hist[-150:]]
                item["zone"] = T.launch_zone(v["type"])
            else:
                rays = []
                for k in T.current:
                    w = next((w for w in self.workers if w.cam.id == k[0]), None); d = w.snapshot.get(k[1]) if w else None
                    if d and getattr(w.cam, "placed", True): az, el = ray_angles(w.cam.pixel_to_ray(d[1].x, d[1].y)); rays.append(dict(cam=k[0], pos=list(w.cam.pos[:2]), az=round(az, 1), el=round(el, 1)))
                item["rays"] = rays
            boxes = []                                   # where the object is in each camera's picture, 0-1 of the frame
            for k in T.current:
                w = next((w for w in self.workers if w.cam.id == k[0]), None); d = w.snapshot.get(k[1]) if w else None
                if d:
                    W, H = float(w.cam.width), float(w.cam.height); x0, y0, x1, y1 = d[1].shown()
                    boxes.append(dict(camera=k[0], left=round(max(0.0, x0 / W), 4), top=round(max(0.0, y0 / H), 4),
                                      right=round(min(1.0, x1 / W), 4), bottom=round(min(1.0, y1 / H), 4), confidence=round(float(d[1].conf), 3)))
            item["boxes"] = boxes
            item["aircraft"] = getattr(T, "aircraft", None); item["remote_id"] = getattr(T, "remote_id", None); item["rid_state"] = getattr(T, "rid_state", None)
            aid = self.alerts.by_target.get(T.id)
            if not aid and not v["rejected"] and any(self.analyses.get(k, {}).get("confirmed") for k in T.current): item["possible"] = True      # amber in the picture: looks like a drone, not long enough for an alert
            if aid and self.alerts.alerts[aid]["target"] != T.id: continue     # an older piece of a re-linked object
            if aid: item["alert"] = {k: v for k, v in self.alerts.alerts[aid].items() if k != "path"}   # path: internal, numpy
            targets.append(item)
        cams = [dict(id=w.cam.id, pos=list(w.cam.pos[:2]), azimuth=w.cam.azimuth, hfov=w.cam.hfov, placed=getattr(w.cam, "placed", True), **w.status) for w in self.workers]
        air = [dict(callsign=a["callsign"], x=round(a["x"]), y=round(a["y"]), z=round(a["z"]), track=round(np.degrees(np.arctan2(a["vx"], a["vy"])) % 360)) for a in self.air]
        rids = [dict(id=r["id"], x=round(r["x"]), y=round(r["y"]), z=round(r["z"]), operator=r.get("operator")) for r in self.rids]
        fs = dict(flight_data=self.flights.status(t) if self.flights else None, remote_id=self.rid.status(t) if self.rid else None)
        return dict(t=round(t, 2), site=self.site, cameras=cams, targets=targets, aircraft=air, remote_ids=rids, feeds=fs,
                    counts=dict(unchecked=self.store.unchecked() if getattr(self, "store", None) else 0, known=sum(1 for x in targets if x.get("aircraft")),
                                alerts=sum(1 for x in targets if x.get("alert", {}).get("status") == "open" and x["alert"].get("decision") != "dismiss"),      # every open card counts, also while the drone is briefly out of sight
                                tracking=sum(1 for x in targets if not x.get("alert") and not x["verdict"]["rejected"] and len(x.get("trail", [])) > 10),
                                rejected=sum(1 for x in targets if x["verdict"]["rejected"])))

def run_offline(cfg_path, max_s=None, every_fusion=3, db=":memory:"):
    """Lockstep replay of file sources (no real-time pacing). Used for tests and evaluation.
    Returns (fuser, alerts, analyses_by_cam_track, timeline of states)."""
    cfg = yaml.safe_load(open(cfg_path, encoding="utf-8")); cdir = os.path.dirname(os.path.abspath(cfg_path)); find_models(cfg, cdir)
    cams, _ = load_cameras(cfg, cdir); clock = [0.0]
    _, flights, rid = make_feeds(cfg, cdir, lambda: clock[0])
    caps = [cv2.VideoCapture(c["source"]) for c in cfg["cameras"]]
    # one thread, cameras in turn: nothing to batch across, so no batcher (it would only add its wait)
    dets = [make_detector(dict(c.get("detector", cfg.get("detector", {})), batch=False)) for c in cfg["cameras"]]
    trk = [Tracker() for _ in cams]; fuser = Fuser(cams); store = Store(db); am = AlertManager(store)
    fps = caps[0].get(cv2.CAP_PROP_FPS) or 15; f = 0; analyses = {}
    while True:
        frames = [c.read() for c in caps]
        if not all(ok for ok, _ in frames): break
        f += 1; t = f / fps
        if max_s and t > max_s: break
        for i, (_, fr) in enumerate(frames): trk[i].update(t, dets[i](fr))
        if f % every_fusion: continue
        cam_tracks = {}
        for cam, tk in zip(cams, trk):
            cam_tracks[cam.id] = {}
            for tr in tk.live(t):
                if t - tr.last_t > 0.4: continue
                a = analyse(tr)
                if a["n"] < 3: continue
                cam_tracks[cam.id][tr.id] = (tr.last_t, tr.last); analyses[(cam.id, tr.id)] = a
        clock[0] = t; fuser.update(t, cam_tracks); feeds.annotate(fuser.targets, t, fuser.cams, flights, rid)
        am.update(t, fuser.targets, analyses)
    return fuser, am, analyses, store
