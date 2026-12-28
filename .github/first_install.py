"""The one-line install, on a computer that has nothing: runs the script, starts mainship from the starter it made, waits for the console. Twice: the second is an update."""
import os, pathlib, subprocess, sys, time, urllib.request
win = os.name == "nt"; here = pathlib.Path(__file__).resolve().parents[1]; tmp = pathlib.Path(sys.argv[1]).resolve(); tmp.mkdir(exist_ok=True); d = tmp / "Zoë B" / "mainship"; d.parent.mkdir(exist_ok=True)
src = tmp / ("m.zip" if win else "m.tar.gz"); subprocess.run(["git", "archive", "--prefix=mainship-main/", "-o", str(src), "HEAD"], cwd=here, check=True)
env = dict(os.environ, MAINSHIP_DIR=str(d), MAINSHIP_SRC=src.as_uri(), MAINSHIP_NO_START="1")
if win: env["MAINSHIP_SRC"] = "http://127.0.0.1:8099/m.zip"; web = subprocess.Popen([sys.executable, "-m", "http.server", "8099", "--bind", "127.0.0.1", "-d", str(tmp)])
get = lambda: subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"Get-Content -Raw '{here / 'install' / 'get.ps1'}' | iex"] if win else ["sh", "-c", f"cat '{here}/install/get.sh' | sh"], env=env, check=True)
get(); (d / ".run" / "site.yaml").write_text("mine") ; get(); assert (d / ".run" / "site.yaml").read_text() == "mine", "an update must keep the site"; (d / ".run" / "site.yaml").unlink()
p = subprocess.Popen([str(d / ("mainship.bat" if win else "mainship.command"))], stdin=subprocess.DEVNULL, start_new_session=not win); t = time.time()
try:
    while True:
        if p.poll() is not None: sys.exit(f"stopped by itself ({p.returncode})")
        try: urllib.request.urlopen("http://127.0.0.1:8000/api/me", timeout=5).read(); break
        except OSError:
            if time.time() - t > 1200: sys.exit("no console after 20 minutes")
            time.sleep(2)
    print(f"console up after {time.time() - t:.0f} s")
finally:
    if win: subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)]); web.terminate()
    else:
        import signal; os.killpg(p.pid, signal.SIGTERM)
