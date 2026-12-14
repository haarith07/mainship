---
title: mainship v0.1 drone detector
emoji: 🛰️
colorFrom: blue
colorTo: gray
sdk: gradio
sdk_version: 6.33.0
app_file: app.py
pinned: false
license: apache-2.0
short_description: Open-source, detect-only drone detection (RF-DETR)
---

# mainship v0.1 · drone detector demo

Upload a photo or a short clip and see what the released **mainship v0.1** detector finds. Code, docs and the full
system (multi-camera fusion, alerts, TAK / VMS / SAPIENT outputs): https://github.com/haarith07/mainship

## Model

- **Architecture:** RF-DETR Medium (Apache 2.0), fine-tuned to one class, `drone`.
- **Weights:** `det_rfdetr_v01_final.pth`, downloaded from the repo's `weights` branch and checked against
  SHA-256 `bb3e6dca…69f04b5` (`models/MANIFEST.sha256`).
- **Training data:** public drone datasets including the Halmstad Drone Dataset (CC0) and synthetic tiles; birds,
  aircraft and helicopters as negatives. Held-out Halmstad clips were never trained on.

## Limits, plainly

- On small, distant drones the **boxes are often much larger than the drone**. The drone is usually inside the box,
  but the box is not a tight outline. A tighter-box version is in progress.
- It can mistake **birds, aircraft and helicopters** for drones. The full mainship system adds tracking, a type
  classifier, flight-data and Remote ID cross-checks to cut these down; this demo is the raw detector only.
- One frame at a time, on CPU: clips are checked for their first 10 seconds, every 3rd frame.
- **Detect-only.** It finds and reports. A person decides what an object is and what, if anything, to do.

## Run it yourself

```bash
pip install -r requirements.txt gradio
python app.py
```
