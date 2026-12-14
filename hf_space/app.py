"""mainship v0.1 demo (Hugging Face Space): find drones in a photo or a short clip.

Runs the released v0.1 detector (RF-DETR, Apache 2.0) on CPU. The weights are downloaded once from the project's
GitHub `weights` branch and checked against their published SHA-256. Every box shown is the model's own output.
mainship detects and reports only.
"""
import hashlib, os, tempfile, urllib.request

import cv2
import gradio as gr
import numpy as np
from PIL import Image

RAW = "https://raw.githubusercontent.com/haarith07/mainship/weights/"
PARTS = [f"det_rfdetr_v01_final.pth.part{i:02d}" for i in range(4)]     # kept in parts under 50 MB
SHA = "bb3e6dcaa4ecb60094d690e0589ab8b1fd1b6116ee2a5b93dba55504869f04b5"
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "det_rfdetr_v01_final.pth")
MAX_SECONDS, EVERY = 10, 3          # clips: first 10 s, every 3rd frame (CPU Space)
_model = None


def model():
    global _model
    if _model is None:
        if not os.path.exists(PATH):
            with open(PATH + ".part", "wb") as out:
                for p in PARTS:
                    with urllib.request.urlopen(RAW + p, timeout=120) as r: out.write(r.read())
            os.replace(PATH + ".part", PATH)
        h = hashlib.sha256(open(PATH, "rb").read()).hexdigest()
        if h != SHA: os.remove(PATH); raise RuntimeError("weights checksum mismatch")
        import rfdetr
        try: _model = rfdetr.RFDETR.from_checkpoint(PATH)
        except Exception: _model = rfdetr.RFDETRMedium(pretrain_weights=PATH)
    return _model


def detect(rgb, conf):
    d = model().predict(Image.fromarray(rgb), threshold=float(conf))
    return [(tuple(int(v) for v in b), float(c)) for b, c in zip(d.xyxy, d.confidence)]


def draw(rgb, dets):
    out = rgb.copy(); t = max(2, rgb.shape[1] // 400)
    for (x0, y0, x1, y1), c in dets:
        cv2.rectangle(out, (x0, y0), (x1, y1), (40, 120, 255), t)
        cv2.putText(out, f"drone {c:.2f}", (x0, max(14, y0 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * t, (40, 120, 255), t)
    return out


def on_image(img, conf):
    if img is None: return None, "Add a photo."
    rgb = np.asarray(img.convert("RGB")); dets = detect(rgb, conf)
    return draw(rgb, dets), f"{len(dets)} object(s) at confidence ≥ {conf:.2f}."


def on_video(path, conf):
    if not path: return None, "Add a clip."
    cap = cv2.VideoCapture(path); fps = cap.get(cv2.CAP_PROP_FPS) or 25
    out = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False).name; w = None; i = n = hits = 0
    while i < MAX_SECONDS * fps:
        ok, f = cap.read()
        if not ok: break
        if i % EVERY == 0:
            rgb = cv2.cvtColor(f, cv2.COLOR_BGR2RGB); dets = detect(rgb, conf); hits += bool(dets); n += 1
            fr = cv2.cvtColor(draw(rgb, dets), cv2.COLOR_RGB2BGR)
            if w is None: w = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), fps / EVERY, (fr.shape[1], fr.shape[0]))
            w.write(fr)
        i += 1
    if w is None: return None, "Could not read that clip."
    w.release()
    return out, f"Something found in {hits} of {n} frames checked (first {MAX_SECONDS} s, every {EVERY}rd frame)."


NOTE = ("**mainship v0.1** · open-source, detect-only drone detection · [code](https://github.com/haarith07/mainship). "
        "Boxes are the model's raw output. v0.1's boxes on small, distant drones are often much larger than the drone; "
        "it can also mistake birds and aircraft for drones. A person should always decide what an object is.")

with gr.Blocks(title="mainship v0.1 drone detector") as demo:
    gr.Markdown("# mainship v0.1 · drone detector\n" + NOTE)
    conf = gr.Slider(0.1, 0.9, value=0.3, step=0.05, label="Confidence threshold")
    with gr.Tab("Photo"):
        i_in = gr.Image(type="pil", label="Photo"); i_btn = gr.Button("Detect")
        i_out = gr.Image(label="Result"); i_txt = gr.Markdown()
        i_btn.click(on_image, [i_in, conf], [i_out, i_txt])
    with gr.Tab("Clip"):
        v_in = gr.Video(label="Clip (first 10 s are checked)"); v_btn = gr.Button("Detect")
        v_out = gr.Video(label="Result"); v_txt = gr.Markdown()
        v_btn.click(on_video, [v_in, conf], [v_out, v_txt])

if __name__ == "__main__":
    demo.launch()
