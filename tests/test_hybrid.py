"""HybridDetector logic with a fake trained model (no torch needed): motion finds, the model confirms."""
import numpy as np
from mainship.detect import HybridDetector

class FakeResult:
    def __init__(self, boxes): self.xyxy = np.array(boxes, float).reshape(-1, 4); self.confidence = np.full(len(boxes), 0.9)
    def __len__(self): return len(self.xyxy)

class FakeRF:
    """Says 'drone' (a box in the middle of the window) only when `answer` is True."""
    cls = None
    def __init__(self): self.answer = False; self.calls = 0; self.det = self
    def predict(self, wins, threshold, shape):
        self.calls += len(wins)
        return [FakeResult([[20, 20, 28, 28]] if self.answer else []) for w in wins]

def frames(n=60):
    rng = np.random.default_rng(0)
    for i in range(n):
        f = np.full((240, 320, 3), 180, np.uint8) + rng.integers(0, 3, (240, 320, 3), dtype=np.uint8)
        x = 40 + 3 * i; f[100:104, x:x + 4] = 40                      # a 4 px speck crossing the sky
        yield f

def run(answer_from):
    rf = FakeRF(); hy = HybridDetector(None, rf=rf, motion=dict(warmup=10, thresh=14), recheck=10)
    out = []
    for i, f in enumerate(frames()):
        rf.answer = i >= answer_from
        out.append(hy(f))
    return rf, out

def test_unconfirmed_speck_cannot_alert():
    rf, out = run(answer_from=10**9)
    dets = [d for ds in out for d in ds]
    assert dets, "motion should find the speck"
    assert all(d.type == "not_drone" for d in dets)          # never confirmed -> blocked from alerting
    assert rf.calls >= 2                                      # ...but it was checked, and re-checked

def test_confirmed_speck_is_a_drone_and_stays_one():
    rf, out = run(answer_from=0)
    assert all(d.type == "drone" for ds in out[-10:] for d in ds) and any(out[-10:])
    assert rf.calls <= 8                                      # each blob checked once when it appears, not every frame


def test_batched_predict_merges_cameras():
    """Cross-camera batcher: every caller gets back exactly its own results, and concurrent callers share one call."""
    import threading
    from mainship.detect import BatchedPredict
    class Fake:
        def __init__(self): self.sizes = []
        def predict(self, wins, threshold=0.3, shape=None):
            self.sizes.append(len(wins)); return [("r", w, threshold) for w in wins]
    f = Fake(); b = BatchedPredict(f, wait=0.5); b.clients = 4
    out = {}; go = threading.Barrier(4)
    def cam(i):
        go.wait(); out[i] = b.predict([f"c{i}w0", f"c{i}w1"], threshold=0.3, shape=(256, 256))
    th = [threading.Thread(target=cam, args=(i,)) for i in range(4)]
    [t.start() for t in th]; [t.join() for t in th]
    assert all(out[i] == [("r", f"c{i}w0", 0.3), ("r", f"c{i}w1", 0.3)] for i in range(4))
    assert f.sizes == [8]                                   # 4 cameras x 2 windows -> one forward pass
    b.clients = 1; t0 = __import__("time").monotonic(); b.predict(["x"])
    assert __import__("time").monotonic() - t0 < 0.2        # a lone camera doesn't wait out the batch window


def test_batched_predict_passes_errors():
    from mainship.detect import BatchedPredict
    class Bad:
        def predict(self, wins, **kw): raise RuntimeError("cuda oom")
    b = BatchedPredict(Bad()); b.clients = 1
    import pytest
    with pytest.raises(RuntimeError): b.predict(["x"])
