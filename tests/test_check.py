"""Pre-flight check (`python -m mainship check`): a good site passes, common set-up mistakes FAIL."""
import os, shutil, subprocess
import cv2, numpy as np, pytest, yaml
from mainship.check import run_checks, FAIL, OK, WARN
from mainship.auth import add_user, new_totp_secret

def _video(p, n=12):
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 15, (320, 240))
    for i in range(n): w.write(np.full((240, 320, 3), i * 10, np.uint8))
    w.release()

def _site(tmp, **over):
    _video(tmp / "a.mp4"); _video(tmp / "b.mp4")
    cfg = dict(site=dict(lat=42.0, lon=24.9, alt=160), clock="video", detector=dict(kind="motion"),
               auth=dict(users="users.yaml"), remote_id=dict(kind="http", key="x" * 32),
               cameras=[dict(id="a", source="a.mp4", pos=[0, 0, 10], azimuth=0, elevation=5, hfov=30, width=320, height=240),
                        dict(id="b", source="b.mp4", pos=[300, 0, 10], azimuth=350, elevation=5, hfov=30, width=320, height=240)])
    cfg.update(over); p = tmp / "site.yaml"; yaml.safe_dump(cfg, open(p, "w")); return str(p)

def _by(res): return {n: s for s, n, _ in res}

def test_good_site_ready(tmp_path):
    p = _site(tmp_path); add_user(str(tmp_path / "users.yaml"), "ops", "long-password-1", "admin", new_totp_secret())
    r = _by(run_checks(p, load_models=False, cam_timeout=3))
    assert FAIL not in r.values(), r
    assert r["camera a"] == OK and r["camera b"] == OK and r["two-factor"] == OK and r["remote id"] == OK

def test_common_mistakes_fail(tmp_path):
    p = _site(tmp_path, remote_id=dict(kind="http", key="CHANGE-ME-long-random-string"),
              detector=dict(kind="hybrid", det="models/nope.pth"))
    cfg = yaml.safe_load(open(p)); cfg["cameras"][1]["source"] = "missing.mp4"; yaml.safe_dump(cfg, open(p, "w"))
    r = _by(run_checks(p, load_models=False, cam_timeout=3))
    assert r["camera a"] == OK and r["camera b"] == FAIL
    assert r["remote id"] == FAIL and r["model det"] == FAIL and r["logins"] == FAIL   # example key, missing model, no users

def test_wrong_resolution_and_no_2fa_warn(tmp_path):
    p = _site(tmp_path); add_user(str(tmp_path / "users.yaml"), "ops", "long-password-1", "admin")
    cfg = yaml.safe_load(open(p)); cfg["cameras"][0]["width"] = 1280; yaml.safe_dump(cfg, open(p, "w"))
    r = _by(run_checks(p, load_models=False, cam_timeout=3))
    assert r["camera a"] == WARN and r["two-factor"] == WARN

@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_tls_files(tmp_path):
    p = _site(tmp_path); add_user(str(tmp_path / "users.yaml"), "ops", "long-password-1", "admin", new_totp_secret())
    c, k = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", k, "-out", c, "-days", "90", "-subj", "/CN=mainship"],
                   check=True, capture_output=True)
    assert _by(run_checks(p, False, 3, str(c), str(k)))["https"] == OK
    assert _by(run_checks(p, False, 3, str(c), str(tmp_path / "none.pem")))["https"] == FAIL
