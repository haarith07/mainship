"""No camera to hand? A short clip of a real drone, run through the real detector like any other camera. It comes straight from Pexels (free licence, by its
own address, never from us), is checked before it is opened, and its alerts are tests: they never reach a phone, a report or another system as real."""
import hashlib, os, urllib.request

URL = "https://videos.pexels.com/video-files/31904563/13590474_1920_1080_25fps.mp4"; SHA = "e7adfcfe860a320d497979c8a991d1c57778ec74c8adec12ee7bb9ec8ca14c1a"; SIZE = 15_948_054
NAME = "Sample"

def good(path):
    try:
        with open(path, "rb") as f: return hashlib.sha256(f.read(SIZE + 1)).hexdigest() == SHA
    except OSError: return False
def get(folder, url=URL):
    """-> the clip on this computer. Raises ValueError with words a person can act on."""
    p = os.path.join(folder, "sample.mp4")
    if good(p): return p
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mainship"}), timeout=60) as r: b = r.read(SIZE + 1)
    except OSError: raise ValueError("The sample could not be downloaded. Check the internet connection and try again")
    if hashlib.sha256(b).hexdigest() != SHA: raise ValueError("The sample has changed since we checked it, so it was not used")
    with open(p + ".part", "wb") as f: f.write(b)
    os.replace(p + ".part", p); return p
def speed():
    """The clip lasts 11 seconds. Without a graphics card that is only a few looks, too few to be sure of anything: then it plays slower."""
    try: import torch; return 1.0 if torch.cuda.is_available() or torch.backends.mps.is_available() else 0.3
    except Exception: return 0.3
def entry(path): return dict(id=NAME, source=path, pos=[0.0, 0.0, 4.0], azimuth=0.0, elevation=0.0, hfov=70.0, width=1920, height=1080, placed=False, loop=True, speed=speed())
