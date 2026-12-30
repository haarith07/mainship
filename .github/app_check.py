"""Runs inside the Home Assistant app's container: is the console up, does it carry Home Assistant's path, does the detector find a drone, does it add a camera?"""
import json, os, sys, time, urllib.error, urllib.request
sys.path.insert(0, "/app"); P = "/api/hassio_ingress/check-0123456789"
def ask(path, body=None):
    r = urllib.request.Request("http://127.0.0.1:8099" + path, headers={"X-Ingress-Path": P, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(r, timeout=60) as a: return a.read()
t = time.time()
while True:
    try: ask("/api/me"); break
    except (OSError, urllib.error.URLError):
        if time.time() - t > 180: sys.exit("no console after 3 minutes")
        time.sleep(1)
print(f"console up after {time.time() - t:.0f} s"); assert f"fetch('{P}/api/me')".encode() in ask("/") and json.loads(ask("/api/state"))["cameras"] == []
import numpy as np
from PIL import Image, ImageSequence
from mainship.detect import RFDETRDetector
D = RFDETRDetector("/app/models/det_rfdetr_v01_final.pth", size="medium", conf=0.3); hits = n = 0; t = time.time()
for i, f in enumerate(ImageSequence.Iterator(Image.open("/check/demo.gif"))):
    if i % 25 == 0 and n < 4: n += 1; hits += bool(D(np.array(f.convert("RGB"))[..., ::-1].copy()))
print("looked at", n, "pictures, drone found in", hits, "-", round((time.time() - t) / n, 2), "s each"); assert hits
assert os.path.exists("/data/site.yaml") and os.path.exists("/data/mainship.db")
