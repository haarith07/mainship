"""Latitude/longitude ↔ site metres (local tangent plane, WGS84). Accurate to ~0.1% within 50 km.
World frame everywhere else in mainship: x = east, y = north, z = up, metres, site centre = (0, 0, 0)."""
import math

A = 6378137.0; E2 = 6.69437999014e-3

def _radii(lat):
    s = math.sin(math.radians(lat)); d = 1 - E2 * s * s
    return A * (1 - E2) / d ** 1.5, A / math.sqrt(d)          # meridian (north), prime vertical (east)

class Site:
    def __init__(self, lat, lon, alt=0.0): self.lat, self.lon, self.alt = float(lat), float(lon), float(alt)
    def to_xyz(self, lat, lon, alt=None):
        M, N = _radii(self.lat)
        return (math.radians(lon - self.lon) * N * math.cos(math.radians(self.lat)),
                math.radians(lat - self.lat) * M, (self.alt if alt is None else alt) - self.alt)
    def to_lla(self, x, y, z=0.0):
        M, N = _radii(self.lat)
        return (self.lat + math.degrees(y / M), self.lon + math.degrees(x / (N * math.cos(math.radians(self.lat)))), self.alt + z)

def site_from_cfg(cfg):
    s = cfg.get("site", {})
    return Site(s["lat"], s["lon"], s.get("alt", 0.0)) if "lat" in s and "lon" in s else None
