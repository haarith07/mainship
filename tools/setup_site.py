"""One-command site setup: python tools/setup_site.py --dir site --admin ops

Makes <dir>/site.yaml from the example (with a fresh random Remote ID receiver key), creates the first admin login
with two-factor (prints the authenticator key + otpauth URI to scan), then runs the pre-flight check.
Then start it, sign in, and press Add camera:
    python -m mainship run <dir>/site.yaml --host 0.0.0.0   (or: docker compose up -d)
"""
import argparse, getpass, os, secrets, shutil, sys
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from mainship.auth import add_user, new_totp_secret, totp_uri
from mainship.check import run_checks, print_report


def start_empty(s):
    """The example's cameras, outputs and flight-data receiver are made up: keep them as commented examples, so a new site
    doesn't try to reach machines that aren't there. Cameras are added in the console (Add camera)."""
    out, off = [], False
    for l in s.split("\n"):
        key = l.split(":")[0] if l[:1] not in (" ", "#", "") else None
        if key is not None: off = key in ("cameras", "outputs", "flight_data")
        out.append("# " + l if off and l.strip() and not l.startswith("#") else l)
    return "\n".join(out).rstrip("\n") + "\n\ncameras: []\n"


def setup(d, admin, password, models_dir=None, force=False):
    os.makedirs(d, exist_ok=True)
    site = os.path.join(d, "site.yaml")
    if os.path.exists(site) and not force:
        print(f"{site} exists — leaving it (use --force to start over)")
    else:
        s = open(os.path.join(HERE, "config", "example_site.yaml"), encoding="utf-8").read()
        s = s.replace("CHANGE-ME-long-random-string", secrets.token_urlsafe(32))
        m = models_dir or os.path.join(HERE, "models")
        try: rel = os.path.relpath(m, d)
        except ValueError: rel = os.path.abspath(m)                # Windows: the site is on another drive
        s = s.replace("models/", rel.replace(os.sep, "/") + "/")
        s = start_empty(s)
        with os.fdopen(os.open(site, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: f.write(s)
        print(f"wrote {site} (Remote ID receiver key generated)")
    users = os.path.join(d, "users.yaml")
    sec = new_totp_secret()
    add_user(users, admin, password, "admin", sec)
    print(f"admin login '{admin}' created with two-factor.\n  authenticator key: {sec}\n  or scan: {totp_uri(admin, sec)}")
    return site


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default="site"); ap.add_argument("--admin", default="admin")
    ap.add_argument("--password-stdin", action="store_true", help="read the admin password from stdin (scripts)")
    ap.add_argument("--models", default=None, help="folder with det_rfdetr_v01_final.pth (python tools/get_model.py) (default: the models folder here)")
    ap.add_argument("--force", action="store_true")
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"): s.reconfigure(errors="replace")
    a = ap.parse_args()
    pw = sys.stdin.readline().strip() if a.password_stdin else getpass.getpass(f"password for {a.admin} (12+ characters): ")
    if len(pw) < 12: sys.exit("password too short: use 12+ characters")
    site = setup(a.dir, a.admin, pw, a.models, a.force)
    print("\npre-flight check (add cameras in the console, then re-run `python -m mainship check` until READY):\n")
    print_report(run_checks(site, load_models=False, cam_timeout=3))
