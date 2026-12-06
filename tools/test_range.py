"""Run the full mainship pipeline on every test-range scenario and score it against ground truth.
    python tools/test_range.py                    # all scenarios (builds any missing videos, ~2 min each)
    python tools/test_range.py swarm busy_sky     # some
    python tools/test_range.py --rebuild          # re-render videos
Writes data/range/report.md + report.json. SYNTHETIC: rendered sky and drones, not real footage."""
import argparse, json, math, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mainship.engine import run_offline
from tools.scenarios import SCENARIOS, build

ROOT = "data/range"
RAY_TOL = 2.0               # degrees: a single-camera target's ray must point this close to a true object
BEARING_TOL = 10.0          # degrees: launch-zone bearing must point within this of the true approach

def ang(a, b): return abs((a - b + 180) % 360 - 180)

def score(d, site="site.yaml"):
    meta = json.load(open(f"{d}/truth.json")); objs = meta["objects"]; checks = meta.get("checks", {})
    T = {k: np.array(v) for k, v in meta["truth"].items()}
    t0 = time.time(); fuser, am, _, store = run_offline(f"{d}/{site}"); secs = time.time() - t0
    match, errs = {}, {}                                      # target id -> object name
    for tg in fuser.targets.values():
        if len(tg.hist) < 10: continue
        pts = np.array([[t, *p] for t, p in tg.hist]); best = None
        for k, arr in T.items():
            e = np.median([np.linalg.norm(arr[np.argmin(abs(arr[:, 0] - r[0])), 1:] - r[1:]) for r in pts])
            rng = np.median(np.linalg.norm(arr[:, 1:3], axis=1))
            if e < max(15.0, 0.02 * rng) and (best is None or e < best[1]): best = (k, e)
        if best: match[tg.id] = best[0]; errs.setdefault(best[0], []).append(best[1])
    ray_only = set()
    # single-camera (bearing-only) targets have no 3D path: match them by their last ray instead (within RAY_TOL)
    for tg in fuser.targets.values():
        if tg.id in match or not getattr(tg, "rays", None): continue
        best = None
        for kk, r in tg.rays.items():
            c = np.asarray(tg.ray_from[kk], float)
            for k, arr in T.items():
                p = arr[np.argmin(abs(arr[:, 0] - tg.last_t)), 1:] - c
                a = float(np.degrees(np.arccos(np.clip(np.dot(r, p) / (np.linalg.norm(r) * np.linalg.norm(p)), -1, 1))))
                if a <= RAY_TOL and (best is None or a < best[1]): best = (k, a)
        if best: match[tg.id] = best[0]; ray_only.add(tg.id)
    alerts = store.q("SELECT id, target_id, status, opened_t FROM alerts")
    by_obj = {}
    for a in alerts: by_obj.setdefault(match.get(a["target_id"]), []).append(a)
    rows, ok = [], True
    for name, o in objs.items():
        tids = [tid for tid, n in match.items() if n == name]; tgs = [fuser.targets[i] for i in tids]
        r = dict(object=name, kind=o["kind"], role=o["role"], tracked=bool(tids), fragments=len([i for i in tids if i not in ray_only]),
                 err_m=round(float(min(errs[name])), 1) if name in errs else None)
        al = by_obj.get(name, [])
        if o["role"] == "drone":
            r["alerted"] = any(a["status"] == "open" for a in al)
            if al:
                ta = min(a["opened_t"] for a in al); arr = T[name]; p = arr[np.argmin(abs(arr[:, 0] - ta)), 1:]
                r["first_alert_s"] = round(ta, 1); r["range_at_alert_m"] = round(float(np.linalg.norm(p[:2])))
            want = "broadcasting" if o["rid"] else "silent"
            # a drone tracked in several pieces: report the most settled answer (a short early piece stays "checking")
            # (Remote ID is matched in 3D: judge it on pieces placed in 3D, not on single-camera pieces matched by ray)
            states = [t.rid_state for t in tgs if getattr(t, "rid_state", None) and t.id not in ray_only]
            r["remote_id"] = next((st for st in ("broadcasting", "silent", "checking") if st in states), None); r["rid_ok"] = r["remote_id"] == want
            if name in checks.get("launch_bearing", {}):
                lz = next((z for z in (t.launch_zone(o["kind"]) for t in tgs) if z), None)
                r["launch_bearing_err"] = round(ang(lz["bearing"], checks["launch_bearing"][name]), 1) if lz else None
            r["pass"] = bool(r["alerted"] and r["rid_ok"] and (r.get("launch_bearing_err", 0) is not None) and (r.get("launch_bearing_err") or 0) <= BEARING_TOL)
        elif o["role"] == "aircraft":
            cs = next((t.aircraft.get("callsign") for t in tgs if getattr(t, "aircraft", None)), None)
            r["labelled"] = cs; r["alerted"] = bool(al); r["pass"] = (not al) and (cs is not None or not tids)
        else:
            r["alerted"] = any(a["status"] == "open" for a in al); r["pass"] = not r["alerted"]
        ok &= r["pass"]; rows.append(r)
    # every alert an operator would have seen on nothing real counts, however it ended (lost / auto-rejected too).
    # (Until 3 Dec 2026 only alerts still open at the end counted, and single-camera alerts could never be matched.)
    false_alarms = len(by_obj.get(None, []))
    # an alert folded into an earlier one by its Remote ID serial (alerts.RID_MERGE_S) is listed apart: the operator
    # saw it for the moment between opening and the serial match, then one alert again.
    merged = sum(1 for v in by_obj.values() for a in v if a["status"] == "merged")
    dup_alerts = sum(max(0, len([a for a in v if a["status"] != "merged"]) - 1) for k, v in by_obj.items() if k is not None)
    ok &= false_alarms == 0
    return dict(scenario=meta["scenario"], about=meta["about"], passed=bool(ok), false_alarms=false_alarms, extra_alerts=dup_alerts, merged_alerts=merged, run_s=round(secs, 1), objects=rows,
                alerts=[dict(id=a["id"], object=match.get(a["target_id"]), status=a["status"], opened_t=a["opened_t"]) for a in alerts],
                events=[dict(t=e["t"], kind=e["kind"], alert=e["alert_id"], data=e["data"]) for e in store.q("SELECT t, kind, alert_id, data FROM events") if e["kind"].startswith("alert")])

def report(results, det="motion detector"):
    L = ["# mainship test range — scorecard", "", f"_{time.strftime('%Y-%m-%d %H:%M', time.gmtime())} UTC · SYNTHETIC scenarios (rendered sky and drones), {det}, 3 cameras. Not real footage._", "",
         f"**{sum(r['passed'] for r in results)}/{len(results)} scenarios pass.**", ""]
    for r in results:
        L += [f"## {'✅' if r['passed'] else '❌'} {r['scenario']}", r["about"], "",
              "| object | role | tracked | 3D err | alert | first alert | range at alert | Remote ID | launch bearing err | pass |", "|---|---|---|---|---|---|---|---|---|---|"]
        for o in r["objects"]:
            f = lambda k, u="": "—" if o.get(k) is None else f"{o[k]}{u}"
            alert = ("yes" if o.get("alerted") else "no")
            rid = o.get("remote_id") or ("—" if o["role"] != "drone" else "none")
            if o["role"] == "aircraft": rid = f"ADS-B: {o.get('labelled') or 'not labelled'}"
            L.append(f"| {o['object']} | {o['role']} | {'yes' if o['tracked'] else 'no'}{' ×' + str(o['fragments']) if o['fragments'] > 1 else ''} | {f('err_m', ' m')} | {alert} | "
                     f"{f('first_alert_s', ' s')} | {f('range_at_alert_m', ' m')} | {rid} | {f('launch_bearing_err', '°')} | {'✅' if o['pass'] else '❌'} |")
        L += ["", f"False alarms (alerts on nothing real, shown at any time): **{r['false_alarms']}** · extra alerts for an already-alerted object: {r.get('extra_alerts', 0)}" + (f" (+{r['merged_alerts']} folded into the first once the same Remote ID serial matched)" if r.get('merged_alerts') else ""), ""]
    return "\n".join(L)

def _repeatable():
    """Same input, same result: Python randomises set ordering per run (via string hashing), which changes the order
    cross-camera pairs are tried in fusion; on the borderline hard_weather scenario that flipped pass/fail between runs."""
    if os.environ.get("PYTHONHASHSEED") != "0":
        os.environ["PYTHONHASHSEED"] = "0"; os.execv(sys.executable, [sys.executable] + sys.argv)
    try:
        import torch; torch.manual_seed(0); torch.set_num_threads(max(1, os.cpu_count() or 1))
    except Exception: pass

def main():
    _repeatable()
    ap = argparse.ArgumentParser(); ap.add_argument("names", nargs="*"); ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--hybrid", default=None, help="trained detector weights: run the hybrid detector (motion finds, RF-DETR confirms)")
    ap.add_argument("--conf", type=float, default=None, help="hybrid: confidence for the zoomed checks (conf and spot_conf)")
    ap.add_argument("--cls", default=None, help="type classifier (.onnx) for the hybrid detector")
    ap.add_argument("--out", default=None, help="report name (default report)")
    a = ap.parse_args(); names = a.names or list(SCENARIOS); results = []
    for n in names:
        d = f"{ROOT}/{n}"
        if a.rebuild or not os.path.exists(f"{d}/site.yaml"): print(f"rendering {n}…"); build(n, d, verbose=False)
        site = "site.yaml"
        if a.hybrid:
            import yaml
            cfg = yaml.safe_load(open(f"{d}/site.yaml")); mo = cfg["detector"]
            cfg["detector"] = dict(kind="hybrid", det=a.hybrid, **{k: mo[k] for k in ("min_area", "max_area", "warmup", "thresh") if k in mo})
            if a.cls: cfg["detector"]["cls"] = a.cls
            if a.conf is not None: cfg["detector"].update(conf=a.conf, spot_conf=a.conf)
            site = "site_hybrid.yaml"; yaml.safe_dump(cfg, open(f"{d}/{site}", "w"), sort_keys=False)
        print(f"running {n}…"); results.append(score(d, site)); print("  passed" if results[-1]["passed"] else "  FAILED")
    os.makedirs(ROOT, exist_ok=True)
    name = a.out or ("report_hybrid" if a.hybrid else "report")
    md = report(results, "hybrid detector (motion finds, RF-DETR confirms)" if a.hybrid else "motion detector")
    open(f"{ROOT}/{name}.md", "w").write(md); json.dump(results, open(f"{ROOT}/{name}.json", "w"), indent=1)
    print("\n" + md)
    return 0 if all(r["passed"] for r in results) else 1

if __name__ == "__main__": sys.exit(main())
