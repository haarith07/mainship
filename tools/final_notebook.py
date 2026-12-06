"""Builds notebooks/mainship_v01_final_kaggle.ipynb: the last training round of v0.1.

Starts from the v0.1 release detector and fixes the two things it left:
  - tiny drones (<16 px) caught 81 %      -> 9,000 pasted tiny drones, half of them 3-16 px only (12,000 raised tiny-bird false alarms)
  - the type classifier only saw renders -> real crops: Halmstad drone clips (all quadcopters) as `quadcopter`,
                                            Halmstad bird / airplane / helicopter clips as `not_drone`, plus the
                                            synthetic crops for the types no real footage covers
Held-out Halmstad clips (number % 3 == 0) stay out of both trainings and are the scorecard, as before.
Result: models/det_rfdetr_v01_final.pth + models/cls_types.onnx/.json."""
import os
from frontier_notebook import build_frontier
from rfdetr_notebook import md, code, src

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INTRO = """# mainship · **v0.1 final** — tiny drones + real-footage type classifier (Kaggle)
Fine-tuned from the **v0.1 release** detector. Real drone boxes tightened (auto-labels were 4-6x too big). Adds 9,000 tiny pasted drones (half of them 3–16 px) and retrains the
**type classifier on real crops** (Halmstad drones = quadcopters, Halmstad birds / airplanes / helicopters = not a drone)
next to the synthetic ones. Held-out clips are never trained on and stay the scorecard.

**Setup (right-hand panel):** GPU T4 ×2 · Internet On · Secrets: `ROBOFLOW_API_KEY` ticked. **Add Input:** the v0.1 run
(notebook05e5c78825, the fetch run — its output has `models/det_rfdetr_v01.pth`). Then **Save Version → Save & Run All** (≈ 3.5 h).
Result: `models/det_rfdetr_v01_final.pth` + `models/cls_types.onnx` / `.json` + scorecards."""

CROPS = """# Type-classifier crops. Same crop as the site software (mainship/detect.py: square, 2x the box + 8 px, 96 px).
# REAL: training clips only — drone clips (all quadcopters) -> quadcopter, bird/airplane/helicopter clips -> not_drone.
# Held-out clips -> crops_real_test (the classifier's own real scorecard, never trained on).
# SYNTHETIC: rendered crops for every type (the types no real footage covers: fpv, fixed-wing, flying wing, loitering…).
import subprocess, random, shutil
from collections import Counter
from tighten_box import tighten
def crop96(frame, b, out=96):
    H, W = frame.shape[:2]; cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2; s = max(b[2] - b[0], b[3] - b[1]) * 2 + 8
    x0, y0, x1, y1 = int(cx - s / 2), int(cy - s / 2), int(cx + s / 2), int(cy + s / 2)
    pad = np.zeros((max(y1 - y0, 1), max(x1 - x0, 1), 3), frame.dtype)
    sx0, sy0, sx1, sy1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
    if sx1 > sx0 and sy1 > sy0: pad[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = frame[sy0:sy1, sx0:sx1]
    return cv2.resize(pad, (out, out), interpolation=cv2.INTER_LINEAR)
procs = [subprocess.Popen(['python', 'synth.py', '--n', str(N_CLS_SYN), '--out', f'synth_cls_{s}', '--crops', 'crops', '--size', '640', '--seed', str(s)]
                          + (['--bg', BG] if os.path.isdir(BG) and os.listdir(BG) else [])) for s in (31, 32, 33, 34)]
labeller = RFWrap(RF, RF_SIZE)
def clips_to_crops(clips, root, tag):
    n = Counter()
    for v, c in clips:
        cls = 'quadcopter' if c == 'drone' else 'not_drone'
        cap = cv2.VideoCapture(v); i = 0
        while True:
            ok, fr = cap.read()
            if not ok: break
            if i % CLS_EVERY == 0:
                # drones: the detector's sure box; others: its best guess, however unsure (whatever it would look at)
                b = labeller(fr, conf=0.5 if c == 'drone' else 0.02)
                if len(b):
                    x0, y0, x1, y1, _ = tighten(fr, b[b[:, 4].argmax()])     # the detector's box is loose on this footage
                    if max(x1 - x0, y1 - y0) >= 12:                       # TYPE_MIN_PX: smaller blobs are never classified
                        d = f'{root}/{cls}'; os.makedirs(d, exist_ok=True)
                        cv2.imwrite(f'{d}/{tag}_{os.path.basename(v)[:-4]}_{i:04d}.jpg', crop96(fr, (x0, y0, x1, y1))); n[cls] += 1
            i += 1
        cap.release()
    return n
print('real training crops:', clips_to_crops(HAL_TRAIN, 'crops/train', 'hal'))
print('real held-out crops:', clips_to_crops(HAL_TEST, 'crops_real_test', 'hal'))
# 1 in 8 real training crops moves to val, so the trainer's own val accuracy includes real footage
for c in ('quadcopter', 'not_drone'):
    for p in sorted(glob.glob(f'crops/train/{c}/hal_*.jpg'))[::8]:
        os.makedirs(f'crops/val/{c}', exist_ok=True); shutil.move(p, f'crops/val/{c}/')
codes = [p.wait() for p in procs]; assert not any(codes), codes
for sp in ('train', 'val'): print(sp, {c: len(os.listdir(f'crops/{sp}/{c}')) for c in sorted(os.listdir(f'crops/{sp}'))})"""

CLS_SCORE = """# Type classifier on REAL held-out crops (never trained on). What matters on a site:
#  - real drones called `not_drone` -> that track can never alert (track.py blocks not_drone > 0.5): must be LOW
#  - birds / airplanes / helicopters called a drone type -> the classifier no longer vetoes them: lower is better
!pip -q install onnxruntime 2>&1 | tail -1
import onnxruntime as ort
def onnx_cls(path):
    meta = json.load(open(path[:-5] + '.json')); s = ort.InferenceSession(path, providers=['CPUExecutionProvider'])
    mean, std = np.array(meta['mean'], np.float32), np.array(meta['std'], np.float32)
    def f(bgr):
        x = cv2.resize(bgr, (meta['size'], meta['size']))[..., ::-1].astype(np.float32) / 255
        x = ((x - mean) / std).transpose(2, 0, 1)[None]
        return meta['classes'][int(s.run(None, {'x': x})[0].argmax())]
    return f
OLD_CLS = find_file('cls_types.onnx')
rows = []
for name, path in [('new (real + synthetic)', 'models/cls_types.onnx')] + ([('old (synthetic only)', OLD_CLS)] if os.path.exists(OLD_CLS) and os.path.exists(OLD_CLS[:-5] + '.json') else []):
    f = onnx_cls(path); r = {'classifier': name}
    for c in ('quadcopter', 'not_drone'):
        ps = sorted(glob.glob(f'crops_real_test/{c}/*.jpg')); pred = [f(cv2.imread(p)) for p in ps]
        if c == 'quadcopter':
            r['real drones kept as a drone'] = f"{100 * np.mean([p != 'not_drone' for p in pred]):.0f}% ({len(ps)})"
            r['…called quadcopter'] = f"{100 * np.mean([p == 'quadcopter' for p in pred]):.0f}%"
        else:
            r['birds/planes/helis vetoed'] = f"{100 * np.mean([p == 'not_drone' for p in pred]):.0f}% ({len(ps)})"
    rows.append(r)
print(pd.DataFrame(rows).to_string(index=False)); json.dump(rows, open('cls_real_heldout.json', 'w'), indent=1)"""


def build_final(kag_nb, find):
    nb = build_frontier(kag_nb, find); C = nb["cells"]
    def at(start): return next(i for i, c in enumerate(C) if src(c).startswith(start))
    C[0] = md(INTRO)
    s = at("# ---- settings ----")
    new = (src(C[s]).replace("N_TINY = 9000 ", "N_TINY = 9000 ").replace("EP_FT, EP_COCO = 4, 14", "EP_FT, EP_COCO = 3, 14")
           + "\nTINY_MAX = 16                 # half of the tiny drones are 3-16 px only (v0.1 caught 81 % of those)"
           + "\nN_CLS_SYN = 1500             # synthetic tiles per worker for classifier crops (4 workers)"
           + "\nCLS_EVERY = 4                # every 4th frame of each Halmstad clip -> one real crop"
           + "\nEP_CLS = 15")
    assert "N_TINY = 9000" in new and "EP_FT, EP_COCO = 3, 14" in new, "settings changed; update final_notebook.py"
    C[s] = code(new)
    i = at("import os\nIN =")
    new = src(C[i]).replace('V3 = find_file("det_rfdetr_v7.pth")    # the model we start from (v7)',
                            'V3 = find_file("det_rfdetr_v01.pth")    # the model we start from (v0.1 release)')
    assert "det_rfdetr_v01.pth" in new, "inputs cell changed; update final_notebook.py"
    C[i] = code(new)
    g = at("# REAL drones from the training clips")
    old = "x0, y0, x1, y1, cf = b[b[:, 4].argmax()]; H, W = fr.shape[:2]"
    assert old in src(C[g]), "auto-label cell changed; update final_notebook.py"
    C[g] = code(src(C[g]).replace("auto-labelled by v7", "auto-labelled by v0.1, boxes tightened onto the drone (v0.1's own boxes here are 4-6x too big)")
                .replace("from rfdetr_wrap import RFWrap", "from rfdetr_wrap import RFWrap\nfrom tighten_box import tighten")
                .replace(old, "x0, y0, x1, y1, cf = tighten(fr, b[b[:, 4].argmax()]); H, W = fr.shape[:2]"))
    d = at("import subprocess")
    old = "'--bird_only', str(BIRD_ONLY), '--seed', str(s)] for s in (1, 2)]"
    assert old in src(C[d]), "tiny_paste cell changed; update final_notebook.py"
    C[d] = code(src(C[d]).replace(old, old + "\ncmds[1] += ['--min_px', '3', '--max_px', str(TINY_MAX)]   # the second half: really tiny only"))
    # classifier code is written next to the other helpers
    w = at("%%writefile rfdetr_wrap.py")
    C.insert(w + 1, code("%%writefile train_typecls.py\n" + open(os.path.join(HERE, "tools", "train_typecls.py")).read()))
    C.insert(w + 2, code("%%writefile tighten_box.py\n" + open(os.path.join(HERE, "tools", "tighten_box.py")).read()))
    t = at("RF = 'rf_out") if any(src(c).startswith("RF = 'rf_out") for c in C) else at("import rfdetr, glob")
    C[t + 1:t + 1] = [md("## 5b · Type classifier on real + synthetic crops (~25 min)"), code("from rfdetr_wrap import RFWrap\nimport glob, cv2, numpy as np, json\n" + CROPS),
                      code("!mkdir -p models\n!python train_typecls.py --data crops --epochs {EP_CLS} --out models/cls_types")]
    # scorecards: new vs the v0.1 release (the frontier builder named them v0.1 vs v7)
    for c in C:
        x = src(c)
        if x.startswith(("# v0.1 vs v7 on three test sets", "# Real-footage scorecard on the HELD-OUT", "# Independent scorecard: DUT")):
            x = (x.replace("v0.1 vs v7", "final vs v0.1").replace("('v0.1', RFWrap(RF", "('final', RFWrap(RF").replace("('v7', RFWrap(V3", "('v0.1', RFWrap(V3")
                  .replace("('v0.1 @0.", "('final @0.").replace("('v7 @0.3', M4, 0.3)", "('v0.1 @0.3', M4, 0.3)"))
            c["source"] = x
    r = at("# Real-footage scorecard on the HELD-OUT")
    C[r + 1:r + 1] = [md("### Type classifier — real held-out crops"), code(CLS_SCORE)]
    for c in C:
        x = src(c)
        x = (x.replace("## 2 · Inputs: the v4 detector to start from (the v4 run's output)", "## 2 · Inputs: the v0.1 release detector to start from (the v0.1 run's output)")
              .replace("## 5 · Train RF-DETR v0.1 (from v7)", "## 5 · Train RF-DETR v0.1 final (from v0.1)")
              .replace("## 6 · Scorecard — v0.1 vs v7", "## 6 · Scorecard — final vs v0.1"))
        if x.startswith("!nvidia-smi"): x = x.replace("roboflow", "roboflow onnx", 1)   # train_typecls exports ONNX
        c["source"] = x
    C[at("!mkdir -p models\n!cp")] = code("!mkdir -p models\n!cp {RF} models/det_rfdetr_v01_final.pth\n!ls -la models\n"
                                          "print('saved models/det_rfdetr_v01_final.pth + models/cls_types.onnx/.json — download them from the Output tab')")
    return nb


if __name__ == "__main__":
    import json, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build_notebooks as B
    kag = json.load(open(B.KAG))
    out = os.path.join(HERE, "notebooks", "mainship_v01_final_kaggle.ipynb")
    json.dump(build_final(kag, B.find), open(out, "w"), indent=1); print(out)
