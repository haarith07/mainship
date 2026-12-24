"""`python -m mainship test-outputs site.yaml`: send one clearly-marked TEST detection to each configured output, so an
installer can check the wiring (TAK map, MQTT broker, webhook, XProtect alarm) before any drone flies.

The record says TEST everywhere it can: label "TEST - mainship output test", type "test", "test": true, and the TAK
callsign "MAINSHIP TEST". It sits 200 m north of the site centre. SAPIENT and ONVIF are left out unless named with
--kinds: a SAPIENT fusion node may be live, and the ONVIF streams only exist while mainship runs.
"""
import time, yaml

from .geo import site_from_cfg
from .outputs import KINDS, SCHEMA, check_cfg, iso

DEFAULT_KINDS = ("jsonl", "webhook", "mqtt", "cot", "milestone")


def test_record(cfg, geo):
    site = cfg.get("site") or {}
    r = dict(schema=SCHEMA, test=True, site=site.get("name"), time=iso(), t=0.0, target_id=0, type="test",
             label="TEST - mainship output test", type_confidence=1.0, confirmed=True,
             cameras=[c["id"] for c in cfg.get("cameras", [])][:1], position=None, velocity=None, bearings=None,
             boxes=[dict(camera=c["id"], left=0.45, top=0.45, right=0.55, bottom=0.55, confidence=1.0) for c in cfg.get("cameras", [])[:1]],
             alert=dict(id=0, status="open", decision=None), known_aircraft=None, remote_id=None)
    pos = dict(x_m=0.0, y_m=200.0, z_m=50.0, dist_m=206)
    if geo is not None:
        lat, lon, alt = geo.to_lla(0.0, 200.0, 50.0); pos.update(lat=round(lat, 7), lon=round(lon, 7), alt_m=round(alt, 1))
    r["position"] = pos
    return r


def run(path, kinds=None):
    cfg = yaml.safe_load(open(path, encoding="utf-8")); geo = site_from_cfg(cfg)
    rec = test_record(cfg, geo); kinds = set(kinds or DEFAULT_KINDS); ok = True
    outs = cfg.get("outputs") or []
    if not outs: print("no outputs: in the site file"); return 1
    for o in outs:
        k = o.get("kind"); name = f"{k:<10}"
        if k not in kinds: print(f"[ skip ] {name} (add --kinds {k} to include)"); continue
        bad = check_cfg(o)
        if bad: print(f"[ FAIL ] {name} {'; '.join(bad)}"); ok = False; continue
        if k == "cot" and "lat" not in rec["position"]: print(f"[ FAIL ] {name} needs the site lat/lon"); ok = False; continue
        if k == "onvif": print(f"[ skip ] {name} streams exist only while mainship runs: open one with ffmpeg or the VMS"); continue
        try:
            if k == "sapient":
                from .sapient import SapientSink
                s = SapientSink(o, geo, (cfg.get("site") or {}).get("name")); s.start(); time.sleep(2); s.put([rec]); time.sleep(2)
                err = None if s.stats["connected"] else (s.stats["last_error"] or "not connected")
            else:
                s = KINDS[k](o); s.send([dict(rec, target_id="TEST") if k == "cot" else rec])
                time.sleep(1.0 if k == "mqtt" else 0.1); err = s.stats.get("last_error")
            print(f"[ {'warn' if err else ' ok '} ] {name} {err or 'sent - look for MAINSHIP TEST / TEST - mainship output test'}")
            s.stop = True; s.close()
        except Exception as e:
            print(f"[ FAIL ] {name} {type(e).__name__}: {e}"[:200]); ok = False
    return 0 if ok else 1
