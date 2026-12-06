"""mainship synthetic drone types: simple 3D meshes built from primitives.
Units: metres. Axes: x = forward (nose), y = left wing, z = up."""
import numpy as np

CLASSES = ["quadcopter", "fpv_quad", "delta_owa", "x_wing_loiter", "fixed_wing_recon", "flying_wing"]
LABELS = {  # how each class shows up on the alert card
    "quadcopter": "Quadcopter (DJI-type)",
    "fpv_quad": "FPV quad",
    "delta_owa": "Delta-wing one-way attack (Shahed-type)",
    "x_wing_loiter": "X-wing loitering munition (Lancet-type)",
    "fixed_wing_recon": "Fixed-wing recon (Orlan-type)",
    "flying_wing": "Flying wing",
}

class Mesh:
    def __init__(self): self.tris = []; self.cols = []
    def add(self, tris, col):
        tris = np.asarray(tris, float).reshape(-1, 3, 3)
        self.tris.append(tris); self.cols += [col] * len(tris)
        return self
    def arrays(self):
        cols = np.array([tuple(c) + (1.0,) if len(c) == 3 else tuple(c) for c in self.cols], float)
        return np.concatenate(self.tris), cols

def box(c, s):
    c = np.array(c, float); h = np.array(s, float) / 2
    v = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * h + c
    f = [(0,1,3),(0,3,2),(4,6,7),(4,7,5),(0,4,5),(0,5,1),(2,3,7),(2,7,6),(0,2,6),(0,6,4),(1,5,7),(1,7,3)]
    return v[np.array(f)]

def cyl(p0, p1, r0, r1=None, n=14):
    """Cone/cylinder between two points, capped."""
    r1 = r0 if r1 is None else r1
    p0, p1 = np.array(p0, float), np.array(p1, float)
    a = p1 - p0; a /= np.linalg.norm(a)
    t = np.cross(a, [0, 0, 1]) if abs(a[2]) < .9 else np.cross(a, [1, 0, 0]); t /= np.linalg.norm(t)
    b = np.cross(a, t)
    ang = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ring = lambda p, r: p + r * (np.cos(ang)[:, None] * t + np.sin(ang)[:, None] * b)
    A, B = ring(p0, r0), ring(p1, r1); out = []
    for i in range(n):
        j = (i + 1) % n
        out += [(A[i], A[j], B[j]), (A[i], B[j], B[i]), (p0, A[j], A[i]), (p1, B[i], B[j])]
    return np.array(out)

def plate(poly, th=0.01, axis=2):
    """Flat convex polygon (2D points in the plane normal to `axis`), extruded by th."""
    poly = np.array(poly, float); out = []
    def lift(p, d):
        q = np.insert(p, axis, d); return q
    top = [lift(p, th / 2) for p in poly]; bot = [lift(p, -th / 2) for p in poly]
    for i in range(1, len(poly) - 1):
        out += [(top[0], top[i], top[i + 1]), (bot[0], bot[i + 1], bot[i])]
    for i in range(len(poly)):
        j = (i + 1) % len(poly); out += [(top[i], bot[i], bot[j]), (top[i], bot[j], top[j])]
    return np.array(out)

def rot(tris, axis, deg, about=(0, 0, 0)):
    a = np.radians(deg); c, s = np.cos(a), np.sin(a); about = np.array(about, float)
    R = {"x": [[1,0,0],[0,c,-s],[0,s,c]], "y": [[c,0,s],[0,1,0],[-s,0,c]], "z": [[c,-s,0],[s,c,0],[0,0,1]]}[axis]
    return (tris - about) @ np.array(R).T + about

def disc(c, r, n=16):  # spinning propeller blur, in the xy plane
    c = np.array(c, float); ang = np.linspace(0, 2 * np.pi, n + 1)
    return np.array([(c, c + [r*np.cos(ang[i]), r*np.sin(ang[i]), 0], c + [r*np.cos(ang[i+1]), r*np.sin(ang[i+1]), 0]) for i in range(n)])

def prop_disc_x(c, r, n=16):  # disc facing forward (pusher/tractor)
    return rot(disc((0, 0, 0), r, n), "y", 90) + np.array(c, float)

# ---------------- the six types ----------------
def quadcopter(col):
    m = Mesh(); arm = 0.17
    m.add(box((0, 0, 0), (0.20, 0.09, 0.07)), col)
    m.add(box((0.10, 0, -0.03), (0.04, 0.05, 0.04)), (0.15, 0.15, 0.17))       # gimbal camera
    for sx in (1, -1):
        for sy in (1, -1):
            p = np.array((sx * arm * 0.75, sy * arm, 0))
            m.add(cyl((0, 0, 0), p, 0.012), col)
            m.add(cyl(p + (0, 0, -0.02), p + (0, 0, 0.03), 0.018), (0.2, 0.2, 0.22))
            m.add(disc(p + (0, 0, 0.035), 0.11), (0.45, 0.45, 0.47, 0.35))
    return m

def fpv_quad(col):
    m = Mesh(); a = 0.13; dark = (0.12, 0.12, 0.13)
    m.add(box((0, 0, 0), (0.11, 0.07, 0.03)), dark)
    m.add(box((0, 0, 0.035), (0.10, 0.04, 0.035)), col)                        # battery
    m.add(box((0.065, 0, 0.01), (0.03, 0.03, 0.03)), dark)                     # camera
    for sx in (1, -1):
        for sy in (1, -1):
            p = np.array((sx * a, sy * a, 0))
            m.add(cyl((0, 0, 0), p, 0.01), dark)
            m.add(cyl(p + (0, 0, -0.01), p + (0, 0, 0.02), 0.016), dark)
            m.add(disc(p + (0, 0, 0.025), 0.065), (0.3, 0.3, 0.32, 0.35))
    return m

def delta_owa(col):  # ~3.5 m long, ~2.5 m span, pusher prop
    m = Mesh()
    m.add(cyl((1.6, 0, 0), (1.9, 0, 0), 0.17, 0.02), col)                       # nose cone
    m.add(cyl((-1.5, 0, 0), (1.6, 0, 0), 0.19, 0.17), col)                      # fuselage
    m.add(plate([(0.6, 0.15), (-1.45, 1.25), (-1.45, -1.25)], 0.05), col)       # delta wing
    for sy in (1, -1):
        m.add(plate([(-1.0, 0), (-1.45, 0), (-1.45, 0.45), (-1.25, 0.45)], 0.03, axis=1) + (0, sy * 1.25, 0), col)  # winglets
    m.add(prop_disc_x((-1.6, 0, 0), 0.38), (0.35, 0.35, 0.37, 0.35))
    return m

def x_wing_loiter(col):  # tandem X wings, ~1.6 m
    m = Mesh()
    m.add(cyl((0.75, 0, 0), (0.95, 0, 0), 0.07, 0.02), col)
    m.add(cyl((-0.7, 0, 0), (0.75, 0, 0), 0.075), col)
    for x0, span in ((0.35, 0.55), (-0.55, 0.5)):
        w = plate([(x0, 0), (x0 - 0.25, 0), (x0 - 0.3, span), (x0 - 0.12, span)], 0.012)
        w = np.concatenate([w, rot(w, "x", 180)])
        m.add(rot(w, "x", 45), col); m.add(rot(w, "x", -45), col)
    m.add(prop_disc_x((-0.75, 0, 0), 0.16), (0.35, 0.35, 0.37, 0.35))
    return m

def fixed_wing_recon(col):  # high straight wing, conventional tail, ~3 m span
    m = Mesh()
    m.add(cyl((0.55, 0, 0), (0.8, 0, -0.02), 0.11, 0.04), col)
    m.add(cyl((-0.6, 0, 0), (0.55, 0, 0), 0.12, 0.11), col)
    m.add(cyl((-1.45, 0, 0.05), (-0.6, 0, 0), 0.03, 0.08), col)                 # tail boom
    m.add(plate([(0.25, 1.5), (0.0, 1.5), (0.0, -1.5), (0.25, -1.5)], 0.03) + (0, 0, 0.12), col)  # high wing
    m.add(plate([(-1.3, 0.45), (-1.5, 0.45), (-1.5, -0.45), (-1.3, -0.45)], 0.02) + (0, 0, 0.05), col)
    m.add(plate([(-1.25, 0), (-1.5, 0), (-1.5, 0.35), (-1.4, 0.35)], 0.02, axis=1), col)
    m.add(box((0.15, 0, -0.14), (0.12, 0.1, 0.06)), (0.2, 0.2, 0.22))          # camera ball
    m.add(prop_disc_x((-0.65, 0, 0.15), 0.22), (0.35, 0.35, 0.37, 0.35))
    return m

def flying_wing(col):  # swept wing, no tail, ~2 m span
    m = Mesh()
    right = plate([(0.45, 0.0), (-0.05, 1.0), (-0.25, 1.0), (-0.15, 0.0)], 0.04)
    left = right.copy(); left[..., 1] *= -1
    m.add(right, col); m.add(left, col)
    m.add(cyl((-0.15, 0, 0), (0.5, 0, 0), 0.08, 0.05), col)
    for sy in (1, -1):
        m.add(plate([(-0.05, 0), (-0.25, 0), (-0.25, 0.15), (-0.15, 0.15)], 0.015, axis=1) + (0, sy * 1.0, 0), col)
    m.add(prop_disc_x((-0.2, 0, 0), 0.14), (0.35, 0.35, 0.37, 0.35))
    return m

def bird(col, flap):  # hard negative: body + two flapping wings
    m = Mesh()
    m.add(cyl((-0.15, 0, 0), (0.18, 0, 0.01), 0.04, 0.025), col)
    m.add(cyl((0.18, 0, 0.01), (0.25, 0, 0.0), 0.022, 0.005), col)
    m.add(plate([(-0.15, -0.03), (-0.28, -0.08), (-0.28, 0.08), (-0.15, 0.03)], 0.006), col)  # tail
    for sy in (1, -1):
        w = plate([(0.06, 0), (-0.06, 0), (-0.12, 0.38), (0.0, 0.32)], 0.006)
        w[..., 1] *= sy
        m.add(rot(w, "x", sy * flap), col)
    return m

BUILDERS = dict(quadcopter=quadcopter, fpv_quad=fpv_quad, delta_owa=delta_owa,
                x_wing_loiter=x_wing_loiter, fixed_wing_recon=fixed_wing_recon, flying_wing=flying_wing)
COLOURS = {
    "quadcopter": [(0.55, 0.56, 0.58), (0.85, 0.86, 0.88), (0.2, 0.2, 0.22)],
    "fpv_quad": [(0.15, 0.15, 0.16), (0.6, 0.15, 0.12), (0.3, 0.32, 0.3)],
    "delta_owa": [(0.62, 0.63, 0.62), (0.2, 0.2, 0.22), (0.78, 0.78, 0.76)],
    "x_wing_loiter": [(0.33, 0.38, 0.3), (0.55, 0.56, 0.55), (0.4, 0.4, 0.38)],
    "fixed_wing_recon": [(0.75, 0.76, 0.76), (0.45, 0.48, 0.42), (0.6, 0.62, 0.64)],
    "flying_wing": [(0.85, 0.85, 0.83), (0.3, 0.3, 0.32), (0.55, 0.58, 0.5)],
}

# ---------------- hard negatives (never labelled as drones) ----------------
def airliner(col):
    m = Mesh()
    m.add(cyl((-14, 0, 0), (14, 0, 0), 1.9), col); m.add(cyl((14, 0, 0), (17, 0, -0.3), 1.9, 0.3), col)
    m.add(cyl((-18, 0, 0.8), (-14, 0, 0), 0.4, 1.9), col)
    m.add(plate([(3, 1.5), (-3, 1.5), (-9, 17), (-6, 17)], 0.4), col); m.add(plate([(3, -1.5), (-6, -17), (-9, -17), (-3, -1.5)], 0.4), col)
    m.add(plate([(-14, 0.5), (-17, 0.5), (-18.5, 6), (-17, 6)], 0.2) + (0, 0, 1), col)
    m.add(plate([(-14, -0.5), (-17, -6), (-18.5, -6), (-17, -0.5)], 0.2) + (0, 0, 1), col)
    m.add(plate([(-13, 0), (-17.5, 0), (-19, 7), (-17, 7)], 0.2, axis=1) + (0, 0, 1), col)
    for sy in (6, -6): m.add(cyl((1, sy, -1.2), (5, sy, -1.2), 1.0), (0.3, 0.3, 0.32))
    return m

def light_aircraft(col):
    m = Mesh()
    m.add(cyl((-2.5, 0, 0), (2.8, 0, 0), 0.6, 0.45), col); m.add(cyl((-6, 0, 0.3), (-2.5, 0, 0), 0.15, 0.6), col)
    m.add(plate([(1.2, 5.5), (0, 5.5), (0, -5.5), (1.2, -5.5)], 0.12) + (0, 0, 0.6), col)
    m.add(plate([(-5, 1.8), (-6, 1.8), (-6, -1.8), (-5, -1.8)], 0.08) + (0, 0, 0.3), col)
    m.add(plate([(-5, 0), (-6.2, 0), (-6.2, 1.6), (-5.6, 1.6)], 0.08, axis=1) + (0, 0, 0.3), col)
    m.add(prop_disc_x((2.9, 0, 0), 0.9), (0.3, 0.3, 0.3, 0.35))
    return m

def helicopter(col):
    m = Mesh()
    m.add(cyl((-1.5, 0, 0), (2.2, 0, -0.1), 1.0, 0.7), col); m.add(cyl((-6.5, 0, 0.4), (-1.5, 0, 0), 0.15, 0.6), col)
    m.add(plate([(-6, 0), (-7, 0), (-7, 1.3), (-6.5, 1.3)], 0.1, axis=1) + (0, 0, 0.4), col)
    m.add(disc((0, 0, 1.3), 5.5, 24), (0.35, 0.35, 0.35, 0.3))
    for sy in (0.7, -0.7): m.add(box((0.2, sy, -1.1), (3.2, 0.1, 0.1)), (0.2, 0.2, 0.2))
    return m

def balloon(col):
    m = Mesh(); n = 10
    for i in range(n):  # stack of cones ≈ sphere
        a0, a1 = np.pi * i / n, np.pi * (i + 1) / n
        m.add(cyl((0, 0, -np.cos(a0) * 0.5 + 0.001), (0, 0, -np.cos(a1) * 0.5), max(np.sin(a0) * 0.5, 0.01), max(np.sin(a1) * 0.5, 0.01), 12), col)
    m.add(cyl((0, 0, -0.5), (0, 0, -1.4), 0.004, 0.004, 4), (0.9, 0.9, 0.9))
    return m

def kite(col):
    m = Mesh()
    m.add(plate([(0.6, 0), (0, 0.4), (-0.9, 0), (0, -0.4)], 0.01), col)
    m.add(box((-1.6, 0, 0), (1.4, 0.02, 0.01)), col)
    return m

NEGATIVES = dict(airliner=airliner, light_aircraft=light_aircraft, helicopter=helicopter, balloon=balloon, kite=kite)
NEG_COLOURS = dict(airliner=[(0.85, 0.86, 0.88), (0.6, 0.62, 0.66)], light_aircraft=[(0.9, 0.9, 0.9), (0.7, 0.2, 0.2)],
                   helicopter=[(0.25, 0.3, 0.25), (0.8, 0.8, 0.82), (0.7, 0.15, 0.1)], balloon=[(0.9, 0.2, 0.2), (0.95, 0.95, 0.95), (0.2, 0.4, 0.9)],
                   kite=[(0.9, 0.3, 0.1), (0.2, 0.5, 0.9), (0.95, 0.85, 0.1)])
