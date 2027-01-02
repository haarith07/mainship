"""Login for the console. Users live in a YAML file with salted PBKDF2 hashes; sessions are HMAC-signed cookies.
Roles: admin (everything), operator (decide alerts, calibrate), viewer (watch only).
  python -m mainship adduser <name> --role operator --users config/users.yaml [--totp]
Two-factor: --totp gives the user a 6-digit authenticator-app code (RFC 6238 TOTP, any app: Google/Microsoft
Authenticator, 1Password...). Failed logins are rate-limited per IP and per username."""
import base64, hashlib, hmac, json, os, secrets, struct, time, threading
from collections import defaultdict, deque
import yaml
from . import keep

ROLES = ("viewer", "operator", "admin")
ITER = 200_000
SESSION_S = 12 * 3600
MAX_FAILS = 5          # failed logins allowed per IP (and per username) in FAIL_WINDOW_S before a lock-out
FAIL_WINDOW_S = 600
LOCK_S = 600

# ---------- TOTP (RFC 6238), no dependency ----------
def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")

def totp(secret, t=None, step=30, digits=6):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    h = hmac.new(key, struct.pack(">Q", int((time.time() if t is None else t) // step)), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)

def check_totp(secret, code, t=None):
    """Accept the current 30 s code and one step either side (clock drift)."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != 6: return False
    now = time.time() if t is None else t
    return any(hmac.compare_digest(totp(secret, now + d * 30), code) for d in (-1, 0, 1))

def totp_uri(name, secret, issuer="mainship"):
    return f"otpauth://totp/{issuer}:{name}?secret={secret}&issuer={issuer}&digits=6&period=30"

class RateLimit:
    """Failed attempts per key in a sliding window; LOCK_S lock-out after MAX_FAILS."""
    def __init__(self, max_fails=MAX_FAILS, window=FAIL_WINDOW_S, lock=LOCK_S):
        self.max, self.window, self.lock = max_fails, window, lock
        self.fails = defaultdict(deque); self.until = {}; self.mu = threading.Lock()
    def locked(self, key, now=None):
        now = time.monotonic() if now is None else now
        with self.mu: return self.until.get(key, 0) > now
    def fail(self, key, now=None):
        now = time.monotonic() if now is None else now
        with self.mu:
            q = self.fails[key]; q.append(now)
            while q and q[0] < now - self.window: q.popleft()
            if len(q) >= self.max: self.until[key] = now + self.lock; q.clear()
    def ok(self, key):
        with self.mu: self.fails.pop(key, None); self.until.pop(key, None)

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return f"pbkdf2_sha256${ITER}${salt}${hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), ITER).hex()}"

def check_pw(pw, stored):
    try: _, it, salt, h = stored.split("$")
    except ValueError: return False
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), int(it)).hex(), h)

class Auth:
    def __init__(self, users_path, secret_path):
        self.users_path = users_path
        self.key = self._secret(secret_path)
        self.limit = RateLimit()
    @staticmethod
    def _secret(path):
        """What logins are signed with. A file a power cut left empty must never become an empty key, which anybody could sign with: a short one is replaced, and everybody signs in again."""
        try:
            with open(path, encoding="utf-8") as f: k = f.read().strip()
        except (OSError, UnicodeDecodeError): k = ""
        if len(k) < 32: k = secrets.token_hex(32); keep.write(path, k, private=True)
        return k.encode()
    def users(self):
        return (yaml.safe_load(open(self.users_path, encoding="utf-8")) or {}).get("users", {}) if os.path.exists(self.users_path) else {}
    def login(self, name, pw, code=None, ip="?"):
        """-> session token, or None."""
        return self.attempt(name, pw, code, ip)[0]
    def attempt(self, name, pw, code=None, ip="?"):
        """-> (token, None) or (None, reason): 'locked' | 'bad' | 'code' (2FA code needed or wrong)."""
        keys = ("ip:" + ip, "user:" + name)
        if any(self.limit.locked(k) for k in keys): return None, "locked"
        u = self.users().get(name)
        if not u or not check_pw(pw, u["hash"]):
            for k in keys: self.limit.fail(k)
            time.sleep(0.5); return None, "bad"                                     # slow down guessing
        if u.get("totp"):
            if not code: return None, "code"                                        # right password: ask for the code
            if not check_totp(u["totp"], code):
                for k in keys: self.limit.fail(k)
                time.sleep(0.5); return None, "code"
        for k in keys: self.limit.ok(k)
        return self.token(name, u.get("role", "viewer")), None
    def token(self, name, role):
        body = base64.urlsafe_b64encode(json.dumps(dict(u=name, r=role, exp=int(time.time()) + SESSION_S)).encode()).decode()
        return body + "." + hmac.new(self.key, body.encode(), hashlib.sha256).hexdigest()
    def verify(self, tok):
        try:
            body, sig = tok.rsplit(".", 1)
            if not hmac.compare_digest(sig, hmac.new(self.key, body.encode(), hashlib.sha256).hexdigest()): return None
            d = json.loads(base64.urlsafe_b64decode(body))
            u = self.users().get(d["u"])
            if d["exp"] < time.time() or not u: return None
            return dict(name=d["u"], role=u.get("role", "viewer"))             # as it is now, not as it was at sign-in
        except Exception: return None

def add_user(path, name, pw, role, totp_secret=None):
    if role not in ROLES: raise ValueError(f"role must be one of {ROLES}")
    data = (yaml.safe_load(open(path, encoding="utf-8")) or {}) if os.path.exists(path) else {}
    data.setdefault("users", {})[name] = dict(hash=hash_pw(pw), role=role, **({"totp": totp_secret} if totp_secret else {}))
    keep.write(path, yaml.safe_dump(data), private=True)
