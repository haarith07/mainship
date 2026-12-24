"""Download the v0.1 model files into models/ and check them.

    python tools/get_model.py            # detector only (the default config needs nothing else)
    python tools/get_model.py --cls      # also the optional drone-type classifier

The detector is kept on the repo's `weights` branch in parts under 50 MB; this joins them into
models/det_rfdetr_v01_final.pth and checks it against models/MANIFEST.sha256. Standard library only.
"""
import argparse, hashlib, os, sys, urllib.request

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


def fetch(name, dest):
    print(f"  downloading {name} ...", flush=True)
    with urllib.request.urlopen(RAW + name, timeout=120) as r, open(dest, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b: break
            f.write(b)


def get(name, parts, want):
    final = os.path.join(MODELS, name)
    if os.path.exists(final) and sha256(final) == want:
        print(f"{name}: already here and checked"); return True
    tmp = final + ".download"
    with open(tmp, "wb") as out:
        for p in parts:
            fetch(p, tmp + ".part")
            out.write(open(tmp + ".part", "rb").read())
    os.remove(tmp + ".part")
    if sha256(tmp) != want:
        os.remove(tmp); print(f"{name}: checksum mismatch, nothing saved (try again)"); return False
    os.replace(tmp, final); print(f"{name}: saved and checked"); return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cls", action="store_true", help="also download the optional type classifier (off by default)")
    a = ap.parse_args()
    m = manifest(); ok = get("det_rfdetr_v01_final.pth", PARTS, m["det_rfdetr_v01_final.pth"])
    if a.cls: ok = get("cls_types.onnx", ["cls_types.onnx"], m["cls_types.onnx"]) and ok
    sys.exit(0 if ok else 1)
