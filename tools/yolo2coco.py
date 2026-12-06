"""YOLO-format dataset -> COCO folder that RF-DETR trains on.
    from yolo2coco import convert
    convert([("real/images/train", "real/labels/train"), ("synth/images/train", "synth/labels/train")], "coco/train")
Every drone label becomes category 1 'drone' (Roboflow's layout: id 0 is the 'drones' supercategory).
Images with no labels are kept: they are free hard negatives."""
import json, os, shutil, sys
from PIL import Image

EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")

def convert(pairs, out_dir, link=True):
    os.makedirs(out_dir, exist_ok=True)
    images, anns = [], []
    for src_i, (img_dir, lab_dir) in enumerate(pairs):
        for name in sorted(os.listdir(img_dir)):
            if not name.lower().endswith(EXTS): continue
            src = os.path.join(img_dir, name); dst_name = f"s{src_i}_{name}"; dst = os.path.join(out_dir, dst_name)
            if not os.path.exists(dst):
                try:
                    if link: os.link(src, dst)
                    else: raise OSError
                except OSError:
                    shutil.copy(src, dst)
            with Image.open(src) as im: W, H = im.size
            iid = len(images); images.append(dict(id=iid, file_name=dst_name, width=W, height=H))
            lab = os.path.join(lab_dir, os.path.splitext(name)[0] + ".txt")
            if not os.path.exists(lab): continue
            for line in open(lab):
                r = line.split()
                if len(r) < 5: continue
                cx, cy, w, h = (float(v) for v in r[1:5])
                bw, bh = w * W, h * H; x0, y0 = max(0.0, cx * W - bw / 2), max(0.0, cy * H - bh / 2)
                bw, bh = min(bw, W - x0), min(bh, H - y0)
                if bw < 1 or bh < 1: continue
                anns.append(dict(id=len(anns), image_id=iid, category_id=1, bbox=[round(x0, 2), round(y0, 2), round(bw, 2), round(bh, 2)],
                                 area=round(bw * bh, 2), iscrowd=0, segmentation=[]))
    coco = dict(images=images, annotations=anns,
                categories=[dict(id=0, name="drones", supercategory="none"), dict(id=1, name="drone", supercategory="drones")])
    json.dump(coco, open(os.path.join(out_dir, "_annotations.coco.json"), "w"))
    print(f"{out_dir}: {len(images)} images, {len(anns)} drone boxes")
    return coco

if __name__ == "__main__":
    # python yolo2coco.py OUT IMG_DIR LAB_DIR [IMG_DIR LAB_DIR ...]
    a = sys.argv[1:]; convert(list(zip(a[1::2], a[2::2])), a[0])
