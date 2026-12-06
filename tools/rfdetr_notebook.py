"""Builds notebooks/mainship_rfdetr_kaggle.ipynb from the Kaggle accuracy-v2 notebook (called by build_notebooks.py).
Same data recipe, but the detector is RF-DETR (Apache 2.0) and the scorecard compares it with the YOLO models."""
import copy, os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s}
code = lambda s: {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s}
src = lambda c: "".join(c["source"])

INTRO = """# mainship · detector on **RF-DETR** (Kaggle)
Same data recipe as accuracy v2 (real Roboflow images + synthetic tiny-drone tiles, validated on REAL images only),
trained on **RF-DETR** instead of YOLO. RF-DETR's nano–large sizes are **Apache 2.0**: mainship can ship it to customers
without open-sourcing the product or buying a licence. YOLO (AGPL-3.0) stays for research comparisons only.

**Setup (right-hand panel):** GPU T4 ×2 · Internet On · Secrets: `ROBOFLOW_API_KEY` ticked.
Optional **Add Input**: a dataset containing `det_v2.pt` (the YOLO v2 run) and/or `best.pt` (Round 2) → the scorecard compares all of them.

Then **Run All** (FAST ≈ 2–3 h on a T4). Result: `models/det_rfdetr.pth` + `models/cls_types.onnx` in the Output tab + the side-by-side scorecard."""

SETTINGS = """# ---- settings ----
FAST = True                 # True ≈ 2–3 h on a T4. False ≈ 2× longer, a little more accurate.
RF_SIZE = "medium"          # nano | small | medium | large  (all Apache 2.0)
N_SYN = 750 if FAST else 1500   # synthetic tiles per worker (4 workers)
EP_RF = 12  if FAST else 30     # training passes
BATCH, ACC = 4, 4               # 4 x 4 = effective batch 16; fits a 16 GB T4
EP_CLS = 15 if FAST else 30     # type-classifier passes
print("FAST" if FAST else "FULL", dict(RF_SIZE=RF_SIZE, N_SYN=N_SYN, EP_RF=EP_RF, EP_CLS=EP_CLS))"""

WRAP = """%%writefile rfdetr_wrap.py
\"\"\"Load a fine-tuned RF-DETR checkpoint and run it on BGR frames -> (N,5) [x0,y0,x1,y1,conf].\"\"\"
import numpy as np, torch
from PIL import Image
import rfdetr

def load(weights=None, size="medium"):
    cls = getattr(rfdetr, "RFDETR" + size.capitalize())
    if not weights: return cls()
    try:                                    # rfdetr >= 1.7: model class + classes read from our own checkpoint
        from rfdetr.detr import RFDETR
        return RFDETR.from_checkpoint(weights, trust_checkpoint=True)
    except (ImportError, AttributeError, TypeError):
        pass
    args = torch.load(weights, map_location="cpu", weights_only=False).get("args")
    n = getattr(args, "num_classes", None) if args is not None else None
    return cls(pretrain_weights=weights, **({"num_classes": int(n)} if n else {}))

class RFWrap:
    def __init__(self, weights, size="medium"): self.m = load(weights, size)
    def __call__(self, bgr, conf=0.25):
        d = self.m.predict(Image.fromarray(np.ascontiguousarray(bgr[..., ::-1])), threshold=conf)
        d = d[0] if isinstance(d, list) else d
        if not len(d): return np.zeros((0, 5))
        return np.column_stack([np.asarray(d.xyxy, float).reshape(-1, 4), np.asarray(d.confidence, float).reshape(-1)])"""

CONVERT = """# RF-DETR trains on COCO folders. Train = real + synthetic; valid/test = REAL only (honest numbers).
from yolo2coco import convert
convert([('real/images/train', 'real/labels/train'), ('synth/images/train', 'synth/labels/train')], 'coco/train')
convert([('real/images/val', 'real/labels/val')], 'coco/valid')
convert([('real/images/test', 'real/labels/test')], 'coco/test')"""

TRAIN = """import rfdetr, glob
model = getattr(rfdetr, "RFDETR" + RF_SIZE.capitalize())()     # COCO-pretrained start
model.train(dataset_dir='coco', epochs=EP_RF, batch_size=BATCH, grad_accum_steps=ACC, lr=1e-4, output_dir='rf_out', early_stopping=True)
RF = 'rf_out/checkpoint_best_total.pth'
if not os.path.exists(RF): RF = sorted(glob.glob('rf_out/*.pth'))[-1]
print('detector:', RF)"""

SCORE = """# Same REAL test images, same matching rules as evalsize.py. Lower false alarms + higher tiny/small recall = better.
import glob, time, cv2, numpy as np, evalsize
from rfdetr_wrap import RFWrap
ims = sorted(glob.glob('real/images/test/*'))
def scorecard(fn):
    res, t = [], 0.0
    for p in ims:
        im = cv2.imread(p); H, W = im.shape[:2]; t0 = time.time(); pred = fn(im); t += time.time() - t0
        res.append((evalsize.load_gt(p, W, H), pred))
    out = evalsize.score(res); out['ms / image'] = (round(1000 * t / max(len(ims), 1), 1), len(ims)); return out
def yolo_fn(path):
    from ultralytics import YOLO
    m = YOLO(path)
    def f(im):
        r = m.predict(im, imgsz=640, conf=0.25, verbose=False)[0]
        if not len(r.boxes): return np.zeros((0, 5))
        b = np.column_stack([r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy()])
        return b[r.boxes.cls.cpu().numpy() == 0]          # multi-class Round 2 model: drone class only
    return f
rf = RFWrap(RF, RF_SIZE)
cols = [('RF-DETR', scorecard(lambda im: rf(im, 0.25)))]
for name, p in (('YOLO v2', YV2), ('YOLO R2', OLD)):
    if os.path.exists(p): cols.append((name, scorecard(yolo_fn(p))))
print(f"{'':24s}" + ''.join(f"{n:>10s}" for n, _ in cols) + '     n')
for k in cols[0][1]:
    print(f"{k:24s}" + ''.join(f"{str(c[k][0]):>10s}" for _, c in cols) + f" {cols[0][1][k][1]:>5}")"""

def evalsize_cell(get):
    """evalsize.py without the pipeline.py import (pipeline pulls in trackfeat, which these notebooks don't ship)."""
    c = get("%%writefile evalsize.py"); s = src(c)
    assert "    from pipeline import iou\n" in s, "evalsize.py changed; update rfdetr_notebook.evalsize_cell"
    c["source"] = s.replace("    from pipeline import iou\n", "") + IOU
    return c

IOU = """

def iou(box, boxes):
    \"\"\"IoU of one box [x1,y1,x2,y2] against an (N,4) array.\"\"\"
    boxes = np.asarray(boxes, float).reshape(-1, 4)
    x1 = np.maximum(box[0], boxes[:, 0]); y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2]); y2 = np.minimum(box[3], boxes[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    u = (box[2] - box[0]) * (box[3] - box[1]) + (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1]) - inter
    return np.where(u > 0, inter / np.maximum(u, 1e-9), 0.0)
"""

def build(kag_nb, find):
    K = kag_nb["cells"]; get = lambda start: copy.deepcopy(K[find(K, start)])
    inputs = src(get("import os\nIN =")).replace(
        'OLD = find_file("best.pt"); BG = find_dir("background"); NEG = find_dir("negative")\nfor p in (OLD, BG, NEG)',
        'OLD = find_file("best.pt"); YV2 = find_file("det_v2.pt"); BG = find_dir("background")\nfor p in (OLD, YV2, BG)')
    assert "YV2" in inputs, "inputs cell changed; update rfdetr_notebook.py"
    yolo2coco = open(os.path.join(HERE, "tools", "yolo2coco.py")).read()
    typecls = open(os.path.join(HERE, "tools", "train_typecls.py")).read()
    C = [md(INTRO),
         code("!nvidia-smi -L\n!pip -q install 'rfdetr[train,loggers]' roboflow ultralytics onnx onnxscript   # [train] = training deps; ultralytics only for the YOLO comparison"),
         code(SETTINGS),
         md("## 1 · Code"),
         get("%%writefile models.py"), get("%%writefile render.py"), get("%%writefile synth.py"),
         evalsize_cell(get),
         code("%%writefile yolo2coco.py\n" + yolo2coco), code("%%writefile train_typecls.py\n" + typecls), code(WRAP),
         md("## 2 · Inputs (optional): YOLO models to compare against"), code(inputs),
         md("## 3 · Your real dataset (Roboflow, key from Kaggle Secrets)"),
         get("# OPTION A — Roboflow, key from Kaggle Secrets"), get("# Remap:"),
         md("## 4 · Synthetic tiles (~10 min) → COCO folders"), get("import subprocess"), code(CONVERT),
         md("## 5 · Train RF-DETR"), code(TRAIN),
         md("## 6 · Train the type classifier (~10 min)\nMobileNetV3 (BSD-3) on the synthetic crops: 6 drone types + `not_drone`. Exported to ONNX, so sites run it without PyTorch."),
         code("!mkdir -p models\n!python train_typecls.py --data crops --epochs {EP_CLS} --out models/cls_types"),
         md("## 7 · Scorecard — RF-DETR vs YOLO, same REAL test images"), code(SCORE),
         md("**Tiny/small recall** = how early far-away drones are caught. **False alarms / image** = how often it cries wolf. "
            "**ms / image** = speed on this GPU. If RF-DETR matches or beats YOLO, it becomes mainship's detector."),
         md("## 8 · Save"),
         code("!mkdir -p models\n!cp {RF} models/det_rfdetr.pth\nprint('saved models/det_rfdetr.pth + models/cls_types.onnx/.json — download them from the Output tab')")]
    return {"cells": C, "metadata": kag_nb["metadata"], "nbformat": 4, "nbformat_minor": 5}

# ======================= tiny-drone retraining (v4) =======================
TINY_INTRO = """# mainship · RF-DETR **v4 — tiny, far-away drones** (Kaggle)
The v3 detector scores 97% on the real test photos, but those are mostly close-up drones. On the virtual test range it
missed ~40% of drones that are 1–5 px wide — and catching drones far away is the whole point.

This run adds far more tiny drones to training:
1. **Real drones, shrunk:** real labelled drones cut out of your Roboflow photos, shrunk to 4–32 px and pasted into
   real drone-free photos (`tiny_paste.py`).
2. **The hybrid detector's view:** some of those as the zoomed-in window the site's hybrid detector asks about
   (motion finds a speck → a 48 px window around it is blown up and checked).
3. **More, smaller synthetic drones:** synthetic tiles biased to 3–48 px.

Validation still uses REAL images only. The scorecard tests v4 against v3 on: the real test photos, **held-out tiny
drones** (made from the TEST split's drones, never seen in training) and the zoomed view.

**Setup (right-hand panel):** GPU T4 ×2 · Internet On · Secrets: `ROBOFLOW_API_KEY` ticked.
**Add Input (recommended):** a dataset with the v3 `det_rfdetr.pth` → training starts from it (faster, better) and the
scorecard compares v3 vs v4. Without it, training starts from COCO and runs longer.

Then **Run All** (≈ 2–3 h on a T4). Result: `models/det_rfdetr_v4.pth` in the Output tab + the scorecard."""

TINY_SETTINGS = """# ---- settings ----
FAST = True                     # True ≈ 2–3 h on a T4
RF_SIZE = "medium"              # must match the v3 checkpoint if you fine-tune from it
N_SYN = 1000 if FAST else 2000  # synthetic tiles per worker (4 workers), biased to 3-48 px
N_TINY = 6000 if FAST else 12000  # real drones shrunk to 4-32 px, pasted into real drone-free photos
ZOOM = 0.35                     # share of N_TINY saved as the hybrid detector's zoomed view
EP_FT, EP_COCO = 8, 14          # passes: fine-tuning from v3 / starting from COCO
BATCH, ACC = 4, 4
print("FAST" if FAST else "FULL", dict(N_SYN=N_SYN, N_TINY=N_TINY, ZOOM=ZOOM))"""

TINY_INPUTS = """import os
IN = "/kaggle/input"
def find_file(name):
    for root, _, files in os.walk(IN):
        if name in files: return os.path.join(root, name)
    return "missing: " + name
def find_dir(word):
    for root, dirs, _ in os.walk(IN):
        for d in dirs:
            if word in d.lower(): return os.path.join(root, d)
    return "missing: " + word
V3 = find_file("det_rfdetr.pth"); BG = find_dir("background")
for p in (V3, BG): print(("✓ " if os.path.exists(p) else "✗ ") + p)"""

TINY_DATA = """import subprocess
# 1) real drones, shrunk (train split only) + held-out test sets made from the TEST split's drones
cmds = [['python', 'tiny_paste.py', '--real', 'real', '--out', 'tiny', '--n', str(N_TINY // 2), '--zoom', str(ZOOM), '--seed', str(s)] for s in (1, 2)]
cmds += [['python', 'tiny_paste.py', '--real', 'real', '--split', 'test', '--out', 'tiny_test', '--n', '400', '--seed', '7'],
         ['python', 'tiny_paste.py', '--real', 'real', '--split', 'test', '--out', 'zoom_test', '--n', '400', '--zoom', '1', '--seed', '8']]
# 2) synthetic tiles, biased small
extra = ['--bg', BG] if os.path.isdir(BG) and os.listdir(BG) else []
cmds += [['python', 'synth.py', '--n', str(N_SYN), '--out', 'synth', '--one_class', '--size', '640', '--seed', str(s)] + extra for s in (21, 22, 23, 24)]
procs = [subprocess.Popen(c) for c in cmds]
codes = [p.wait() for p in procs]; assert not any(codes), codes
for d in ('tiny', 'tiny_test', 'zoom_test', 'synth'): print(d, len(os.listdir(f'{d}/images/train')), 'images')

from yolo2coco import convert
convert([('real/images/train', 'real/labels/train'), ('synth/images/train', 'synth/labels/train'), ('tiny/images/train', 'tiny/labels/train')], 'coco/train')
convert([('real/images/val', 'real/labels/val')], 'coco/valid')
convert([('real/images/test', 'real/labels/test')], 'coco/test')"""

TINY_TRAIN = """import rfdetr, glob
cls = getattr(rfdetr, "RFDETR" + RF_SIZE.capitalize())
model = None
if os.path.exists(V3):
    try:
        model = cls(pretrain_weights=V3); EP = EP_FT; print('fine-tuning from v3:', V3)
    except Exception as e:
        print('could not start from v3 (', repr(e)[:200], ') -> starting from COCO')
if model is None: model = cls(); EP = EP_COCO
model.train(dataset_dir='coco', epochs=EP, batch_size=BATCH, grad_accum_steps=ACC, lr=1e-4, output_dir='rf_out', early_stopping=True)
RF = 'rf_out/checkpoint_best_total.pth'
if not os.path.exists(RF): RF = sorted(glob.glob('rf_out/*.pth'))[-1]
print('detector:', RF)"""

TINY_SCORE = """# v4 vs v3 on three test sets. Same matching rules as evalsize.py.
import glob, time, cv2, numpy as np, evalsize
from rfdetr_wrap import RFWrap
def scorecard(fn, ims):
    res, t = [], 0.0
    for p in ims:
        im = cv2.imread(p); H, W = im.shape[:2]; t0 = time.time(); pred = fn(im); t += time.time() - t0
        res.append((evalsize.load_gt(p, W, H), pred))
    out = evalsize.score(res); out['ms / image'] = (round(1000 * t / max(len(ims), 1), 1), len(ims)); return out
models = [('v4', RFWrap(RF, RF_SIZE))] + ([('v3', RFWrap(V3, RF_SIZE))] if os.path.exists(V3) else [])
for title, folder in (('REAL test photos', 'real/images/test'), ('held-out TINY drones (4-32 px)', 'tiny_test/images/train'),
                      ('hybrid ZOOMED view', 'zoom_test/images/train')):
    ims = sorted(glob.glob(folder + '/*')); cols = [(n, scorecard(lambda im, m=m: m(im, 0.25), ims)) for n, m in models]
    print(f"\\n== {title} ({len(ims)} images) ==")
    print(f"{'':24s}" + ''.join(f"{n:>10s}" for n, _ in cols) + '     n')
    for k in cols[0][1]:
        print(f"{k:24s}" + ''.join(f"{str(c[k][0]):>10s}" for _, c in cols) + f" {cols[0][1][k][1]:>5}")"""

def build_tiny(kag_nb, find):
    K = kag_nb["cells"]; get = lambda start: copy.deepcopy(K[find(K, start)])
    syn = get("%%writefile synth.py"); s = src(syn)
    old = 'def tiny_size():  # log-uniform 6..140 px, biased small\n    return int(math.exp(random.uniform(math.log(6), math.log(140))) if random.random() < 0.8 else random.uniform(40, 220))'
    assert old in s, "synth.py tiny_size changed; update rfdetr_notebook.build_tiny"
    syn["source"] = s.replace(old, 'def tiny_size():  # v4: log-uniform 3..48 px for most drones (far away), some bigger\n'
                                   '    return int(math.exp(random.uniform(math.log(3), math.log(48))) if random.random() < 0.85 else random.uniform(40, 160))')
    syn["source"] = syn["source"].replace('if box and box[2] - box[0] >= 3 and box[3] - box[1] >= 3:', 'if box and box[2] - box[0] >= 2 and box[3] - box[1] >= 2:')
    yolo2coco = open(os.path.join(HERE, "tools", "yolo2coco.py")).read()
    tiny = open(os.path.join(HERE, "tools", "tiny_paste.py")).read()
    C = [md(TINY_INTRO),
         code("!nvidia-smi -L\n!pip -q install 'rfdetr[train,loggers]' roboflow"),
         code(TINY_SETTINGS),
         md("## 1 · Code"),
         get("%%writefile models.py"), get("%%writefile render.py"), syn, evalsize_cell(get),
         code("%%writefile yolo2coco.py\n" + yolo2coco), code("%%writefile tiny_paste.py\n" + tiny), code(WRAP),
         md("## 2 · Inputs: the v3 detector to start from (recommended)"), code(TINY_INPUTS),
         md("## 3 · Your real dataset (Roboflow, key from Kaggle Secrets)"),
         get("# OPTION A — Roboflow, key from Kaggle Secrets"), get("# Remap:"),
         md("## 4 · Tiny drones: real shrunk + zoomed view + small synthetic (~15 min) → COCO folders"), code(TINY_DATA),
         md("## 5 · Train RF-DETR v4"), code(TINY_TRAIN),
         md("## 6 · Scorecard — v4 vs v3"), code(TINY_SCORE),
         md("**What good looks like:** tiny-drone recall clearly up, REAL-photo recall about the same as v3, false alarms not up. "
            "If REAL recall drops a lot, keep v3 for close range and use v4 only inside the hybrid detector."),
         md("## 7 · Save"),
         code("!mkdir -p models\n!cp {RF} models/det_rfdetr_v4.pth\nprint('saved models/det_rfdetr_v4.pth — download it from the Output tab')")]
    return {"cells": C, "metadata": kag_nb["metadata"], "nbformat": 4, "nbformat_minor": 5}

# ======================= v5: small birds as hard negatives =======================
V5_INTRO = """# mainship · RF-DETR **v5 — tiny drones, and tiny birds that are NOT drones** (Kaggle)
v4 catches tiny, far-away drones, but it also calls small, distant birds "drone". On the virtual test range that is the
one thing stopping a more sensitive detector from being switched on (it reached the far drone at 3.4 km in bad weather,
but birds and cloud raised false alarms).

This run fine-tunes v4 with everything v4 saw, plus **small birds as hard negatives**: real birds cut from your Roboflow
photos (the bird class), shrunk to 2–16 px and pasted into sky with **no label**, including the zoomed-in view the
site's hybrid detector checks. The scorecard compares v5 with v4 on real photos, tiny drones, and **false alarms on
held-out tiny birds**.

**Setup (right-hand panel):** GPU T4 ×2 · Internet On · Secrets: `ROBOFLOW_API_KEY` ticked.
**Add Input:** the output of the v4 run (it contains `rf_out/checkpoint_best_total.pth`) → training starts from v4.

Then **Save Version → Save & Run All** (≈ 1h15). Result: `models/det_rfdetr_v5.pth` in the Output tab + the scorecard."""

V5_SETTINGS = """# ---- settings ----
RF_SIZE = "medium"
N_SYN = 150                  # a few synthetic tiles per worker (v4 already learned from 4,000 of them)
N_TINY = 6000                # real drones shrunk to 4-32 px; half of the images also get small birds (unlabelled)
ZOOM = 0.35                  # share saved as the hybrid detector's zoomed view (half of those centred on a bird)
BIRD_FRAC, BIRD_ONLY = 0.5, 0.5   # of images: with small birds / of those: birds only, no drone (pure negatives)
EP_FT, EP_COCO = 3, 14       # fine-tuning from v4 needs few passes (~25 min each on one T4)
BATCH, ACC = 4, 4"""

V5_INPUTS = """import os
IN = "/kaggle/input"
def find_file(*names):
    for root, _, files in os.walk(IN):
        for n in names:
            if n in files: return os.path.join(root, n)
    return "missing: " + "/".join(names)
def find_dir(word):
    for root, dirs, _ in os.walk(IN):
        for d in dirs:
            if word in d.lower(): return os.path.join(root, d)
    return "missing: " + word
V3 = find_file("det_rfdetr_v4.pth", "checkpoint_best_total.pth")    # the model we start from (v4)
BG = find_dir("background")
for p in (V3, BG): print(("✓ " if os.path.exists(p) else "✗ ") + p)"""

V5_BIRDS = """# Bird boxes from the dataset (its bird class), kept aside: they become small unlabelled birds pasted into sky.
BIRD_CLASSES = ['1', 'bird', 'birds']
birdk = {i for i, n in enumerate(names) if str(n).strip().lower() in BIRD_CLASSES}
print('bird classes:', [names[i] for i in birdk]); assert birdk, 'no bird class matched — update BIRD_CLASSES'
nb = {}
for split, out in (('train', 'train'), ('valid', 'val'), ('test', 'test')):
    os.makedirs(f'birds/{out}', exist_ok=True); n = 0
    for lab in glob.glob(f'{REAL}/{split}/labels/*.txt'):
        rows = [l.split() for l in open(lab)]
        rows = [r for r in rows if r and int(r[0]) in birdk]
        if rows:
            open(f'birds/{out}/' + os.path.basename(lab), 'w').write(''.join('1 ' + ' '.join(r[1:5]) + '\\n' for r in rows)); n += 1
    nb[out] = n
print('images with birds:', nb); assert nb['train'] > 100 and nb['test'] > 10, nb"""

V5_DATA = """import subprocess
T = ['python', 'tiny_paste.py', '--real', 'real', '--birds', 'birds']
cmds = [T + ['--out', 'tiny', '--n', str(N_TINY // 2), '--zoom', str(ZOOM), '--bird_frac', str(BIRD_FRAC), '--bird_only', str(BIRD_ONLY), '--seed', str(s)] for s in (1, 2)]
# held-out test sets, all from the TEST split: tiny drones (tiles / zoomed) and tiny birds only (tiles / zoomed)
cmds += [T + ['--split', 'test', '--out', 'tiny_test', '--n', '400', '--seed', '7'],
         T + ['--split', 'test', '--out', 'zoom_test', '--n', '400', '--zoom', '1', '--seed', '8'],
         T + ['--split', 'test', '--out', 'bird_test', '--n', '400', '--bird_frac', '1', '--bird_only', '1', '--seed', '9'],
         T + ['--split', 'test', '--out', 'bird_zoom_test', '--n', '400', '--bird_frac', '1', '--bird_only', '1', '--zoom', '1', '--seed', '10']]
extra = ['--bg', BG] if os.path.isdir(BG) and os.listdir(BG) else []
cmds += [['python', 'synth.py', '--n', str(N_SYN), '--out', 'synth', '--one_class', '--size', '640', '--seed', str(s)] + extra for s in (21, 22, 23, 24)]
procs = [subprocess.Popen(c) for c in cmds]
codes = [p.wait() for p in procs]; assert not any(codes), codes
for d in ('tiny', 'tiny_test', 'zoom_test', 'bird_test', 'bird_zoom_test', 'synth'): print(d, len(os.listdir(f'{d}/images/train')), 'images')

from yolo2coco import convert
convert([('real/images/train', 'real/labels/train'), ('synth/images/train', 'synth/labels/train'), ('tiny/images/train', 'tiny/labels/train')], 'coco/train')
convert([('real/images/val', 'real/labels/val')], 'coco/valid')
convert([('real/images/test', 'real/labels/test')], 'coco/test')"""

V5_SCORE = TINY_SCORE.replace("models = [('v4', RFWrap(RF, RF_SIZE))] + ([('v3', RFWrap(V3, RF_SIZE))] if os.path.exists(V3) else [])",
                              "models = [('v5', RFWrap(RF, RF_SIZE))] + ([('v4', RFWrap(V3, RF_SIZE))] if os.path.exists(V3) else [])")
V5_SCORE = V5_SCORE.replace("('hybrid ZOOMED view', 'zoom_test/images/train')):",
                            "('hybrid ZOOMED view', 'zoom_test/images/train'),\n                      ('tiny BIRDS only — every hit is a false alarm', 'bird_test/images/train'),\n                      ('ZOOMED tiny birds — every hit is a false alarm', 'bird_zoom_test/images/train')):")

def build_v5(kag_nb, find):
    nb = build_tiny(kag_nb, find); C = nb["cells"]
    def at(start): return next(i for i, c in enumerate(C) if src(c).startswith(start))
    C[0] = md(V5_INTRO)
    C[at("# ---- settings ----")] = code(V5_SETTINGS)
    C[at("import os\nIN =")] = code(V5_INPUTS)
    C.insert(at("# Remap:") + 1, code(V5_BIRDS))
    C[at("import subprocess")] = code(V5_DATA)
    sc = at("# v4 vs v3"); C[sc] = code(V5_SCORE.replace("# v4 vs v3", "# v5 vs v4"))
    C[at("!mkdir -p models")] = code("!mkdir -p models\n!cp {RF} models/det_rfdetr_v5.pth\nprint('saved models/det_rfdetr_v5.pth — download it from the Output tab')")
    for i, c in enumerate(C):
        if c["cell_type"] == "markdown":
            c["source"] = (src(c).replace("Scorecard — v4 vs v3", "Scorecard — v5 vs v4").replace("Train RF-DETR v4", "Train RF-DETR v5 (from v4)")
                           .replace("Inputs: the v3 detector to start from (recommended)", "Inputs: the v4 detector to start from (the v4 run's output)")
                           .replace("Tiny drones: real shrunk + zoomed view + small synthetic (~15 min)", "Tiny drones + tiny birds (unlabelled) + zoomed views + small synthetic (~20 min)"))
    good = [i for i, c in enumerate(C) if src(c).startswith("**What good looks like:**")]
    if good: C[good[0]] = md("**What good looks like:** far fewer hits on the two tiny-bird sets than v4, while tiny-drone and real-photo recall stay about the same.")
    return nb
