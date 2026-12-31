"""mainship as a Home Assistant app: the console opens inside Home Assistant, which has already checked who you are.

    python -m mainship.ingress        (started by home_assistant/app/Dockerfile; everything it keeps is in /data)

Home Assistant shows the console under a path of its own (the X-Ingress-Path header), so addresses in the pages get that path in front. Only Home
Assistant's own proxy may talk to it: nothing else on the network reaches the console, so there is no second login. With Home Assistant's MQTT broker
(the Mosquitto app) the drone sensors appear by themselves; without one the console still works, and can be connected by hand on its Home Assistant page."""
import json, os, re, urllib.request, uuid

PROXY = {"172.30.32.2", "127.0.0.1"}               # Home Assistant's proxy, and this container itself (the health check)
PORT = 8099
PATH = re.compile(r"/api/hassio_ingress/[A-Za-z0-9_-]{8,200}")
# our own pages only ever use these addresses, always right after a quote (tests/test_ingress.py checks every page)
LINK = re.compile(rb"""(["'`])/(?=(?:api|ws|login|history|cameras|calibrate|frigate|home|phone|trial)\b|["'`])""")
SITE = """# made by the Home Assistant app. Cameras are added in the console.
site: {name: Home, lat: 0.0, lon: 0.0, alt: 0}
clock: wall
auth: false
home_assistant_app: true
db: %s
detector: {kind: rfdetr, det: %s, size: medium, conf: 0.3}

cameras: []
"""


def put_path(page, path): return LINK.sub(lambda m: m[1] + path.encode() + b"/", page)


class Ingress:
    """Goes around the console: turns everyone away but Home Assistant, and puts its path in front of the addresses in a page."""
    def __init__(self, app, allowed=PROXY): self.app, self.allowed = app, set(allowed)
    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"): return await self.app(scope, receive, send)
        if (scope.get("client") or ("",))[0] not in self.allowed:
            if scope["type"] == "websocket": await receive(); return await send({"type": "websocket.close", "code": 1008})
            await send({"type": "http.response.start", "status": 403, "headers": [(b"content-type", b"text/plain")]}); return await send({"type": "http.response.body", "body": b"Open mainship from Home Assistant."})
        path = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"x-ingress-path"), "")
        if scope["type"] == "websocket" or not PATH.fullmatch(path): return await self.app(scope, receive, send)
        start, body = {}, []
        async def out(m):
            if m["type"] == "http.response.start":
                h = dict(m["headers"])
                if not h.get(b"content-type", b"").startswith(b"text/html"): return await send(m)
                start.update(m); return
            if not start or m["type"] != "http.response.body": return await send(m)                       # pictures, video, data: as they are
            body.append(m.get("body", b""))
            if m.get("more_body"): return
            page = put_path(b"".join(body), path); drop = (b"content-length", b"etag", b"last-modified", b"cache-control")
            start["headers"] = [(k, v) for k, v in start["headers"] if k.lower() not in drop] + [(b"content-length", str(len(page)).encode()), (b"cache-control", b"no-store")]
            await send(start); await send({"type": "http.response.body", "body": page})
        # a page kept by the browser could hold an old path: always send it whole
        scope = dict(scope, headers=[(k, v) for k, v in scope["headers"] if k not in (b"if-none-match", b"if-modified-since", b"range")] if not scope["path"].startswith("/api/") else scope["headers"])
        await self.app(scope, receive, out)


def broker(token, ask=urllib.request.urlopen):
    """Home Assistant's own MQTT broker, or None when there isn't one."""
    if not token: return None
    try:
        with ask(urllib.request.Request("http://supervisor/services/mqtt", headers={"Authorization": f"Bearer {token}"}), timeout=10) as r: d = json.load(r).get("data") or {}
        return dict(host=str(d["host"]), port=int(d["port"]), username=str(d.get("username") or ""), password=str(d.get("password") or ""), tls=bool(d.get("ssl"))) if d.get("host") and d.get("port") else None
    except (OSError, ValueError, KeyError, TypeError): return None


def use_broker(folder, b):
    """Writes the broker down for home.py, unless it was connected to another one by hand. -> what the log should say"""
    p = os.path.join(folder, "home.json"); old = {}
    try:
        with open(p, encoding="utf-8") as f: old = json.load(f)
    except (OSError, ValueError): pass
    if old.get("host") and not old.get("from_app"): return "MQTT: using the broker you connected by hand"
    if not b: return "MQTT: Home Assistant has no broker yet. Install the Mosquitto broker app and restart mainship to get the drone sensors"
    new = dict(old, **b, id=old.get("id") or uuid.uuid4().hex[:12], from_app=True)
    with os.fdopen(os.open(p + ".part", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: json.dump(new, f)
    os.replace(p + ".part", p); return "MQTT: connected through Home Assistant's own broker"


def site_file(folder, model):
    os.makedirs(folder, exist_ok=True); p = os.path.join(folder, "site.yaml")
    if not os.path.exists(p):
        with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as f: f.write(SITE % (os.path.join(folder, "mainship.db"), model))
    return p


def main(folder="/data", model="/app/models/det_rfdetr_v01_final.pth"):
    import uvicorn
    from . import __version__
    from .detect import runs_on
    from .engine import Engine
    from .server import create_app
    site = site_file(folder, model); print(use_broker(folder, broker(os.environ.get("SUPERVISOR_TOKEN"))), flush=True)
    eng = Engine(site).start(); print(f"mainship {__version__} · {len(eng.workers)} cameras · open it from Home Assistant's sidebar"); print(runs_on(), flush=True)
    uvicorn.run(Ingress(create_app(eng)), host="0.0.0.0", port=PORT, log_level="warning", proxy_headers=False)


if __name__ == "__main__": main()
