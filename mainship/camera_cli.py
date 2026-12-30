"""`mainship find-cameras` and `mainship add-camera`: from "there is a camera on the wall" to "mainship is watching it"."""
import getpass, os, re, sys, time
from . import cameras as C


def find(seconds=4.0):
    print(f"looking for cameras on this network ({seconds:.0f} s) ...")
    got = C.discover(seconds)
    for m in got: print(f"  {m['host']:15s}  {m['name']} {m['model']}".rstrip())
    if not got:
        print("  none answered. Cameras on another network or VLAN can't be found this way, and some have ONVIF switched off\n"
              "  (often under Network > Integration). Add those by hand: mainship add-camera site.yaml --host <address> --make <make>"); return 1
    print(f"{len(got)} found. Next: python -m mainship add-camera site.yaml --host {got[0]['host']} --user <camera user>"); return 0

def probe(source, timeout_s=10.0, measure_s=1.5):
    """(width, height, frames per second) of a working stream, or None."""
    cap = C.open_capture(source, timeout_s); n = 0; shape = None; t0 = None; end = time.monotonic() + timeout_s
    while cap.isOpened() and time.monotonic() < end and (t0 is None or time.monotonic() - t0 < 0.5 + measure_s):
        ok, f = cap.read()
        if not ok: break
        shape = f.shape; t0 = t0 or time.monotonic()
        if time.monotonic() - t0 > 0.5: n += 1                # the first moment is a burst of frames saved up while connecting
    fps = n / max(time.monotonic() - t0 - 0.5, 0.1) if n else 0.0
    cap.release(); return (shape[1], shape[0], fps) if shape is not None else None

MAC = "On a Mac, also allow Terminal under Privacy & Security, Local Network. " if sys.platform == "darwin" else ""
NO_LINK = ("Battery cameras and ones that only work through their maker's cloud (Ring, Blink, Nest) usually have no video link mainship can use")

def _play(tries, say):
    """The first address that really gives a picture, and why the last one didn't."""
    why = ""
    for src in tries:
        why = C.rtsp_reason(src, 4.0) if isinstance(src, str) else ""      # asked first: opening a stream with a wrong password counts as several bad logins, and some makes lock after five
        if why.startswith(("wrong user", "the camera wants a user", "the camera refused", "the camera is there, but not")):
            say(f"  no picture from {C.hide_login(src)}: {why}")
            if "not at this" in why: continue
            break
        r = probe(src)
        if r: return (C.normalise(src), *r), ""
        why = C.rtsp_reason(src) if isinstance(src, str) else ""; say(f"  no picture from {C.hide_login(src)}: {why or 'unknown reason'}")
        if why.startswith("wrong user"): break                    # more tries would lock the account
    return None, why

def _find_stream(host, port, channel, user, password, onvif_url, say):
    """Nobody said what make it is: ask by ONVIF on the usual ports, then try the addresses common makes use."""
    login = ""; heard = False
    try: asks = [onvif_url] if onvif_url else [m["xaddr"] for m in C.discover(2.0) if m["host"] == host] if channel == 1 else []
    except OSError: asks = []                                     # searching can be blocked (a Mac asks for permission): the address still works
    web = [] if onvif_url else C.open_ports(host, C.ONVIF_PORTS); asks += [f"http://{host}:{p}/onvif/device_service" for p in web]
    for x in dict.fromkeys(a.replace(f"{host}/", f"{host}:80/") for a in asks):
        try: st = C.stream_uris(x, user, password)
        except C.CameraError as e:
            say(f"  ONVIF at {x}: {e}"); heard |= "HTTP" in str(e)
            if "wrong user" in str(e): login = str(e); break
            continue
        if channel == 1 and st:
            for z in st: say(f"  stream {z['profile']}: {z['width']}x{z['height']} {z['codec']}")
            r, why = _play([C.with_login(z["uri"], user, password) for z in st], say)
            if r: return r
            if why.startswith("wrong user"): raise C.CameraError(why)
        heard = True; break
    ports = [port] if port else C.open_ports(host, C.RTSP_PORTS)
    for p in ports:
        for src in C.guesses(host, p, user, password, channel):
            why = C.rtsp_reason(src, 4.0)
            if why.startswith(("wrong user", "the camera wants a user", "the camera refused", "the camera is busy")): raise C.CameraError(why)
            if why.startswith(("nothing answers", "something is at", "that address")): break
            if why: continue
            r = probe(src)
            if r: say(f"  found by trying: {C.hide_login(src)}"); return (src, *r)
    if login: raise C.CameraError(login + ". Some makes need a separate camera account made in their app")
    if ports: raise C.CameraError("the camera is there, but it doesn't use a stream address mainship knows. Search for your model's RTSP address and paste it under \"It wasn't found\"")
    if C.open_ports(host, (C.REOLINK_PORT,)): raise C.CameraError("something is at that address, but its video link is off. If it is a Reolink: " + C.REOLINK_OFF[0].lower() + C.REOLINK_OFF[1:])
    if web or heard: raise C.CameraError("something is at that address, but its video link is off. Switch on RTSP or ONVIF in the camera's own app or web page. " + NO_LINK)
    raise C.CameraError("nothing answers at that address. Check that the camera is on, on the same network as this computer, and that the address is right. " + MAC + NO_LINK)

def connect(host=None, url=None, make=None, channel=1, user=None, password=None, onvif_url=None, say=lambda m: None):
    """Find a stream that gives a picture -> (source, width, height, frames per second). Raises CameraError."""
    try:
        if url is not None: tries = [C.with_login(C.tidy_url(url), user, password)]
        else:
            host, port = C.tidy_host(host)
            if not make: return _find_stream(host, port, channel, user, password, onvif_url, say)
            tries = C.stream_urls(make, host, user, password, channel, port or 554)
    except ValueError as e: raise C.CameraError(str(e)) from None
    r, why = _play(tries, say)
    if r: return r
    if (make or "").lower() == "reolink" and "video port is closed" in why: raise C.CameraError("the camera is there, but its video link is off. " + C.REOLINK_OFF)
    if isinstance(C.normalise(tries[0]), int):
        raise C.CameraError("no picture from this computer's webcam. Close other apps that use it, and allow Terminal to use the camera in your privacy settings")
    raise C.CameraError(why or "no picture. Check the address, the login and that RTSP is switched on")

def add(a, password=None):
    if not os.path.exists(a.config): print(f"no site file {a.config}: make one with python tools/setup_site.py"); return 1
    if not a.url and not a.host: print("give --host <address> or --url <stream>"); return 1
    if a.user and password is None:
        password = os.environ.get("MAINSHIP_CAMERA_PASSWORD") or getpass.getpass(f"password for {a.user} on {a.host or 'the camera'}: ")
    try: src, w, h, fps = connect(a.host, a.url, a.make, a.channel, a.user, password, a.onvif_url, print)
    except C.CameraError as e: print(f"not added: {e}"); return 1
    name = a.name or re.sub(r"\W+", "_", f"cam_{a.host or C.hide_login(a.url)}").strip("_")[:40]
    try: C.add_to_site(a.config, C.camera_entry(name, src, w, h))
    except (ValueError, AssertionError) as e: print(f"not added: {e}"); return 1
    print(f"added {name}: {C.hide_login(src)} · {w}x{h} · {fps:.0f} frames/s\n"
          "It can detect drones now. For direction and 3D position, set where it stands in the site file, remove `placed: false`, then calibrate."); return 0
