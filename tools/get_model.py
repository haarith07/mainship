"""Download the v0.1 model files into models/ and check them.

    python tools/get_model.py            # detector only (the default config needs nothing else)
    python tools/get_model.py --cls      # also the optional drone-type classifier

The detector is kept on the repo's `weights` branch in parts under 50 MB; this joins them into
models/det_rfdetr_v01_final.pth and checks it against models/MANIFEST.sha256. Standard library only.
"""
import argparse, hashlib, http.client, os, shutil, sys, time, urllib.error, urllib.request

RAW = "https://raw.githubusercontent.com/haarith07/mainship/weights/"
PARTS = [f"det_rfdetr_v01_final.pth.part{i:02d}" for i in range(4)]
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS = os.path.join(HERE, "models")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def manifest():
    out = {}
    for line in open(os.path.join(MODELS, "MANIFEST.sha256"), encoding="utf-8"):
        if line.strip():
            h, name = line.split(); out[name] = h
    return out


WAITS = (2, 5, 10, 20, 40, 60)     # seconds between tries: GitHub is sometimes too busy for a moment (seen: 503), and Wi-Fi drops

def fetch(name, dest):
    """One file, all of it, or an OSError after several tries. It gets its real name only when it is complete."""
    for wait in (*WAITS, None):
        try:
            print(f"  downloading {name} ...", flush=True)
            with urllib.request.urlopen(RAW + name, timeout=60) as r, open(dest + ".new", "wb") as f:
                n = 0
                while b := r.read(1 << 20): f.write(b); n += len(b)
                size = r.headers.get("Content-Length")
            if size and int(size) != n: raise OSError(f"it stopped after {n >> 20} of {int(size) >> 20} MB")
            os.replace(dest + ".new", dest); return
        except (OSError, http.client.HTTPException) as e:
            gone = isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404, 410)
            if wait is None or gone: raise e if isinstance(e, OSError) else OSError(str(e))
            print(f"  that didn't work ({e}); trying again in {wait} s", flush=True); time.sleep(wait)


def get(name, parts, want):
    final = os.path.join(MODELS, name)
    if os.path.exists(final) and sha256(final) == want:
        print(f"{name}: already here and checked"); return True
    have = [os.path.join(MODELS, p + ".download") for p in parts]; tmp = final + ".download.all"
    try:
        for p, h in zip(parts, have):
            if not os.path.exists(h): fetch(p, h)              # parts from an earlier, broken-off run are kept
    except OSError as e:
        print(f"{name}: could not be downloaded ({e}). Run it again: it carries on where it stopped"); return False
    with open(tmp, "wb") as out:
        for h in have:
            with open(h, "rb") as f: shutil.copyfileobj(f, out, 1 << 20)
    good = sha256(tmp) == want
    for h in have: os.remove(h)
    if not good:
        os.remove(tmp); print(f"{name}: checksum mismatch, nothing saved (try again)"); return False
    os.replace(tmp, final); print(f"{name}: saved and checked"); return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cls", action="store_true", help="also download the optional type classifier (off by default)")
    a = ap.parse_args()
    m = manifest(); ok = get("det_rfdetr_v01_final.pth", PARTS, m["det_rfdetr_v01_final.pth"])
    if a.cls: ok = get("cls_types.onnx", ["cls_types.onnx"], m["cls_types.onnx"]) and ok
    sys.exit(0 if ok else 1)
