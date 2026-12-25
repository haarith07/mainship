"""The model download survives a busy server, a broken-off file and a second run. Served by the test itself."""
import hashlib, http.server, importlib.util, os, threading
import pytest

A, B = os.urandom(3000), os.urandom(2000)

@pytest.fixture
def tool(tmp_path, monkeypatch):
    f = os.path.join(os.path.dirname(__file__), "..", "tools", "get_model.py"); sp = importlib.util.spec_from_file_location("get_model", f); g = importlib.util.module_from_spec(sp); sp.loader.exec_module(g)
    plan, asked = [], []                                        # what the server does with the next requests; "" = answer properly
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            asked.append(self.path); do = plan.pop(0) if plan else ""; body = {"/m0": A, "/m1": B}.get(self.path)
            if do == "busy" or body is None: self.send_response(503 if do == "busy" else 404); self.send_header("Content-Length", "0"); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body[:700] if do == "cut" else body)
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(g, "RAW", f"http://127.0.0.1:{s.server_port}/"); monkeypatch.setattr(g, "MODELS", str(tmp_path)); monkeypatch.setattr(g, "WAITS", (0, 0, 0)); monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield g, plan, asked, tmp_path
    s.shutdown(); s.server_close()

WANT = hashlib.sha256(A + B).hexdigest()

def test_busy_and_broken_off(tool):
    g, plan, asked, d = tool; plan += ["busy", "busy", "", "cut"]
    assert g.get("m.pth", ["m0", "m1"], WANT) and (d / "m.pth").read_bytes() == A + B and sorted(os.listdir(d)) == ["m.pth"]

def test_second_run_carries_on(tool, capsys):
    g, plan, asked, d = tool; plan += [""] + ["busy"] * 4
    assert not g.get("m.pth", ["m0", "m1"], WANT) and "carries on" in capsys.readouterr().out and not (d / "m.pth").exists()
    assert g.get("m.pth", ["m0", "m1"], WANT) and asked.count("/m0") == 1

def test_wrong_file_is_never_saved(tool):
    g, plan, asked, d = tool; assert not g.get("m.pth", ["m0", "m1"], "0" * 64) and os.listdir(d) == []
    assert not g.get("n.pth", ["nope"], WANT) and asked.count("/nope") == 1       # not there: no point in asking again
