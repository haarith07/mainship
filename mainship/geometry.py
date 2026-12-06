"""Camera geometry. World frame: metres, x = east, y = north, z = up, origin = protected site.
A camera is a pinhole with a known position, pointing direction (azimuth from north, elevation) and
horizontal field of view. Pixels become rays; rays from 2+ cameras become a 3D position."""
from dataclasses import dataclass
import numpy as np

@dataclass
class Camera:
    id: str
    pos: tuple                 # (x, y, z) metres
    azimuth: float             # degrees clockwise from north, centre of view
    elevation: float           # degrees above horizon, centre of view
    hfov: float                # horizontal field of view, degrees
    width: int = 1280
    height: int = 720
    roll: float = 0.0          # degrees, camera rotated clockwise about its view axis (mounting tilt)

    def basis(self):
        a, e = np.radians(self.azimuth), np.radians(self.elevation)
        fwd = np.array([np.cos(e) * np.sin(a), np.cos(e) * np.cos(a), np.sin(e)])
        right = np.array([np.cos(a), -np.sin(a), 0.0])           # horizontal, to the right of fwd
        up = np.cross(right, fwd)
        if self.roll:
            r = np.radians(self.roll); right, up = right * np.cos(r) - up * np.sin(r), up * np.cos(r) + right * np.sin(r)
        return fwd, right, up

    @property
    def f(self):  # focal length in pixels
        return (self.width / 2) / np.tan(np.radians(self.hfov) / 2)

    def pixel_to_ray(self, u, v):
        fwd, right, up = self.basis()
        d = fwd + ((u - self.width / 2) / self.f) * right - ((v - self.height / 2) / self.f) * up
        return d / np.linalg.norm(d)

    def project(self, p):
        """World point → (u, v, depth). depth <= 0 means behind the camera."""
        fwd, right, up = self.basis(); r = np.asarray(p, float) - np.asarray(self.pos, float)
        z = r @ fwd
        if z <= 1e-6: return None
        return (self.width / 2 + self.f * (r @ right) / z, self.height / 2 - self.f * (r @ up) / z, z)

def ray_angles(d):
    """Unit ray → (azimuth deg from north, elevation deg)."""
    return float(np.degrees(np.arctan2(d[0], d[1])) % 360), float(np.degrees(np.arcsin(np.clip(d[2], -1, 1))))

def closest_approach(c1, d1, c2, d2):
    """Two rays → (midpoint, gap metres, t1, t2). t = distance along each ray."""
    c1, d1, c2, d2 = map(lambda a: np.asarray(a, float), (c1, d1, c2, d2))
    w = c1 - c2; b = d1 @ d2; den = 1 - b * b
    if den < 1e-9: return None
    t1 = (b * (d2 @ w) - (d1 @ w)) / den; t2 = ((d2 @ w) - b * (d1 @ w)) / den
    p1, p2 = c1 + t1 * d1, c2 + t2 * d2
    return (p1 + p2) / 2, float(np.linalg.norm(p1 - p2)), float(t1), float(t2)

def triangulate(rays):
    """rays: list of (origin, unit dir). Least-squares closest point."""
    A = np.zeros((3, 3)); b = np.zeros(3)
    for c, d in rays:
        M = np.eye(3) - np.outer(d, d); A += M; b += M @ np.asarray(c, float)
    return np.linalg.solve(A, b)
