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

def connect(host=None, url=None, make=None, channel=1, user=None, password=None, onvif_url=None, say=lambda m: None):
    """Find a stream that gives a picture -> (source, width, height, frames per second). Raises CameraError."""
    try:
        if url is not None: tries = [C.with_login(url, user, password)]
        elif make: tries = [C.stream_url(make, host, user, password, channel)]
        else:
            xaddr = onvif_url or next((m["xaddr"] for m in C.discover(2.0) if m["host"] == host), f"http://{host}/onvif/device_service")
            st = C.stream_uris(xaddr, user, password)
            for x in st: say(f"  stream {x['profile']}: {x['width']}x{x['height']} {x['codec']}")
            tries = [C.with_login(x["uri"], user, password) for x in st]
            if not tries: raise C.CameraError("the camera has no RTSP stream mainship can use")
    except ValueError as e: raise C.CameraError(str(e)) from None
    for src in tries:
        r = probe(src)
        if r: return (C.normalise(url) if url is not None and not user else src, *r)
        why = C.rtsp_reason(src) if isinstance(src, str) else ""; say(f"  no picture from {C.hide_login(src)}: {why or 'unknown reason'}")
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
