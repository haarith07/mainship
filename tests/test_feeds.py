import json, numpy as np
from mainship.geo import Site
from mainship.geometry import Camera
from mainship import feeds
from mainship.auth import Auth, add_user, hash_pw, check_pw

SITE = Site(42.0679, 24.8508, 160)

class T:  # minimal fused target
    def __init__(self, tid, p, t, bearing_only=False, rays=None, current=()):
        self.id = tid; self.hist = [(t, np.array(p, float))]; self.last_t = t; self.bearing_only = bearing_only
        self.current = set(current) or {("c1", 1)}; self.rays = rays or {}

def rec_at(x, y, z):
    return SITE.to_lla(x, y, z)

def test_flight_data_replay_labels_known_aircraft(tmp_path):
    lat, lon, alt = rec_at(2000, 1500, 300)
    p = tmp_path / "adsb.jsonl"; p.write_text(json.dumps(dict(t=0.0, hex="4ca1b2", flight="RYR12AB ", lat=lat, lon=lon, alt_m=alt, gs_ms=60, track=90)) + "\n")
    fl = feeds.FlightData(dict(kind="replay", path=str(p)), SITE, lambda: 0)
    tg = {1: T(1, (2060, 1500, 300), 1.0), 2: T(2, (500, 400, 80), 1.0)}     # #1 is where the plane is after 1 s at 60 m/s east
    feeds.annotate(tg, 1.0, {}, flights=fl)
    assert tg[1].aircraft["callsign"] == "RYR12AB" and tg[2].aircraft is None

def test_dump1090_format(tmp_path):
    lat, lon, _ = rec_at(-800, 300, 0)
    f = tmp_path / "aircraft.json"; f.write_text(json.dumps(dict(now=0, aircraft=[dict(hex="abc123", flight="TEST1", lat=lat, lon=lon, alt_baro=1500, gs=120, track=180, seen_pos=0.5), dict(hex="nopos")])))
    fl = feeds.FlightData(dict(kind="dump1090", url=str(f), interval=0.05), SITE, lambda: 10.0)
    import time; time.sleep(0.3)
    a = fl.current(10.0); assert len(a) == 1 and a[0]["callsign"] == "TEST1"
    assert abs(a[0]["z"] - (1500 * 0.3048 - 160)) < 1 and abs(a[0]["vy"] + 120 * 0.514444) < 0.1

def test_remote_id_broadcasting_and_silent():
    rid = feeds.RemoteID(dict(kind="http"), SITE, lambda: 0)
    lat, lon, alt = rec_at(300, 380, 60); olat, olon, _ = rec_at(-900, 1200, 0)
    assert rid.ingest(dict(serial="1581F5FKD229000XX", latitude=lat, longitude=lon, alt_geo=alt, operator_latitude=olat, operator_longitude=olon), t=0.0)
    tg = {1: T(1, (305, 382, 61), 0.5), 2: T(2, (1500, 1600, 230), 0.5)}
    feeds.annotate(tg, 0.5, {}, rid=rid)
    assert tg[1].rid_state == "broadcasting" and tg[1].remote_id["operator"] == [-900, 1200]
    assert tg[2].rid_state == "checking"
    for t in np.arange(1, 7, 0.5):
        rid.ingest(dict(id="1581F5FKD229000XX", lat=lat, lon=lon, alt=alt), t=t)
        for x in tg.values(): x.last_t = t; x.hist.append((t, x.hist[-1][1]))
        feeds.annotate(tg, t, {}, rid=rid)
    assert tg[2].rid_state == "silent" and tg[1].rid_state == "broadcasting"

def test_bearing_only_match_by_angle():
    cam = Camera("c1", (0, 0, 10), 45, 5, 30); lat, lon, alt = rec_at(1000, 1000, 200)
    fl_rec = dict(id="x", callsign="X1", t=0.0, x=1000, y=1000, z=200 - 160 + 160, vx=0, vy=0)
    d = np.array([1000, 1000, 190.0]); d /= np.linalg.norm(d)
    tg = {1: T(1, (0, 0, 0), 0.0, bearing_only=True, rays={("c1", 1): d})}
    class F:
        def current(self, t): return [dict(fl_rec, z=200)]
    feeds.annotate(tg, 0.0, {"c1": cam}, flights=F())
    assert tg[1].aircraft and tg[1].aircraft["callsign"] == "X1"

def test_auth(tmp_path):
    assert check_pw("pw", hash_pw("pw")) and not check_pw("nope", hash_pw("pw"))
    u = tmp_path / "users.yaml"; add_user(str(u), "alice", "s3cret!", "operator")
    a = Auth(str(u), str(tmp_path / "secret"))
    tok = a.login("alice", "s3cret!"); assert a.verify(tok) == dict(name="alice", role="operator")
    assert a.login("alice", "wrong") is None and a.verify(tok[:-2] + ("00" if tok[-2:] != "00" else "11")) is None

def test_an_id_from_the_air_can_not_carry_code_or_nonsense():
    """Anyone nearby can broadcast any text as a drone's ID, and it is shown in the console."""
    rid = feeds.RemoteID(dict(kind="http"), SITE, lambda: 0); lat, lon, _ = rec_at(100, 100, 0)
    assert rid.ingest(dict(id="<img src=x onerror=alert(1)>", lat=lat, lon=lon), t=0) and rid.current(0)[0]["id"] == "imgsrcxonerroralert1"
    for bad in (dict(lat="nan"), dict(lat="x"), dict(lat=91), dict(lon=float("inf")), dict(id="<>"), dict(alt="inf"), dict(speed=[1])): assert not rid.ingest(dict(dict(id="A1", lat=lat, lon=lon), **bad), t=0), bad
    assert rid.ingest(dict(id="B1", lat=lat, lon=lon, operator_lat=0, operator_lon=0), t=0) and "operator" not in next(r for r in rid.current(0) if r["id"] == "B1")      # no pilot position is not "the pilot is at 0, 0"
    for i in range(700): rid.ingest(dict(id=f"F{i}", lat=lat, lon=lon), t=1 + i * .001)
    assert len(rid.store.items) == 500
