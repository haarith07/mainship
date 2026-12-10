# Data sources and licences

The released model weights (`det_rfdetr_v01_final.pth` and the optional drone-type classifier) were trained and tested on the
datasets below. All of them allow commercial use. CC BY 4.0 requires attribution, which this file provides.

| Dataset | Used for | Licence | Source |
|---|---|---|---|
| Halmstad Drone Detection Dataset (Svanström et al.) | training (most clips) and the held-out real-video test (94 clips) | CC0 1.0 (public domain) | [GitHub](https://github.com/DroneDetectionThesis/Drone-detection-dataset), [Zenodo DOI 10.5281/zenodo.5500576](https://doi.org/10.5281/zenodo.5500576) |
| DUT Anti-UAV (Zhao et al., 2022) | extra training images (train split) and an independent scorecard (test split) | Apache 2.0 (per its repository) | [GitHub](https://github.com/wangdongdut/DUT-Anti-UAV) |
| "drone detection" by dronenotdrone on Roboflow Universe (6,999 images) | training images | CC BY 4.0 | [Roboflow Universe](https://universe.roboflow.com/dronenotdrone/drone-detection-pq8sj) |
| Synthetic renders made by `tools/make_test_site.py` and `tools/scenarios.py` | training and the virtual test range | Apache 2.0 (this repo) | this repo |

The demo clips in `docs/` and in mainship's social posts are from the Halmstad dataset (CC0). They are public test footage,
not footage from a mainship installation.

## Citations

- Svanström F, Alonso-Fernandez F and Englund C. (2021). *A Dataset for Multi-Sensor Drone Detection*. Data in Brief.
- Svanström F, Englund C and Alonso-Fernandez F. (2020). *Real-Time Drone Detection and Tracking With Visible, Thermal and Acoustic Sensors*. ICPR 2020.
- Zhao J, Zhang J, Li D and Wang D. (2022). *Vision-based Anti-UAV Detection and Tracking*. IEEE Transactions on Intelligent Transportation Systems. arXiv:2205.10851.
- dronenotdrone. (2024). *drone detection Dataset*. Roboflow Universe. https://universe.roboflow.com/dronenotdrone/drone-detection-pq8sj (CC BY 4.0).

## Models and libraries

- RF-DETR (Roboflow), Apache 2.0: the detector architecture and pretrained starting weights.
- MobileNetV3 (torchvision), BSD-3-Clause: the drone-type classifier.
- Ultralytics YOLO (AGPL-3.0) is used only in research notebooks and is not part of the released model or the runtime.

If you are a dataset author and something here is wrong, open an issue and it will be fixed.
