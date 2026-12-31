"""mainship starts by itself when you log in. Switched on and off by the person, on the console's Test page. One small file in the place this system keeps for that; off removes it.

Through a normal window, not a hidden service: macOS gives camera and local network permission to the program that opened it, and people can see it runs."""
import os, plistlib, shlex, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

class Starter:
    def __init__(self, folder=HERE, home=None, system=None):
        self.folder, self.system = folder, system or ("win" if os.name == "nt" else sys.platform); home = home or os.path.expanduser("~")
        self.file = os.path.join(home, "Library", "LaunchAgents", "co.mainship.start.plist") if self.system == "darwin" else \
                    os.path.join(home, "AppData", "Roaming", "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "mainship.cmd") if self.system == "win" else os.path.join(home, ".config", "autostart", "mainship.desktop")
    def _starter(self):
        """What the desktop icon starts. Installed another way (git, a zip)? Then the same small file is made here."""
        p = os.path.join(self.folder, "mainship.bat" if self.system == "win" else "mainship.command")
        if not os.path.exists(p):
            if self.system == "win": text = f'@echo off\r\ntitle mainship\r\ncd /d "%~dp0"\r\n"{sys.executable}" start.py\r\nif errorlevel 1 pause\r\n'
            else: text = f'#!/bin/sh\ncd "$(dirname "$0")" && exec {shlex.quote(sys.executable)} start.py\n'
            with open(p, "w", encoding="utf-8", newline="") as f: f.write(text)
            os.chmod(p, 0o755)
        return p
    def on(self): return os.path.isfile(self.file)
    def set(self, yes):
        if not yes:
            if self.on(): os.remove(self.file)
            return False
        p = self._starter(); os.makedirs(os.path.dirname(self.file), exist_ok=True)
        if self.system == "darwin": body = plistlib.dumps(dict(Label="co.mainship.start", ProgramArguments=["/usr/bin/open", "-a", "Terminal", p], RunAtLoad=True))
        elif self.system == "win": body = f'@echo off\r\nchcp 65001 >nul\r\nstart "mainship" /min "{p}"\r\n'.encode()
        else: body = f'[Desktop Entry]\nType=Application\nName=mainship\nExec="{p}"\nTerminal=true\n'.encode()
        with open(self.file, "wb") as f: f.write(body)
        return True
