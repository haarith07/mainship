#!/usr/bin/env python3
"""Try mainship on this computer: installs what it needs, opens the console in the browser.

    python3 start.py            (Mac / Linux)        py start.py   (Windows)

The first run downloads about 1-2 GB and takes a few minutes; later runs start straight away. Everything stays inside this
folder (.run/). The console only answers this computer (127.0.0.1), so there is no login. For a real site with other people
on the network use tools/setup_site.py instead: it makes logins with two-factor.
Standard library only, and old-Python friendly: it runs before anything is installed."""
import hashlib, os, platform, shutil, subprocess, sys, threading, time, urllib.request, venv, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__)); RUN = os.path.join(HERE, ".run"); WIN = os.name == "nt"
MODEL = "det_rfdetr_v01_final.pth"; PORT = 8000
SITE = """# made by start.py: this computer only. Cameras are added in the console.
site: {name: My site, lat: 0.0, lon: 0.0, alt: 0}
clock: wall
local_only: true
auth: false
db: %s
detector: {kind: rfdetr, det: %s, size: medium, conf: 0.3}

cameras: []
"""

def say(m): print("\n" + m, flush=True)
def exe(env, name): return os.path.join(env, "Scripts" if WIN else "bin", name + (".exe" if WIN else ""))
def run(*a): subprocess.run(list(a), check=True)

def want(name):
    with open(os.path.join(HERE, "models", "MANIFEST.sha256"), encoding="utf-8") as f: return next(l.split()[0] for l in f if l.strip() and l.split()[1] == name)
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def get_model(py):
    """The v0.1 model (134 MB): downloaded once by tools/get_model.py, which checks its SHA-256."""
    dst = os.path.join(HERE, "models", MODEL); env = dict(os.environ)
    if platform.system() == "Darwin" and os.path.exists("/etc/ssl/cert.pem"): env.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")   # Python from python.org has no certificates of its own
    if not os.path.exists(dst): say("Getting the v0.1 model (134 MB, first time only) ...")
    ok = subprocess.run([py, os.path.join(HERE, "tools", "get_model.py")], env=env).returncode == 0
    return dst if ok and sha(dst) == want(MODEL) else None

def torch_for():
    """Which PyTorch to ask for. The usual one ignores an NVIDIA card on Windows, and on Linux it brings gigabytes of NVIDIA files a computer without the card
    can't use. Macs need nothing special: the usual one runs on Apple's graphics. None = the usual one."""
    card = bool(shutil.which("nvidia-smi"))
    if WIN: return "auto" if card else None
    return "cpu" if platform.system() == "Linux" and not card else None

def install():
    env = os.path.join(RUN, "env"); py = exe(env, "python"); req = os.path.join(HERE, "requirements.txt")
    done = os.path.join(RUN, "installed"); mark = sha(req) + sha(os.path.abspath(__file__))
    if os.path.exists(done) and os.path.exists(py) and open(done, encoding="utf-8").read() == mark: return py
    say("Installing (first time only, a few minutes) ...")
    boot = os.path.join(RUN, "boot"); venv.create(boot, with_pip=True, clear=True)
    run(exe(boot, "python"), "-m", "pip", "install", "-q", "--disable-pip-version-check", "uv")        # uv brings its own Python if this one is too old
    uv = exe(boot, "uv"); run(uv, "venv", "-q", "--clear", "--python", "3.12", env)
    get = [uv, "pip", "install", "--python", py, "-r", req, "rfdetr>=1.7"]; kind = torch_for()
    if kind == "auto": say("Found an NVIDIA graphics card: getting the version that uses it (about 3 GB) ...")
    try: run(*get, *(["--torch-backend=" + kind] if kind else []))
    except subprocess.CalledProcessError:
        if not kind: raise
        say("That version could not be installed; getting the usual one. mainship will work, but slower."); run(*get)
    with open(done, "w", encoding="utf-8") as f: f.write(mark)
    return py

def ready(port):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:%d/api/me" % port, timeout=2) as r: return r.status == 200
    except OSError: return False

def stay_awake():
    """While mainship runs, this computer doesn't go to sleep by itself (the screen may). A laptop with its lid shut still does."""
    try:
        if WIN: import ctypes; ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        elif platform.system() == "Darwin": subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    except (OSError, AttributeError): pass

def main():
    os.makedirs(RUN, exist_ok=True)
    if ready(PORT): say("mainship is already running: http://127.0.0.1:%d" % PORT); webbrowser.open("http://127.0.0.1:%d" % PORT); return 0
    try: py = install()
    except (subprocess.CalledProcessError, OSError) as e:
        say("Installing failed (%s). Check the internet connection and run it again." % type(e).__name__); return 1
    model = get_model(py)
    if not model: say("The model could not be downloaded. Check the internet connection and run it again."); return 1
    site = os.path.join(RUN, "site.yaml")
    if not os.path.exists(site):
        q = lambda p: "'" + p.replace("'", "''") + "'"
        with os.fdopen(os.open(site, os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as f: f.write(SITE % (q(os.path.join(RUN, "mainship.db")), q(model)))
    env = dict(os.environ, PYTORCH_ENABLE_MPS_FALLBACK="1")
    if platform.system() == "Darwin":
        # macOS only asks for camera permission from a program's main thread; mainship opens cameras from background ones
        say("If macOS asks to let Terminal use the camera, choose Allow (only needed for this Mac's own webcam).")
        subprocess.run([py, "-c", "import cv2,time\nc=cv2.VideoCapture(0)\nfor _ in range(10):\n  c.read(); time.sleep(.1)"], cwd=HERE, stderr=subprocess.DEVNULL)
        env["OPENCV_AVFOUNDATION_SKIP_AUTH"] = "1"
    say("Starting mainship. Leave this window open; press Ctrl+C here to stop.")
    stay_awake(); was_up = []; falls = []
    def show(p):
        for _ in range(240):
            if p.poll() is not None: return
            if ready(PORT):
                was_up.append(1); say("Ready: http://127.0.0.1:%d" % PORT)
                if len(was_up) == 1: webbrowser.open("http://127.0.0.1:%d" % PORT)
                return
            time.sleep(0.5)
    p = None
    try:
        while True:
            p = subprocess.Popen([py, "-m", "mainship", "run", site, "--port", str(PORT)], cwd=HERE, env=env); threading.Thread(target=show, args=(p,), daemon=True).start(); rc = p.wait()
            falls = [t for t in falls if time.time() - t < 3600] + [time.time()]
            if rc == 0 or not was_up or len(falls) > 5: return rc          # stopped on purpose, never came up, or keeps falling over: starting it again won't help
            say("mainship stopped by itself (%s). Starting it again ..." % rc); time.sleep(5)
    except KeyboardInterrupt:
        if p is None: return 0
        if p.poll() is None: p.terminate()
        try: p.wait(10)
        except subprocess.TimeoutExpired: p.kill()
        say("Stopped."); return 0

if __name__ == "__main__": sys.exit(main())
