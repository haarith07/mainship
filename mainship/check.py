"""Pre-flight health check: `python -m mainship check <site.yaml>`.

Reads the site file and tries everything the live system will need, without starting it:
cameras open and deliver frames, models load, flight-data / Remote ID set up, calibration saved,
logins exist (and use two-factor), TLS files readable, clock synced. Prints one line per check;
exit code 1 if anything FAILs, so it can gate a start-up script.
"""
import os, ssl, subprocess, time, urllib.request
import yaml

OK, WARN, FAIL = "OK", "WARN", "FAIL"


def _cam(c, cfg_dir, timeout_s):
    import cv2
    src = c.get("source")
    if src is None: return FAIL, "no source"
    if isinstance(src, str) and not src.startswith(("rtsp", "http")) and not src.isdigit():
        p = src if os.path.isabs(src) else os.path.join(cfg_dir, src)
        if not os.path.exists(p) and not os.path.exists(src): return FAIL, f"file not found: {src}"
        src = p if os.path.exists(p) else src
    if isinstance(src, str) and src.isdigit(): src = int(src)
    cap = cv2.VideoCapture()
    try: cap.setExceptionMode(False)
    except Exception: pass
    params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(timeout_s * 1000), cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(timeout_s * 1000)]
    try: opened = cap.open(src, cv2.CAP_ANY, params)
    except Exception: opened = cap.open(src)
    if not opened: return FAIL, "can't open stream (address, password, network?)"
    t0, n, shape = time.time(), 0, None
    while n < 10 and time.time() - t0 < timeout_s:
        ok, f = cap.read()
        if not ok: break
        n += 1; shape = f.shape
    dt = max(time.time() - t0, 1e-6); cap.release()
    if n == 0: return FAIL, "opened but no frames"
    w, h = shape[1], shape[0]
    want = (c.get("width", 1280), c.get("height", 720))
    msg = f"{w}x{h}, {n} frames in {dt:.1f} s"
    if (w, h) != tuple(want): return WARN, msg + f" — site file says {want[0]}x{want[1]} (calibration assumes that size)"
    return OK, msg


def _models(det, load):
    out = []
    kind = det.get("kind", "motion")
    if kind == "motion": return [(WARN, "detector", "motion only — no trained model; types will show 'Unknown object'")]
    for key in ("det", "cls"):
        p = det.get(key)
        if not p: continue
        if not os.path.exists(p): out.append((FAIL, f"model {key}", f"missing: {p}")); continue
        mb = os.path.getsize(p) / 1e6
        out.append((OK, f"model {key}", f"{p} ({mb:.0f} MB)"))
    if load and not any(s == FAIL for s, *_ in out):
        try:
            from .engine import make_detector
            t0 = time.time(); make_detector(det)
            out.append((OK, "models load", f"{kind} ready in {time.time() - t0:.1f} s"))
        except Exception as e:
            out.append((FAIL, "models load", f"{type(e).__name__}: {e}"[:160]))
    return out


def _manifest(paths):
    """Model files against models/MANIFEST.sha256 (the files we tested): a wrong or half-downloaded file FAILs."""
    import hashlib
    out = []
    for p in paths:
        man = os.path.join(os.path.dirname(p) or ".", "MANIFEST.sha256")
        if not os.path.exists(man) or not os.path.exists(p): continue
        want = {l.split()[1]: l.split()[0] for l in open(man) if len(l.split()) == 2}.get(os.path.basename(p))
        if not want: out.append((WARN, "model hash", f"{os.path.basename(p)} not in MANIFEST.sha256 (untested model)")); continue
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
        out.append((OK, "model hash", f"{os.path.basename(p)} matches the tested release") if h.hexdigest() == want
                   else (FAIL, "model hash", f"{os.path.basename(p)} differs from the tested release (corrupt or wrong file)"))
    return out


def _clock():
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], capture_output=True, text=True, timeout=3)
        v = r.stdout.strip()
        if v == "yes": return OK, "NTP synchronised"
        if v == "no": return WARN, "not NTP-synchronised — cameras/receivers on different clocks blur fusion and the audit log"
    except Exception: pass
    return WARN, "couldn't tell (no timedatectl) — make sure every machine syncs to the same NTP server"


def _tls(cert, key):
    if not cert and not key: return WARN, "plain HTTP — fine on a closed LAN, otherwise run with --cert/--key"
    if bool(cert) != bool(key): return FAIL, "give both --cert and --key"
    for p in (cert, key):
        if not os.path.exists(p): return FAIL, f"missing: {p}"
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
    except Exception as e: return FAIL, f"cert/key don't load: {e}"
    try:
        info = ssl._ssl._test_decode_cert(cert)
        left = (ssl.cert_time_to_seconds(info["notAfter"]) - time.time()) / 86400
        if left < 0: return FAIL, "certificate expired"
        if left < 14: return WARN, f"certificate expires in {left:.0f} days"
        return OK, f"certificate valid {left:.0f} more days"
    except Exception: return OK, "cert and key load"


def run_checks(config, load_models=True, cam_timeout=8.0, cert=None, key=None, net_timeout=3.0):
    """Returns a list of (status, name, detail)."""
    res = []
    add = lambda s, n, d: res.append((s, n, d))
    try: cfg = yaml.safe_load(open(config)) or {}
    except Exception as e: return [(FAIL, "site file", f"can't read {config}: {e}")]
    cfg_dir = os.path.dirname(os.path.abspath(config))
    add(OK, "site file", config)

    s = cfg.get("site") or {}
    if "lat" in s and "lon" in s: add(OK, "site position", f"{s['lat']}, {s['lon']}")
    else: add(WARN if not (cfg.get("flight_data") or cfg.get("remote_id")) else FAIL, "site position",
              "no lat/lon — flight data, Remote ID and GPS landmarks need it")
    if cfg.get("clock", "video") != "wall" and any(str(c.get("source", "")).startswith(("rtsp", "http")) for c in cfg.get("cameras", [])):
        add(WARN, "clock", "live cameras but `clock: video` — set `clock: wall`")

    cams = cfg.get("cameras") or []
    if not cams: add(FAIL, "cameras", "none in the site file")
    ids = [c.get("id") for c in cams]
    if len(set(ids)) != len(ids): add(FAIL, "cameras", "duplicate camera ids")
    for c in cams:
        miss = [k for k in ("id", "pos", "azimuth", "elevation", "hfov") if k not in c]
        if miss: add(FAIL, f"camera {c.get('id', '?')}", "missing " + ", ".join(miss)); continue
        try: st, d = _cam(c, cfg_dir, cam_timeout)
        except Exception as e: st, d = FAIL, f"{type(e).__name__}: {e}"[:160]
        add(st, f"camera {c['id']}", d)
    if len(cams) == 1: add(WARN, "cameras", "one camera gives bearing only — range/3D needs two overlapping views")
    if len(cams) > 4: add(WARN, "cameras", f"{len(cams)} cameras — check the machine keeps up (watch fps on the console)")

    cal = os.path.join(cfg_dir, cfg.get("calibration", "calibration.yaml"))
    if os.path.exists(cal):
        done = set((yaml.safe_load(open(cal)) or {}).keys())
        left = [i for i in ids if i not in done]
        add(WARN if left else OK, "calibration", f"not calibrated: {', '.join(left)}" if left else f"all {len(ids)} cameras calibrated")
    else: add(WARN, "calibration", "none saved — open the Calibrate page; bearings use the site-file guesses")

    dets = [cfg.get("detector", {})] + [c["detector"] for c in cams if "detector" in c]
    seen = []
    for d in dets:
        if d in seen: continue
        seen.append(d)
        for r in _models(d, load_models): add(*r)
        for r in _manifest([d[k] for k in ("det", "cls") if d.get(k)]): add(*r)

    fl = cfg.get("flight_data")
    if not fl: add(WARN, "flight data", "off — airliners and light aircraft won't be labelled as known traffic")
    elif fl.get("url"):
        try:
            with urllib.request.urlopen(fl["url"], timeout=net_timeout) as r: n = len((__import__("json").load(r) or {}).get("aircraft", []))
            add(OK, "flight data", f"{fl.get('kind')} reachable, {n} aircraft now")
        except Exception as e: add(FAIL, "flight data", f"{fl['url']} not reachable: {type(e).__name__}")
    elif fl.get("path"):
        p = os.path.join(cfg_dir, fl["path"])
        add(OK if os.path.exists(p) else FAIL, "flight data", fl["path"] if os.path.exists(p) else f"missing: {fl['path']}")
    else: add(OK, "flight data", fl.get("kind", "?"))

    rid = cfg.get("remote_id")
    if not rid: add(WARN, "remote id", "off — legal, broadcasting drones can't be told apart")
    elif rid.get("kind") == "http":
        k = str(rid.get("key", ""))
        if not k or "CHANGE-ME" in k: add(FAIL, "remote id", "receiver key is the example value — set a long random key")
        elif len(k) < 20: add(WARN, "remote id", "receiver key is short — use 20+ characters")
        else: add(OK, "remote id", "http receiver key set")
    else: add(OK, "remote id", rid.get("kind", "?"))

    auth = cfg.get("auth", {})
    if auth is False: add(WARN, "logins", "auth: false — anyone on the network can use the console")
    else:
        up = os.path.join(cfg_dir, (auth or {}).get("users", "users.yaml"))
        users = ((yaml.safe_load(open(up)) or {}).get("users", {}) if os.path.exists(up) else {})
        if not users: add(FAIL, "logins", f"no users in {os.path.relpath(up)} — python -m mainship adduser <name> --role admin --users {os.path.relpath(up)}")
        else:
            admins = [n for n, u in users.items() if u.get("role") == "admin"]
            no2fa = [n for n, u in users.items() if not u.get("totp")]
            add(OK if admins else WARN, "logins", f"{len(users)} users, {len(admins)} admin" + ("" if admins else " — nobody can manage the site"))
            add(WARN if no2fa else OK, "two-factor", f"off for: {', '.join(no2fa)}" if no2fa else "on for every user")

    outs = cfg.get("outputs") or []
    if not outs: add(OK, "outputs", "console only (add `outputs:` for MQTT, webhook, CoT/TAK, Milestone XProtect, ONVIF metadata, SAPIENT or JSON lines)")
    for o in outs:
        from .outputs import check_cfg
        bad = check_cfg(o); name = f"output {o.get('kind', '?')}"
        if bad: add(FAIL, name, "; ".join(bad)); continue
        if o["kind"] == "cot" and not ("lat" in s and "lon" in s): add(FAIL, name, "CoT needs the site lat/lon (positions are sent as GPS)")
        elif o["kind"] == "mqtt":
            try: import paho.mqtt.client  # noqa: F401
            except ImportError: add(FAIL, name, "pip install paho-mqtt"); continue
            add(OK, name, f"{o.get('host', 'localhost')}:{o.get('port', 1883)} topic {o.get('topic', 'mainship')}")
        elif o["kind"] == "sapient":
            try: import google.protobuf  # noqa: F401
            except ImportError: add(FAIL, name, "pip install protobuf"); continue
            if not ("lat" in s and "lon" in s): add(WARN, name, "no site lat/lon: SAPIENT reports will only carry bearings, not positions")
            else: add(OK, name, f"{o['host']}:{o['port']} (BSI Flex 335 v2.0)")
        elif o["kind"] == "onvif":
            if not o.get("username") or not o.get("password"): add(WARN, name, "allow_no_login: anyone who can reach the ports can read the detections")
            else: add(OK, name, f"rtsp://<this machine>:{o.get('port', 8554)}/mainship/<camera id> (ONVIF metadata)"
                      + (f"; ONVIF device http://<this machine>:{o.get('http_port', 8090)}/onvif/device_service" if o.get("services", True) else ""))
        elif o["kind"] == "milestone":
            unmapped = [c.get("id") for c in cfg.get("cameras", []) if c.get("id") not in (o.get("cameras") or {})]
            if unmapped and not o.get("source"): add(WARN, name, f"cameras not mapped to XProtect cameras: {', '.join(map(str, unmapped))}")
            else: add(OK, name, f"{o['host']}:{o.get('port', 9090)} — allow only this machine's address in XProtect (port 9090 has no login)")
        elif o["kind"] == "webhook" and not str(o["url"]).startswith("https://"): add(WARN, name, "webhook is not https — detections go over the network in clear")
        else: add(OK, name, o.get("url") or o.get("path") or f"{o.get('host', '239.2.3.1')}:{o.get('port', 6969)}")
    k = cfg.get("outputs_key")
    if k is not None and len(str(k)) < 20: add(WARN, "outputs key", "short — use 20+ random characters")
    add(*(lambda t: (t[0], "https", t[1]))(_tls(cert, key)))
    add(*(lambda t: (t[0], "clock sync", t[1]))(_clock()))
    return res


def print_report(res):
    mark = {OK: "  ok  ", WARN: " warn ", FAIL: " FAIL "}
    w = max(len(n) for _, n, _ in res)
    for s, n, d in res: print(f"[{mark[s]}] {n.ljust(w)}  {d}")
    nf, nw = sum(s == FAIL for s, *_ in res), sum(s == WARN for s, *_ in res)
    print(f"\n{'NOT READY' if nf else 'READY'} — {nf} fail, {nw} warn, {len(res) - nf - nw} ok")
    return 1 if nf else 0
