"""HTTP + WebSocket API, login, and the operator console."""
import asyncio, hmac, json, os, re, threading, urllib.parse, time
import cv2
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, Depends
from fastapi.responses import FileResponse, Response, StreamingResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from .auth import Auth
from .calibrate import solve
from .geometry import Camera
from . import autostart, cameras, camera_cli, trial

WEB = os.path.join(os.path.dirname(__file__), "web")
COOKIE = "mainship_session"
RANK = {"viewer": 0, "operator": 1, "admin": 2}

class Decision(BaseModel):
    decision: str            # "confirm" | "dismiss"
    note: str = ""

class Login(BaseModel):
    username: str
    password: str
    code: str = ""           # 6-digit authenticator code, for users with 2FA

class CalPoint(BaseModel):
    u: float; v: float
    x: float | None = None; y: float | None = None; z: float | None = None          # site metres, or…
    lat: float | None = None; lon: float | None = None; alt: float | None = None    # …GPS

class CalSolve(BaseModel):
    points: list[CalPoint]
    fix_hfov: float | None = None

class NewCamera(BaseModel):
    name: str
    host: str = ""; url: str = ""; make: str = ""; channel: int = 1
    username: str = ""; password: str = ""
    lat: float | None = None; lon: float | None = None; height: float | None = None; azimuth: float | None = None
    fov: float | None = None      # horizontal field of view, degrees

class CloudSet(BaseModel):
    key: str = ""; pictures: bool | None = None; test: bool = False

class HomeSet(BaseModel):
    host: str = ""; port: int = 1883; username: str = ""; password: str = ""; tls: bool = False; test: bool = False

class FrigateSet(BaseModel):
    url: str = ""; username: str = ""; password: str = ""; camera: str = ""

class Flight(BaseModel):
    do: str                  # start | stop | add | forget
    note: str = ""; id: int = 0; at: str = ""; seconds: int = 0

class Switch(BaseModel):
    on: bool

class CalApply(BaseModel):
    azimuth: float; elevation: float; hfov: float; roll: float = 0.0

def make_auth(engine):
    a = engine.cfg.get("auth", {})
    if a is False: return None
    a = a or {}
    return Auth(os.path.join(engine.dir, a.get("users", "users.yaml")), os.path.join(engine.dir, a.get("secret", ".mainship_secret")))

def create_app(engine):
    from . import __version__
    app = FastAPI(title="mainship", version=__version__)
    auth = make_auth(engine)
    in_home = bool(engine.cfg.get("home_assistant_app"))
    OPEN = {"/login", "/api/login", "/favicon.ico", "/healthz"}

    # `local_only: true` (start.py): no login, so refuse anything not addressed to this computer. The Host check stops a web page
    # elsewhere from reaching the console through a name it points at 127.0.0.1; the Origin check stops its scripts.
    local_only = bool(engine.cfg.get("local_only")); LOCAL = {"127.0.0.1", "localhost", "::1"}
    def local(c):
        o = c.headers.get("origin")
        return (c.client is None or c.client.host in LOCAL) and c.url.hostname in LOCAL and (not o or urllib.parse.urlsplit(o).hostname in LOCAL)

    def foreign(c):
        """Asked for by a page of another site. SameSite cookies stop most of that; this also covers a console without a login, and the live connection."""
        if in_home: return False                    # inside Home Assistant the address bar shows Home Assistant's own name, and only it can reach this (ingress.py)
        o = c.headers.get("origin"); return bool(o) and urllib.parse.urlsplit(o).netloc.lower() != (c.headers.get("host") or "").lower()

    def user_of(req_or_ws):
        if auth is None: return dict(name="local", role="admin")
        tok = req_or_ws.cookies.get(COOKIE)
        return auth.verify(tok) if tok else None

    # other systems (VMS bridges, scripts, dashboards) read detections with a key instead of a login: `outputs_key:` in the site file
    def key_ok(req_or_ws):
        want = engine.cfg.get("outputs_key")
        got = req_or_ws.headers.get("x-mainship-key") or req_or_ws.query_params.get("key")
        return bool(want and got and hmac.compare_digest(str(want), str(got)))

    def rid_key(request):
        """A receiver's key. Without one in the site file nothing gets in this way: an absent header must never match an absent key."""
        want, got = (engine.cfg.get("remote_id") or {}).get("key"), request.headers.get("x-mainship-key")
        return bool(want and got and hmac.compare_digest(str(want).encode(), str(got).encode()))

    # what every answer carries: no other site may frame the console (a click on "Dismiss" that you didn't mean), guess at file types or learn its address
    SAFE = {"X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}
    PAGE = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' ws: wss:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    MOST = 2 << 20                                # no request here is ever bigger than 2 MB

    @app.middleware("http")
    async def gate(request: Request, call_next):
        p = request.url.path
        if local_only and not local(request): return JSONResponse({"detail": "this console only answers its own computer"}, status_code=403)
        if auth is not None and p not in OPEN and not user_of(request):
            if p.startswith("/api/remoteid") and rid_key(request):
                return await call_next(request)          # receiver bridges post with a shared key instead of a login
            if p == "/api/detections" and key_ok(request): return await call_next(request)
            if p.startswith("/api/"): return JSONResponse({"detail": "login required"}, status_code=401)
            return RedirectResponse("/login")
        return await call_next(request)

    @app.middleware("http")
    async def dress(request: Request, call_next):
        size = request.headers.get("content-length")
        if size and (not size.isdigit() or int(size) > MOST): r = JSONResponse({"detail": "too big"}, status_code=413)
        elif request.method not in ("GET", "HEAD", "OPTIONS") and foreign(request): r = JSONResponse({"detail": "asked for by another site"}, status_code=403)
        else: r = await call_next(request)
        for k, v in SAFE.items(): r.headers.setdefault(k, v if not in_home or k != "X-Frame-Options" else "SAMEORIGIN")
        if r.headers.get("content-type", "").startswith("text/html"): r.headers.setdefault("Content-Security-Policy", PAGE if not in_home else PAGE.replace("frame-ancestors 'none'", "frame-ancestors 'self'"))
        return r

    def need(role):
        def dep(request: Request):
            u = user_of(request)
            if not u or RANK[u["role"]] < RANK[role]: raise HTTPException(403, f"{role} role required")
            return u
        return dep

    @app.get("/healthz")
    def healthz():
        """Liveness for Docker/monitoring: no login, no site details — only whether every camera is delivering frames."""
        bad = [w.cam.id for w in getattr(engine, "workers", []) if w.status.get("state") in ("error", "no signal", "stopped")]
        ill = bool(engine.view().get("trouble")) if hasattr(engine, "view") else False      # mainship itself: alerts stopped, the disk full
        return JSONResponse({"ok": not bad and not ill, "cameras_down": len(bad), **({"trouble": True} if ill else {})}, status_code=503 if bad or ill else 200)

    # ---------- pages ----------
    @app.get("/")
    def index(): return FileResponse(os.path.join(WEB, "index.html"))
    @app.get("/login")
    def login_page(): return FileResponse(os.path.join(WEB, "login.html"))
    @app.get("/calibrate")
    def cal_page(): return FileResponse(os.path.join(WEB, "calibrate.html"))

    # ---------- auth ----------
    @app.post("/api/login")
    def login(body: Login, request: Request):
        if auth is None: return {"ok": True, "auth": False}
        tok, why = auth.attempt(body.username, body.password, body.code, ip=request.client.host if request.client else "?")
        if why == "locked": raise HTTPException(429, "too many failed attempts, try again in 10 minutes")
        if why == "code": raise HTTPException(401, "code")
        if not tok: raise HTTPException(401, "wrong username or password")
        r = JSONResponse({"ok": True})
        r.set_cookie(COOKIE, tok, httponly=True, samesite="strict", max_age=12 * 3600, secure=request.url.scheme == "https")
        return r
    @app.post("/api/logout")
    def logout():
        r = JSONResponse({"ok": True}); r.delete_cookie(COOKIE); return r
    @app.get("/api/me")
    def me(request: Request): return dict(user_of(request) or {}, auth=auth is not None, local_only=local_only, in_home=in_home)      # in_home: Home Assistant is the login

    # ---------- live state ----------
    @app.get("/api/state")
    def state():
        return JSONResponse(engine.view())
    @app.get("/api/alerts")
    def alerts(limit: int = 100):
        pr = getattr(engine, "proof", None); has = lambda a, n: pr is not None and os.path.isfile(pr.path(a, n))
        return [dict(r, picture=has(r["id"], "picture.jpg"), clip=has(r["id"], "clip.webm")) for r in engine.store.q("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (max(1, min(limit, 1000)),))]
    @app.get("/api/events")
    def events(limit: int = 40): return engine.store.q("SELECT at, t, kind, alert_id, data FROM events ORDER BY id DESC LIMIT ?", (limit,))
    @app.post("/api/alerts/{aid}/decision")
    def decide(aid: int, d: Decision, u=Depends(need("operator"))):
        if not engine.alerts.decide(aid, d.decision, u["name"], d.note): raise HTTPException(400, "unknown alert or decision")
        return {"ok": True}

    @app.get("/history")
    def history(): return FileResponse(os.path.join(WEB, "history.html"))
    @app.get("/api/alerts/{aid}/{name}")
    def proof_file(aid: int, name: str):
        kind = {"picture.jpg": "image/jpeg", "clip.webm": "video/webm"}.get(name); pr = getattr(engine, "proof", None)
        if not kind or pr is None or not os.path.isfile(pr.path(aid, name)): raise HTTPException(404)
        return FileResponse(pr.path(aid, name), media_type=kind, headers={"Cache-Control": "private, max-age=3600"})

    # ---------- a site's 14-day test ----------
    test = trial.Trial(engine, autostart.Starter() if local_only else None)          # only start.py's own install may add itself to what starts at login
    @app.get("/trial")
    def trial_page(): return FileResponse(os.path.join(WEB, "trial.html"))
    @app.get("/api/trial")
    def trial_get(): return test.status()
    @app.post("/api/trial/flight")
    def trial_flight(b: Flight, u=Depends(need("operator"))):
        try: test.begin() if b.do == "start" else test.finish(b.note) if b.do == "stop" else test.add(b.at, b.seconds, b.note) if b.do == "add" else test.forget(b.id) if b.do == "forget" else (_ for _ in ()).throw(ValueError("unknown"))
        except ValueError as e: raise HTTPException(400, str(e))
        return test.status()
    @app.post("/api/trial/autostart")
    def trial_autostart(b: Switch, u=Depends(need("admin"))):
        if not test.starter: raise HTTPException(400, "This way of running mainship starts another way")
        try: test.starter.set(b.on)
        except OSError: raise HTTPException(500, "This computer didn't allow it")
        return test.status()
    @app.get("/api/trial/report")
    def trial_report(save: bool = False):
        h = test.report(str((engine.cfg.get("site") or {}).get("name") or "My site"), __version__)
        if h is None: raise HTTPException(404, "Nothing watched yet")
        return Response(h, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", **({"Content-Disposition": 'attachment; filename="mainship_test_report.html"'} if save else {})})

    # ---------- cameras ----------
    def worker(cid):
        w = next((w for w in engine.workers if w.cam.id == cid), None)
        if w is None: raise HTTPException(404)
        return w
    @app.get("/api/cameras/{cid}.jpg")
    def frame(cid: str):
        w = worker(cid); w.watched = time.monotonic()
        if w.jpeg is None: raise HTTPException(404)
        return Response(w.jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    @app.get("/api/cameras/{cid}/full.jpg")
    def full(cid: str):
        w = worker(cid)
        if w.last_frame is None: raise HTTPException(404)
        ok, buf = cv2.imencode(".jpg", w.last_frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        return Response(buf.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    @app.get("/api/cameras/{cid}/mjpeg")
    async def mjpeg(cid: str):
        w = worker(cid)
        async def gen():
            while True:
                w.watched = time.monotonic()
                if w.jpeg: yield b"--f\r\nContent-Type: image/jpeg\r\n\r\n" + w.jpeg + b"\r\n"
                await asyncio.sleep(0.1)
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=f")

    # ---------- find and add cameras (admin only: it makes this machine open network connections) ----------
    adding = threading.Lock()
    @app.get("/cameras")
    def cam_page(u=Depends(need("admin"))): return FileResponse(os.path.join(WEB, "cameras.html"))
    @app.get("/api/setup/cameras")
    def cam_find(u=Depends(need("admin"))):
        have = {urllib.parse.urlsplit(str(c.get("source"))).hostname for c in engine.cfg.get("cameras") or []}
        try: found = cameras.discover(4.0); blocked = False
        except OSError: found = []; blocked = True
        out = [dict(host=m["host"], name=m["name"][:60], model=m["model"][:60], added=m["host"] in have) for m in found]
        quiet = [h for h in cameras.video_ports() if h not in {m["host"] for m in found}]          # ONVIF off, but the video port is open
        if blocked and not quiet: raise HTTPException(503, "The network can't be searched. Check this computer is on the same network as the camera. " + camera_cli.MAC + "You can also type the camera's address below")
        seen = {m["host"] for m in found} | set(quiet) | have
        off = [h for h in cameras.video_ports(port=cameras.REOLINK_PORT) if h not in seen]            # nothing but Reolink's own port answers: say which switch to press
        return dict(found=out + [dict(host=h, name="", model="", added=h in have) for h in quiet] + [dict(host=h, name="Maybe a Reolink", model="with its video link off", added=False, fix=cameras.REOLINK_OFF) for h in off])
    @app.post("/api/setup/cameras")
    def cam_add(b: NewCamera, u=Depends(need("admin"))):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", b.name): raise HTTPException(400, "name: letters, numbers, - and _ only")
        if any(c.id == b.name for c in engine.cams): raise HTTPException(400, "there is already a camera with that name")
        host, url = b.host.strip(), cameras.tidy_url(b.url)
        if url and not re.fullmatch(r"\d{1,2}|(rtsps?|https?)://\S+", url): raise HTTPException(400, "stream address must start with rtsp:// or http://, or be a webcam number")
        if not url and not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", cameras.tidy_host(host)[0]): raise HTTPException(400, "camera address: something like 192.168.1.20")
        if b.fov is not None and not 1 <= b.fov <= 170: raise HTTPException(400, "field of view: between 1 and 170 degrees")
        pos = None; az = 0.0
        if any(v is not None for v in (b.lat, b.lon, b.azimuth)):
            if None in (b.lat, b.lon, b.azimuth): raise HTTPException(400, "position needs latitude, longitude and compass direction, or none of them")
            if engine.geo is None: raise HTTPException(400, "site lat/lon not set in the site file")
            pos = engine.geo.to_xyz(b.lat, b.lon, None); az = b.azimuth % 360; pos = (pos[0], pos[1], b.height if b.height is not None else 4.0)
        if not adding.acquire(blocking=False): raise HTTPException(409, "another camera is being added")
        try:
            src, w, h, fps = camera_cli.connect(host or None, url or None, b.make or None, b.channel, b.username or None, b.password)
            twin = next((c.get("id") for c in engine.cfg.get("cameras") or [] if cameras.normalise(c.get("source")) == cameras.normalise(src)), None)
            if twin: raise ValueError(f"That camera is already added, as {twin}. Twice would mean two alerts for everything it sees")
            engine.add_camera(cameras.camera_entry(b.name, src, w, h, pos, az, hfov=b.fov), by=u["name"])
        except cameras.CameraError as e: raise HTTPException(400, str(e))
        except (ValueError, AssertionError) as e: raise HTTPException(400, str(e))
        except OSError: raise HTTPException(500, "could not write the site file")
        finally: adding.release()
        return dict(ok=True, id=b.name, width=w, height=h, fps=round(fps, 1), placed=pos is not None)

    @app.post("/api/setup/sample")
    def sample_add(u=Depends(need("admin"))):
        from . import sample
        if any(c.id == sample.NAME for c in engine.cams): raise HTTPException(400, "The sample is already playing")
        if not adding.acquire(blocking=False): raise HTTPException(409, "another camera is being added")
        try: engine.add_camera(sample.entry(sample.get(engine.dir)), by=u["name"])
        except (ValueError, AssertionError) as e: raise HTTPException(400, str(e))
        except OSError: raise HTTPException(500, "could not save the sample")
        finally: adding.release()
        return dict(ok=True)
    @app.delete("/api/setup/cameras/{cid}")
    def cam_remove(cid: str, u=Depends(need("admin"))):
        if not any(w.cam.id == cid for w in engine.workers): raise HTTPException(404, "no camera with that name")
        if not adding.acquire(blocking=False): raise HTTPException(409, "another camera is being added")
        try: engine.remove_camera(cid, by=u["name"])
        except ValueError as e: raise HTTPException(400, str(e))
        except OSError: raise HTTPException(500, "could not write the site file")
        finally: adding.release()
        return dict(ok=True)

    # ---------- phone alerts through mainship Cloud (admin: it sends alerts off the site) ----------
    @app.get("/phone")
    def phone_page(u=Depends(need("admin"))): return FileResponse(os.path.join(WEB, "phone.html"))
    @app.get("/api/setup/cloud")
    def cloud_get(u=Depends(need("admin"))): return engine.cloud.status()
    @app.post("/api/setup/cloud")
    def cloud_set(b: CloudSet, u=Depends(need("admin"))):
        try:
            if b.key: engine.cloud.connect(b.key); engine.store.event(0.0, "cloud_connected", None, by=u["name"])
            if b.pictures is not None: engine.cloud.pictures(b.pictures)
            if b.test: engine.cloud.test()
        except ValueError as e: raise HTTPException(400, str(e))
        except OSError: raise HTTPException(500, "could not save the key")
        return engine.cloud.status()
    @app.delete("/api/setup/cloud")
    def cloud_off(u=Depends(need("admin"))):
        engine.cloud.disconnect(); engine.store.event(0.0, "cloud_disconnected", None, by=u["name"]); return engine.cloud.status()

    # ---------- Home Assistant, over MQTT on this network ----------
    @app.get("/home")
    def home_page(u=Depends(need("admin"))): return FileResponse(os.path.join(WEB, "home.html"))
    @app.get("/api/setup/home")
    def home_get(u=Depends(need("admin"))): return engine.home.status()
    @app.post("/api/setup/home")
    def home_set(b: HomeSet, u=Depends(need("admin"))):
        try:
            if b.host: engine.home.connect(b.host, b.port, b.username, b.password, b.tls); engine.store.event(0.0, "home_connected", None, by=u["name"])
            if b.test: engine.home.test()
        except ValueError as e: raise HTTPException(400, str(e))
        except ImportError: raise HTTPException(400, "paho-mqtt is missing. Install it with: pip install paho-mqtt")
        except OSError: raise HTTPException(500, "could not save the settings")
        return engine.home.status()
    @app.delete("/api/setup/home")
    def home_off(u=Depends(need("admin"))):
        engine.home.disconnect(); engine.store.event(0.0, "home_disconnected", None, by=u["name"]); return engine.home.status()

    # ---------- Frigate, on this network ----------
    @app.get("/frigate")
    def frigate_page(u=Depends(need("admin"))): return FileResponse(os.path.join(WEB, "frigate.html"))
    @app.get("/api/setup/frigate")
    def frigate_get(u=Depends(need("admin"))): return engine.frigate.status()
    @app.get("/api/setup/frigate/cameras")
    def frigate_cams(u=Depends(need("admin"))):
        try: return dict(cameras=engine.frigate.cameras())
        except ValueError as e: raise HTTPException(400, str(e))
    @app.post("/api/setup/frigate")
    def frigate_set(b: FrigateSet, u=Depends(need("admin"))):
        try:
            if b.url: c = engine.frigate.connect(b.url, b.username, b.password); engine.store.event(0.0, "frigate_connected", None, by=u["name"]); return dict(engine.frigate.status(), found=c)
            if not adding.acquire(blocking=False): raise HTTPException(409, "another camera is being added")
            try: return engine.frigate.add(b.camera, by=u["name"])
            finally: adding.release()
        except cameras.CameraError as e: raise HTTPException(400, str(e))
        except (ValueError, AssertionError) as e: raise HTTPException(400, str(e))
        except OSError: raise HTTPException(500, "could not save the settings")
    @app.delete("/api/setup/frigate")
    def frigate_off(u=Depends(need("admin"))):
        engine.frigate.disconnect(); engine.store.event(0.0, "frigate_disconnected", None, by=u["name"]); return engine.frigate.status()

    # ---------- calibration ----------
    @app.get("/api/calibration")
    def cal_list():
        return [dict(id=c.id, pos=list(c.pos), azimuth=c.azimuth, elevation=c.elevation, hfov=c.hfov, roll=c.roll, width=c.width, height=c.height)
                for c in engine.cams]
    @app.post("/api/calibration/{cid}/solve")
    def cal_solve(cid: str, body: CalSolve, u=Depends(need("operator"))):
        cam = next((c for c in engine.cams if c.id == cid), None)
        if cam is None: raise HTTPException(404)
        pts = []
        for p in body.points:
            if p.lat is not None and p.lon is not None:
                if engine.geo is None: raise HTTPException(400, "site lat/lon not set in the site file")
                w = engine.geo.to_xyz(p.lat, p.lon, p.alt)
            elif None not in (p.x, p.y, p.z): w = (p.x, p.y, p.z)
            else: raise HTTPException(400, "each landmark needs x,y,z or lat,lon(,alt)")
            pts.append(((p.u, p.v), w))
        r = solve(Camera(cam.id, cam.pos, cam.azimuth, cam.elevation, cam.hfov, cam.width, cam.height), pts, body.fix_hfov)
        c = r.pop("camera")
        proj = [list(map(lambda v: round(v, 1), c.project(w)[:2])) if c.project(w) else None for _, w in pts]
        return dict(r, azimuth=round(c.azimuth, 4), elevation=round(c.elevation, 4), hfov=round(c.hfov, 4), roll=round(c.roll, 4), projected=proj)
    @app.post("/api/calibration/{cid}/apply")
    def cal_apply(cid: str, body: CalApply, u=Depends(need("operator"))):
        return engine.apply_calibration(cid, body.model_dump(), by=u["name"])

    # ---------- Remote ID receivers post here ----------
    @app.post("/api/remoteid")
    async def remoteid(request: Request):
        u = user_of(request)
        if not rid_key(request) and (not u or RANK[u["role"]] < RANK["operator"]): raise HTTPException(403, "a receiver's key, or the operator role, is required")      # made-up signals make alerts
        if engine.rid is None: raise HTTPException(400, "remote_id not configured in the site file")
        try: m = await request.json()
        except ValueError: raise HTTPException(400, "not JSON")
        m = m if isinstance(m, list) else [m]
        if len(m) > 1000 or not all(isinstance(x, dict) for x in m): raise HTTPException(400, "send up to 1000 messages, each an object")
        n = sum(engine.rid.ingest(x) for x in m)
        return {"accepted": n}

    # ---------- detections for other systems (schema mainship.detection/1, docs/INTEGRATION.md) ----------
    @app.get("/api/detections")
    def detections():
        return JSONResponse(dict(schema="mainship.detection/1", records=engine.outputs.latest, outputs=engine.outputs.status()))
    @app.websocket("/ws/detections")
    async def ws_detections(sock: WebSocket):
        if foreign(sock) or (local_only and not local(sock)) or (auth is not None and not user_of(sock) and not key_ok(sock)): await sock.close(code=4401); return
        await sock.accept(); seen = None
        try:
            while True:
                recs = engine.outputs.latest
                if recs is not seen: await sock.send_text(json.dumps(recs)); seen = recs
                await asyncio.sleep(0.2)
        except (WebSocketDisconnect, RuntimeError): pass

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        if foreign(sock) or (local_only and not local(sock)) or (auth is not None and not user_of(sock)): await sock.close(code=4401); return
        await sock.accept()
        try:
            while True:
                s = json.dumps(engine.view())
                await sock.send_text(s); await asyncio.sleep(0.25)
        except (WebSocketDisconnect, RuntimeError): pass
    return app
