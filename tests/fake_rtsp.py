"""A stand-in RTSP security camera on 127.0.0.1, for tests only: H.264 over RTP, TCP-interleaved or UDP, digest login.
Our own code, just enough of RFC 2326 / 6184 for ffmpeg to play it the way it plays a real camera."""
import hashlib, os, random, re, socket, socketserver, struct, subprocess, threading, time

def h264(path_or_src, seconds=4, fps=15, size="640x360", gop=15, hevc=False):
    """Annex-B H.264 (or H.265) -> list of frames, each a list of NAL units. path_or_src: a clip, or None for ffmpeg's test picture."""
    src = ["-i", path_or_src] if path_or_src else ["-f", "lavfi", "-i", f"testsrc=size={size}:rate={fps}"]
    raw = subprocess.run(["ffmpeg", "-v", "error", *src, "-t", str(seconds), "-r", str(fps), "-an", *(["-c:v", "libx265", "-preset", "ultrafast",
                          "-x265-params", f"log-level=none:slices=1:repeat-headers=1:keyint={gop}:bframes=0"] if hevc else ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                          "-x264-params", "slices=1:sliced-threads=0:repeat-headers=1", "-g", str(gop), "-bf", "0"]), "-pix_fmt", "yuv420p", "-f", "hevc" if hevc else "h264", "-"], capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout
    nals = [n.rstrip(b"\0") for n in re.split(b"\0\0\0?\1", raw) if n]; frames, cur = [], []
    for n in nals:
        cur.append(n)
        if ((n[0] >> 1 & 63) < 32) if hevc else (n[0] & 31 in (1, 5)): frames.append(cur); cur = []
    return frames

class RtspCam:
    def __init__(self, frames, fps=15, user=None, password=None, tcp=True, path="/live", hevc=False, offer=('Digest realm="cam", nonce="n0nce"',), audio=False, lose=0.0):
        me = self; self.audio, self.lose = audio, lose; self.offer = "".join(f"WWW-Authenticate: {o}\r\n" for o in offer); self.hevc = hevc; self.frames, self.fps, self.user, self.password, self.tcp, self.path, self.on = frames, fps, user, password, tcp, path, True
        self.logins_refused = 0; self.plays = 0; self.socks = set()
        class H(socketserver.StreamRequestHandler):
            def handle(h): me.socks.add(h.connection); me._serve(h)
        class S(socketserver.ThreadingTCPServer): allow_reuse_address = True; daemon_threads = True
        self.s = S(("127.0.0.1", 0), H); self.port = self.s.server_address[1]; threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.url = f"rtsp://127.0.0.1:{self.port}{path}"
    def cut(self):
        """The cable is pulled: every connection dies and new ones are dropped."""
        self.on = False
        for c in list(self.socks):
            try: c.shutdown(socket.SHUT_RDWR)
            except OSError: pass
        self.socks.clear()
    def freeze(self): self.on = None                 # the connection stays up but no picture comes any more
    def back(self): self.on = True
    def close(self): self.cut(); self.s.shutdown(); self.s.server_close()

    def _ok(self, req, head):
        if not self.user: return True
        au = head.get("authorization", ""); a = dict(re.findall(r'(\w+)="([^"]*)"', au)); sha = "SHA-256" in au
        if (sha and "SHA-256" not in self.offer) or (not sha and self.offer.count("Digest") == self.offer.count("SHA-256")): return False
        md = lambda s: (hashlib.sha256 if sha else hashlib.md5)(s.encode()).hexdigest()
        return a.get("username") == self.user and a.get("response") == md(f"{md(f'{self.user}:cam:{self.password}')}:n0nce:{md(req[0] + ':' + a.get('uri', ''))}")
    def _serve(self, h):
        if self.on is False: return
        play = None; lock = threading.Lock(); ch = 0
        try:
            while True:
                l = h.rfile.readline()
                if not l: return
                if l[:1] == b"$": h.rfile.read(struct.unpack(">H", (l + h.rfile.read(max(0, 4 - len(l))))[2:4])[0]); continue   # RTCP from the player
                req = l.decode("latin1").split(); head = {}
                if len(req) < 3: continue
                while (x := h.rfile.readline().strip()): k, _, v = x.decode("latin1").partition(":"); head[k.lower()] = v.strip()
                def reply(code="200 OK", extra="", body=""):
                    with lock: h.wfile.write((f"RTSP/1.0 {code}\r\nCSeq: {head.get('cseq', 0)}\r\n{extra}" + (f"Content-Length: {len(body)}\r\n" if body else "") + f"\r\n{body}").encode())
                m = req[0]
                if m == "OPTIONS": reply(extra="Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"); continue
                if not self._ok(req, head): self.logins_refused += 1; reply("401 Unauthorized", self.offer); continue
                if m == "DESCRIBE":
                    if not req[1].split("127.0.0.1", 1)[-1].partition("/")[2] == self.path.lstrip("/"): reply("404 Not Found"); continue
                    reply(extra="Content-Type: application/sdp\r\n", body="v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=cam\r\nt=0 0\r\nm=video 0 RTP/AVP 96\r\nc=IN IP4 0.0.0.0\r\n" + ("a=rtpmap:96 H265/90000\r\n" if self.hevc else "a=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1\r\n") + "a=control:track1\r\n" + ("m=audio 0 RTP/AVP 8\r\nc=IN IP4 0.0.0.0\r\na=rtpmap:8 PCMA/8000\r\na=control:track2\r\n" if self.audio else ""))
                elif m == "SETUP":
                    t = head.get("transport", "")
                    if req[1].endswith("track2"):                                # the sound: accepted, sent as silence
                        if "TCP" not in t: reply("461 Unsupported Transport"); continue
                        threading.Thread(target=self._sound, args=(h.wfile, lock), daemon=True).start(); reply(extra="Transport: RTP/AVP/TCP;unicast;interleaved=2-3\r\nSession: 1\r\n"); continue
                    if "TCP" in t:
                        if not self.tcp: reply("461 Unsupported Transport"); continue
                        def send(p, w=h.wfile): 
                            with lock: w.write(b"$\0" + struct.pack(">H", len(p)) + p)
                        reply(extra="Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\nSession: 1\r\n")
                    else:
                        cp = int(re.search(r"client_port=(\d+)", t)[1]); u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("127.0.0.1", 0))
                        send = lambda p: u.sendto(p, ("127.0.0.1", cp)); sp = u.getsockname()[1]
                        reply(extra=f"Transport: RTP/AVP;unicast;client_port={cp}-{cp + 1};server_port={sp}-{sp + 1}\r\nSession: 1\r\n")
                elif m == "PLAY":
                    reply(extra="Session: 1\r\n"); self.plays += 1; threading.Thread(target=self._stream, args=(send,), daemon=True).start()
                elif m == "TEARDOWN": reply(); return
                else: reply(extra="Session: 1\r\n")
        except (OSError, ValueError): pass
        finally: self.socks.discard(h.connection)
    def _sound(self, w, lock):
        n = 0
        try:
            time.sleep(.3)
            while self.on is not False:
                p = struct.pack(">BBHII", 0x80, 8, n & 0xffff, n * 160, 9) + b"\xd5" * 160; n += 1
                with lock: w.write(b"$\2" + struct.pack(">H", len(p)) + p)
                time.sleep(.02)
        except (OSError, ValueError): pass
    def _stream(self, send):
        seq = random.randrange(1000); t0 = time.monotonic(); i = 0
        def pk(pay, ts, last):
            nonlocal seq; seq = (seq + 1) & 0xffff
            if self.lose and random.random() < self.lose: return
            send(struct.pack(">BBHII", 0x80, 96 | (128 if last else 0), seq, ts & 0xffffffff, 7) + pay)
        try:
            while self.on is not False:
                if self.on is None: time.sleep(.05); continue
                ts = int((time.monotonic() - t0) * 90000)
                fr = self.frames[i % len(self.frames)]; i += 1
                for j, n in enumerate(fr):
                    end = j == len(fr) - 1
                    if len(n) <= 1300: pk(n, ts, end); continue
                    if self.hevc:                                    # RFC 7798 fragments
                        b = n[2:]; parts = [b[k:k + 1300] for k in range(0, len(b), 1300)]
                        for k, q in enumerate(parts): pk(bytes([(n[0] & 0x81) | (49 << 1), n[1], (n[0] >> 1 & 63) | (128 if k == 0 else 0) | (64 if k == len(parts) - 1 else 0)]) + q, ts, end and k == len(parts) - 1)
                        continue
                    b = n[1:]; parts = [b[k:k + 1300] for k in range(0, len(b), 1300)]          # FU-A fragments
                    for k, q in enumerate(parts): pk(bytes([(n[0] & 0x60) | 28, (n[0] & 31) | (128 if k == 0 else 0) | (64 if k == len(parts) - 1 else 0)]) + q, ts, end and k == len(parts) - 1)
                time.sleep(max(0, t0 + i / self.fps - time.monotonic()))
        except OSError: pass
