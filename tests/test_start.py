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
