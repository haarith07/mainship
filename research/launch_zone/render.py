"""Tiny flat-shaded rasteriser (numpy + PIL). Good enough for silhouettes at 6-120 px."""
import numpy as np
from PIL import Image, ImageDraw

def rotation(yaw, pitch, roll):
    y, p, r = np.radians([yaw, pitch, roll])
    Rz = np.array([[np.cos(y), -np.sin(y), 0], [np.sin(y), np.cos(y), 0], [0, 0, 1]])
    Ry = np.array([[np.cos(p), 0, np.sin(p)], [0, 1, 0], [-np.sin(p), 0, np.cos(p)]])
    Rx = np.array([[1, 0, 0], [0, np.cos(r), -np.sin(r)], [0, np.sin(r), np.cos(r)]])
    return Rz @ Ry @ Rx

def render(mesh, attitude, view_elev, view_azim, size=256, sun=(0.3, 0.2, 1.0), ambient=0.35, ss=3):
    """Returns RGBA uint8 array (size x size), object fitted to the frame with a margin."""
    tris, cols = mesh.arrays()
    tris = tris @ rotation(*attitude).T
    # camera: looking at origin from direction (elev, azim); build view basis
    e, a = np.radians(view_elev), np.radians(view_azim)
    fwd = -np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    right = np.cross(fwd, [0, 0, 1]); right = right / (np.linalg.norm(right) + 1e-9) if np.linalg.norm(right) > 1e-6 else np.array([0, 1, 0])
    up = np.cross(right, fwd)
    V = np.stack([right, up, -fwd])          # rows: x, y, depth(towards camera)
    pts = tris @ V.T
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    s = np.array(sun, float); s /= np.linalg.norm(s)
    lam = np.abs(n @ s)                        # two-sided lighting
    shade = cols[:, :3] * (ambient + (1 - ambient) * lam)[:, None]
    xy = pts[..., :2]; lo, hi = xy.reshape(-1, 2).min(0), xy.reshape(-1, 2).max(0)
    span = (hi - lo).max() * 1.12 + 1e-9; c = (lo + hi) / 2
    S = size * ss
    P = ((xy - c) / span + 0.5) * S; P[..., 1] = S - P[..., 1]
    order = np.argsort(pts[..., 2].mean(1))   # far first
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    lay = Image.new("RGBA", (S, S), (0, 0, 0, 0)); dl = ImageDraw.Draw(lay); has = False
    for i in order:
        r, g, b = (np.clip(shade[i], 0, 1) * 255).astype(int)
        poly = [tuple(p) for p in P[i]]
        if cols[i, 3] >= 1: d.polygon(poly, fill=(r, g, b, 255))
        else: dl.polygon(poly, fill=(r, g, b, int(255 * cols[i, 3]))); has = True
    if has: im.alpha_composite(lay)
    return np.asarray(im.resize((size, size), Image.LANCZOS))
