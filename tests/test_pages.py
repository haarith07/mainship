"""Every console page's own script must at least parse: one stray bracket leaves the operator with an empty screen."""
import glob, os, re, shutil, subprocess
import pytest

PAGES = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "mainship", "web", "*.html")))

@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("page", PAGES, ids=os.path.basename)
def test_scripts_parse(page, tmp_path):
    for i, js in enumerate(re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", open(page, encoding="utf-8").read(), re.S)):
        f = tmp_path / f"{i}.js"; f.write_text(js, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True); assert r.returncode == 0, r.stderr
