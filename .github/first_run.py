"""Runs start.py the way a new user does, waits for the console, then lets the installed copy look at real pictures of a drone."""
import json, os, subprocess, sys, time, urllib.request
p = subprocess.Popen([sys.executable, "start.py"]); t = time.time()
get = lambda path: urllib.request.urlopen("http://127.0.0.1:8000" + path, timeout=5).read()
try:
    while True:
        if p.poll() is not None: sys.exit(f"start.py stopped by itself ({p.returncode})")
        try: get("/api/me"); break
        except OSError:
            if time.time() - t > 1200: sys.exit("no console after 20 minutes")
            time.sleep(2)
    print(f"console up after {time.time() - t:.0f} s", flush=True)
    assert b"mainship" in get("/") and json.loads(get("/api/state"))["cameras"] == []
finally:
    p.terminate()
py = os.path.join(".run", "env", *(["Scripts", "python.exe"] if os.name == "nt" else ["bin", "python"]))
look = """
import cv2, time
from PIL import Image, ImageSequence; import numpy as np
from mainship.detect import RFDETRDetector
D = RFDETRDetector('models/det_rfdetr_v01_final.pth', size='medium', conf=0.3); hits = n = 0; t = time.time()
for i, f in enumerate(ImageSequence.Iterator(Image.open('docs/demo.gif'))):
    if i % 25 == 0 and n < 6: n += 1; hits += bool(D(cv2.cvtColor(np.array(f.convert('RGB')), cv2.COLOR_RGB2BGR)))
print('looked at', n, 'pictures, drone found in', hits, '-', round((time.time() - t) / n, 2), 's each'); assert hits
"""
sys.exit(subprocess.run([py, "-c", look]).returncode)
