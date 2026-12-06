"""Keeps the Colab and Kaggle training notebooks in sync.
Edit notebooks/mainship_accuracy_v2.ipynb (the Colab one), then run:  python tools/build_notebooks.py
It (re)applies the shared settings cell and writes notebooks/mainship_accuracy_v2_kaggle.ipynb."""
import copy, json, os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(HERE, "notebooks", "mainship_accuracy_v2.ipynb")
KAG = os.path.join(HERE, "notebooks", "mainship_accuracy_v2_kaggle.ipynb")
RFD = os.path.join(HERE, "notebooks", "mainship_rfdetr_kaggle.ipynb")
TINY = os.path.join(HERE, "notebooks", "mainship_rfdetr_tiny_kaggle.ipynb")
V5 = os.path.join(HERE, "notebooks", "mainship_rfdetr_v5_kaggle.ipynb")
ROBOFLOW = dict(workspace="YOUR_WORKSPACE", project="YOUR_PROJECT", version=2)   # not secret; the API key is
# Which dataset class names are drones. Checked in Roboflow (Dec 2026): '0' = drones (6,409 boxes), '1' = birds (7,387),
# 'drone' = drones (86), 'not drone' = negatives (381). Everything not listed becomes a hard negative (image kept, no box).
DRONE_CLASSES = ["0", "drone", "drones", "uav"]

REMAP = """# Remap: the dataset's drone classes → 0 'drone'. Everything else (birds, 'not drone', planes…) is dropped
# from the labels but the IMAGE is kept — those become free hard negatives.
import yaml, glob, shutil
DRONE_CLASSES = %r     # see tools/build_notebooks.py: checked against the Roboflow class list
names = yaml.safe_load(open(f'{REAL}/data.yaml'))['names']
names = names if isinstance(names, list) else [names[k] for k in sorted(names)]
keep = {i for i, n in enumerate(names) if str(n).strip().lower() in DRONE_CLASSES}
print('classes:', names, '→ kept as drone:', [names[i] for i in keep])
assert keep, 'no drone class matched — update DRONE_CLASSES'
counts, boxes = {}, {}
for split, out in (('train', 'train'), ('valid', 'val'), ('test', 'test')):
    os.makedirs(f'real/images/{out}', exist_ok=True); os.makedirs(f'real/labels/{out}', exist_ok=True); n = b = 0
    for im in glob.glob(f'{REAL}/{split}/images/*'):
        base = os.path.splitext(os.path.basename(im))[0]; shutil.copy(im, f'real/images/{out}/')
        lab = f'{REAL}/{split}/labels/{base}.txt'
        rows = [l.split() for l in open(lab)] if os.path.exists(lab) else []
        with open(f'real/labels/{out}/{base}.txt', 'w') as f:
            for r in rows:
                if r and int(r[0]) in keep: f.write('0 ' + ' '.join(r[1:5]) + '\\n'); b += 1
        n += 1
    counts[out] = n; boxes[out] = b
print('images:', counts, ' drone boxes:', boxes)
# Guard: a wrong class map silently trains on almost no drones (it happened once). Fail loudly instead.
assert boxes['train'] > 0.3 * counts['train'], f"only {boxes['train']} drone boxes in {counts['train']} train images — check DRONE_CLASSES"
assert boxes['test'] > 0, 'no drone boxes in the test split — the scorecard would be empty'""" % DRONE_CLASSES

md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s}
code = lambda s: {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s}
src = lambda c: "".join(c["source"])

SETTINGS = '''# ---- settings ----
FAST = True   # True ≈ 1.5 h on a free T4 (fits a free session). False ≈ 3 h, a little more accurate.
N_SYN  = 750 if FAST else 1500    # synthetic tiles per worker (4 workers)
EP_DET = 30  if FAST else 60      # detector training passes
EP_CLS = 20  if FAST else 30      # type-classifier passes
EP_HN  = 8   if FAST else 15      # hard-negative fine-tune passes
print("FAST" if FAST else "FULL", dict(N_SYN=N_SYN, EP_DET=EP_DET, EP_CLS=EP_CLS, EP_HN=EP_HN))'''

def find(cells, start):
    return next(i for i, c in enumerate(cells) if src(c).lstrip().startswith(start))

def colab(nb):
    C = nb["cells"]
    if not any(src(c).startswith("# ---- settings ----") for c in C):
        C.insert(find(C, "!nvidia-smi") + 1, code(SETTINGS))
    else:
        C[find(C, "# ---- settings ----")] = code(SETTINGS)
    i = find(C, "## 3 · Your real dataset")
    C[i] = md("## 3 · Your real dataset\n**Option A (Roboflow, recommended):** click the 🔑 **Secrets** icon on the left → add `ROBOFLOW_API_KEY` = your key → turn on *Notebook access*. "
              "The key never goes in the code.\n\n**Option B:** put the exported zip at `mainship_data/dataset.zip` in Drive and run the second cell instead.")
    C[i + 1] = code(f'''# OPTION A — Roboflow, key from Colab Secrets
from roboflow import Roboflow
from google.colab import userdata
rf = Roboflow(api_key=userdata.get("ROBOFLOW_API_KEY"))
dataset = rf.workspace("{ROBOFLOW['workspace']}").project("{ROBOFLOW['project']}").version({ROBOFLOW['version']}).download("yolov11")
REAL = dataset.location''')
    C[find(C, "# Remap")] = code(REMAP)
    for c in C:
        s = src(c)
        s = s.replace("'--n', '1500'", "'--n', str(N_SYN)")
        s = s.replace("epochs=60, batch=16, name='det_v2', patience=20", "epochs=EP_DET, batch=16, name='det_v2', patience=10 if FAST else 20")
        s = s.replace("imgsz=96, epochs=30, batch=128", "imgsz=96, epochs=EP_CLS, batch=128")
        s = s.replace("imgsz=640, epochs=15, batch=16, name='det_v2_hn'", "imgsz=640, epochs=EP_HN, batch=16, name='det_v2_hn'")
        if s.startswith("VIDEO = ") and "os.path.exists(VIDEO)" not in s:
            s = s.replace("!python pipeline.py", "import os\nif not os.path.exists(VIDEO): print('upload', VIDEO, 'first (folder icon, left)')\n!python pipeline.py")
        c["source"] = s
    return nb

KAGGLE_INTRO = """# mainship · accuracy v2 — **Kaggle** version
Same notebook as the Colab one, adapted for Kaggle's free GPUs (~30 h/week).

**One-time setup (right-hand panel → Settings):**
1. **Accelerator:** GPU T4 ×2 (or P100). Needs a phone-verified Kaggle account.
2. **Internet:** On.
3. **Add-ons → Secrets:** add `ROBOFLOW_API_KEY` = your Roboflow key, tick it for this notebook.
4. **Add Input → Upload:** a dataset called `mainship-models` containing your Round 2 `best.pt`
   (optional: `mainship-backgrounds` with drone-free photos, `mainship-negatives` with drone-free videos).

Then **Run All**. Results land in the Output tab (`models/det_v2.pt`, `models/cls_v2.pt`)."""

def kaggle(colab_nb):
    nb = copy.deepcopy(colab_nb); C = nb["cells"]
    C[0] = md(KAGGLE_INTRO + "\n\n---\n" + src(C[0]).split("\n", 1)[1])
    i = find(C, "## 2 · Drive"); C[i] = md("## 2 · Inputs: your old model, backgrounds, drone-free footage\nFound automatically under `/kaggle/input` (see setup above).")
    C[i + 1] = code('''import os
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
OLD = find_file("best.pt"); BG = find_dir("background"); NEG = find_dir("negative")
for p in (OLD, BG, NEG): print(("✓ " if os.path.exists(p) else "✗ ") + p)''')
    i = find(C, "## 3 · Your real dataset")
    C[i] = md("## 3 · Your real dataset\n**Option A:** Roboflow with the `ROBOFLOW_API_KEY` secret (setup step 3).\n\n**Option B:** upload the exported zip as an input dataset and run the second cell instead.")
    C[i + 1] = code(f'''# OPTION A — Roboflow, key from Kaggle Secrets
from roboflow import Roboflow
from kaggle_secrets import UserSecretsClient
rf = Roboflow(api_key=UserSecretsClient().get_secret("ROBOFLOW_API_KEY"))
dataset = rf.workspace("{ROBOFLOW['workspace']}").project("{ROBOFLOW['project']}").version({ROBOFLOW['version']}).download("yolov11")
REAL = dataset.location''')
    C[i + 2] = code('''# OPTION B — exported zip uploaded as an input dataset
# import glob; z = glob.glob("/kaggle/input/**/*.zip", recursive=True)[0]
# !unzip -q -o "{z}" -d real_raw
# REAL = "real_raw"''')
    for c in C:
        s = src(c)
        s = s.replace("path: /content", "path: {os.getcwd()}")
        if s.startswith("VIDEO = "):
            s = s.replace("VIDEO = 'mixkit-drone-view-over-trees-613-hd-ready.mp4'",
                          "VIDEO = find_file('mixkit-drone-view-over-trees-613-hd-ready.mp4')   # upload it as an input dataset")
        if "/content/drive/MyDrive/mainship_models" in s:
            s = ("!mkdir -p models\n!cp {DET} models/det_v2.pt\n!cp {CLS} models/cls_v2.pt\n"
                 "print('saved models/det_v2.pt + models/cls_v2.pt — download them from the Output tab')")
        c["source"] = s
    for c in C:
        if c["cell_type"] == "markdown":
            c["source"] = src(c).replace("folder icon (left)", "Add Input → Upload (right panel)").replace("Runtime → **T4 GPU**", "Settings → **GPU T4 ×2**")
    nb["metadata"] = {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                      "kaggle": {"accelerator": "nvidiaTeslaT4", "isInternetEnabled": True, "isGpuEnabled": True}}
    return nb

if __name__ == "__main__":
    nb = colab(json.load(open(SRC)))
    json.dump(nb, open(SRC, "w"), indent=1)
    kag = kaggle(nb)
    json.dump(kag, open(KAG, "w"), indent=1)
    import sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from rfdetr_notebook import build, build_tiny, build_v5
    json.dump(build(kag, find), open(RFD, "w"), indent=1)
    json.dump(build_tiny(kag, find), open(TINY, "w"), indent=1)
    json.dump(build_v5(kag, find), open(V5, "w"), indent=1)
    from v6_notebook import build_v6, build_v7
    json.dump(build_v7(kag, find), open(os.path.join(os.path.dirname(V5), "mainship_rfdetr_v7_kaggle.ipynb"), "w"), indent=1)
    json.dump(build_v6(kag, find), open(os.path.join(os.path.dirname(V5), "mainship_rfdetr_v6_kaggle.ipynb"), "w"), indent=1)
    from real_footage_notebook import build as build_real
    build_real()
    from real_footage_notebook import build_release; build_release()
    from gpu_bench_notebook import build as build_bench
    from frontier_notebook import build_frontier
    json.dump(build_frontier(kag, find), open(os.path.join(os.path.dirname(V5), "mainship_frontier_v01_kaggle.ipynb"), "w"), indent=1)
    from final_notebook import build_final
    json.dump(build_final(kag, find), open(os.path.join(os.path.dirname(V5), "mainship_v01_final_kaggle.ipynb"), "w"), indent=1)
    build_bench()
    print("updated", SRC, "and wrote", KAG, "and", RFD)
