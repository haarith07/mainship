"""Throughput of the shared trained model with N cameras: direct calls vs detect.BatchedPredict.
Each 'camera' thread asks for `--wins` zoomed checks (48 px sky windows blown up to 256 px) per frame, like
HybridDetector does. Prints checks/s and per-camera frames/s for each mode.
  python tools/bench_batch.py models/det_rfdetr_v4.pth --cams 1 4 8 12 --frames 6"""
import argparse, sys, threading, time, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from PIL import Image
from mainship.detect import RFDETRDetector, BatchedPredict

def run(pred, n_cams, frames, wins, shape):
    rng = np.random.default_rng(0)
    ims = [Image.fromarray(rng.integers(150, 200, (48, 48, 3), dtype=np.uint8)) for _ in range(wins)]
    lock = threading.Lock(); done = [0]
    def cam():
        for _ in range(frames):
            pred.predict(ims, threshold=0.3, shape=(shape, shape))
            with lock: done[0] += 1
    th = [threading.Thread(target=cam) for _ in range(n_cams)]
    t0 = time.monotonic(); [t.start() for t in th]; [t.join() for t in th]; dt = time.monotonic() - t0
    return done[0] * wins / dt, done[0] / dt / n_cams

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("det"); ap.add_argument("--size", default="medium")
    ap.add_argument("--cams", type=int, nargs="+", default=[1, 4, 8]); ap.add_argument("--frames", type=int, default=6)
    ap.add_argument("--wins", type=int, default=2); ap.add_argument("--shape", type=int, default=256)
    a = ap.parse_args()
    rf = RFDETRDetector(a.det, a.size, None, conf=0.3, tiled=False)
    run(rf.det, 1, 2, a.wins, a.shape)                                    # warm-up
    try:
        import torch; dev = "GPU " + torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
    except Exception: dev = "?"
    print(f"device: {dev} · {a.wins} checks per camera-frame at {a.shape} px\n")
    print("cameras | direct checks/s | batched checks/s | speed-up | batched fps per camera")
    for n in a.cams:
        d, _ = run(rf.det, n, a.frames, a.wins, a.shape)
        b = BatchedPredict(rf.det); b.clients = n
        bb, fpc = run(b, n, a.frames, a.wins, a.shape)
        print(f"{n:7d} | {d:15.1f} | {bb:16.1f} | {bb / d:7.2f}x | {fpc:.1f}  (avg batch {b.items / max(b.calls, 1):.1f})")
