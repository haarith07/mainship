"""Login hardening: TOTP two-factor, rate limiting."""
import time
from mainship.auth import Auth, RateLimit, add_user, check_totp, new_totp_secret, totp

def test_totp_known_vector():
    # RFC 6238 appendix B, SHA-1, secret "12345678901234567890", T=59 -> 94287082 (8 digits); 6 digits -> 287082
    import base64
    sec = base64.b32encode(b"12345678901234567890").decode()
    assert totp(sec, 59, digits=8) == "94287082" and totp(sec, 59) == "287082"

def test_totp_window():
    s = new_totp_secret(); t = 1_000_000
    assert check_totp(s, totp(s, t), t) and check_totp(s, totp(s, t - 30), t) and not check_totp(s, totp(s, t - 90), t)
    assert not check_totp(s, "", t) and not check_totp(s, "12345", t)

def test_rate_limit_locks_and_clears():
    r = RateLimit(max_fails=3, window=60, lock=100)
    for _ in range(3): r.fail("ip:1", now=0)
    assert r.locked("ip:1", now=10) and not r.locked("ip:1", now=101) and not r.locked("ip:2", now=10)

def test_login_with_2fa(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    users = tmp_path / "users.yaml"; sec = new_totp_secret()
    add_user(str(users), "op", "operator-pass-1", "operator", sec)
    a = Auth(str(users), str(tmp_path / "secret"))
    assert a.attempt("op", "operator-pass-1", ip="a")[1] == "code"              # right password, code needed
    assert a.attempt("op", "operator-pass-1", "000000" if totp(sec) != "000000" else "111111", ip="a")[1] == "code"
    tok, why = a.attempt("op", "operator-pass-1", totp(sec), ip="a")
    assert tok and why is None and a.verify(tok)["name"] == "op"

def test_login_lockout(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    users = tmp_path / "users.yaml"; add_user(str(users), "op", "operator-pass-1", "operator")
    a = Auth(str(users), str(tmp_path / "secret"))
    for _ in range(5): assert a.attempt("op", "wrong", ip="9.9.9.9")[1] == "bad"
    assert a.attempt("op", "operator-pass-1", ip="9.9.9.9")[1] == "locked"      # even the right password, for 10 min
    assert a.attempt("op", "operator-pass-1", ip="8.8.8.8")[1] == "locked"      # the username is locked too
