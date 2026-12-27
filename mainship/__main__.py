"""mainship command line.
  python -m mainship run   <site.yaml> [--port 8000]   live system + console at http://localhost:8000
  python -m mainship eval  <site dir>                   score a synthetic site against ground truth
  python -m mainship adduser <name> --role operator     add a console login (users file next to the site file)
  python -m mainship find-cameras                       list the ONVIF cameras on this network
  python -m mainship add-camera <site.yaml> --host 192.168.1.20 --user admin     connect a camera and add it to the site
  python -m mainship check <site.yaml> [--cert --key]   pre-flight health check (cameras, models, receivers, logins, TLS, clock)
  python -m mainship test-outputs <site.yaml>          send one TEST detection to each output (TAK, MQTT, webhook, XProtect)
"""
import argparse, sys

def main():
    ap = argparse.ArgumentParser(prog="mainship"); sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("config"); r.add_argument("--host", default="127.0.0.1"); r.add_argument("--port", type=int, default=8000)
    r.add_argument("--cert", default=None, help="TLS certificate (PEM): serve HTTPS directly"); r.add_argument("--key", default=None, help="TLS private key (PEM)")
    e = sub.add_parser("eval"); e.add_argument("site")
    u = sub.add_parser("adduser", help="create or update a console login")
    u.add_argument("name"); u.add_argument("--role", default="operator", choices=["viewer", "operator", "admin"])
    u.add_argument("--users", default="config/users.yaml"); u.add_argument("--password", default=None)
    u.add_argument("--totp", action="store_true", help="turn on two-factor login (authenticator app)")
    c = sub.add_parser("check", help="pre-flight health check before going live")
    c.add_argument("config"); c.add_argument("--cert", default=None); c.add_argument("--key", default=None)
    c.add_argument("--no-models", action="store_true", help="skip loading the models (faster)")
    c.add_argument("--cam-timeout", type=float, default=8.0)
    t = sub.add_parser("test-outputs", help="send one clearly-marked TEST detection to each output")
    t.add_argument("config"); t.add_argument("--kinds", nargs="*", default=None, help="only these kinds (sapient, onvif are opt-in)")
    f = sub.add_parser("find-cameras", help="list ONVIF cameras on this network"); f.add_argument("--seconds", type=float, default=4.0)
    n = sub.add_parser("add-camera", help="test a camera and add it to the site file")
    n.add_argument("config"); n.add_argument("--name", default=None, help="what to call it, e.g. north_gate")
    n.add_argument("--host", help="the camera's address (ONVIF, or with --make)"); n.add_argument("--user", default=None)
    n.add_argument("--make", default=None, help="for cameras without ONVIF: hikvision, dahua, axis, reolink, tapo ...")
    n.add_argument("--channel", type=int, default=1, help="camera number on a recorder (NVR/DVR)")
    n.add_argument("--url", default=None, help="a stream address, or a webcam number (0)")
    n.add_argument("--onvif-url", default=None, help="ONVIF address if it is not http://<host>/onvif/device_service")
    for s in (sys.stdout, sys.stderr):                             # a Windows log file can't hold every character: never stop over one
        if hasattr(s, "reconfigure"): s.reconfigure(errors="replace")
    a = ap.parse_args()
    if a.cmd in ("find-cameras", "add-camera"):
        from . import camera_cli
        sys.exit(camera_cli.find(a.seconds) if a.cmd == "find-cameras" else camera_cli.add(a))
    if a.cmd == "test-outputs":
        from .testout import run as test_outputs
        sys.exit(test_outputs(a.config, a.kinds))
    if a.cmd == "check":
        from .check import run_checks, print_report
        sys.exit(print_report(run_checks(a.config, not a.no_models, a.cam_timeout, a.cert, a.key)))
    if a.cmd == "run":
        import uvicorn
        from .engine import Engine
        from .server import create_app
        eng = Engine(a.config).start()
        if bool(a.cert) != bool(a.key): sys.exit("give both --cert and --key")
        from . import __version__
        from .detect import runs_on
        print(f"mainship {__version__} · {len(eng.workers)} cameras · console: {'https' if a.cert else 'http'}://{a.host}:{a.port}"); print(runs_on(), flush=True)
        uvicorn.run(create_app(eng), host=a.host, port=a.port, log_level="warning", ssl_certfile=a.cert, ssl_keyfile=a.key)
    elif a.cmd == "adduser":
        import getpass
        from .auth import add_user
        pw = a.password or getpass.getpass(f"password for {a.name}: ")
        if len(pw) < 10: sys.exit("use at least 10 characters")
        from .auth import new_totp_secret, totp_uri
        sec = new_totp_secret() if a.totp else None
        add_user(a.users, a.name, pw, a.role, sec); print(f"saved {a.name} ({a.role}) to {a.users}")
        if sec:
            print("two-factor on. Add this to an authenticator app (scan as a QR, or type the key):")
            print("  key:", sec); print("  uri:", totp_uri(a.name, sec))
    elif a.cmd == "eval":
        import runpy; sys.argv = ["evaluate_site", a.site]
        from tools import evaluate_site; evaluate_site.main(a.site)

if __name__ == "__main__": main()
