"""The sample clip: fetched from its own address, checked before use, and never mistaken for a real drone."""
import hashlib, os, pytest, yaml
from starlette.testclient import TestClient
from mainship import sample
from mainship.engine import Engine
from mainship.server import create_app
from mainship.outputs import records

def test_a_changed_clip_is_not_used(tmp_path):
    f = tmp_path / "other.mp4"; f.write_bytes(b"not the clip")
    with pytest.raises(ValueError, match="changed"): sample.get(str(tmp_path), f.as_uri())
    with pytest.raises(ValueError, match="downloaded"): sample.get(str(tmp_path), (tmp_path / "gone.mp4").as_uri())
    assert not os.path.exists(tmp_path / "sample.mp4")
def test_it_is_a_camera_like_any_other_but_never_a_real_alarm(tmp_path, monkeypatch):
    f = tmp_path / "clip.mp4"; f.write_bytes(b"clip"); monkeypatch.setattr(sample, "SHA", hashlib.sha256(b"clip").hexdigest()); monkeypatch.setattr(sample, "get", lambda d, get=sample.get: get(d, f.as_uri()))
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="x", lat=0.0, lon=0.0, alt=0), clock="wall", db=str(tmp_path / "t.db"), auth=False, local_only=True, detector=dict(kind="motion"), cameras=[]), sort_keys=False))
    e = Engine(str(p)); c = TestClient(create_app(e), client=("127.0.0.1", 5), base_url="http://127.0.0.1"); r = c.post("/api/setup/sample"); assert r.status_code == 200, r.text; assert c.post("/api/setup/sample").status_code == 400
    w = e.workers[0]; w.stop = True; assert w.cam.id == "Sample" and w.loop and yaml.safe_load(p.read_text())["cameras"][0]["id"] == "Sample"
    told = []; e.proof.phone.tell = lambda *a, **k: told.append(a); e.proof.alert(1, 0, "Sample", None, None, None); assert not told; e.proof.alert(2, 0, "yard", None, None, None); assert told
    t = lambda cams: dict(targets=[dict(id=1, live=True, verdict=dict(type="drone", type_conf=.9, pattern="x", rejected=False, confirmed=True), cameras=cams, label="Drone", boxes=[])], t=1, site={}, cameras=[]); assert not list(records(t(["Sample"])))
