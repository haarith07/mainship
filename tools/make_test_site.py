"""Synthetic test site: 3 fixed cameras filming the same sky, with ground truth (the 'baseline' test-range scenario).
  python tools/make_test_site.py --out data/demo
Writes cam1.mp4 cam2.mp4 cam3.mp4, truth.json and a ready-to-run site.yaml. More scenarios: tools/scenarios.py --list"""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.scenarios import build

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="data/demo"); a = ap.parse_args()
    build("baseline", a.out)
