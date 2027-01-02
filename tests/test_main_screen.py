"""The main screen: every part its script uses is on the page, every menu entry opens, and the picture is big enough to judge."""
import os, re, types, cv2, numpy as np, yaml, pytest
from starlette.testclient import TestClient
from mainship.engine import Engine, CameraWorker
from mainship.server import create_app
import mainship
PAGE = open(os.path.join(os.path.dirname(mainship.__file__), "web", "index.html"), encoding="utf-8").read()

def test_every_part_the_script_uses_is_there():
    made = {"img-", "st-"}; ids = set(re.findall(r'id="([\w-]+)"', PAGE)); used = set(re.findall(r"\$\('([\w-]+)'\)", PAGE)) - made
    assert used and not used - ids, used - ids
def test_every_menu_entry_opens(tmp_path):
    p = tmp_path / "site.yaml"; p.write_text(yaml.safe_dump(dict(site=dict(name="x", lat=53.0, lon=-2.0, alt=0), db=str(tmp_path / "t.db"), auth=False, local_only=True, cameras=[])))
    c = TestClient(create_app(Engine(str(p))), client=("127.0.0.1", 5), base_url="http://127.0.0.1"); menu = PAGE[PAGE.index('id="mnu"'):PAGE.index("</nav>")]; links = re.findall(r'href="(/\w+)"', menu)
    assert len(links) >= 5 and all(c.get(u).status_code == 200 for u in links), links
@pytest.mark.parametrize("w,h,out", [(1920, 1080, 1280), (3840, 2160, 1280), (640, 360, 640), (1280, 720, 1280)])
def test_the_picture_is_large_but_never_blown_up(w, h, out):
    me = types.SimpleNamespace(alerting={1}, tracker=types.SimpleNamespace(interval=1), jpeg=None, _where=lambda i, d, f, s=None: d.xyxy()); f = np.zeros((h, w, 3), "uint8"); keep = f.copy()
    d = types.SimpleNamespace(xyxy=lambda: (w * .4, h * .4, w * .5, h * .5)); CameraWorker._preview(me, f, {1: (None, d, dict(pattern="hovering", confirmed=True, type="drone"), [])})
    im = cv2.imdecode(np.frombuffer(me.jpeg, "uint8"), 1); assert im.shape[1] == out and im.max() > 150 and (f == keep).all()      # the camera's own frame is not drawn on
def test_events_the_screen_tells_are_ones_we_write():
    src = "".join(open(os.path.join(r, f), encoding="utf-8").read() for r, _, F in os.walk(os.path.dirname(mainship.__file__)) for f in F if f.endswith(".py"))
    told = set(re.findall(r"[{,\s](\w+):(?:e|\(e,d\)|\(\))=>", PAGE[PAGE.index("const TELL="):PAGE.index("async function log()")]))
    assert len(told) > 8 and not [k for k in told if f'"{k}"' not in src and k != "step_undone"], [k for k in told if f'"{k}"' not in src]
