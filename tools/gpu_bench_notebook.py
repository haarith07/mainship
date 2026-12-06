"""Builds notebooks/mainship_gpu_batch_bench_kaggle.ipynb (called by build_notebooks.py).
Measures on a real GPU what tools/bench_batch.py measures: the shared detector with 1-12 cameras, each camera
calling it directly vs all cameras sharing one forward pass (detect.BatchedPredict). ~10 min on a T4."""
import json, os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s}
code = lambda s: {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s}

def build():
    det_src = open(os.path.join(HERE, "mainship", "detect.py")).read()
    bench = open(os.path.join(HERE, "tools", "bench_batch.py")).read()
    bench = bench.replace("from mainship.detect import", "from detect import").replace(
        "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))", "sys.path.insert(0, '.')")
    C = [md("# mainship · GPU batching benchmark (Kaggle)\nHow many cameras one T4 can check per second, with and without "
            "cross-camera batching. **Setup:** GPU T4, Internet On, Add Input: the v4 run (notebook2587f28485). Save & Run All (~10 min)."),
         code("!pip -q install 'rfdetr' 2>&1 | tail -1\n!nvidia-smi --query-gpu=name,memory.total --format=csv"),
         code("open('detect.py', 'w').write(%r)\nopen('bench_batch.py', 'w').write(%r)\nprint('ok')" % (det_src, bench)),
         code("import glob\nW = (sorted(glob.glob('/kaggle/input/**/det_rfdetr_v4.pth', recursive=True)) or "
              "sorted(glob.glob('/kaggle/input/**/checkpoint_best_total.pth', recursive=True)))[0]\nprint(W)"),
         code("!python bench_batch.py {W} --cams 1 4 8 12 --frames 25 2>&1 | grep -v -i warn | tee bench.txt")]
    nb = {"cells": C, "nbformat": 4, "nbformat_minor": 5,
          "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                       "kaggle": {"accelerator": "nvidiaTeslaT4", "isInternetEnabled": True, "isGpuEnabled": True}}}
    out = os.path.join(HERE, "notebooks", "mainship_gpu_batch_bench_kaggle.ipynb")
    json.dump(nb, open(out, "w"), indent=1); return out

if __name__ == "__main__": print(build())
