"""mainship synthetic drone-type data generator.
Pastes rendered drones (6 types) and birds (unlabelled hard negatives) into backgrounds,
mostly at tiny sizes, with motion blur, haze, noise and JPEG artefacts. Writes a YOLO dataset.

  python synth.py --n 5000 --out synth_data                 # procedural skies / ground
  python synth.py --n 5000 --out synth_data --bg my_backgrounds/   # + your own drone-free photos/frames
"""
import argparse, glob, io, math, os, random
import numpy as np
from PIL import Image, ImageFilter
from models import BUILDERS, COLOURS, CLASSES, bird
from render import render

W, H = 1280, 720

# ---------------- backgrounds ----------------
def fractal(w, h, octaves=5, base=4, persist=0.5):
    out = np.zeros((h, w), np.float32); amp = 1.0; tot = 0
    for o in range(octaves):
        g = base * 2 ** o
        n = np.random.rand(max(2, h * g // w), g).astype(np.float32)
        out += amp * np.asarray(Image.fromarray((n * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC), np.float32) / 255
        tot += amp; amp *= persist
    return out / tot

def lerp(a, b, t): return a[None, None] * (1 - t[..., None]) + b[None, None] * t[..., None]

def bg_sky():
    kind = random.choice(["clear", "clear", "overcast", "dusk", "hazy"])
    t = np.linspace(0, 1, H)[:, None] * np.ones((1, W))
    if kind == "clear": top, bot = np.array([70, 125, 200]), np.array([175, 205, 235])
    elif kind == "overcast": top, bot = np.array([150, 155, 162]), np.array([205, 207, 210])
    elif kind == "dusk": top, bot = np.array([60, 75, 120]), np.array([235, 160, 110])
    else: top, bot = np.array([170, 185, 200]), np.array([215, 220, 222])
    img = lerp(top.astype(np.float32), bot.astype(np.float32), t)
    cl = np.clip((fractal(W, H, 6, 3) - random.uniform(0.45, 0.62)) * 3, 0, 1) * random.uniform(0.3, 1)
    cloud = np.array([235, 236, 238], np.float32) if kind != "dusk" else np.array([240, 190, 160], np.float32)
    img = img * (1 - cl[..., None]) + cloud * cl[..., None]
    if random.random() < 0.45:  # treeline / skyline along the bottom
        hz = int(H * random.uniform(0.6, 0.92)); edge = (fractal(W, 1, 6, 8)[0] * 60).astype(int)
        tex = fractal(W, H, 6, 16)[..., None]
        ground = np.array([35, 50, 30], np.float32) * (0.6 + 0.8 * tex)
        for x in range(W): img[hz - edge[x]:, x] = ground[hz - edge[x]:, x]
    return img, "sky"

def bg_ground():  # looking down: trees, fields
    a = fractal(W, H, 7, 8, 0.72); b = fractal(W, H, 5, 3)
    dark, green, field = np.array([20, 32, 18]), np.array([70, 95, 45]), np.array([120, 120, 70])
    img = lerp(dark.astype(np.float32), green.astype(np.float32), a)
    m = np.clip((b - 0.55) * 4, 0, 1); img = img * (1 - m[..., None]) + field * m[..., None] * (0.8 + 0.4 * a[..., None])
    return img, "ground"

def bg_file(paths):
    im = Image.open(random.choice(paths)).convert("RGB")
    s = max(W / im.width, H / im.height) * random.uniform(1, 1.6)
    im = im.resize((int(im.width * s) + 1, int(im.height * s) + 1))
    x, y = random.randint(0, im.width - W), random.randint(0, im.height - H)
    return np.asarray(im.crop((x, y, x + W, y + H)), np.float32), random.choice(["sky", "ground"])

# ---------------- objects ----------------
def motion_blur(rgba, length, angle):
    if length < 1.5: return rgba
    a = rgba.astype(np.float32); a[..., :3] *= a[..., 3:] / 255
    pad = int(length) + 2; a = np.pad(a, ((pad, pad), (pad, pad), (0, 0)))
    out = np.zeros_like(a); n = int(length * 2) + 1
    dx, dy = math.cos(angle), math.sin(angle)
    for k in range(n):
        t = (k / (n - 1) - 0.5) * length
        out += np.roll(np.roll(a, int(round(t * dy)), 0), int(round(t * dx)), 1)
    out /= n; al = out[..., 3:]
    out[..., :3] = np.where(al > 0, out[..., :3] / np.maximum(al, 1e-3) * 255, 0)
    return np.clip(out, 0, 255).astype(np.uint8)

def make_object(cls, view):
    if cls == "bird":
        mesh = bird(random.choice([(0.25, 0.22, 0.2), (0.4, 0.38, 0.36), (0.15, 0.15, 0.15), (0.8, 0.8, 0.8)]), random.uniform(-35, 45))
        att = (random.uniform(0, 360), random.uniform(-15, 15), random.uniform(-30, 30))
    else:
        mesh = BUILDERS[cls](random.choice(COLOURS[cls]))
        tilt = 18 if cls in ("quadcopter", "fpv_quad") else 35
        att = (random.uniform(0, 360), random.uniform(-tilt / 2, tilt / 2), random.uniform(-tilt, tilt))
    elev = random.uniform(-85, -3) if view == "sky" else random.uniform(45, 90)
    sun = (random.uniform(-1, 1), random.uniform(-1, 1), random.uniform(0.3, 1))
    return render(mesh, att, elev, random.uniform(0, 360), size=256, sun=sun, ambient=random.uniform(0.25, 0.5))

def place(img, rgba, size, rng_xy=None):
    a = rgba[..., 3]; ys, xs = np.nonzero(a > 10)
    rgba = rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = rgba.shape[:2]; s = size / max(h, w)
    nw, nh = max(2, round(w * s)), max(2, round(h * s))
    p = np.asarray(Image.fromarray(rgba).resize((nw, nh), Image.LANCZOS)).astype(np.float32)
    # backlit / exposure + haze toward local background colour
    p[..., :3] *= random.uniform(0.45, 1.1)
    x0, y0 = rng_xy or (random.randint(0, W - nw - 1), random.randint(0, H - nh - 1))
    local = img[y0:y0 + nh, x0:x0 + nw].reshape(-1, 3).mean(0)
    haze = random.uniform(0, 0.55) * (1 if size < 30 else 0.4)
    p[..., :3] = p[..., :3] * (1 - haze) + local * haze
    p = motion_blur(np.clip(p, 0, 255).astype(np.uint8), random.choice([0, 0, random.uniform(1, max(2, min(size * 0.7, 24)))]), random.uniform(0, math.pi))
    if random.random() < 0.4: p = np.asarray(Image.fromarray(p).filter(ImageFilter.GaussianBlur(random.uniform(0.3, 0.9))))
    p = p.astype(np.float32); ph, pw = p.shape[:2]
    x0 = min(max(0, x0 - (pw - nw) // 2), W - pw); y0 = min(max(0, y0 - (ph - nh) // 2), H - ph)
    al = p[..., 3:] / 255
    before = img[y0:y0 + ph, x0:x0 + pw].copy()
    img[y0:y0 + ph, x0:x0 + pw] = before * (1 - al) + p[..., :3] * al
    m = p[..., 3] > 100
    if m.sum() == 0 or np.abs(img[y0:y0 + ph, x0:x0 + pw][m] - before[m]).mean() < 10:
        img[y0:y0 + ph, x0:x0 + pw] = before; return None   # invisible: don't keep an unlearnable label
    ys, xs = np.nonzero(p[..., 3] > 40)
    if len(xs) == 0: return None
    return (x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1)

def tiny_size():  # log-uniform 6..140 px, biased small
    return int(math.exp(random.uniform(math.log(6), math.log(140))) if random.random() < 0.8 else random.uniform(40, 220))

def sample(bg_paths):
    img, view = (bg_file(bg_paths) if bg_paths and random.random() < 0.6 else (bg_sky() if random.random() < 0.7 else bg_ground()))
    img = img.astype(np.float32); labels = []
    if random.random() > 0.1:  # 10% pure negatives
        for _ in range(random.choice([1, 1, 1, 2, 3])):
            ci = random.randrange(len(CLASSES))
            box = place(img, make_object(CLASSES[ci], view), tiny_size())
            if box and box[2] - box[0] >= 3 and box[3] - box[1] >= 3: labels.append((ci, box))
    for _ in range(random.choice([0, 0, 1, 2])):  # birds: unlabelled hard negatives
        place(img, make_object("bird", view), tiny_size())
    img = img + np.random.normal(0, random.uniform(0, 6), img.shape)
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=random.randint(55, 95)); buf.seek(0)
    return Image.open(buf).convert("RGB"), labels

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000); ap.add_argument("--out", default="synth_data")
    ap.add_argument("--bg", default=None); ap.add_argument("--val", type=float, default=0.1); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(); random.seed(a.seed); np.random.seed(a.seed)
    bg = sorted(glob.glob(os.path.join(a.bg, "**", "*.*"), recursive=True)) if a.bg else []
    bg = [p for p in bg if p.lower().endswith((".jpg", ".jpeg", ".png"))]
    for sp in ("train", "val"):
        os.makedirs(f"{a.out}/images/{sp}", exist_ok=True); os.makedirs(f"{a.out}/labels/{sp}", exist_ok=True)
    for i in range(a.n):
        sp = "val" if random.random() < a.val else "train"
        im, labels = sample(bg); name = f"syn_{a.seed}_{i:06d}"
        im.save(f"{a.out}/images/{sp}/{name}.jpg", quality=95)
        with open(f"{a.out}/labels/{sp}/{name}.txt", "w") as f:
            for ci, (x0, y0, x1, y1) in labels:
                f.write(f"{ci} {(x0 + x1) / 2 / W:.6f} {(y0 + y1) / 2 / H:.6f} {(x1 - x0) / W:.6f} {(y1 - y0) / H:.6f}\n")
        if (i + 1) % 200 == 0: print(f"{i + 1}/{a.n}")
    with open(f"{a.out}/data.yaml", "w") as f:
        f.write(f"path: {os.path.abspath(a.out)}\ntrain: images/train\nval: images/val\nnames:\n" + "".join(f"  {i}: {c}\n" for i, c in enumerate(CLASSES)))
    print("done:", a.out)

if __name__ == "__main__": main()
