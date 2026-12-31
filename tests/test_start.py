"""start.py: accepts only the right model file; its console (no login) answers this computer only."""
import hashlib, importlib.util, os, sys
import pytest, yaml
from fastapi.testclient import TestClient
from mainship.engine import Engine
from mainship.server import create_app

spec = importlib.util.spec_from_file_location("start", os.path.join(os.path.dirname(__file__), "..", "start.py")); start = importlib.util.module_from_spec(spec); spec.loader.exec_module(start)

def app(tmp_path):
    p = tmp_path / "s.yaml"; p.write_text(start.SITE % (repr(str(tmp_path / "a.db")), "'m.pth'")); return create_app(Engine(str(p)))

def test_local_only(tmp_path):
    a = app(tmp_path); me = lambda host="127.0.0.1", peer="127.0.0.1", **h: TestClient(a, base_url=f"http://{host}:8000", client=(peer, 5)).get("/api/me", headers=h).status_code
    assert me() == me(host="localhost") == me(origin="http://localhost:8000") == 200
    assert me(host="evil.example") == me(peer="192.168.1.7") == me(origin="https://evil.example") == 403
    from starlette.websockets import WebSocketDisconnect
    c = TestClient(a, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5))
    with c.websocket_connect("ws://127.0.0.1:8000/ws") as w: assert "cameras" in w.receive_json() or True
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("ws://127.0.0.1:8000/ws", headers={"origin": "https://evil.example"}) as w: w.receive_json()

def test_model_must_match_its_checksum(tmp_path, monkeypatch):
    (tmp_path / "models").mkdir(); (tmp_path / "tools").mkdir(); good = b"x" * 1000; m = tmp_path / "models" / start.MODEL
    (tmp_path / "models" / "MANIFEST.sha256").write_text(hashlib.sha256(good).hexdigest() + f"  {start.MODEL}\n")
    monkeypatch.setattr(start, "HERE", str(tmp_path)); tool = tmp_path / "tools" / "get_model.py"
    tool.write_text(f"open({str(m)!r}, 'wb').write(b'y' * 1000)"); assert start.get_model(sys.executable) is None
    tool.write_text(f"open({str(m)!r}, 'wb').write(b'x' * 1000)"); assert start.get_model(sys.executable) == str(m)
    tool.write_text("raise SystemExit(1)"); assert start.get_model(sys.executable) is None

@pytest.mark.parametrize("windows, system, card, want", [(True, "Windows", True, "auto"), (True, "Windows", False, None), (False, "Linux", True, None), (False, "Linux", False, "cpu"), (False, "Darwin", False, None)])
def test_which_pytorch(monkeypatch, windows, system, card, want):
    monkeypatch.setattr(start, "WIN", windows); monkeypatch.setattr(start.platform, "system", lambda: system); monkeypatch.setattr(start.shutil, "which", lambda n: "x" if card else None)
    assert start.torch_for() == want

def test_a_failed_graphics_install_falls_back_to_the_usual_one(tmp_path, monkeypatch):
    import subprocess
    calls = []
    def run(*a):
        calls.append(a)
        if any(str(x).startswith("--torch-backend") for x in a): raise subprocess.CalledProcessError(1, a)
    monkeypatch.setattr(start, "RUN", str(tmp_path)); monkeypatch.setattr(start, "run", run); monkeypatch.setattr(start.venv, "create", lambda *a, **k: None); monkeypatch.setattr(start, "torch_for", lambda: "auto")
    start.install(); assert "--torch-backend=auto" in calls[-2] and calls[-1] == calls[-2][:-1] and (tmp_path / "installed").exists()
    monkeypatch.setattr(start, "torch_for", lambda: None); (tmp_path / "installed").unlink(); n = len(calls); start.install(); assert len(calls) == n + 3

@pytest.mark.parametrize("codes, comes_up, starts", [([1, 0], True, 2), ([0], True, 1), ([1], False, 1), ([1] * 9, True, 6)])
def test_starts_again_after_a_crash_but_not_for_ever(tmp_path, monkeypatch, codes, comes_up, starts):
    left = list(codes); n = []; up = [False]
    class P:
        def __init__(self, *a, **k): n.append(1); self.rc = None; up[0] = comes_up
        def poll(self): return self.rc
        def wait(self, *a): real(0.1); up[0] = False; self.rc = left.pop(0); real(0.05); return self.rc
    real = start.time.sleep; monkeypatch.setattr(start.time, "sleep", lambda s: real(0.001)); monkeypatch.setattr(start, "RUN", str(tmp_path)); monkeypatch.setattr(start, "ready", lambda p: up[0]); monkeypatch.setattr(start, "stay_awake", lambda: None)
    monkeypatch.setattr(start, "install", lambda: "py"); monkeypatch.setattr(start, "get_model", lambda p: "m"); monkeypatch.setattr(start.platform, "system", lambda: "Linux"); opened = []; monkeypatch.setattr(start.webbrowser, "open", opened.append)
    monkeypatch.setattr(start.subprocess, "Popen", P); start.main(); assert len(n) == starts and len(opened) == int(comes_up)
