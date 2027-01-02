"""Settings survive a power cut, and a damaged login file never opens the door."""
import os, pytest, yaml
from mainship import keep
from mainship.auth import Auth, add_user

def test_there_is_never_half_a_file(tmp_path, monkeypatch):
    p = str(tmp_path / "a.yaml"); keep.write(p, "old"); real = os.replace
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("power cut")))
    with pytest.raises(OSError): keep.write(p, "new")
    assert open(p).read() == "old"; monkeypatch.setattr(os, "replace", real); keep.write(p, "new"); assert open(p).read() == "new" and os.listdir(tmp_path) == ["a.yaml"]
@pytest.mark.skipif(os.name == "nt", reason="file rights work differently on Windows")
def test_secrets_are_for_us_alone_and_rights_never_get_looser(tmp_path):
    p = str(tmp_path / "s"); open(p + ".part", "w").write("x"); os.chmod(p + ".part", 0o666); keep.write(p, "k", private=True); assert os.stat(p).st_mode & 0o777 == 0o600
    keep.write(p, "k2"); assert os.stat(p).st_mode & 0o777 == 0o600
@pytest.mark.parametrize("left", [b"", b"\n", b"abc", b"\xff\xfe\x00"])
def test_an_empty_secret_is_never_signed_with(tmp_path, left):
    u, s = str(tmp_path / "u.yaml"), str(tmp_path / "secret"); add_user(u, "boss", "a-long-password", "admin"); open(s, "wb").write(left); a = Auth(u, s); assert len(a.key) == 64
    b = Auth(u, s); assert b.key == a.key; a.key = left.strip(); forged = a.token("boss", "admin"); assert b.verify(forged) is None
def test_a_role_taken_away_is_gone_at_once(tmp_path):
    u, s = str(tmp_path / "u.yaml"), str(tmp_path / "secret"); add_user(u, "sam", "a-long-password", "admin"); a = Auth(u, s); t = a.attempt("sam", "a-long-password")[0]; assert a.verify(t)["role"] == "admin"
    add_user(u, "sam", "a-long-password", "viewer"); assert a.verify(t)["role"] == "viewer"; keep.write(u, yaml.safe_dump(dict(users={})), private=True); assert a.verify(t) is None
def test_a_ruined_calibration_does_not_stop_the_start(tmp_path):
    from mainship.engine import load_cameras
    c = dict(cameras=[dict(id="yard", pos=[0, 0, 5], azimuth=10, elevation=5, hfov=60)])
    for bad in (b"", b"yard: {azimuth: [", b"\xff\xfe", b"just words"): (tmp_path / "calibration.yaml").write_bytes(bad); assert load_cameras(c, str(tmp_path))[0][0].azimuth == 10
def test_nothing_else_writes_settings_in_place():
    import glob, mainship, re
    for f in glob.glob(os.path.join(os.path.dirname(mainship.__file__), "*.py")): assert not re.search(r'open\([^)]*(path|cal|users|self\.file)[^)]*,\s*"w"', open(f, encoding="utf-8").read()), f
