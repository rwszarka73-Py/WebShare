"""tunnel.py - a free Cloudflare "quick tunnel" so people outside your network can reach WebShare
without any router setup (works behind CGNAT / ISP blocking). No Cloudflare account needed.

WebShare downloads Cloudflare's official cloudflared program the first time it's used and keeps
it in its own tools folder. cloudflared connects OUT to Cloudflare and hands back a public
https://<random-words>.trycloudflare.com link that forwards to this computer's WebShare.
"""
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.request

RELEASES = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def tools_dir():
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "WebShare", "tools")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "WebShare", "tools")


def _asset_name():
    """The cloudflared download for this computer, or "" if there isn't one."""
    m = platform.machine().lower()
    if sys.platform.startswith("win"):
        return "cloudflared-windows-amd64.exe" if m in ("amd64", "x86_64", "arm64") else "cloudflared-windows-386.exe"
    if sys.platform.startswith("linux"):
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64",
                "armv7l": "arm", "armv6l": "arm", "i386": "386", "i686": "386"}.get(m)
        return f"cloudflared-linux-{arch}" if arch else ""
    return ""


def _exe_name():
    return "cloudflared.exe" if sys.platform.startswith("win") else "cloudflared"


def find_cloudflared():
    """WebShare's own copy first, then one installed on the system. "" if none."""
    own = os.path.join(tools_dir(), _exe_name())
    if os.path.isfile(own):
        return own
    return shutil.which("cloudflared") or ""


def download_cloudflared(log=print):
    """Download cloudflared into WebShare's tools folder. Returns its path (raises on failure)."""
    asset = _asset_name()
    if not asset:
        raise RuntimeError(f"No cloudflared download for this computer ({sys.platform}, {platform.machine()}).")
    folder = tools_dir()
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, _exe_name())
    part = dest + ".part"
    log("Downloading Cloudflare's tunnel program (one time only, about 40 MB)...")
    with urllib.request.urlopen(RELEASES + asset, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, next_report = 0, 25
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total and done * 100 // total >= next_report:
                log(f"  {next_report}% downloaded")
                next_report += 25
    if os.path.getsize(part) < 1_000_000:
        os.remove(part)
        raise RuntimeError("The download was incomplete. Check your internet connection and try again.")
    os.replace(part, dest)
    os.chmod(dest, os.stat(dest).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log("Tunnel program installed.")
    return dest


class Tunnel:
    """start() runs in the background and calls on_url(url) or on_error(message) once.
    log(text) gets progress messages. stop() ends the tunnel."""

    def __init__(self, port, on_url, on_error, log=print):
        self.port = port
        self.on_url, self.on_error, self.log = on_url, on_error, log
        self.proc = None
        self.url = ""
        self._stopping = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._stopping = True
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()

    def _run(self):
        try:
            exe = find_cloudflared() or download_cloudflared(self.log)
        except Exception as e:   # noqa: BLE001 - shown to the user
            self.on_error(f"Couldn't get the tunnel program: {e}")
            return
        if self._stopping:
            return
        flags = subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0
        try:
            self.proc = subprocess.Popen(
                [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, errors="replace", creationflags=flags)
        except OSError as e:
            self.on_error(f"Couldn't start the tunnel program: {e}")
            return
        proc = self.proc
        deadline = time.time() + 45
        timer = threading.Timer(45, lambda: (not self.url and proc.poll() is None) and proc.terminate())
        timer.daemon = True
        timer.start()
        last_lines = []
        for line in proc.stdout:   # keep reading for the whole run so the pipe never fills up
            line = line.strip()
            if not self.url:
                last_lines = (last_lines + [line])[-5:]
                m = URL_RE.search(line)
                if m:
                    self.url = m.group(0)
                    timer.cancel()
                    self.on_url(self.url)
        timer.cancel()
        if self._stopping:
            return
        if not self.url:
            why = "it took too long" if time.time() >= deadline else "it stopped"
            detail = next((ln for ln in reversed(last_lines) if "ERR" in ln or "error" in ln.lower()), "")
            self.on_error(f"The internet link didn't start ({why})." + (f"\n{detail}" if detail else ""))
        else:
            self.on_error("The internet link closed unexpectedly. Stop and start sharing to get a new one.")
