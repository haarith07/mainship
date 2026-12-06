"""Run a mainship model on a video with tracking.
  python track.py --model best.pt --video clip.mp4 [--names drone] [--imgsz 1280]
Writes: <video>_tracked.mp4 (boxes, IDs, trails) and <video>_tracks.json (one entry per track)."""
import argparse, json, collections
import cv2, numpy as np
from ultralytics import YOLO
import trackfeat
from trackfeat import analyse, alert_line

ap = argparse.ArgumentParser()
ap.add_argument("--model", required=True); ap.add_argument("--video", required=True)
ap.add_argument("--imgsz", type=int, default=1280); ap.add_argument("--conf", type=float, default=0.2)
ap.add_argument("--names", default=None, help="comma list to override class names, e.g. 'drone' for a 1-class model")
a = ap.parse_args()

model = YOLO(a.model)
names = a.names.split(",") if a.names else [model.names[i] for i in sorted(model.names)]
trackfeat.NAMES = names
cap = cv2.VideoCapture(a.video); fps = cap.get(cv2.CAP_PROP_FPS) or 30
W, H = int(cap.get(3)), int(cap.get(4)); cap.release()
base = a.video.rsplit(".", 1)[0]
out = cv2.VideoWriter(base + "_tracked.mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
tracks = collections.defaultdict(list)
BLUE, AMBER, GREY = (255, 107, 77), (58, 163, 232), (160, 160, 160)

for f, r in enumerate(model.track(a.video, stream=True, persist=True, tracker="bytetrack.yaml",
                                  imgsz=a.imgsz, conf=a.conf, verbose=False)):
    img = r.orig_img.copy()
    if r.boxes is not None and r.boxes.id is not None:
        for (x, y, w, h), tid, c, s in zip(r.boxes.xywh.cpu().numpy(), r.boxes.id.int().cpu().tolist(),
                                          r.boxes.cls.int().cpu().tolist(), r.boxes.conf.cpu().tolist()):
            tracks[tid].append(dict(f=f, x=float(x), y=float(y), w=float(w), h=float(h), cls=int(c), conf=float(s)))
    # draw every live track: trail + box + live verdict
    for tid, tr in tracks.items():
        if tr[-1]["f"] != f: continue
        an = analyse(tr, fps); col = BLUE if an["confirmed"] else GREY
        if an["pattern"].startswith("flapping"): col = AMBER
        pts = np.array([[d["x"], d["y"]] for d in tr[-60:]], np.int32)
        cv2.polylines(img, [pts], False, col, 2, cv2.LINE_AA)
        d = tr[-1]; x0, y0 = int(d["x"] - d["w"] / 2 - 4), int(d["y"] - d["h"] / 2 - 4)
        cv2.rectangle(img, (x0, y0), (int(d["x"] + d["w"] / 2 + 4), int(d["y"] + d["h"] / 2 + 4)), col, 2)
        lab = f"#{tid} {an['type']} {int(an['type_conf']*100)}%" + ("" if an["confirmed"] else " (tracking)")
        cv2.putText(img, lab, (x0, max(14, y0 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2, cv2.LINE_AA)
        cv2.putText(img, an["pattern"], (x0, int(d["y"] + d["h"] / 2 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)
    out.write(img)
out.release()

summary = {tid: analyse(tr, fps) for tid, tr in tracks.items()}
json.dump(summary, open(base + "_tracks.json", "w"), indent=1)
conf = [tid for tid, s in summary.items() if s["confirmed"]]
mins = max(f, 1) / fps / 60
print(f"{len(tracks)} tracks, {len(conf)} confirmed alerts over {mins:.1f} min")
for tid in conf: print(alert_line(tid, summary[tid]))
print("saved:", base + "_tracked.mp4", base + "_tracks.json")
