"""Settings files that survive a power cut: written beside the old one, pushed all the way to the disk, then swapped in. There is never half a file."""
import os

def write(path, text, private=False):
    part = path + ".part"; flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if private and os.path.exists(part): os.remove(part)              # left by a crash, perhaps with looser rights
    with os.fdopen(os.open(part, flags, 0o600 if private else 0o644), "wb") as f: f.write(text.encode() if isinstance(text, str) else text); f.flush(); os.fsync(f.fileno())
    if not private and os.path.exists(path):
        try: os.chmod(part, os.stat(path).st_mode & 0o777)            # never looser than it was
        except OSError: pass
    os.replace(part, path)
    try:
        d = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try: os.fsync(d)
        finally: os.close(d)
    except OSError: pass                                              # Windows can't do this, and doesn't need to
