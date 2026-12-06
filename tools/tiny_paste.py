"""Make tiny, far-away REAL drones: cut real labelled drones out of the training set, shrink them to 4-32 px and
paste them into drone-free real backgrounds (bird / sky photos from the same dataset). Writes a YOLO dataset.

Why: the real set is mostly close-up drones (test set: 619 of 669 drones are > 64 px), so the detector rarely sees a
drone that is a few pixels wide; on the synthetic test range it missed ~40% of 1-5 px drones.

    python tiny_paste.py --real real --out tiny --n 3000                 # train set (drones + backgrounds from real/train)
    python tiny_paste.py --real real --split test --out tiny_test --n 300   # held-out test set (from real/test)

--zoom F: a fraction F of the images are the hybrid detector's view instead of a whole tile: a small window around one
tiny drone (max(48, 4 x size) px, like HybridDetector.check) blown up to 640 px. That's exactly what the trained
detector is asked about at a site, so it should be in training.
"""
import argparse, glob, math, os, random
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

T = 640

def read_boxes(lab, W, H, cls="0"):
    out = []
    if os.path.exists(lab):
        for l in open(lab):
            r = l.split()
            if len(r) >= 5 and (cls is None or r[0] == cls):
                cx, cy, w, h = (float(v) for v in r[1:5]); out.append((cx * W, cy * H, w * W, h * H))
    return out

def index(real, split="train"):
    drones, empty = [], []
    for im in sorted(glob.glob(f"{real}/images/{split}/*")):
        lab = f"{real}/labels/{split}/" + os.path.splitext(os.path.basename(im))[0] + ".txt"
        has = os.path.exists(lab) and any(l.startswith("0 ") for l in open(lab))
        (drones if has else empty).append((im, lab))
    return drones, empty

def background(path):
    im = Image.open(path).convert("RGB"); s = max(T / im.width, T / im.height) * random.uniform(1.0, 1.5)
    im = im.resize((max(T, int(im.width * s) + 1), max(T, int(im.height * s) + 1)), Image.BILINEAR)
    x, y = random.randint(0, im.width - T), random.randint(0, im.height - T)
    return im.crop((x, y, x + T, y + T))

def drone_patch(im_path, lab, cls="0"):
    im = Image.open(im_path).convert("RGB"); boxes = read_boxes(lab, im.width, im.height, cls)
    boxes = [b for b in boxes if max(b[2], b[3]) >= 12]          # need some pixels to shrink from
    if not boxes: return None
    cx, cy, w, h = random.choice(boxes); m = 0.15
    x0, y0 = max(0, int(cx - w / 2 * (1 + m))), max(0, int(cy - h / 2 * (1 + m)))
    x1, y1 = min(im.width, int(cx + w / 2 * (1 + m))), min(im.height, int(cy + h / 2 * (1 + m)))
    if x1 - x0 < 4 or y1 - y0 < 4: return None
    return im.crop((x0, y0, x1, y1)), (w / (x1 - x0), h / (y1 - y0))   # patch + drone fraction of the patch

def paste(bg, patch, frac, size):
    pw, ph = patch.size; s = size / max(pw * frac[0], ph * frac[1])
    nw, nh = max(2, round(pw * s)), max(2, round(ph * s))
    p = patch.resize((nw, nh), Image.LANCZOS)
    if random.random() < 0.4: p = p.filter(ImageFilter.GaussianBlur(random.uniform(0.2, 0.7)))
    mask = Image.new("L", (nw, nh), 0); ImageDraw.Draw(mask).ellipse((0, 0, nw - 1, nh - 1), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(0.5, min(nw, nh) * 0.12)))
    x, y = random.randint(0, T - nw), random.randint(0, T - nh)
    # haze toward the local background so a far drone isn't unnaturally crisp
    local = np.asarray(bg.crop((x, y, x + nw, y + nh)), np.float32).mean((0, 1))
    a = np.asarray(p, np.float32); hz = random.uniform(0.0, 0.35)
    p = Image.fromarray(np.clip(a * (1 - hz) + local * hz, 0, 255).astype(np.uint8))
    bg.paste(p, (x, y), mask)
    bw, bh = nw * frac[0], nh * frac[1]
    return (x + nw / 2) / T, (y + nh / 2) / T, bw / T, bh / T, size

def zoom(bg, rows, focus=None):
    """The hybrid detector's view: a max(48, 4 x size) px window around one object (the first drone, or `focus`),
    blown up to T px. Only drones (rows) are labelled; a bird in focus is an unlabelled hard negative."""
    cx, cy, _, _, size = focus or rows[0]; s = int(max(48, 4 * size)); x0, y0 = int(cx * T - s / 2), int(cy * T - s / 2)
    im = Image.new("RGB", (s, s)); im.paste(bg.crop((max(x0, 0), max(y0, 0), min(x0 + s, T), min(y0 + s, T))), (max(-x0, 0), max(-y0, 0)))
    out = []
    for bx, by, bw, bh, _ in rows:
        l, t, r, b = (bx - bw / 2) * T - x0, (by - bh / 2) * T - y0, (bx + bw / 2) * T - x0, (by + bh / 2) * T - y0
        l, t, r, b = max(l, 0), max(t, 0), min(r, s), min(b, s)
        if r - l >= 1 and b - t >= 1: out.append(((l + r) / 2 / s, (t + b) / 2 / s, (r - l) / s, (b - t) / s, 0))
    return im.resize((T, T), random.choice([Image.BILINEAR, Image.BICUBIC])), out

def birds_index(birds_dir, real, split):
    """Images with bird boxes: birds_dir/<split>/<name>.txt (YOLO rows, any class) next to real/images/<split>."""
    out = []
    for lab in sorted(glob.glob(f"{birds_dir}/{split}/*.txt")):
        base = os.path.splitext(os.path.basename(lab))[0]
        ims = glob.glob(f"{real}/images/{split}/{base}.*")
        if ims and os.path.getsize(lab): out.append((ims[0], lab))
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--real", default="real"); ap.add_argument("--out", default="tiny")
    ap.add_argument("--n", type=int, default=3000); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--min_px", type=float, default=4); ap.add_argument("--max_px", type=float, default=32)
    ap.add_argument("--split", default="train"); ap.add_argument("--zoom", type=float, default=0.0)
    ap.add_argument("--birds", default=None, help="dir of bird boxes (birds/<split>/<name>.txt): paste small birds as unlabelled hard negatives")
    ap.add_argument("--bird_frac", type=float, default=0.0, help="share of images that also (or only) get small birds")
    ap.add_argument("--bird_only", type=float, default=0.0, help="share of those with NO drone at all (pure negatives)")
    ap.add_argument("--bird_px", default="2,16")
    a = ap.parse_args(); random.seed(a.seed); np.random.seed(a.seed)
    drones, empty = index(a.real, a.split)
    assert drones and empty, f"need drone images ({len(drones)}) and drone-free backgrounds ({len(empty)}) in {a.real}"
    birds = birds_index(a.birds, a.real, a.split) if a.birds else []
    if a.bird_frac: assert birds, f"no bird boxes found in {a.birds}/{a.split}"
    bmin, bmax = (float(v) for v in a.bird_px.split(","))
    os.makedirs(f"{a.out}/images/train", exist_ok=True); os.makedirs(f"{a.out}/labels/train", exist_ok=True)
    made = nb = 0
    while made < a.n:
        bg = background(random.choice(empty)[0]); rows = []; brows = []
        with_birds = birds and random.random() < a.bird_frac
        only_birds = with_birds and random.random() < a.bird_only
        if not only_birds:
            for _ in range(random.choice([1, 1, 2, 3])):
                dp = drone_patch(*random.choice(drones))
                if dp is None: continue
                size = math.exp(random.uniform(math.log(a.min_px), math.log(a.max_px)))
                rows.append(paste(bg, dp[0], dp[1], size))
        if with_birds:
            for _ in range(random.choice([1, 2, 3])):
                bp = drone_patch(*random.choice(birds), cls=None)
                if bp is None: continue
                size = math.exp(random.uniform(math.log(bmin), math.log(bmax)))
                brows.append(paste(bg, bp[0], bp[1], size))        # pasted, never labelled
        if not rows and not brows: continue
        if random.random() < a.zoom:
            focus = random.choice(brows) if brows and (not rows or random.random() < 0.5) else None
            bg, rows = zoom(bg, rows, focus)
        name = f"tiny_{a.split}_{a.seed}_{made:05d}"
        bg.save(f"{a.out}/images/train/{name}.jpg", quality=random.randint(70, 95))
        with open(f"{a.out}/labels/train/{name}.txt", "w") as f:
            for cx, cy, w, h, _ in rows: f.write(f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}\n")
        made += 1; nb += bool(brows)
        if made % 500 == 0: print(f"{made}/{a.n}")
    print(f"tiny drones: {made} images ({nb} with small birds as negatives) from {len(drones)} drone photos, "
          f"{len(birds)} bird photos and {len(empty)} drone-free backgrounds")

if __name__ == "__main__": main()
