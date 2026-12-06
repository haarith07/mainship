"""Builds notebooks/mainship_real_footage_kaggle.ipynb (called by build_notebooks.py).
Scores the shipped detectors on REAL filmed video: the Halmstad drone-detection dataset (Svanström et al. 2021,
CC0, zenodo.org/records/5500576) — 285 visible-light 10 s clips of drones, birds, airplanes and helicopters, filmed
around Swedish airports. Until we film our own drone, this is the honest real-world check."""
import json, os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s}
code = lambda s: {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s}

INTRO = """# mainship · real-footage check (Kaggle)
Everything so far was scored on still photos or on our own generated test range. This runs the detector on **real
filmed video**: the Halmstad drone-detection dataset (Svanström, Alonso-Fernandez & Englund, *Data in Brief* 2021,
**CC0**) — 285 visible-light clips, 10 s each, of **drones** (3 types), **birds**, **airplanes** and **helicopters**.

Scored per clip: a drone clip is **caught** if the detector calls "drone" in ≥ 10 sampled frames; a bird / airplane /
helicopter clip is a **false alarm** if it does. Note: the dataset's camera sat on a pan/tilt that followed the target,
so the background moves — harder for the motion part of the hybrid detector than our fixed site cameras.

**Setup (right-hand panel):** GPU T4 · Internet On. **Add Input:** the v4 run (notebook2587f28485) and, if done, the
v5 run (notebook55210ee9e7). Then **Save Version → Save & Run All** (≈ 45 min). Result: the scorecard + `real_footage.json`
and example frames in the Output tab."""

SETUP = """!pip -q install 'rfdetr' 2>&1 | tail -1
import glob, os, json, re, zipfile, urllib.request
os.makedirs('halmstad', exist_ok=True)
if not glob.glob('halmstad/**/*.mp4', recursive=True):
    rec = json.load(urllib.request.urlopen('https://zenodo.org/api/records/5500576'))
    f = rec['files'][0]; url = f['links']['self']; print('downloading', f['key'], round(f['size'] / 1e6), 'MB')
    urllib.request.urlretrieve(url, 'halmstad.zip'); zipfile.ZipFile('halmstad.zip').extractall('halmstad'); os.remove('halmstad.zip')
vids = sorted(glob.glob('halmstad/**/*.mp4', recursive=True))
print(len(vids), 'videos, e.g.', [os.path.basename(v) for v in vids[:3]])
CLIPS = []
for v in vids:
    m = re.match(r'V_(DRONE|BIRD|AIRPLANE|HELICOPTER)', os.path.basename(v).upper())   # visible only; IR_* skipped
    if m: CLIPS.append((v, m.group(1).lower()))
from collections import Counter
print('visible clips by class:', Counter(c for _, c in CLIPS))"""

WEIGHTS = """# the detector checkpoints from the training runs (Add Input)
def find(*pats):
    for p in pats:
        h = sorted(glob.glob('/kaggle/input/**/' + p, recursive=True))
        if h: return h[0]
MODELS = {}
v4 = find('det_rfdetr_v4.pth', 'notebook2587f28485/**/checkpoint_best_total.pth')
v5 = find('det_rfdetr_v5.pth')
if v4: MODELS['v4'] = v4
if v5: MODELS['v5'] = v5
print(MODELS); assert MODELS, 'Add Input: the v4 (and v5) training notebooks'"""

RUN = """import cv2, numpy as np, time, sys
sys.path.insert(0, '.')
from detect import RFDETRDetector, HybridDetector
STEP = 2          # every 2nd frame (~15 fps, like the site cameras)
MIN_FRAMES = 10   # clip-level call: 'drone' in >= 10 sampled frames
def run_clip(path, det, hybrid):
    cap = cv2.VideoCapture(path); n = hits = 0; i = 0; best = None
    while True:
        ok, fr = cap.read()
        if not ok: break
        i += 1
        if i % STEP: continue
        n += 1; ds = det(fr)
        ds = [d for d in ds if d.type != 'not_drone'] if hybrid else [d for d in ds if d.conf >= 0.3]
        if ds:
            hits += 1
            if best is None or len(ds) > len(best[1]): best = (fr, ds)
    cap.release(); return n, hits, best
RES = {}; os.makedirs('examples', exist_ok=True)
for name, w in MODELS.items():
    rf = RFDETRDetector(w, 'medium', conf=0.3, tiled=False)      # 640x512 frames: one full-frame pass
    for mode in ('full-frame', 'hybrid'):
        t = time.time(); rows = []
        for k, (v, c) in enumerate(CLIPS):
            det = HybridDetector(None, conf=0.3, rf=rf) if mode == 'hybrid' else rf
            n, h, best = run_clip(v, det, mode == 'hybrid')
            rows.append(dict(clip=os.path.basename(v), cls=c, frames=n, hits=h, flagged=h >= MIN_FRAMES))
            if best is not None and k % 15 == 0:                 # a few example frames to eyeball
                fr, ds = best
                for d in ds:
                    x0, y0, x1, y1 = map(int, d.xyxy()); cv2.rectangle(fr, (x0 - 3, y0 - 3), (x1 + 3, y1 + 3), (0, 0, 255), 2)
                cv2.imwrite(f'examples/{name}_{mode}_{c}_{k}.jpg', fr)
        RES[f'{name} {mode}'] = rows; print(f'{name} {mode}: {len(rows)} clips in {time.time() - t:.0f}s')
json.dump(RES, open('real_footage.json', 'w'), indent=1)"""

SCORE = """import pandas as pd
out = []
for key, rows in RES.items():
    df = pd.DataFrame(rows); r = {'detector': key}
    d = df[df.cls == 'drone']
    r['drones caught'] = f"{d.flagged.sum()}/{len(d)} ({100 * d.flagged.mean():.0f}%)"
    r['drone frames hit'] = f"{100 * d.hits.sum() / max(d.frames.sum(), 1):.0f}%"
    for c in ('bird', 'airplane', 'helicopter'):
        x = df[df.cls == c]; r[f'{c} false alarms'] = f"{x.flagged.sum()}/{len(x)}"
    out.append(r)
print(pd.DataFrame(out).to_string(index=False))
print('\\nmissed drone clips (first model, hybrid):')
k = next((k for k in RES if 'hybrid' in k), None)
if k: print([r['clip'] for r in RES[k] if r['cls'] == 'drone' and not r['flagged']][:30])"""


RELEASE_WEIGHTS = """# release check: v0.1 vs v7 vs v4 (Add Input: the release run notebook55210ee9e7, the v7 run notebook05e5c78825)
def find(*pats):
    for p in pats:
        h = sorted(glob.glob('/kaggle/input/**/' + p, recursive=True))
        if h: return h[0]
MODELS = {k: w for k, w in (('v0.1', find('det_rfdetr_v01.pth')), ('v7', find('det_rfdetr_v7.pth'))) if w}
print(MODELS); assert 'v0.1' in MODELS, 'Add Input: the v0.1 release run (notebook55210ee9e7)'
# held-out clips only (clip number % 3 == 0): v7 and v0.1 trained on the others
CLIPS = [(v, c) for v, c in CLIPS if int(re.search(r'_(\\d+)', os.path.basename(v)).group(1)) % 3 == 0]
from collections import Counter; print('held-out clips:', Counter(c for _, c in CLIPS))"""

def build_release():
    nb = json.load(open(build()))
    C = nb["cells"]; C[0] = md("# mainship · v0.1 release — real-footage check, **hybrid mode** (what a site runs)\n"
        "Held-out Halmstad clips only (never trained on). Full-frame and hybrid, v0.1 vs v7. **Setup:** GPU T4, Internet On, "
        "Add Input: notebook55210ee9e7 (release run) and notebook05e5c78825 (v7). Save & Run All (~30 min).")
    C[2] = code(RELEASE_WEIGHTS)
    p = os.path.join(HERE, 'notebooks', 'mainship_release_real_footage_kaggle.ipynb')
    json.dump(nb, open(p, 'w'), indent=1); return p

def build():
    det_src = open(os.path.join(HERE, 'mainship', 'detect.py')).read()
    cells = [md(INTRO), code(SETUP), code(WEIGHTS),
             md("The shipped detector code (`core/mainship/detect.py`), copied in so this notebook needs no repo access:"),
             code("open('detect.py', 'w').write(" + repr(det_src) + ")\nprint('detect.py written')"),
             code(RUN), code(SCORE)]
    nb = {"cells": cells, "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3"}}, "nbformat": 4, "nbformat_minor": 5}
    p = os.path.join(HERE, 'notebooks', 'mainship_real_footage_kaggle.ipynb')
    json.dump(nb, open(p, 'w'), indent=1); return p



FINAL_INTRO = """# mainship · v0.1 final — real-footage check of the **site mode** (hybrid) and how to stop its false alarms
Held-out Halmstad clips only (number % 3 == 0, never trained on). v0.1 release in hybrid mode called 9/17 bird and
8/19 airplane clips "drone" (full-frame: 0/17, 0/19): small blobs go through the zoomed check, which blows a 10 px bird
up 5x. Variants, all with the **v0.1 final** detector:
- full-frame · hybrid as shipped · hybrid + the new real-footage **type classifier** (vetoes `not_drone`) ·
  hybrid with a **capped zoom** (`zoom_px` 24: a blob is enlarged to ~24 px, no more) · capped zoom + classifier

**Setup:** GPU T4 ×2 · Internet On · **Add Input:** notebookc8ca699140 (v0.1 final run: `det_rfdetr_v01_final.pth`,
`cls_types.onnx/.json`). Save & Run All (~75 min)."""

FINAL_WEIGHTS = """def find(*pats):
    for p in pats:
        h = sorted(glob.glob('/kaggle/input/**/' + p, recursive=True))
        if h: return h[0]
DET, CLS = find('det_rfdetr_v01_final.pth'), find('cls_types.onnx')
if not (DET and CLS):            # a big run output arrives zipped (_output_.zip): pull the three files out of it
    os.makedirs('w', exist_ok=True)
    for z in sorted(glob.glob('/kaggle/input/**/*.zip', recursive=True)):
        with zipfile.ZipFile(z) as Z:
            for n in Z.namelist():
                if n.endswith(('det_rfdetr_v01_final.pth', 'models/cls_types.onnx', 'models/cls_types.json')): Z.extract(n, 'w')
    DET = DET or next(iter(glob.glob('w/**/det_rfdetr_v01_final.pth', recursive=True)), None)
    CLS = CLS or next(iter(glob.glob('w/**/cls_types.onnx', recursive=True)), None)
print(DET, CLS); assert DET and CLS, 'Add Input: notebookc8ca699140 (the v0.1 final run)'
!pip -q install onnxruntime 2>&1 | tail -1
CLIPS = [(v, c) for v, c in CLIPS if int(re.search(r'_(\\d+)', os.path.basename(v)).group(1)) % 3 == 0]
from collections import Counter; print('held-out clips:', Counter(c for _, c in CLIPS))"""

FINAL_RUN = """import cv2, numpy as np, time, sys
sys.path.insert(0, '.')
from mainship.detect import RFDETRDetector, HybridDetector
STEP, MIN_FRAMES = 2, 10      # every 2nd frame (~15 fps, like site cameras); a clip is called 'drone' at >= 10 frames
def run_clip(path, det, hybrid):
    cap = cv2.VideoCapture(path); n = hits = 0; i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        i += 1
        if i % STEP: continue
        n += 1; ds = det(fr)
        ds = [d for d in ds if d.type != 'not_drone'] if hybrid else [d for d in ds if d.conf >= 0.3]
        hits += int(bool(ds))
    cap.release(); return n, hits
rf_plain = RFDETRDetector(DET, 'medium', conf=0.2, tiled=False)
rf_cls = RFDETRDetector(DET, 'medium', CLS, conf=0.2, tiled=False)
VARIANTS = [('full-frame', None), ('hybrid', dict(rf=rf_plain)), ('hybrid + classifier', dict(rf=rf_cls)),
            ('hybrid, zoom 24px', dict(rf=rf_plain, zoom_px=24)), ('hybrid, zoom 24px + classifier', dict(rf=rf_cls, zoom_px=24))]
RES = {}
for name, kw in VARIANTS:
    t = time.time(); rows = []
    for v, c in CLIPS:
        det = HybridDetector(None, conf=0.2, spot_conf=0.2, **kw) if kw else rf_plain   # the shipped site settings
        n, h = run_clip(v, det, kw is not None)
        rows.append(dict(clip=os.path.basename(v), cls=c, frames=n, hits=h, flagged=h >= MIN_FRAMES))
    RES[name] = rows; print(f'{name}: {len(rows)} clips in {time.time() - t:.0f}s', flush=True)
json.dump(RES, open('real_footage_final.json', 'w'), indent=1)"""


def build_final_check():
    det_src = open(os.path.join(HERE, 'mainship', 'detect.py')).read()
    cls_src = open(os.path.join(HERE, 'mainship', 'typecls.py')).read()
    pkg = ("import os; os.makedirs('mainship', exist_ok=True); open('mainship/__init__.py', 'w').write('')\n"
           "open('mainship/detect.py', 'w').write(" + repr(det_src) + ")\n"
           "open('mainship/typecls.py', 'w').write(" + repr(cls_src) + ")\nprint('mainship/detect.py + typecls.py written')")
    cells = [md(FINAL_INTRO), code(SETUP), code(FINAL_WEIGHTS),
             md("The shipped detector + classifier code (`core/mainship/detect.py`, `typecls.py`), copied in:"), code(pkg),
             code(FINAL_RUN), code(SCORE.replace("first model, hybrid", "hybrid as shipped"))]
    nb = {"cells": cells, "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3"}}, "nbformat": 4, "nbformat_minor": 5}
    p = os.path.join(HERE, 'notebooks', 'mainship_v01_final_real_check_kaggle.ipynb')
    json.dump(nb, open(p, 'w'), indent=1); return p


if __name__ == '__main__':
    print(build()); print(build_release()); print(build_final_check())
