# mainship v0.1

Free, open-source camera software that spots small drones and tells them apart from birds and aircraft.
It **detects and alerts**; it does not take anything down. Built in public by Haarith.

![mainship spotting a drone and ignoring planes, birds and helicopters](docs/demo.gif)

**Why:** drones are now a front-line weapon in modern warfare, and the same cheap drones turn up over airports, prisons, power
sites and events. Cameras are cheap; the hard part is telling a drone from a bird or a plane fast enough to act.

## v0.1 results (honest)

Held-out real video: 94 clips from the public Halmstad drone dataset that the model never trained on.

| | drone clips caught | bird / plane / helicopter clips wrongly flagged |
|---|---|---|
| **v0.1 (full frame, default)** | **37 / 38 (97%)** | **6 / 56 (11%)** |

On 44 filmed scenes with no drone in them (streets, ports, car parks, 24 s each) it raised a false alert in 2, and drew a passing
false box in 22% of looks: expect some false alarms on busy scenes.

Still early: about 1 in 9 birds, planes or helicopters raises a false alarm, the test footage is one dataset at 640x512, and the
long-range mode is experimental. Details and every other mode: [The detector](#with-the-trained-models).

## Connect your cameras

The easy way, no git or Python needed ([with steps](https://mainship.co/get)):

```bash
curl -fsSL https://www.mainship.co/get.sh | sh        # Mac and Linux, in Terminal
irm https://www.mainship.co/get.ps1 | iex             # Windows, in PowerShell
```

The scripts are [`install/get.sh`](install/get.sh) and [`install/get.ps1`](install/get.ps1). They put everything in one folder, `mainship`, in your user folder, and add a desktop icon on Mac
and Windows. Or with git:

```bash
git clone --depth 1 https://github.com/haarith07/mainship && cd mainship
python3 start.py            # Windows: py start.py
```

The first run installs what it needs and downloads the model (allow 1-2 GB), then opens the console in your browser. Press
**Add camera**, then **Find cameras on this network**, or type the camera's address and login, or use the computer's webcam.
mainship tests the picture before it saves a camera, and starts watching it straight away. Remove one under **Cameras**.

- **Which cameras:** ones that offer an **RTSP** stream (most IP security cameras and recorders do) or are found by **ONVIF**, and webcams.
  On a Mac, allow Terminal under Privacy & Security, Local Network, if it asks or finds nothing.
  Battery cameras and ones that only work through their maker's cloud (Ring, Blink, Nest) usually can't be used.
- **Which login:** the camera's own, not your account with its maker. Some makes, such as Tapo, need a separate camera account made in their app first. It is stored in `.run/site.yaml` on your computer.
- **One camera is enough for an alert.** It takes 3-4 seconds when it is sure, about 10 when it is not, longer at under one or two looks a second. Direction, 3D position and checks against known
  aircraft need the camera's position (Calibrate).
- **Speed:** without a graphics card a camera gets a look every second or few, and more cameras share that. Fast fly-pasts can be missed.
- **History** keeps a picture and a short clip of every alert, on your computer, for 30 days. Answer "Was it a drone?" there at any time. Testing it at your site? Follow the
  [tester guide](docs/TESTER_GUIDE.md); the console's Test page checks the setup, times your test flights and makes a one-page report.
- **On your phone, anywhere (optional):** [mainship Cloud](https://mainship.co/cloud) sends alerts to your phone and warns you if the computer or a camera goes quiet. It's a paid extra and opens in January: [join the list](https://www.mainship.co/cloud#join). Paste
  its key under **Phone alerts**. Never your video or camera passwords: see `mainship/cloud.py`.
- The console answers this computer only and has no login. For a site with several people use `tools/setup_site.py` (logins with two-factor).

From the command line: `python -m mainship find-cameras` and `python -m mainship add-camera site.yaml --host 192.168.1.20 --user viewer`.
Tested so far with stand-in network cameras (H.264, H.265, logins, dropouts, freezes), **not yet across real makes**: got one? [Be the first on the list](docs/CAMERAS.md), working or not.

## Get the model

```bash
python tools/get_model.py      # downloads models/det_rfdetr_v01_final.pth (134 MB) and checks its SHA-256
```

Add `--cls` for the optional drone-type classifier. The files live on this repo's
[`weights` branch](https://github.com/haarith07/mainship/tree/weights); checksums are in `models/MANIFEST.sha256`,
and `python -m mainship check config/example_site.yaml` verifies them again.

## Licence and data

Code: Apache 2.0 (see `LICENSE`). The detector is RF-DETR (Apache 2.0). The released weights were trained on the Halmstad Drone
Detection Dataset (CC0), DUT Anti-UAV (Apache 2.0), a Roboflow Universe drone dataset (CC BY 4.0) and synthetic renders; sources,
licences and citations are in [DATA.md](DATA.md). Demo footage is public test footage from the Halmstad dataset.

**Use responsibly.** mainship only detects and alerts; it does not jam, take over or bring down anything, and it is not a
certified safety or defence product. You are responsible for using it lawfully where you are, including privacy, aviation and
export rules. Test it on your own cameras first, and never rely on it alone to protect people or property.

## How it works

Camera-based drone detection for fixed sites. Cameras in, an operator console out:
**is it a drone, what type, where is it, where did it come from** — and a person decides.

```
cameras ─► detector ─► tracker ─► behaviour ─┐
(RTSP/files)  (per camera, own thread)        ├─► fusion (2+ cameras → 3D) ─► alerts ─► console + audit log
cameras ─► detector ─► tracker ─► behaviour ─┘                        └─► launch zone
```

## Home Assistant

mainship appears in Home Assistant by itself, with a **Drone** sensor for each camera and the last picture. A drone can then turn on
a light, message your phone or start a recording. It uses the cameras you already have, over MQTT, on your own network.
Home Assistant OS on an Intel or AMD computer can run mainship itself: add `https://github.com/haarith07/mainship` under **Apps → Repositories** and press Install.
Or connect it from another computer in about a minute: [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md).

## Frigate

Already use [Frigate](https://frigate.video)? Bring its cameras in with one press each. Every drone goes on Frigate's timeline, with its own recording:
[docs/FRIGATE.md](docs/FRIGATE.md).

## Connect it to other systems

Every object becomes one JSON detection record ([schema](docs/detection.schema.json)), sent to whatever the site already
runs: **MQTT**, a **webhook**, a **JSON lines** file, **Cursor-on-Target** so drones show on **TAK** maps,
**Milestone XProtect** analytics events (an alarm on the right camera, box drawn on the video), an **ONVIF metadata
stream** per camera over RTSP (the analytics stream of ONVIF Profile M), or **SAPIENT**
(BSI Flex 335 v2.0, the UK MOD standard behind NATO's counter-drone interface) as a detect-only sensor node. Other software
can also read `GET /api/detections` or `WS /ws/detections` with a key. Setup and examples: [docs/INTEGRATION.md](docs/INTEGRATION.md).
A VMS can find mainship by itself as an ONVIF device (WS-Discovery, device, Media2, analytics and event services, read-only) and
raise its own alarm from mainship's alerts.

## Quick start (no trained model needed)

```bash
pip install -r requirements.txt
python tools/make_test_site.py --out data/demo     # 3 synthetic cameras, ~2 min to render
python -m mainship run data/demo/site.yaml          # open http://localhost:8000
python tools/evaluate_site.py data/demo             # score against ground truth
pip install pytest httpx2 && pytest -q             # about 120 tests, a minute or two
```

The demo site: a Shahed-type drone inbound at 180 km/h (no Remote ID), a recon quad hovering 500 m out (broadcasting Remote ID),
a bird circling close to one camera, and a light aircraft crossing at 450 m (broadcasting ADS-B).
Expected: **2 alerts (the drones) — quad "broadcasting, serial + pilot position", Shahed-type "SILENT"; the plane labelled
"Known aircraft LZ-PLV" with no alert; the bird rejected; nothing else alerts.**
Measured on this synthetic site: fused 3D position error ≈ 0–1 m (quad), 1–4 m (Shahed-type at 2–3.5 km), ~6 m (plane at 3 km).

## Virtual test range

`tools/scenarios.py` scripts flights (drones, birds, aircraft, Remote ID, ADS-B) and renders them as 3-camera video with
ground truth; `tools/test_range.py` runs the whole pipeline on each one and writes `data/range/report.md`.

| scenario | what it checks |
|---|---|
| `baseline` | Shahed-type inbound (silent), quad hovering (Remote ID), bird near a camera, light aircraft (ADS-B) |
| `swarm` | three quads from three bearings + a Shahed-type: separate tracks, separate launch bearings |
| `birds_only` | four birds close to the cameras + an aircraft: zero alerts |
| `busy_sky` | airliner + helicopter (ADS-B) + one silent fixed-wing recon: exactly one alert |
| `long_range` | Shahed-type from 5 km: range at first alert |
| `hard_weather` | baseline under drifting clouds, mast vibration and sensor noise: robustness of the motion detector |

All synthetic: it proves the logic (tracking, 3D fusion, launch zone, flight-data and Remote ID checks, alert rules), not
real-world accuracy.

## With the trained models

**Licensing:** the shipped detector is **RF-DETR** (nano–large sizes are Apache 2.0). Ultralytics YOLO is AGPL-3.0 — it would force
the whole product open-source (or a paid licence) the moment a customer runs it — so YOLO is kept for research comparisons only.
Train it with `notebooks/mainship_rfdetr_kaggle.ipynb` → `models/det_rfdetr.pth` → `detector: {kind: rfdetr, det: models/det_rfdetr.pth, size: medium}`
(`pip install rfdetr`). The scorecard in that notebook compares RF-DETR against the YOLO models on the same real test images.
The drone-type classifier is MobileNetV3 (BSD-3) trained in the same notebook and exported to ONNX (`models/cls_types.onnx` + `.json`), run with onnxruntime — no Ultralytics and no PyTorch needed at a site.

**v0.1 release (default): the trained detector on the whole frame.** `detector: {kind: rfdetr, det: models/det_rfdetr_v01_final.pth, conf: 0.3}`.
Get it with `python tools/get_model.py` (checked against `models/MANIFEST.sha256`). Honest numbers on held-out real video (94 Halmstad clips the model never trained on,
`notebooks/mainship_v01_final_real_check_kaggle.ipynb`):

| mode | drone clips caught | bird / plane / helicopter clips flagged |
|---|---|---|
| **full frame (default)** | **37/38 (97%)** | **6/56 (11%)**: 2/17 birds, 1/19 planes, 3/20 helicopters |
| hybrid (experimental long-range) | 37/38 | 19/56 (34%) |
| hybrid + type classifier veto | 23/38 | 16/56 |

**Limits of v0.1:** it detects and alerts; it does not take anything down. About 1 in 9 bird/plane/helicopter clips still
raises a false "drone". The real-video test is 640x512 visible-light footage from one dataset; larger site cameras are checked in
640 px tiles, which is not yet tested on real footage. The drone-type classifier is off by default: it scores 99% on real drone
crops but rejects real drones in video. Fixing hybrid false alarms and the classifier is v0.2.

**Hybrid detector (experimental long-range mode):** `detector: {kind: hybrid, det: models/det_rfdetr_v01_final.pth, conf: 0.2, spot_conf: 0.2}`. Two cheap
finders propose specks: the motion detector (moving specks, down to 1–2 px) and a dark-point finder (drones flying straight
at a camera barely move in the image, so motion loses them). Each speck gets a zoomed-in check by the trained detector, and
only confirmed specks can lead to an alert. It finds smaller, farther drones on the synthetic test range (6/6, 0 false alarms,
docs/test_range_scorecard_v01.md), but on real video it zoom-checks birds and planes too (19/56 flagged above; the Halmstad
camera also pans, which a fixed site camera does not). Compare: `python tools/test_range.py --hybrid models/det_rfdetr.pth`
→ `data/range/report_hybrid.md`; frame level: `python tools/detector_bench.py baseline --rfdetr models/det_rfdetr.pth --hybrid`.

**Tiny drones:** `notebooks/mainship_rfdetr_tiny_kaggle.ipynb` retrains the detector (v4) with far more far-away drones —
real drones cut from the dataset and shrunk to 4–32 px (`tools/tiny_paste.py`), the hybrid's zoomed view, and smaller
synthetic drones — and scores v4 vs v3 on real photos, held-out tiny drones and the zoomed view.

YOLO research notebooks:

Train with `notebooks/mainship_accuracy_v2.ipynb` (Colab) or `notebooks/mainship_accuracy_v2_kaggle.ipynb` (Kaggle, free ~30 GPU h/week).
`FAST = True` (default) fits a free session (~1.5 h on a T4). The Roboflow key goes in the platform's **Secrets**, never in the code. Put your own Roboflow workspace and project names where the notebooks say `YOUR_WORKSPACE` / `YOUR_PROJECT`.
Edit the Colab notebook only, then `python tools/build_notebooks.py` regenerates the Kaggle one. Then put `det_v2.pt` + `cls_v2.pt` in `models/`, `pip install ultralytics`,
then use `detector: {kind: yolo, ...}` — see `config/example_site.yaml`. Types (Shahed-type, FPV, quad…) only appear with
the classifier; the model-free motion detector can only say "unknown object".

## What's in here

| Module | Job |
|---|---|
| `mainship/geometry.py` | Pinhole camera: pixel ↔ ray, ray crossing, triangulation. World = metres, x east, y north, z up, site at 0,0 |
| `mainship/detect.py` | `TiledDetector` (tiles + merge + type classifier) with `RFDETRDetector` (shipped) / `YoloDetector` (research) backends, `MotionDetector` (model-free) and `HybridDetector` (motion finds, RF-DETR confirms) |
| `mainship/snug.py` | Fits the drawn box to the object: v0.1's own boxes on small drones are much too big. Drawing and reports only |
| `mainship/track.py` | Per-camera tracker + behaviour: hovering / straight / erratic / flapping, confirmation rules |
| `mainship/fusion.py` | Matches tracks across cameras (rays must cross, all pairs must agree), 3D position, speed, heading, launch zone |
| `mainship/alerts.py` | Opens alerts, auto-closes birds, keeps operator decisions. A person always decides |
| `mainship/store.py` | SQLite audit trail: alerts, decisions, events, every fused position |
| `mainship/engine.py` | One thread per camera + fusion loop (live), and `run_offline()` lockstep replay (tests/eval) |
| `mainship/server.py` | FastAPI: `/ws` live state, `/api/alerts`, `/api/alerts/{id}/decision`, camera JPEG/MJPEG |
| `mainship/web/index.html` | Operator console |
| `mainship/geo.py` | GPS ↔ site metres |
| `mainship/calibrate.py` | Solve camera aim / zoom / tilt from 1–4 clicked landmarks (Calibrate page) |
| `mainship/feeds.py` | Flight data (dump1090/readsb, OpenSky, replay) and Remote ID (HTTP/UDP/replay), matched to targets |
| `mainship/auth.py` | Logins: hashed passwords, signed sessions, roles viewer / operator / admin |
| `mainship/web/calibrate.html`, `login.html` | Calibration and sign-in pages |
| `tools/make_test_site.py` | Synthetic multi-camera site with ground truth (+ ADS-B and Remote ID replay files) |
| `tools/evaluate_site.py` | Whole-system score against ground truth |

**Fastest install (a site):** `python tools/setup_site.py --dir site --admin ops` writes `site/site.yaml` (fresh Remote ID key),
creates the first admin login with two-factor and runs the pre-flight check. Put the model files from the release in `models/`
(checked against `models/MANIFEST.sha256`), then `docker compose up -d` (or `python -m mainship run site/site.yaml --host 0.0.0.0`), sign in and press **Add camera**.
`GET /healthz` (no login) answers 503 if a camera has no signal, for Docker or any monitor.

## Setting up a real site
1. Fill in `config/example_site.yaml` (site GPS, cameras, feeds). 2. `python -m mainship adduser you --role admin --users config/users.yaml`.
3. `python -m mainship check config/my_site.yaml` — pre-flight: every camera opens and delivers frames at the expected size, models load, ADS-B reachable, Remote ID key changed, users/admin/2FA, TLS cert expiry, NTP sync. Exits 1 on any FAIL.
   `python -m mainship run config/my_site.yaml --host 0.0.0.0`, sign in. 4. **Calibrate** each camera: click 2–4 landmarks with known GPS,
check the error (aim for < 2 px ≈ < 1 m at 1 km), Apply. 5. Plug in an ADS-B receiver and a Remote ID receiver (anything that can POST JSON:
`{"serial": "...", "lat": .., "lon": .., "alt_geo": .., "operator_latitude": .., "operator_longitude": ..}` with header `x-mainship-key`). For a receiver that prints JSON lines over USB serial (ESP32 / OpenDroneID firmwares), UDP or a pipe, use the bridge: `python tools/rid_bridge.py --serial /dev/ttyUSB0 --url http://127.0.0.1:8000 --key <remote_id.key>`.


## Privacy
A site stores pictures and short clips of alerts (30 days unless you change it), every fused position and any Remote ID data, which can include a drone operator's position.
In the EU and UK that is personal data: whoever runs the site is the data controller and must have a lawful basis, tell
people where cameras are, and set a retention period. mainship's developers do not receive any of this data.

## Roles
**viewer** watches · **operator** confirms/dismisses alerts and calibrates · **admin** everything. Every decision and calibration is logged with the user's name.

## Rules that keep false alarms down
- A camera track must last **1.5 s** before it can alert; a single-camera (bearing-only) target needs **3 s** when the detector is sure (mean confidence 0.75, found in 80% of looks), otherwise **10 s**.
- Bird check: wing-beat wobble of the blob's area, judged by the camera with the **largest** view, only when the object is ≥ 10 px and has ≥ 30 samples. Needs **~2 s of consistent evidence** to auto-close an alert.
- Ghost targets (rays from different objects that happen to cross) are suppressed by requiring **every pair** of cameras in a group to agree, preferring 3-camera agreement. A target that would have to move faster than 120 m/s is split into a new one.
- A fused target must exist for 1 s before it can alert; an object big enough to show wing-beats waits for the bird check first. Below about 7.5 frames/s that check can't run: there, an alert needs 5+ looks, a hit in most frames and 0.5+ mean confidence instead, and the console says so.
- **Known aircraft** (flight-data match within 300 m / 200 m vertical, or 1° for single-camera bearings) never alert, and close any alert already open.
- **Remote ID**: match within 60 m. A confirmed drone with no broadcast for 5 s (while the receiver is working) is flagged **SILENT**.

## Known limits (v0.1)
- Real-video testing so far is one public dataset (Halmstad, 640x512 visible light). The rest of the pipeline (tracking, 3D fusion, launch zone) is tested on **synthetic** footage only. Real sites bring wind-blown trees, insects, compression, rain.
- `MotionDetector` needs a fixed camera and fails against moving backgrounds (trees, water). Use the trained detector there.
- Bird check is weak below ~10 px — the trained classifier's `not_drone` class does that job properly.
- Camera positions/angles must be measured (or calibrated) accurately: 1° of error ≈ 17 m at 1 km.
- File sources are played in real time; if the machine is too slow, frames are dropped to keep cameras in sync.
- Launch zones use per-type priors (`mainship/priors.py`) and assume the drone flew straight before we saw it.
- Logins: salted PBKDF2 passwords, optional authenticator-app 2FA (`adduser --totp`), lock-out after 5 failed attempts per IP or username (10 min), HTTPS with `run --cert c.pem --key k.pem`. Still keep it on a closed network or VPN: it has not had a security review.
- Remote ID / ADS-B can be spoofed. They label and prioritise; they never hide a camera detection from the operator on their own (a matched aircraft is shown, just not alerted).
