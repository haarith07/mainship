# mainship core — what's in here

| File | What it does | Status |
|---|---|---|
| `trackfeat.py` | Track analysis: type vote, speed, heading, straightness, flap score → motion pattern; 8-frame confirmation rule | Tested on synthetic tracks |
| `track.py` | Runs a YOLO model + ByteTrack on a video → annotated video + tracks JSON + alert lines | Run it in Colab (needs ultralytics) |
| `origin.py` | Launch-zone estimator: triangulates angle-only camera bearings, fits the track, runs it backwards with per-type range priors → wedge-shaped launch zone | Tested in simulation |
| `eval_origin.py` | Scores the estimator over 200 simulated flights per type → `origin_results.json` | |
| `fig_origin.py` | Example maps → `origin_examples.png` | |
| `scenario.py` + `console_template.html` | Builds a simulated incident and the mainship console that replays it → `console.html` | |

Run: `python eval_origin.py` · `python fig_origin.py` · `python scenario.py && python -c "open('console.html','w').write(open('console_template.html').read().replace('__SCENARIO__',open('scenario.json').read()))"`

## Simulation assumptions (be honest about these)
- 5 cameras (site + 4 on a 1.5 km ring), perfect calibration and time sync, 0.15° angle noise, 10% dropped frames.
- Each camera already knows which blob is which drone (no association errors).
- Type ranges/speeds/launch distances are priors I set — tune with real data.
Real-world numbers will be worse. The value is the method + the honest failure mode: **a drone that turned before we saw it breaks back-projection.**

## Outer sensor rings vs the dog-leg problem (`outer.py`, 150 flights per type per layout)
| Layout | Shahed-type in zone | …of drones that turned | Orlan-type in zone | …that turned |
|---|---|---|---|---|
| Site only (5 cams) | 76% | 35% | 83% | 69% |
| + 8 posts at 6 km | 74% | 26% | 85% | 70% |
| + 8 at 6 km + 12 at 14 km | 86% | 53% | 89% | 80% |
Posts close in don't help: the turns happen further out. Depth helps. Sample is small (±~4%).
