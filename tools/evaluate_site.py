"""Score the whole system on a synthetic site against ground truth.
  python tools/evaluate_site.py data/demo"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.engine import run_offline

def main(d):
    truth = json.load(open(f"{d}/truth.json", encoding="utf-8"))["truth"]
    fuser, am, analyses, store = run_offline(f"{d}/site.yaml")
    T = {k: np.array(v) for k, v in truth.items()}
    print(f"{'target':8s} {'cams':12s} {'pts':>4s} {'to truth':10s} {'median err':>10s} {'verdict':28s} alert")
    for tg in fuser.targets.values():
        if not tg.hist: continue
        pts = np.array([[t, *p] for t, p in tg.hist])
        best, errs = None, None
        for k, arr in T.items():
            e = [np.linalg.norm(arr[np.argmin(abs(arr[:, 0] - r[0])), 1:] - r[1:]) for r in pts]
            if errs is None or np.median(e) < np.median(errs): best, errs = k, e
        if len(pts) < 10: continue
        v = getattr(tg, "verdict", {}); aid = am.by_target.get(tg.id)
        print(f"#{tg.id:<7d} {','.join(sorted({k[0] for k in tg.members})):12s} {len(pts):4d} {best:10s} {np.median(errs):8.1f} m  "
              f"{(v.get('pattern','') + (' REJECTED' if v.get('rejected') else '')):28s} {'#'+str(aid) if aid else '—'}")
    al = store.q("SELECT id,target_id,label,status FROM alerts")
    print(f"\nalerts raised: {len(al)} ", al)

if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "data/demo")
