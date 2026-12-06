"""Builds notebooks/mainship_frontier_v01_kaggle.ipynb (called by build_notebooks.py): the v0.1 release detector.

Starts from v7 (held-out Halmstad clips: drones 37/38, false alarms birds 2/17, airplanes 2/19, helicopters 4/20;
tiny drones 87 % vs v4 92 %) and fixes what v7 left:
  - helicopters / airplanes still alerting  -> twice as many real heli/plane frames as negatives (HAL_NEG_EVERY 6)
  - tiny-drone recall slipped               -> 50 % more tiny pasted drones, one more pass
  - one camera, one place (Halmstad only)   -> DUT Anti-UAV (35 drone types, varied scenes): its TRAIN split joins
                                               training; its TEST split is the independent scorecard (never trained on)
Scorecards: real photos, tiny drones, tiny birds, held-out Halmstad clips (threshold sweep) and DUT Anti-UAV test
(recall by size, false alarms/image, AP50 — the number the DUT paper reports), release vs v7."""
import os
from v6_notebook import build_v7
from rfdetr_notebook import md, code, src

INTRO = """# mainship · **v0.1 release detector** (Kaggle)
Fine-tuned from **v7**. Adds: twice the real helicopter/airplane negatives, 50 % more tiny drones, and the
**DUT Anti-UAV** dataset (35 drone types, many scenes). DUT's **test split is never trained on**: it is the independent
scorecard, next to the held-out Halmstad clips.

**Setup (right-hand panel):** GPU T4 ×2 · Internet On · Secrets: `ROBOFLOW_API_KEY` ticked. **Add Input:** the v7 run
(notebook05e5c78825 — its output has `models/det_rfdetr_v7.pth`). Then **Save Version → Save & Run All** (≈ 3 h).
Result: `models/det_rfdetr_v01.pth` + scorecards."""

DUT = """# DUT Anti-UAV (Zhao et al. 2022, github.com/wangdongdut/DUT-Anti-UAV): 10,000 visible-light images, 35 drone types.
# train -> extra training positives; test -> independent scorecard. If Google Drive refuses, we carry on without it.
!pip -q install gdown 2>&1 | tail -1
import gdown, zipfile, tarfile, glob, xml.etree.ElementTree as ET
DUT_IDS = {'train': '1RVsSGPUKTdmoyoPTBTWwroyulLek1eTj', 'test': '1L1zeW1EMDLlXHClSDcCjl3rs_A6sVai0'}
DUT_OK = {}
def unpack(p, out):
    os.makedirs(out, exist_ok=True)
    if zipfile.is_zipfile(p): zipfile.ZipFile(p).extractall(out)
    elif tarfile.is_tarfile(p): tarfile.open(p).extractall(out)
    else: raise RuntimeError('unknown archive ' + p)
for split, fid in DUT_IDS.items():
    try:
        p = gdown.download(id=fid, output=f'dut_{split}.archive', quiet=True)
        if p is None: raise RuntimeError('download refused')
        unpack(p, f'dut_raw/{split}'); os.remove(p); DUT_OK[split] = True
    except Exception as e:
        try:                                         # some links are folders
            gdown.download_folder(id=fid, output=f'dut_raw/{split}', quiet=True); DUT_OK[split] = True
        except Exception as e2: print('DUT', split, 'not available:', e, '/', e2); DUT_OK[split] = False
def dut_to_yolo(split, out):
    os.makedirs(f'{out}/images/train', exist_ok=True); os.makedirs(f'{out}/labels/train', exist_ok=True); n = b = 0
    xmls = {os.path.splitext(os.path.basename(x))[0]: x for x in glob.glob(f'dut_raw/{split}/**/*.xml', recursive=True)}
    for im in glob.glob(f'dut_raw/{split}/**/*.jpg', recursive=True):
        k = os.path.splitext(os.path.basename(im))[0]
        if k not in xmls: continue
        r = ET.parse(xmls[k]).getroot(); W = float(r.find('size/width').text); H = float(r.find('size/height').text)
        rows = []
        for o in r.iter('object'):
            bb = o.find('bndbox'); x0, y0, x1, y1 = (float(bb.find(t).text) for t in ('xmin', 'ymin', 'xmax', 'ymax'))
            rows.append(f'0 {(x0+x1)/2/W:.6f} {(y0+y1)/2/H:.6f} {(x1-x0)/W:.6f} {(y1-y0)/H:.6f}')
        shutil.copy(im, f'{out}/images/train/{k}.jpg'); open(f'{out}/labels/train/{k}.txt', 'w').write('\\n'.join(rows) + '\\n'); n += 1; b += len(rows)
    print(f'DUT {split}: {n} images, {b} drone boxes'); return n
import shutil
DUT_N = {s: dut_to_yolo(s, f'dut_{s}') if DUT_OK.get(s) else 0 for s in DUT_IDS}"""

DUT_SCORE = """# Independent scorecard: DUT Anti-UAV TEST split (other cameras, other places, 35 drone types; never trained on).
# Recall by drone size, false alarms per image (boxes on no drone) and AP50 (what the DUT paper reports per detector).
import numpy as np
def ap50(dets, gts):
    allp, npos = [], sum(len(g) for g in gts)
    for d, g in zip(dets, gts):
        used = np.zeros(len(g), bool)
        for x0, y0, x1, y1, c in sorted(d, key=lambda r: -r[4]):
            best, bi = 0, -1
            for j, (a0, b0, a1, b1) in enumerate(g):
                iw = max(0, min(x1, a1) - max(x0, a0)); ih = max(0, min(y1, b1) - max(y0, b0)); inter = iw * ih
                u = (x1 - x0) * (y1 - y0) + (a1 - a0) * (b1 - b0) - inter; o = inter / u if u > 0 else 0
                if o > best: best, bi = o, j
            ok = best >= 0.5 and not used[bi]
            if ok: used[bi] = True
            allp.append((c, ok))
    allp.sort(key=lambda r: -r[0]); tp = np.cumsum([o for _, o in allp]); fp = np.cumsum([not o for _, o in allp])
    rec = tp / max(npos, 1); prec = tp / np.maximum(tp + fp, 1)
    return float(sum(np.max(prec[rec >= t]) if (rec >= t).any() else 0 for t in np.linspace(0, 1, 101)) / 101)
if DUT_N.get('test'):
    ims = sorted(glob.glob('dut_test/images/train/*.jpg')); rows = []
    for name, m in [('v0.1', RFWrap(RF, RF_SIZE)), ('v7', RFWrap(V3, RF_SIZE))]:
        dets, gts, hit, fa, sizes = [], [], [], 0, []
        for im in ims:
            fr = cv2.imread(im); H, W = fr.shape[:2]
            g = [(float(a), float(b), float(c), float(d)) for a, b, c, d in
                 ([(x - w / 2) * W, (y - h / 2) * H, (x + w / 2) * W, (y + h / 2) * H] for _, x, y, w, h in
                  (map(float, l.split()) for l in open(im.replace('/images/', '/labels/')[:-4] + '.txt') if l.strip()))]
            d = m(fr, conf=0.05); dets.append([tuple(r) for r in d]); gts.append(g)
            dd = [r for r in d if r[4] >= 0.3]
            for a0, b0, a1, b1 in g:
                sizes.append(max(a1 - a0, b1 - b0))
                hit.append(any(a0 <= (r[0] + r[2]) / 2 <= a1 and b0 <= (r[1] + r[3]) / 2 <= b1 for r in dd))
            fa += sum(not any(a0 <= (r[0] + r[2]) / 2 <= a1 and b0 <= (r[1] + r[3]) / 2 <= b1 for a0, b0, a1, b1 in g) for r in dd)
        s, h = np.array(sizes), np.array(hit)
        row = {'detector': name, 'AP50': round(ap50(dets, gts), 3), 'recall @0.3': f'{100 * h.mean():.0f}%'}
        for lo, hi, lab in ((0, 16, 'tiny <16px'), (16, 32, 'small 16-32'), (32, 64, 'medium 32-64'), (64, 1e9, 'large >64')):
            k = (s >= lo) & (s < hi); row[lab] = f'{100 * h[k].mean():.0f}% ({k.sum()})' if k.any() else '—'
        row['false alarms / image'] = round(fa / len(ims), 3); rows.append(row)
    print(f'DUT Anti-UAV test: {len(ims)} images'); print(pd.DataFrame(rows).to_string(index=False))
    json.dump(rows, open('dut_test_score.json', 'w'), indent=1)
else:
    print('DUT test split not available — independent scorecard skipped')"""


def build_frontier(kag_nb, find):
    nb = build_v7(kag_nb, find); C = nb["cells"]
    def at(start): return next(i for i, c in enumerate(C) if src(c).startswith(start))
    C[0] = md(INTRO)
    s = at("# ---- settings ----")
    C[s] = code(src(C[s]).replace("N_TINY = 6000 ", "N_TINY = 9000 ").replace("EP_FT, EP_COCO = 3, 14", "EP_FT, EP_COCO = 4, 14")
                + "\nHAL_NEG_EVERY = 6            # heli/plane/bird negatives: every 6th frame (v7: 12) — helicopters still alerted 4/20")
    i = at("import os\nIN =")
    C[i] = code(src(C[i]).replace('V3 = find_file("det_rfdetr_v4.pth", "checkpoint_best_total.pth")    # the model we start from (v4)',
                                  'V3 = find_file("det_rfdetr_v7.pth")    # the model we start from (v7)'))
    h = at("# REAL negatives:")
    C[h] = code(src(C[h]).replace("if i % HAL_EVERY == 0: cv2.imwrite", "if i % (HAL_EVERY if c == 'bird' else HAL_NEG_EVERY) == 0: cv2.imwrite"))
    d = at("import subprocess")
    C.insert(d, code(DUT)); C.insert(d, md("## 4c · DUT Anti-UAV: train split → training, test split → independent scorecard (~5 min)"))
    d = at("import subprocess")
    C[d] = code(src(C[d]).replace("('hal_pos/images/train', 'hal_pos/labels/train')], 'coco/train')",
                                  "('hal_pos/images/train', 'hal_pos/labels/train')] + ([('dut_train/images/train', 'dut_train/labels/train')] if DUT_N.get('train') else []), 'coco/train')"))
    r = at("# Real-footage scorecard on the HELD-OUT clips")
    C.insert(r + 1, code(DUT_SCORE)); C.insert(r + 1, md("### Independent check — DUT Anti-UAV test split (never trained on)"))
    for c in C:
        c["source"] = (src(c).replace("det_rfdetr_v7", "det_rfdetr_v01").replace("'v7 @0.", "'v0.1 @0.").replace("('v4 @0.3', M4, 0.3)", "('v7 @0.3', M4, 0.3)")
                       .replace("v7 vs v4", "v0.1 vs v7").replace("('v7', RFWrap(RF", "('v0.1', RFWrap(RF").replace("('v4', RFWrap(V3", "('v7', RFWrap(V3")
                       .replace("Train RF-DETR v7 (from v4)", "Train RF-DETR v0.1 (from v7)").replace("fine-tuning from v3:", "fine-tuning from:"))
    # the DUT scorecard itself compares against v7 by name; restore what the blanket rename touched there
    k = at("# Independent scorecard: DUT"); C[k] = code(DUT_SCORE); C[0] = md(INTRO)
    i = at("import os\nIN ="); C[i] = code(src(C[i]).replace('find_file("det_rfdetr_v01.pth")', 'find_file("det_rfdetr_v7.pth")'))
    g = at("# REAL drones from the training clips"); C[g] = code(src(C[g]).replace("auto-labelled by v4", "auto-labelled by v7"))
    C[at("!mkdir -p models")] = code("!mkdir -p models\n!cp {RF} models/det_rfdetr_v01.pth\nprint('saved models/det_rfdetr_v01.pth — download it from the Output tab')")
    return nb


if __name__ == "__main__":
    import json, sys
    HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build_notebooks as B
    kag = json.load(open(B.KAG))
    out = os.path.join(HERE, "notebooks", "mainship_frontier_v01_kaggle.ipynb")
    json.dump(build_frontier(kag, B.find), open(out, "w"), indent=1); print(out)
