"""Remote ID receiver bridge: reads drone broadcasts from a receiver and posts them to the mainship console.

Works with any receiver that prints one JSON message per line (most ESP32 / OpenDroneID receiver firmwares, a phone
app's export, or your own script). Nested messages are flattened, so {"location": {"latitude": ...}} becomes
"latitude", which the console already understands (see mainship/feeds.py KEYS for every accepted field name).

  python tools/rid_bridge.py --serial /dev/ttyUSB0 --url http://127.0.0.1:8000 --key <remote_id.key from site.yaml>
  python tools/rid_bridge.py --udp 4777 ...          # receiver sends JSON over UDP
  some_receiver | python tools/rid_bridge.py --stdin ...

The key is the site file's remote_id.key; it lets the bridge post without a console login. No dependencies except
pyserial for --serial (pip install pyserial)."""
import argparse, json, socket, sys, time, urllib.error, urllib.request


def flatten(m, out=None):
    """Nested dict -> one level, keeping the innermost key name (first one wins)."""
    out = {} if out is None else out
    for k, v in m.items():
        if isinstance(v, dict): flatten(v, out)
        elif k not in out: out[k] = v
    return out


def parse(line):
    """One line of receiver output -> list of flat messages (a line may hold one message or a list). Junk -> []."""
    line = line.strip()
    if not line or line[0] not in "[{": return []
    try: m = json.loads(line)
    except ValueError: return []
    return [flatten(x) for x in (m if isinstance(m, list) else [m]) if isinstance(x, dict)]


def lines_serial(port, baud):
    import serial                     # pyserial
    with serial.Serial(port, baud, timeout=1) as s:
        while True:
            b = s.readline()
            if b: yield b.decode("utf-8", "replace")


def lines_udp(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("0.0.0.0", port))
    while True: yield s.recvfrom(65535)[0].decode("utf-8", "replace")


def post(url, key, batch, timeout=3):
    req = urllib.request.Request(url.rstrip("/") + "/api/remoteid", data=json.dumps(batch).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **({"x-mainship-key": key} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.loads(r.read() or b"{}")


def run(lines, url, key, every=0.5, out=sys.stderr):
    batch, last, sent, failed = [], time.monotonic(), 0, 0
    for line in lines:
        batch += parse(line)
        if batch and time.monotonic() - last >= every:
            try:
                n = post(url, key, batch).get("accepted", 0); sent += n
                if n < len(batch): print(f"console accepted {n}/{len(batch)} (messages need an id and a position)", file=out)
            except (urllib.error.URLError, OSError) as e:
                failed += len(batch); print(f"post failed ({e}); dropped {len(batch)} messages", file=out)
            batch, last = [], time.monotonic()
    return sent, failed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--serial", help="serial port, e.g. /dev/ttyUSB0 or COM3"); src.add_argument("--udp", type=int, help="UDP port to listen on")
    src.add_argument("--stdin", action="store_true", help="read lines from standard input")
    ap.add_argument("--baud", type=int, default=115200); ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default=None, help="remote_id.key from the site file"); ap.add_argument("--every", type=float, default=0.5)
    a = ap.parse_args()
    lines = lines_serial(a.serial, a.baud) if a.serial else lines_udp(a.udp) if a.udp else sys.stdin
    print(f"bridging Remote ID to {a.url}/api/remoteid", file=sys.stderr)
    try: run(lines, a.url, a.key, a.every)
    except KeyboardInterrupt: pass


if __name__ == "__main__":
    main()
