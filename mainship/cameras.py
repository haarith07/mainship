"""Get video out of (almost) any camera.

- LiveSource: keeps only the NEWEST frame of a live stream and reconnects by itself, for as long as mainship runs.
- discover(): finds ONVIF cameras on this network (WS-Discovery). It asks who is there; it never tries passwords.
- stream_uris(): asks one ONVIF camera for its RTSP addresses, with the login you give it.
- stream_url(): RTSP address patterns for common makes, for cameras without ONVIF.
Standard library + OpenCV only."""
import base64, hashlib, ipaddress, os, re, select, socket, threading, time, urllib.error, urllib.parse, urllib.request, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

LIVE = ("rtsp://", "rtsps://", "http://", "https://", "rtmp://", "udp://", "tcp://", "srt://")

FROZEN_S = 5.0

def normalise(source):
    """'0' -> 0 (webcam index); everything else unchanged."""
    return int(source) if isinstance(source, str) and source.strip().isdigit() else source

def is_live(source):
    """Webcam or network stream (reconnect, newest frame only) as opposed to a recorded file."""
    s = normalise(source)
    return isinstance(s, int) or (isinstance(s, str) and (s.lower().startswith(LIVE) or s.startswith("/dev/video")))

def hide_login(source):
    """The address without its user name and password, for screens and logs."""
    return re.sub(r"(?<=://)[^/@]+@", "", str(source))

def challenge(head):
    """The login a camera's 401 answer asks for: SHA-256 if it offers that, else MD5, as a dict, or None (basic, or none)."""
    D = [{k.lower(): a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,"]+))', x)} for x in re.findall(r"(?im)^WWW-Authenticate:[ \t]*Digest ([^\r\n]*)", head)]
    D = [d for d in D if d.get("algorithm", "MD5").upper() in ("MD5", "SHA-256")]
    return max(D, key=lambda d: d.get("algorithm", "MD5").upper() == "SHA-256", default=None)

def answer(c, user, password, method, uri, count=1):
    """RFC 7616 / 2617 digest answer to that challenge, as a header line."""
    sha = c.get("algorithm", "MD5").upper() == "SHA-256"; h = lambda x: (hashlib.sha256 if sha else hashlib.md5)(x.encode()).hexdigest()
    realm, nonce = c.get("realm", ""), c.get("nonce", ""); qop = "auth" in re.split(r"[\s,]+", c.get("qop", "")); cn, nc = os.urandom(8).hex(), f"{count:08x}"
    resp = h(h(f"{user}:{realm}:{password}") + f":{nonce}:" + (f"{nc}:{cn}:auth:" if qop else "") + h(f"{method}:{uri}"))
    return (f'Authorization: Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{resp}"' + (", algorithm=SHA-256" if sha else "")
            + (f', qop=auth, nc={nc}, cnonce="{cn}"' if qop else "") + (f', opaque="{c["opaque"]}"' if "opaque" in c else "") + "\r\n")

def _ask_login(sock, clean):
    """Asks the camera about its stream without a login; returns the login it wants (challenge())."""
    sock.sendall(f"DESCRIBE {clean} RTSP/1.0\r\nCSeq: 1\r\nAccept: application/sdp\r\n\r\n".encode()); d = b""
    while b"\r\n\r\n" not in d and len(d) < 65536:
        x = sock.recv(4096)
        if not x: break
        d += x
    head, _, rest = d.partition(b"\r\n\r\n"); m = re.search(rb"(?im)^Content-Length:\s*(\d+)", head); left = min(int(m[1]) if m else 0, 1 << 20) - len(rest)
    while left > 0:                                                    # a page with the refusal: read past it
        x = sock.recv(min(left, 4096))
        if not x: break
        left -= len(x)
    return challenge((head + b"\r\n").decode("latin1"))

def _bare(url):
    p = urllib.parse.urlsplit(url); return p, p.netloc.rpartition("@")[2], p.path + (f"?{p.query}" if p.query else "")

def offers_sha(url, timeout):
    p, real, tail = _bare(url)
    with socket.create_connection((p.hostname, p.port or 554), timeout) as so: c = _ask_login(so, f"rtsp://{real}{tail}")
    return bool(c) and c.get("algorithm", "").upper() == "SHA-256"

def sha_door(url, timeout=8.0):
    """ffmpeg only knows MD5 logins; newer cameras ask for SHA-256. Opens a door on this computer (127.0.0.1, one visitor, then it is gone)
    that passes everything on to the camera and adds the login. Returns the address of that door, which holds no password."""
    p, real, tail = _bare(url); user, pw = (urllib.parse.unquote(x or "") for x in (p.username, p.password))
    ls = socket.create_server(("127.0.0.1", 0)); ls.settimeout(timeout); door = f"127.0.0.1:{ls.getsockname()[1]}"
    def pump(a, b):
        try:
            while x := a.recv(65536): b.sendall(x)
        except OSError: pass
        for q in (a, b):
            try: q.shutdown(socket.SHUT_RDWR)
            except OSError: pass
    def serve():
        try:
            with ls: me, _ = ls.accept()
        except OSError: return
        try:
            with me, socket.create_connection((p.hostname, p.port or 554), timeout) as cam:
                c = _ask_login(cam, f"rtsp://{real}{tail}"); cam.settimeout(None); me.settimeout(None)
                threading.Thread(target=pump, args=(cam, me), daemon=True).start(); f = me.makefile("rb"); n = 0
                while l := f.readline(8192):
                    if l[:1] == b"$":                                  # the player's own reports, mixed into the same connection
                        h = l + f.read(max(0, 4 - len(l))); cam.sendall(h + f.read(max(0, 4 + int.from_bytes(h[2:4], "big") - len(h)))); continue
                    q = l.decode("latin1").replace(door, real, 1).split(); L = []
                    if len(q) != 3: continue
                    while (x := f.readline(8192)).strip():
                        if not x.lower().startswith(b"authorization:"): L.append(x)
                    n += 1; cam.sendall(" ".join(q).encode("latin1") + b"\r\n" + b"".join(L) + (answer(c, user, pw, q[0], q[1], n).encode() if c else b"") + b"\r\n")
        except (OSError, ValueError): pass
    threading.Thread(target=serve, daemon=True).start(); return f"rtsp://{door}{tail}"

def open_capture(source, timeout_s=8.0):
    """Opens a camera, stream or file. An RTSP camera that refuses gets a second try with the newer login, if that is what it asks for."""
    cap = _open(source, timeout_s)
    if not cap.isOpened() and isinstance(source, str) and source.lower().startswith("rtsp://") and "@" in source:
        try:
            if offers_sha(source, min(timeout_s, 5.0)): cap = _open(sha_door(source, timeout_s), timeout_s)
        except (OSError, ValueError): pass
    return cap

def _open(source, timeout_s=8.0):
    import cv2
    s = normalise(source); cap = cv2.VideoCapture()
    try:
        if isinstance(s, int): cap.open(s)
        else: cap.open(s, cv2.CAP_FFMPEG if is_live(s) and not s.startswith("/dev/") else cv2.CAP_ANY,
                       [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(timeout_s * 1000), cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(timeout_s * 1000)])
    except cv2.error:
        pass
    return cap


class LiveSource(threading.Thread):
    """Reads a live stream as fast as it arrives and keeps the newest frame, so a slow detector skips frames
    instead of falling further and further behind. Reconnects with a growing pause (1 -> 15 s).
    Only pictures somebody will look at are unpacked (at most one every EVERY_S, or at once when a reader waits): with big cameras that is most of the work saved."""
    EVERY_S = 0.06
    STEADY_S = 2.0                                             # a lost camera counts as back after this many seconds of new pictures, not after one old one
    def __init__(self, source, timeout_s=8.0, max_wait=15.0, opener=open_capture):
        super().__init__(daemon=True)
        self.source, self.timeout_s, self.max_wait, self.opener = source, timeout_s, max_wait, opener
        self._state, self.reconnects, self.frames = "starting", 0, 0
        self._cond = threading.Condition(); self._latest = None; self._waiting = 0; self._halt = threading.Event(); self._run = None

    @property
    def state(self):
        """'live' only while pictures really arrive: a camera can freeze with its connection still open."""
        with self._cond:
            if self._state != "live": return self._state
            return "no signal" if time.monotonic() - self._latest[1] > FROZEN_S or self._latest[1] - self._run < self.STEADY_S else "live"

    def run(self):
        wait = 1.0; was_live = False
        while not self._halt.is_set():
            cap = self.opener(self.source, self.timeout_s); got = 0
            while cap.isOpened() and not self._halt.is_set():
                if not cap.grab(): break
                now = time.monotonic()
                if got and not self._waiting and now - self._latest[1] < self.EVERY_S: continue
                ok, frame = cap.retrieve()
                if not ok or frame is None: break
                got += 1; self.frames += 1
                if got == 1:
                    if was_live: self.reconnects += 1
                    was_live = True; wait = 1.0
                with self._cond:
                    if self._run is None: self._run = now - self.STEADY_S                      # the very first picture: live at once
                    elif got == 1 or now - self._latest[1] > FROZEN_S: self._run = now         # it was away: wait and see
                    self._state = "live"; self._latest = (self.frames, now, frame); self._cond.notify_all()
            cap.release()
            with self._cond: self._state = "no signal"
            if self._halt.wait(wait): break
            wait = min(self.max_wait, wait * 2)

    def read(self, after=0, timeout=1.0):
        """(number, time it arrived, frame) newer than frame number `after`, or None if nothing new came in time."""
        with self._cond:
            self._waiting += 1
            try: self._cond.wait_for(lambda: self._halt.is_set() or (self._latest is not None and self._latest[0] > after), timeout)
            finally: self._waiting -= 1
            return self._latest if self._latest is not None and self._latest[0] > after else None

    def close(self):
        self._halt.set()
        with self._cond: self._cond.notify_all()


# ---------- cameras without ONVIF: usual addresses ----------
# Main stream (full resolution): far drones need the pixels. Model lines differ, so treat these as first guesses.
# Where a make's own documents name more than one address, all of them, cameras first. {ch} counts from 1, {c0} from 0. Read 26 Dec 2026 in the maker's
# own pages: Hanwha, Milesight, Uniview, Bosch, MOBOTIX, i-PRO, TP-Link (Tapo, VIGI), Digital Watchdog, Avigilon, Reolink. None of it copied from a list others collected.
PATHS = {
    "axis": ("/axis-media/media.amp", "/axis-media/media.amp?camera={ch}"), "hikvision": "/Streaming/Channels/{ch}01", "dahua": "/cam/realmonitor?channel={ch}&subtype=0",
    "amcrest": "/cam/realmonitor?channel={ch}&subtype=0", "hanwha": ("/profile2/media.smp", "/{c0}/profile2/media.smp", "/LiveChannel/{c0}/media.smp"),
    "bosch": ("/?inst=1", "/rtsp_tunnel?line={ch}&inst=1", "/rtsp_tunnel"), "reolink": ("/h264Preview_{ch:02d}_main", "/Preview_{ch:02d}_main"),
    "tapo": "/stream1", "vigi": ("/stream1", "/live/{ch}/1/avm"), "uniview": ("/media/video1", "/unicast/c{ch}/s0/live"), "vivotek": ("/live.sdp", "/live1s1.sdp"),
    "foscam": "/videoMain", "ubiquiti": "/s0", "milesight": "/main", "i-pro": ("/MediaInput/stream_1", "/Src/MediaInput/stream_1/ch_{ch}"),
    "mobotix": ("/stream/profile0", "/stream1", "/mobotix.h264", "/stream0/mobotix.mjpeg"), "avigilon": ("/defaultPrimary?streamType=u", "/defaultPrimary-{c0}?streamType=u"),
    "digital watchdog": ("/channel1", "/profile/profile01", "/stream1/sensor{ch}/", "/rtpvideo1.sdp", "/h264"),
}

# tried after the ones above when nobody knows the make: older or cheaper cameras
MORE_PATHS = ("/h264/ch{ch}/main/av_stream", "/ch{ch}/main/av_stream", "/live0", "/live", "/live/ch00_0", "/11", "/onvif1", "/")
REOLINK_PORT = 9000                      # Reolink's own app uses it, so it answers even when RTSP and ONVIF are switched off, as they are on many new ones (support.reolink.com, 900000621783)
REOLINK_OFF = ("In the Reolink app open the camera's settings, then Network, Advanced, Server Settings, and switch on RTSP and ONVIF. "
               "If the camera is on a Reolink recorder or Home Hub, do it in the recorder's or hub's settings instead. Reolink's battery cameras don't have this")
RTSP_PORTS, ONVIF_PORTS = (554, 8554), (80, 2020, 8000, 8080, 8899)      # 2020: Tapo; 8000: Reolink

def tidy_url(url):
    """A pasted address whose password holds @ / # ? : as typed: escape the login, so the address means what its owner meant."""
    m = re.fullmatch(r"(?i)([a-z]+://)(.+)@((?:[a-z0-9.-]+|\[[0-9a-f:]+\])(?::\d+)?)([/?].*)?", (url or "").strip())
    if not m: return (url or "").strip()
    user, _, pw = m[2].partition(":"); q = lambda x: urllib.parse.quote(urllib.parse.unquote(x) if re.search(r"%[0-9a-fA-F]{2}", x) else x, safe="")
    return m[1] + q(user) + (":" + q(pw) if _ else "") + "@" + m[3] + (m[4] or "")

def tidy_host(text):
    """'http://192.168.1.20/' or '192.168.1.20:8554' as typed -> (host, port or None)"""
    t = re.sub(r"(?i)^[a-z]+://", "", (text or "").strip()).split("/")[0].rpartition("@")[2]; h, c, p = t.partition(":")
    return (h, int(p)) if c and p.isdigit() and 0 < int(p) < 65536 else (h, None)

def open_ports(host, ports, timeout=1.5):
    """Which of these ports answer. All at once: a camera that is off should not cost a minute."""
    ok = []
    def one(p):
        try: socket.create_connection((host, p), timeout).close(); ok.append(p)
        except OSError: pass
    T = [threading.Thread(target=one, args=(p,), daemon=True) for p in ports]; [t.start() for t in T]; [t.join(timeout + 0.5) for t in T]
    return [p for p in ports if p in ok]

def with_login(url, user=None, password=None):
    if not user: return url
    p = urllib.parse.urlsplit(url); q = lambda s: urllib.parse.quote(s or "", safe="")
    return urllib.parse.urlunsplit((p.scheme, f"{q(user)}:{q(password)}@{p.netloc.rpartition('@')[2]}", p.path, p.query, p.fragment))

def make_paths(make, channel=1):
    """Every address this make's cameras and recorders use, for this channel."""
    make = make.lower()
    if make not in PATHS: raise ValueError(f"unknown make '{make}'. Known: {', '.join(sorted(PATHS))}")
    P = PATHS[make]; P = (P,) if isinstance(P, str) else P
    P = _on(P, channel)
    if not P: raise ValueError(f"mainship knows no address for channel {channel} of {make}. Use channel 1, or paste the camera's own address")
    return P

def _on(P, channel):
    """Channel 2 and up: only addresses that name the channel. The others would show channel 1 and nobody would notice."""
    return [x.format(ch=channel, c0=channel - 1) for x in P if channel == 1 or "{c" in x]

def guesses(host, port=554, user=None, password=None, channel=1):
    """Every address we know, most common makes first, each path once."""
    first = ("hikvision", "dahua", "reolink", "tapo", "uniview", "axis", "hanwha"); M = first + tuple(m for m in PATHS if m not in first)
    P = [x for m in M for x in _on([PATHS[m]] if isinstance(PATHS[m], str) else PATHS[m], channel)] + _on(MORE_PATHS, channel)
    return [with_login(f"rtsp://{host}:{port}" + x, user, password) for x in dict.fromkeys(P)]

def stream_urls(make, host, user=None, password=None, channel=1, port=554):
    return [with_login(f"rtsp://{host}:{port}" + x, user, password) for x in make_paths(make, channel)]

def stream_url(make, host, user=None, password=None, channel=1, port=554): return stream_urls(make, host, user, password, channel, port)[0]


def rtsp_reason(url, timeout=5.0):
    """Why an RTSP address gives no picture, in words someone can act on ('' = the camera itself says the stream is fine)."""
    p = urllib.parse.urlsplit(url); un = urllib.parse.unquote
    if p.scheme != "rtsp": return ""
    try: host, port = p.hostname, p.port or 554
    except ValueError: return "the port in the address isn't a number"
    clean = urllib.parse.urlunsplit((p.scheme, p.netloc.rpartition("@")[2], p.path, p.query, ""))
    def ask(sock, n, auth=""):
        sock.sendall(f"DESCRIBE {clean} RTSP/1.0\r\nCSeq: {n}\r\nAccept: application/sdp\r\n{auth}\r\n".encode()); d = b""
        while b"\r\n\r\n" not in d and len(d) < 65536:
            x = sock.recv(4096)
            if not x: break
            d += x
        t = d.decode("latin1"); m = re.match(r"RTSP/1\.\d (\d{3})", t); return int(m[1]) if m else 0, t
    try:
        with socket.create_connection((host, port), timeout) as so:
            code, t = ask(so, 1)
            if code == 401:
                if not p.username: return "the camera wants a user name and password"
                u, w = un(p.username), un(p.password or ""); c = challenge(t)
                if c: auth = answer(c, u, w, "DESCRIBE", clean)
                else: auth = "Authorization: Basic " + base64.b64encode(f"{u}:{w}".encode()).decode() + "\r\n"
                code, t = ask(so, 2, auth)
                if code == 401: return "wrong user name or password. Some makes need a separate camera account made in their app"
            if code == 403: return "the camera refused this account (it may not be allowed to view)"
            if code in (404, 454): return "the camera is there, but not at this stream address (wrong path, make or channel)"
            if code == 453 or code == 503: return "the camera is busy: too many viewers already"
            return "" if code == 200 else "something answered, but not like a camera" if code == 0 else f"the camera answered with error {code}"
    except (socket.timeout, TimeoutError): return "nothing answers at that address"
    except ConnectionRefusedError: return "something is at that address, but its video port is closed (is RTSP switched on?)"
    except OSError: return "that address can't be reached from this computer"


# ---------- ONVIF ----------
_PROBE = ('<?xml version="1.0" encoding="UTF-8"?><e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
          'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
          'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header><w:MessageID>uuid:{id}</w:MessageID>'
          '<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
          '<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>'
          '<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>')

def _xml(data):
    """Parse XML from the network. DTDs are refused (entity-expansion attacks); SOAP forbids them anyway."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data: raise ValueError("XML with a DTD refused")
    return ET.fromstring(data)

def _all(root, name): return [e for e in root.iter() if e.tag.rpartition("}")[2] == name]
def _text(root, name): return next(((e.text or "").strip() for e in _all(root, name) if e.text), "")

def parse_probe_match(data, ip):
    """One discovery answer -> dict(host, xaddr, name, model), or None. Only an address on the machine that answered counts."""
    try: root = _xml(data)
    except (ET.ParseError, ValueError): return None
    urls = [u for u in _text(root, "XAddrs").split() if urllib.parse.urlsplit(u).hostname == ip and u.startswith(("http://", "https://"))]
    if not urls: return None
    sc = dict((s.rsplit("/", 2)[-2], urllib.parse.unquote(s.rsplit("/", 1)[-1])) for s in _text(root, "Scopes").split() if s.count("/") >= 4)
    return dict(host=ip, xaddr=urls[0], name=sc.get("name", ""), model=sc.get("hardware", ""))

def my_addresses():
    """This computer's own IPv4 addresses, the one it reaches the network with first."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as x: x.connect(("192.0.2.1", 9)); out.append(x.getsockname()[0])      # sends nothing
    except OSError: pass
    try: out += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError: pass
    return [ip for ip in dict.fromkeys(out) if not ip.startswith("127.") and ip != "0.0.0.0"]

def discover(timeout=4.0, address=("239.255.255.250", 3702)):
    """Asked from every network card: with a VPN or both cable and Wi-Fi, the default one is often the wrong one."""
    S, found, err = [], {}, None
    for ip in my_addresses() or [None]:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)   # this network only
        try:
            if ip: s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.setblocking(False); S.append(s)
        except OSError as e: err = e; s.close()
    try:
        msg = _PROBE.format(id=uuid.uuid4()).encode(); end = time.monotonic() + timeout; again = sent = 0
        while S and (left := end - time.monotonic()) > 0:
            if again < 3 and time.monotonic() >= end - timeout + again * 0.5:                  # UDP gets lost
                again += 1
                for s in S:
                    try: s.sendto(msg, address); sent += 1
                    except OSError as e: err = e
                if not sent: raise err
            for s in select.select(S, [], [], min(left, 0.25))[0]:
                try: data, (ip, _) = s.recvfrom(65535)
                except OSError: continue                                                    # Windows reports a refused earlier packet here
                m = parse_probe_match(data, ip)
                if m: found[ip] = m
        if not S and err: raise err
    finally: [s.close() for s in S]
    return sorted(found.values(), key=lambda m: socket.inet_aton(m["host"]))

def video_ports(timeout=0.8, nets=None, port=None):
    """Addresses on this computer's own private network (its /24) with the usual video port open: cameras with ONVIF switched off.
    Only a connection is opened and closed; nothing is asked and no password is tried."""
    hosts = []; mine = my_addresses()
    for ip in nets or mine:
        n = ipaddress.ip_network(ip + "/24", strict=False)
        if n.is_private: hosts += [str(h) for h in n.hosts() if str(h) not in mine]
    with ThreadPoolExecutor(128) as ex: ok = list(ex.map(lambda h: bool(open_ports_quick(h, timeout, port or RTSP_PORTS[0])), hosts))
    return [h for h, y in zip(hosts, ok) if y]

def open_ports_quick(host, timeout, port):
    try: socket.create_connection((host, port), timeout).close(); return True
    except OSError: return False

class CameraError(RuntimeError): pass

def _soap(url, body, user, password, offset=0.0, timeout=6.0):
    head = ""
    if user:
        nonce = os.urandom(16); now = datetime.fromtimestamp(time.time() + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        dig = base64.b64encode(hashlib.sha1(nonce + now.encode() + (password or "").encode()).digest()).decode()
        ws = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"
        head = (f'<s:Header><Security s:mustUnderstand="1" xmlns="{ws}wssecurity-secext-1.0.xsd"><UsernameToken><Username>{escape(user)}</Username>'
                f'<Password Type="{ws}username-token-profile-1.0#PasswordDigest">{dig}</Password>'
                f'<Nonce EncodingType="{ws}soap-message-security-1.0#Base64Binary">{base64.b64encode(nonce).decode()}</Nonce>'
                f'<Created xmlns="{ws}wssecurity-utility-1.0.xsd">{now}</Created></UsernameToken></Security></s:Header>')
    env = f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">{head}<s:Body>{body}</s:Body></s:Envelope>'
    req = urllib.request.Request(url, env.encode(), {"Content-Type": "application/soap+xml; charset=utf-8"})
    pw = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    if user: pw.add_password(None, url, user, password or "")
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPDigestAuthHandler(pw))   # some makes want HTTP digest
    try:
        with op.open(req, timeout=timeout) as r: return _xml(r.read(2_000_000))
    except urllib.error.HTTPError as e:
        txt = e.read(100_000).decode("utf-8", "replace")
        if e.code in (401, 403) or "NotAuthorized" in txt: raise CameraError("wrong user name or password") from None
        raise CameraError(f"camera answered HTTP {e.code}") from None
    except (OSError, ET.ParseError, ValueError) as e: raise CameraError(f"no usable answer ({type(e).__name__})") from None

def stream_uris(xaddr, user=None, password=None):
    """[dict(profile, width, height, codec, uri)], biggest picture first. The login is NOT in the uri (see with_login)."""
    host = urllib.parse.urlsplit(xaddr).hostname; dev = "http://www.onvif.org/ver10/device/wsdl"
    off = 0.0
    try:                                                 # logins are time-stamped: follow the camera's clock if it is wrong
        u = _all(_soap(xaddr, f'<GetSystemDateAndTime xmlns="{dev}"/>', None, None), "UTCDateTime")[0]
        off = datetime(*(int(_text(u, k)) for k in ("Year", "Month", "Day", "Hour", "Minute", "Second")), tzinfo=timezone.utc).timestamp() - time.time()
    except (CameraError, IndexError, ValueError): pass
    caps = _soap(xaddr, f'<GetCapabilities xmlns="{dev}"><Category>Media</Category></GetCapabilities>', user, password, off)
    media = next((_text(m, "XAddr") for m in _all(caps, "Media") if _text(m, "XAddr")), xaddr)
    if urllib.parse.urlsplit(media).hostname != host: media = xaddr   # never send the login to another machine
    ns = "http://www.onvif.org/ver10/media/wsdl"; out = []
    for p in _all(_soap(media, f'<GetProfiles xmlns="{ns}"/>', user, password, off), "Profiles"):
        enc = next(iter(_all(p, "VideoEncoderConfiguration")), None); tok = p.get("token")
        if enc is None or not tok: continue
        r = _soap(media, f'<GetStreamUri xmlns="{ns}"><StreamSetup><Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>'
                         '<Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>RTSP</Protocol></Transport></StreamSetup>'
                         f'<ProfileToken>{escape(tok)}</ProfileToken></GetStreamUri>', user, password, off)
        uri = _text(r, "Uri")
        if not uri.startswith(("rtsp://", "rtsps://")): continue
        try: u = urllib.parse.urlsplit(uri); port = u.port
        except ValueError: continue
        if u.hostname != host:              # an old or inside address: ask the camera we are talking to, never send the login to another machine
            uri = urllib.parse.urlunsplit((u.scheme, host + (f":{port}" if port else ""), u.path, u.query, ""))
        out.append(dict(profile=tok, width=int(_text(enc, "Width") or 0), height=int(_text(enc, "Height") or 0), codec=_text(enc, "Encoding"), uri=uri))
    return sorted(out, key=lambda s: -s["width"] * s["height"])


def camera_entry(cid, source, width, height, pos=None, azimuth=0.0, elevation=10.0, hfov=None):
    """A site-file entry. Without a position the camera is `placed: false`: it detects and alerts, but is never used for
    3D or bearings (two cameras both "at 0,0" would otherwise be triangulated into nonsense)."""
    e = dict(id=cid, source=source, pos=[float(v) for v in pos] if pos else [0, 0, 4], azimuth=azimuth, elevation=elevation, hfov=hfov or 80, width=int(width), height=int(height))
    if not pos: e["placed"] = False
    return e

def add_to_site(path, entry):
    """Append a camera to a site file without disturbing its comments. The file then holds a camera login: owner-only."""
    import yaml
    text = open(path, encoding="utf-8").read(); cfg = yaml.safe_load(text) or {}; cams = cfg.get("cameras") or []
    if any(c.get("id") == entry["id"] for c in cams): raise ValueError(f"the site file already has a camera called {entry['id']}")
    keys = list(cfg)
    if "cameras" in keys and keys[-1] != "cameras": raise ValueError("move the 'cameras:' list to the end of the site file first")
    m = re.search(r"^cameras:.*\n(?:\s*#.*\n|\s*\n)*(\s*)- ", text, re.M); ind = m.group(1) if m and cams else "  "
    if not cams: text = re.sub(r"^cameras:.*\n?", "", text, flags=re.M).rstrip("\n") + "\ncameras:\n"
    block = yaml.safe_dump([entry], sort_keys=False, default_flow_style=None, width=1000, allow_unicode=True)
    new = text.rstrip("\n") + "\n" + "".join(ind + l + "\n" for l in block.splitlines())
    got = yaml.safe_load(new)["cameras"]; assert got == cams + [entry], "could not edit the site file safely"
    _write(path, new)

def _write(path, new):
    tmp = path + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: f.write(new)
    os.replace(tmp, path)

def remove_from_site(path, cid):
    """Take one camera out of a site file, leaving the rest and its comments as they are."""
    import yaml
    text = open(path, encoding="utf-8").read(); cams = (yaml.safe_load(text) or {}).get("cameras") or []; left = [c for c in cams if c.get("id") != cid]
    if len(left) != len(cams) - 1: raise ValueError(f"the site file has no camera called {cid}")
    L = text.split("\n"); a = next(i for i, l in enumerate(L) if re.match(r"cameras:", l))
    at = [i for i in range(a + 1, len(L)) if re.match(r"\s*- ", L[i])]; ind = len(L[at[0]]) - len(L[at[0]].lstrip()) if at else 0
    at = [i for i in at if len(L[i]) - len(L[i].lstrip()) == ind]; k = [c.get("id") for c in cams].index(cid)
    if len(at) != len(cams): raise ValueError("could not read the camera list: take it out of the site file by hand")
    end = at[k] + 1
    while end < len(L) and L[end].strip() and len(L[end]) - len(L[end].lstrip()) > ind: end += 1
    del L[at[k]:end]
    if not left: L[a] = "cameras: []"
    new = "\n".join(L)
    if (yaml.safe_load(new).get("cameras") or []) != left: raise ValueError("could not edit the site file safely: take the camera out by hand")
    _write(path, new)
