"""HTTP + WebSocket API, login, and the operator console."""
import asyncio, hmac, json, os
import cv2
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, Depends
from fastapi.responses import FileResponse, Response, StreamingResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from .auth import Auth
from .calibrate import solve
from .geometry import Camera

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
    OPEN = {"/login", "/api/login", "/favicon.ico", "/healthz"}

    def user_of(req_or_ws):
        if auth is None: return dict(name="local", role="admin")
        tok = req_or_ws.cookies.get(COOKIE)
        return auth.verify(tok) if tok else None

    # other systems (VMS bridges, scripts, dashboards) read detections with a key instead of a login: `outputs_key:` in the site file
    def key_ok(req_or_ws):
        want = engine.cfg.get("outputs_key")
        got = req_or_ws.headers.get("x-mainship-key") or req_or_ws.query_params.get("key")
        return bool(want and got and hmac.compare_digest(str(want), str(got)))

    @app.middleware("http")
    async def gate(request: Request, call_next):
        p = request.url.path
        if auth is not None and p not in OPEN and not user_of(request):
            if p.startswith("/api/remoteid") and request.headers.get("x-mainship-key") == engine.cfg.get("remote_id", {}).get("key"):
                return await call_next(request)          # receiver bridges post with a shared key instead of a login
            if p == "/api/detections" and key_ok(request): return await call_next(request)
            if p.startswith("/api/"): return JSONResponse({"detail": "login required"}, status_code=401)
            return RedirectResponse("/login")
        return await call_next(request)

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
        return JSONResponse({"ok": not bad, "cameras_down": len(bad)}, status_code=503 if bad else 200)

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
    def me(request: Request): return dict(user_of(request) or {}, auth=auth is not None)

    # ---------- live state ----------
    @app.get("/api/state")
    def state():
        with engine.lock: return JSONResponse(engine.state)
    @app.get("/api/alerts")
    def alerts(limit: int = 100): return engine.store.q("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
    @app.get("/api/events")
    def events(limit: int = 40): return engine.store.q("SELECT at, t, kind, alert_id, data FROM events ORDER BY id DESC LIMIT ?", (limit,))
    @app.post("/api/alerts/{aid}/decision")
    def decide(aid: int, d: Decision, u=Depends(need("operator"))):
        if not engine.alerts.decide(aid, d.decision, u["name"], d.note): raise HTTPException(400, "unknown alert or decision")
        return {"ok": True}

    # ---------- cameras ----------
    def worker(cid):
        w = next((w for w in engine.workers if w.cam.id == cid), None)
        if w is None: raise HTTPException(404)
        return w
    @app.get("/api/cameras/{cid}.jpg")
    def frame(cid: str):
        w = worker(cid)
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
                if w.jpeg: yield b"--f\r\nContent-Type: image/jpeg\r\n\r\n" + w.jpeg + b"\r\n"
                await asyncio.sleep(0.25)
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=f")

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
        if engine.rid is None: raise HTTPException(400, "remote_id not configured in the site file")
        m = await request.json(); n = sum(engine.rid.ingest(x) for x in (m if isinstance(m, list) else [m]))
        return {"accepted": n}

    # ---------- detections for other systems (schema mainship.detection/1, docs/INTEGRATION.md) ----------
    @app.get("/api/detections")
    def detections():
        return JSONResponse(dict(schema="mainship.detection/1", records=engine.outputs.latest, outputs=engine.outputs.status()))
    @app.websocket("/ws/detections")
    async def ws_detections(sock: WebSocket):
        if auth is not None and not user_of(sock) and not key_ok(sock): await sock.close(code=4401); return
        await sock.accept(); seen = None
        try:
            while True:
                recs = engine.outputs.latest
                if recs is not seen: await sock.send_text(json.dumps(recs)); seen = recs
                await asyncio.sleep(0.2)
        except (WebSocketDisconnect, RuntimeError): pass

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        if auth is not None and not user_of(sock): await sock.close(code=4401); return
        await sock.accept()
        try:
            while True:
                with engine.lock: s = json.dumps(engine.state)
                await sock.send_text(s); await asyncio.sleep(0.25)
        except (WebSocketDisconnect, RuntimeError): pass
    return app
