"""ONVIF analytics metadata: mainship's detections as an ONVIF metadata stream, one per camera, over RTSP.

    outputs:
      - kind: onvif
        port: 8554               # RTSP port (default 8554)
        username: vms            # optional, recommended: RTSP digest login the VMS uses
        password: CHANGE-ME

Each camera gets  rtsp://<this machine>:8554/mainship/<camera id>  — a metadata-only stream (SDP
`application`, `vnd.onvif.metadata/90000`). Every engine cycle (~5 a second) it carries one ONVIF
`tt:MetadataStream / tt:VideoAnalytics / tt:Frame` document (ONVIF Streaming spec: XML split over RTP packets, the
marker bit on the last packet of each document, 90 kHz timestamps), with one `tt:Object` per object that camera sees:

    Shape/BoundingBox + CenterOfGravity   ONVIF normalised coordinates (-1..1, y up)
    Class/Type                            "Drone" (an ONVIF ObjectType) with its likelihood, once judged to be a drone
    GeoLocation                           lon / lat / elevation, when two or more cameras fix it

A VMS or analytics bridge that reads ONVIF metadata (for example Milestone AI Bridge's onvif_analytics_frame format, or
any client of Profile M metadata) can draw the boxes on that camera's video and search them. Transport: RTP over the
RTSP connection (interleaved TCP) or RTP over UDP unicast.

With `services: true` (the default) mainship is also a small ONVIF device (mainship/onvif_services.py): WS-Discovery,
the device service and Media2 with one metadata profile per camera, so a VMS can find these streams by itself.
mainship only detects and reports.
"""
import hashlib, os, random, socket, struct, threading, time
from datetime import datetime, timezone

from .outputs import Sink

NS = "http://www.onvif.org/ver10/schema"
PT = 107                                  # dynamic RTP payload type for vnd.onvif.metadata
MAX_RTP = 1400


def _num(v): return f"{float(v):.4f}".rstrip("0").rstrip(".") if v not in (0, 0.0) else "0"


def _esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def frame_xml(recs, camera, utc=None, events=()):
    """One tt:MetadataStream document for one camera: every record with a box in that camera's picture."""
    t = datetime.fromtimestamp(time.time() if utc is None else utc, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    objs = []
    for r in recs:
        for b in r.get("boxes") or []:
            if b["camera"] != camera: continue
            L, R = 2 * b["left"] - 1, 2 * b["right"] - 1
            T, B = 1 - 2 * b["top"], 1 - 2 * b["bottom"]           # ONVIF: y up, top > bottom
            app = (f'<tt:Shape><tt:BoundingBox left="{_num(L)}" top="{_num(T)}" right="{_num(R)}" bottom="{_num(B)}"/>'
                   f'<tt:CenterOfGravity x="{_num((L + R) / 2)}" y="{_num((T + B) / 2)}"/></tt:Shape>')
            if r.get("confirmed") or r.get("alert"):
                app += f'<tt:Class><tt:Type Likelihood="{_num(r.get("type_confidence") or b.get("confidence", 0))}">Drone</tt:Type></tt:Class>'
            p = r.get("position") or {}
            if "lat" in p:
                app += f'<tt:GeoLocation lon="{p["lon"]}" lat="{p["lat"]}" elevation="{p.get("alt_m", 0)}"/>'
            objs.append(f'<tt:Object ObjectId="{int(r["target_id"])}"><tt:Appearance>{app}</tt:Appearance></tt:Object>')
    ev = ""
    if events:                        # alert changes ride the same stream as tt:Event notifications
        from .onvif_services import alert_message, WSNT, TNS1
        ev = "<tt:Event>" + "".join(alert_message(e) for e in events) + "</tt:Event>"
    xmlns = f'xmlns:tt="{NS}"' + (f' xmlns:wsnt="{WSNT}" xmlns:tns1="{TNS1}"' if events else "")
    return (f'<?xml version="1.0" encoding="UTF-8"?><tt:MetadataStream {xmlns}><tt:VideoAnalytics>'
            f'<tt:Frame UtcTime="{t}" Source="{_esc(camera)}">{"".join(objs)}</tt:Frame></tt:VideoAnalytics>{ev}</tt:MetadataStream>')


def rtp_packets(xml, seq, ts, ssrc):
    """ONVIF metadata over RTP: the document split into packets, marker bit on the last. Returns (packets, next seq)."""
    data = xml.encode("utf-8"); out = []
    for i in range(0, len(data), MAX_RTP):
        last = i + MAX_RTP >= len(data)
        out.append(struct.pack("!BBHII", 0x80, (0x80 if last else 0) | PT, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + data[i:i + MAX_RTP])
        seq += 1
    return out, seq


def sdp(camera, host="0.0.0.0"):
    return ("v=0\r\n" f"o=- {int(time.time())} 1 IN IP4 {host}\r\n" f"s=mainship {camera} metadata\r\n" "t=0 0\r\n"
            "a=control:*\r\n" f"m=application 0 RTP/AVP {PT}\r\n" "c=IN IP4 0.0.0.0\r\n"
            f"a=rtpmap:{PT} vnd.onvif.metadata/90000\r\n" "a=control:track1\r\n" "a=recvonly\r\n")


class _Session:
    def __init__(self, camera, conn, interleaved=None, udp=None):
        self.camera, self.conn, self.interleaved, self.udp = camera, conn, interleaved, udp
        self.id = "%016x" % random.getrandbits(64); self.seq = random.getrandbits(16); self.ssrc = random.getrandbits(32)
        self.t0 = time.time(); self.ts0 = random.getrandbits(32); self.playing = False; self.lock = threading.Lock()
    def send(self, xml):
        pk, self.seq = rtp_packets(xml, self.seq, self.ts0 + int((time.time() - self.t0) * 90000), self.ssrc)
        with self.lock:
            for p in pk:
                if self.interleaved is not None: self.conn.sendall(b"$" + bytes([self.interleaved]) + struct.pack("!H", len(p)) + p)
                else: self.udp[0].sendto(p, self.udp[1])


class OnvifSink(Sink):
    """RTSP server for the per-camera ONVIF metadata streams. Every publish() cycle sends one frame on every playing stream."""
    wants_every_cycle = True

    def __init__(self, cfg, cameras=None, sock=None, site_name=None):
        super().__init__(cfg)
        if not (cfg.get("username") and cfg.get("password")) and not cfg.get("allow_no_login"):
            raise ValueError("onvif output needs `username` and `password` (or `allow_no_login: true` on a closed test network)")
        self.cameras = list(cameras or []); self.sessions = {}; self.slock = threading.Lock()
        self.user, self.pw = cfg.get("username"), cfg.get("password"); self.realm = "mainship"
        self.nonce = os.urandom(16).hex()
        if sock is None:
            sock = socket.socket(); sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((cfg.get("bind", "0.0.0.0"), int(cfg.get("port", 8554)))); sock.listen(16)
        self.srv = sock; self.port = sock.getsockname()[1]
        self.stats.update(clients=0, frames=0)
        threading.Thread(target=self._accept, daemon=True).start()
        self.services = None
        if cfg.get("services", True):                 # ONVIF device/media2 services + WS-Discovery (mainship/onvif_services.py)
            from .onvif_services import OnvifServices
            self.services = OnvifServices(cfg, self.cameras, self.port, site_name)
            self.stats.update(device_service=self.services.xaddr("device_service"), discovery=self.services.disc is not None)

    # ---------- RTSP ----------
    def _accept(self):
        while not self.stop:
            try: c, a = self.srv.accept()
            except OSError: return
            threading.Thread(target=self._client, args=(c, a), daemon=True).start()

    def _auth_ok(self, method, h):
        if not self.user: return True
        a = h.get("authorization", "")
        if not a.lower().startswith("digest "): return False
        f = {}
        for part in a[7:].split(","):
            if "=" in part: k, v = part.split("=", 1); f[k.strip().lower()] = v.strip().strip('"')
        if f.get("username") != self.user or f.get("nonce") != self.nonce or f.get("realm") != self.realm: return False
        md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
        want = md5(f"{md5(f'{self.user}:{self.realm}:{self.pw}')}:{self.nonce}:{md5(method + ':' + f.get('uri', ''))}")
        import hmac
        return hmac.compare_digest(want, f.get("response", ""))

    def _camera(self, url):
        path = url.split("://", 1)[-1].split("/", 1)[-1] if "://" in url else url.lstrip("/")
        parts = [p for p in path.split("?")[0].split("/") if p]
        if len(parts) >= 2 and parts[0] == "mainship" and parts[1] in self.cameras: return parts[1]
        return None

    def _client(self, c, addr):
        buf = b""; mine = []
        try:
            while not self.stop:
                while b"\r\n\r\n" not in buf:
                    if buf[:1] == b"$" and len(buf) >= 4:                   # RTCP from the client: skip it
                        n = struct.unpack("!H", buf[2:4])[0]
                        if len(buf) < 4 + n: break
                        buf = buf[4 + n:]; continue
                    d = c.recv(4096)
                    if not d or len(buf) > 65536: return            # closed, or not RTSP
                    buf += d
                if b"\r\n\r\n" not in buf: continue
                head, buf = buf.split(b"\r\n\r\n", 1)
                lines = head.decode("latin-1").split("\r\n")
                try: method, url, _ = lines[0].split(" ", 2)
                except ValueError: return
                h = {k.strip().lower(): v.strip() for k, v in (l.split(":", 1) for l in lines[1:] if ":" in l)}
                n = min(int(h.get("content-length", 0) or 0), 65536)
                while len(buf) < n: buf += c.recv(4096)
                buf = buf[n:]
                cseq = h.get("cseq", "0")
                def reply(code, text, extra="", body=""):
                    msg = f"RTSP/1.0 {code} {text}\r\nCSeq: {cseq}\r\nServer: mainship\r\n{extra}"
                    if body: msg += f"Content-Length: {len(body.encode())}\r\n"
                    c.sendall((msg + "\r\n" + body).encode())
                if method == "OPTIONS":
                    reply(200, "OK", "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER\r\n"); continue
                if not self._auth_ok(method, h):
                    reply(401, "Unauthorized", f'WWW-Authenticate: Digest realm="{self.realm}", nonce="{self.nonce}"\r\n'); continue
                cam = self._camera(url)
                if method == "DESCRIBE":
                    if cam is None: reply(404, "Not Found"); continue
                    reply(200, "OK", f"Content-Base: {url.rstrip('/')}/\r\nContent-Type: application/sdp\r\n", sdp(cam))
                elif method == "SETUP":
                    cam = cam or next((s.camera for s in mine), None)
                    if cam is None: reply(404, "Not Found"); continue
                    tr = h.get("transport", "")
                    if "interleaved" in tr or "TCP" in tr.upper():
                        ch = 0
                        for p in tr.split(";"):
                            if p.strip().startswith("interleaved="): ch = int(p.split("=")[1].split("-")[0])
                        s = _Session(cam, c, interleaved=ch); t = f"RTP/AVP/TCP;unicast;interleaved={ch}-{ch + 1}"
                    else:
                        cp = next((p.split("=")[1] for p in tr.split(";") if p.strip().startswith("client_port=")), None)
                        if cp is None: reply(461, "Unsupported Transport"); continue
                        port = int(cp.split("-")[0]); u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("0.0.0.0", 0))
                        s = _Session(cam, c, udp=(u, (addr[0], port)))
                        t = f"RTP/AVP;unicast;client_port={cp};server_port={u.getsockname()[1]}-{u.getsockname()[1] + 1}"
                    mine.append(s)
                    with self.slock: self.sessions[s.id] = s
                    reply(200, "OK", f"Transport: {t};ssrc={s.ssrc:08X}\r\nSession: {s.id};timeout=60\r\n")
                elif method == "PLAY":
                    sid = h.get("session", "").split(";")[0]
                    s = self.sessions.get(sid)
                    if s is None: reply(454, "Session Not Found"); continue
                    reply(200, "OK", f"Session: {sid}\r\nRTP-Info: url={url.rstrip('/')}/track1;seq={s.seq & 0xFFFF};rtptime={s.ts0}\r\n")
                    s.playing = True; self.stats["clients"] = sum(1 for x in self.sessions.values() if x.playing)
                elif method == "GET_PARAMETER": reply(200, "OK", f"Session: {h.get('session', '')}\r\n")
                elif method == "TEARDOWN":
                    reply(200, "OK"); return
                else: reply(405, "Method Not Allowed")
        except OSError: return
        finally:
            with self.slock:
                for s in mine:
                    self.sessions.pop(s.id, None)
                    if s.udp: s.udp[0].close()
            self.stats["clients"] = sum(1 for x in self.sessions.values() if x.playing)
            try: c.close()
            except OSError: pass

    # ---------- frames ----------
    def put(self, recs):                 # every cycle, even with no objects: a VMS expects a steady stream of frames
        try: self.q.put_nowait(recs)
        except Exception:
            try: self.q.get_nowait(); self.stats["dropped"] += 1
            except Exception: pass
            self.q.put_nowait(recs)

    def alert_events(self, recs, now=None):
        """Alert changes since the last cycle, one per (alert, camera): state True when an alert opens, False when it
        closes, is lost or an operator dismisses it."""
        now = time.time() if now is None else now
        hold = float(self.cfg.get("event_hold_s", 3))      # a camera briefly losing an open alert's object is not an alarm-off
        cur, still_open = {}, set()
        for r in recs:
            a = r.get("alert") or {}
            if a.get("status") == "open" and a.get("decision") != "dismiss":
                still_open.add(a["id"])
                for cam in r.get("cameras", []):
                    cur[(a["id"], cam)] = dict(alert=a["id"], camera=cam, state=True, target=r["target_id"], type=r.get("type"),
                                               confidence=r.get("type_confidence"), t=now)
        prev = getattr(self, "_open", {}); seen = getattr(self, "_seen", {})
        for k in cur: seen[k] = now
        evs = [v for k, v in cur.items() if k not in prev]
        keep = dict(cur)
        for k, v in prev.items():
            if k in cur: continue
            if k[0] in still_open and now - seen.get(k, now) < hold: keep[k] = v; continue
            evs.append(dict(v, state=False, t=now)); seen.pop(k, None)
        self._open, self._seen = keep, seen
        return evs

    def send(self, recs):
        evs = self.alert_events(recs)
        if evs and self.services: self.services.publish(evs)
        with self.slock: live = [s for s in self.sessions.values() if s.playing]
        docs = {}
        for s in live:
            if s.camera not in docs: docs[s.camera] = frame_xml(recs, s.camera, events=[e for e in evs if e["camera"] == s.camera])
            try: s.send(docs[s.camera]); self.stats["frames"] += 1
            except OSError: s.playing = False

    def close(self):
        self.stop = True
        try: self.srv.close()
        except OSError: pass
        if self.services: self.services.close()
