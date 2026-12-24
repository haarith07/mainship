"""Get video out of (almost) any camera.

- LiveSource: keeps only the NEWEST frame of a live stream and reconnects by itself, for as long as mainship runs.
- discover(): finds ONVIF cameras on this network (WS-Discovery). It asks who is there; it never tries passwords.
- stream_uris(): asks one ONVIF camera for its RTSP addresses, with the login you give it.
- stream_url(): RTSP address patterns for common makes, for cameras without ONVIF.
Standard library + OpenCV only."""
import base64, hashlib, os, re, socket, threading, time, urllib.error, urllib.parse, urllib.request, uuid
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

def open_capture(source, timeout_s=8.0):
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
    instead of falling further and further behind. Reconnects with a growing pause (1 -> 15 s)."""
    def __init__(self, source, timeout_s=8.0, max_wait=15.0, opener=open_capture):
        super().__init__(daemon=True)
        self.source, self.timeout_s, self.max_wait, self.opener = source, timeout_s, max_wait, opener
        self._state, self.reconnects, self.frames = "starting", 0, 0
        self._cond = threading.Condition(); self._latest = None; self._halt = threading.Event()

    @property
    def state(self):
        """'live' only while pictures really arrive: a camera can freeze with its connection still open."""
        with self._cond: return "no signal" if self._state == "live" and time.monotonic() - self._latest[1] > FROZEN_S else self._state

    def run(self):
        wait = 1.0; was_live = False
        while not self._halt.is_set():
            cap = self.opener(self.source, self.timeout_s); got = 0
            while cap.isOpened() and not self._halt.is_set():
                ok, frame = cap.read()
                if not ok or frame is None: break
                got += 1; self.frames += 1
                if got == 1:
                    if was_live: self.reconnects += 1
                    was_live = True; wait = 1.0
                with self._cond:
                    self._state = "live"; self._latest = (self.frames, time.monotonic(), frame); self._cond.notify_all()
            cap.release()
            with self._cond: self._state = "no signal"
            if self._halt.wait(wait): break
            wait = min(self.max_wait, wait * 2)

    def read(self, after=0, timeout=1.0):
        """(number, time it arrived, frame) newer than frame number `after`, or None if nothing new came in time."""
        with self._cond:
            self._cond.wait_for(lambda: self._halt.is_set() or (self._latest is not None and self._latest[0] > after), timeout)
            return self._latest if self._latest is not None and self._latest[0] > after else None

    def close(self):
        self._halt.set()
        with self._cond: self._cond.notify_all()


# ---------- cameras without ONVIF: usual addresses ----------
# Main stream (full resolution): far drones need the pixels. Model lines differ, so treat these as first guesses.
PATHS = {
    "axis": "/axis-media/media.amp", "hikvision": "/Streaming/Channels/{ch}01", "dahua": "/cam/realmonitor?channel={ch}&subtype=0",
    "amcrest": "/cam/realmonitor?channel={ch}&subtype=0", "hanwha": "/profile2/media.smp", "bosch": "/?inst=1", "reolink": "/h264Preview_{ch:02d}_main",
    "tapo": "/stream1", "uniview": "/unicast/c{ch}/s0/live", "vivotek": "/live.sdp", "foscam": "/videoMain", "ubiquiti": "/s0",
}

def with_login(url, user=None, password=None):
    if not user: return url
    p = urllib.parse.urlsplit(url); q = lambda s: urllib.parse.quote(s or "", safe="")
    return urllib.parse.urlunsplit((p.scheme, f"{q(user)}:{q(password)}@{p.netloc.rpartition('@')[2]}", p.path, p.query, p.fragment))

def stream_url(make, host, user=None, password=None, channel=1, port=554):
    if make.lower() not in PATHS: raise ValueError(f"unknown make '{make}'. Known: {', '.join(sorted(PATHS))}")
    return with_login(f"rtsp://{host}:{port}" + PATHS[make.lower()].format(ch=channel), user, password)


def rtsp_reason(url, timeout=5.0):
    """Why an RTSP address gives no picture, in words someone can act on ('' = the camera itself says the stream is fine)."""
    p = urllib.parse.urlsplit(url); un = urllib.parse.unquote
    if p.scheme != "rtsp": return ""
    try: host, port = p.hostname, p.port or 554
    except ValueError: return "the port in the address isn't a number"
    clean = urllib.parse.urlunsplit((p.scheme, p.netloc.rpartition("@")[2], p.path, p.query, "")); md = lambda x: hashlib.md5(x.encode()).hexdigest()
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
                u, w = un(p.username), un(p.password or ""); m = re.search(r"WWW-Authenticate:\s*Digest ([^\r\n]*)", t, re.I)
                if m and "sha" in m[1].lower(): return ""
                if m:
                    a = dict(re.findall(r'(\w+)="([^"]*)"', m[1])); h2 = md("DESCRIBE:" + clean); qop = "auth" in a.get("qop", "").split(",")
                    mid = f"{a.get('nonce', '')}:" + ("00000001:0a4f113b:auth:" if qop else "")
                    realm, nonce = a.get("realm", ""), a.get("nonce", ""); resp = md(md(f"{u}:{realm}:{w}") + ":" + mid + h2)
                    auth = (f'Authorization: Digest username="{u}", realm="{realm}", nonce="{nonce}", uri="{clean}", response="{resp}"'
                            + (', qop=auth, nc=00000001, cnonce="0a4f113b"' if qop else "") + (f', opaque="{a["opaque"]}"' if "opaque" in a else "") + "\r\n")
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

def discover(timeout=4.0, address=("239.255.255.250", 3702)):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)   # this network only
    found = {}
    try:
        msg = _PROBE.format(id=uuid.uuid4()).encode(); end = time.monotonic() + timeout; again = 0
        while (left := end - time.monotonic()) > 0:
            if again < 3 and time.monotonic() >= end - timeout + again * 0.5: s.sendto(msg, address); again += 1     # UDP gets lost
            s.settimeout(min(left, 0.25))
            try: data, (ip, _) = s.recvfrom(65535)
            except (socket.timeout, TimeoutError): continue
            m = parse_probe_match(data, ip)
            if m: found[ip] = m
    finally: s.close()
    return sorted(found.values(), key=lambda m: socket.inet_aton(m["host"]))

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
        if not uri.startswith(("rtsp://", "rtsps://")) or urllib.parse.urlsplit(uri).hostname != host: continue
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
