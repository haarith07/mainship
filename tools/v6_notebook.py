"""Builds notebooks/mainship_rfdetr_v6_kaggle.ipynb (called by build_notebooks.py): v5 + REAL birds, airplanes and
helicopters from filmed video as hard negatives.
Why: the real-footage check (Halmstad dataset, 285 filmed clips) found v4 catches 97-98% of drone clips but also calls
"drone" on 47-50/51 bird clips, 50-52/59 airplane clips and 57-59/61 helicopter clips. The detector has only ever been
told what a drone looks like, never what a close-up bird / plane / helicopter looks like in real video.
Clips are split by clip number (every 3rd clip held out), so the scorecard runs on clips the model never saw."""
import json, os
from rfdetr_notebook import build_v5, md, code, src

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

V6_INTRO = """# mainship · RF-DETR **v6 — real birds, planes and helicopters are NOT drones** (Kaggle)
The real-footage check (Halmstad dataset: 285 filmed clips, CC0) showed v4 catches **97–98 %** of drone clips, but also
calls "drone" on almost every **bird, airplane and helicopter** clip. It had never been shown what those look like on video.

v6 = v5's recipe (tiny drones + tiny pasted birds as negatives, fine-tuned from v4) **plus ~2,500 frames of real birds,
airplanes and helicopters** from two thirds of the Halmstad clips, with **no labels** (every box there would be wrong).
The scorecard re-runs the clip-level real-footage check on the **held-out third** of the clips, v6 vs v4.

**Setup (right-hand panel):** GPU T4 · Internet On · Secrets: `ROBOFLOW_API_KEY` ticked. **Add Input:** the v4 run
(notebook2587f28485). Then **Save Version → Save & Run All** (≈ 1h45). Result: `models/det_rfdetr_v6.pth` + scorecards."""

HAL = """# REAL negatives: birds / airplanes / helicopters from filmed video (Halmstad dataset, CC0, zenodo 5500576).
# Split by clip: clip number % 3 == 0 -> held out for the scorecard, the rest -> training negatives (no labels).
import glob, re, json, zipfile, urllib.request, cv2
os.makedirs('halmstad', exist_ok=True)
if not glob.glob('halmstad/**/*.mp4', recursive=True):
    rec = json.load(urllib.request.urlopen('https://zenodo.org/api/records/5500576'))
    f = rec['files'][0]; print('downloading', f['key'], round(f['size'] / 1e6), 'MB')
    urllib.request.urlretrieve(f['links']['self'], 'halmstad.zip'); zipfile.ZipFile('halmstad.zip').extractall('halmstad'); os.remove('halmstad.zip')
HAL_TRAIN, HAL_TEST = [], []
for v in sorted(glob.glob('halmstad/**/*.mp4', recursive=True)):
    m = re.match(r'V_(DRONE|BIRD|AIRPLANE|HELICOPTER)_(\\d+)', os.path.basename(v).upper())
    if m: (HAL_TEST if int(m.group(2)) % 3 == 0 else HAL_TRAIN).append((v, m.group(1).lower()))
os.makedirs('hal_neg/images/train', exist_ok=True); os.makedirs('hal_neg/labels/train', exist_ok=True)
n = 0
for v, c in HAL_TRAIN:
    if c == 'drone': continue                 # no drone boxes from this dataset: unlabelled drone frames would teach "ignore drones"
    cap = cv2.VideoCapture(v); i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        if i % HAL_EVERY == 0: cv2.imwrite(f'hal_neg/images/train/{c}_{os.path.basename(v)[:-4]}_{i:04d}.jpg', fr); n += 1
        i += 1
    cap.release()
from collections import Counter
print('training negatives:', n, 'frames from', Counter(c for _, c in HAL_TRAIN if c != 'drone'))
print('held-out clips:', Counter(c for _, c in HAL_TEST))"""

REAL_SCORE = """# Real-footage scorecard on the HELD-OUT clips (never trained on): clip-level, same rules as the real-footage check.
# caught = 'drone' in >= 10 sampled frames of a drone clip; false alarm = the same on a bird / airplane / helicopter clip.
import pandas as pd
def run_clip(path, m, step=2):
    cap = cv2.VideoCapture(path); n = hits = 0; i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        i += 1
        if i % step: continue
        n += 1; hits += int(len(m(fr, conf=0.3)) > 0)
    cap.release(); return n, hits
rows = []
for name, m in [('v6', RFWrap(RF, RF_SIZE))] + ([('v4', RFWrap(V3, RF_SIZE))] if os.path.exists(V3) else []):
    r = {'detector': name}; res = [(c, *run_clip(v, m)) for v, c in HAL_TEST]
    d = [x for x in res if x[0] == 'drone']
    r['drones caught'] = f"{sum(h >= 10 for _, _, h in d)}/{len(d)}"
    r['drone frames hit'] = f"{100 * sum(h for _, _, h in d) / max(sum(n for _, n, _ in d), 1):.0f}%"
    for c in ('bird', 'airplane', 'helicopter'):
        x = [h for cc, _, h in res if cc == c]; r[f'{c} false alarms'] = f"{sum(h >= 10 for h in x)}/{len(x)}"
    rows.append(r)
print(pd.DataFrame(rows).to_string(index=False))
json.dump(rows, open('real_heldout.json', 'w'), indent=1)"""


def build_v6(kag_nb, find):
    nb = build_v5(kag_nb, find); C = nb["cells"]
    def at(start): return next(i for i, c in enumerate(C) if src(c).startswith(start))
    C[0] = md(V6_INTRO)
    s = at("# ---- settings ----")
    C[s] = code(src(C[s]) + "\nHAL_EVERY = 12               # every 12th frame of each training bird/plane/heli clip (~25 per clip, ~2,500 frames)")
    d = at("import subprocess")
    C.insert(d, code(HAL))
    C.insert(d, md("## 4a · Real birds, airplanes and helicopters from filmed video (unlabelled negatives, ~4 min)"))
    d = at("import subprocess")
    C[d] = code(src(C[d]).replace("('tiny/images/train', 'tiny/labels/train')], 'coco/train')",
                                  "('tiny/images/train', 'tiny/labels/train'), ('hal_neg/images/train', 'hal_neg/labels/train')], 'coco/train')"))
    sc = at("# v5 vs v4"); C[sc] = code(src(C[sc]).replace("# v5 vs v4", "# v6 vs v4").replace("('v5', RFWrap", "('v6', RFWrap"))
    C.insert(sc + 1, code(REAL_SCORE))
    C.insert(sc + 1, md("### Real filmed video — held-out Halmstad clips (the number that matters)"))
    C[at("!mkdir -p models")] = code("!mkdir -p models\n!cp {RF} models/det_rfdetr_v6.pth\nprint('saved models/det_rfdetr_v6.pth — download it from the Output tab')")
    for c in C:
        if c["cell_type"] == "markdown":
            c["source"] = src(c).replace("v5 vs v4", "v6 vs v4").replace("Train RF-DETR v5 (from v4)", "Train RF-DETR v6 (from v4)")
    good = [i for i, c in enumerate(C) if src(c).startswith("**What good looks like:**")]
    if good: C[good[0]] = md("**What good looks like:** on the held-out real clips, bird / airplane / helicopter false alarms fall a lot "
                             "while drones caught stays ≥ 95 %; tiny-drone and real-photo recall about the same as v4.")
    for c in C:
        if c["cell_type"] == "code" and "det_rfdetr_v5" in src(c) and "cp {RF}" not in src(c):
            c["source"] = src(c).replace("det_rfdetr_v5", "det_rfdetr_v6")
    return nb


# ---------------- v7: v6 + REAL drones from the same clips (auto-labelled by v4) ----------------
# v6 result (held-out Halmstad clips, full frame, conf 0.3): drones caught 29/38 (v4 37/38), false alarms birds 0/17
# (v4 15/17), airplanes 2/19 (15/19), helicopters 4/20 (19/20). It learned "this camera's sky = not a drone" because it
# saw that camera's birds/planes/helis but never its drones. v7 adds the training-split DRONE clips as positives, boxed
# by v4 (one drone per clip: keep v4's single best box per frame if conf >= HAL_LABEL_CONF), and sweeps the threshold.

V7_INTRO = V6_INTRO.replace("v6 — real birds, planes and helicopters are NOT drones", "v7 — real drones AND real birds, planes, helicopters") \
    .replace("v6 = v5's recipe", "v7 = v6's recipe plus the same clips' **real drones**, boxed automatically by v4 (v6 only saw that camera's "
             "birds/planes/helis and started missing its drones: 29/38 caught). v6 was: v5's recipe") \
    .replace("det_rfdetr_v6.pth", "det_rfdetr_v7.pth")

HAL_POS = """# REAL drones from the training clips, auto-labelled by v4: one drone per clip, so keep v4's best box per frame.
from rfdetr_wrap import RFWrap
lab4 = RFWrap(V3, RF_SIZE); npos = 0
os.makedirs('hal_pos/images/train', exist_ok=True); os.makedirs('hal_pos/labels/train', exist_ok=True)
for v, c in HAL_TRAIN:
    if c != 'drone': continue
    cap = cv2.VideoCapture(v); i = 0
    while True:
        ok, fr = cap.read()
        if not ok: break
        if i % HAL_EVERY == 0:
            b = lab4(fr, conf=HAL_LABEL_CONF)
            if len(b):
                x0, y0, x1, y1, cf = b[b[:, 4].argmax()]; H, W = fr.shape[:2]
                n = f'{os.path.basename(v)[:-4]}_{i:04d}'
                cv2.imwrite(f'hal_pos/images/train/{n}.jpg', fr)
                open(f'hal_pos/labels/train/{n}.txt', 'w').write(f'0 {(x0+x1)/2/W:.6f} {(y0+y1)/2/H:.6f} {(x1-x0)/W:.6f} {(y1-y0)/H:.6f}\\n'); npos += 1
        i += 1
    cap.release()
print('auto-labelled real drone frames:', npos)"""


def build_v7(kag_nb, find):
    nb = build_v6(kag_nb, find); C = nb["cells"]
    def at(start): return next(i for i, c in enumerate(C) if src(c).startswith(start))
    C[0] = md(V7_INTRO)
    s = at("# ---- settings ----")
    C[s] = code(src(C[s]) + "\nHAL_LABEL_CONF = 0.5         # v4 box kept as a label only if this sure (one drone per clip)")
    h = at("# REAL negatives:")
    C.insert(h + 1, code(HAL_POS))
    d = at("import subprocess")
    C[d] = code(src(C[d]).replace("('hal_neg/images/train', 'hal_neg/labels/train')], 'coco/train')",
                                  "('hal_neg/images/train', 'hal_neg/labels/train'), ('hal_pos/images/train', 'hal_pos/labels/train')], 'coco/train')"))
    r = at("# Real-footage scorecard on the HELD-OUT clips")
    C[r] = code(src(C[r]).replace("def run_clip(path, m, step=2):", "def run_clip(path, m, step=2, conf=0.3):")
                .replace("hits += int(len(m(fr, conf=0.3)) > 0)", "hits += int(len(m(fr, conf=conf)) > 0)")
                .replace("for name, m in [('v6', RFWrap(RF, RF_SIZE))] + ([('v4', RFWrap(V3, RF_SIZE))] if os.path.exists(V3) else []):\n    r = {'detector': name}; res = [(c, *run_clip(v, m)) for v, c in HAL_TEST]",
                         "M7 = RFWrap(RF, RF_SIZE); M4 = RFWrap(V3, RF_SIZE) if os.path.exists(V3) else None\n"
                         "runs = [('v7 @0.2', M7, 0.2), ('v7 @0.3', M7, 0.3), ('v7 @0.4', M7, 0.4)] + ([('v4 @0.3', M4, 0.3)] if M4 else [])\n"
                         "for name, m, cf in runs:\n    r = {'detector': name}; res = [(c, *run_clip(v, m, conf=cf)) for v, c in HAL_TEST]"))
    for c in C:
        if c["cell_type"] in ("code", "markdown"):
            c["source"] = src(c).replace("det_rfdetr_v6", "det_rfdetr_v7").replace("v6 vs v4", "v7 vs v4").replace("('v6', RFWrap", "('v7', RFWrap") \
                .replace("Train RF-DETR v6 (from v4)", "Train RF-DETR v7 (from v4)")
    return nb
