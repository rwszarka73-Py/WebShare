"""server.py - the little web server behind WebShare (no Qt in here).

ShareServer(folder, port, password, allow_uploads, log).start() / .stop()
Visitors get a clean file-listing page; they can open folders, download files,
download a whole folder as a .zip, and (if allowed) upload files.
"""
import html
import io
import mimetypes
import os
import secrets
import socket
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from base64 import b64decode
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHUNK = 256 * 1024


# ---------------------------------------------------------------- addresses
def local_ips():
    """This computer's network addresses (the ones other devices on your Wi-Fi/LAN can reach)."""
    ips = []
    try:  # the address used for the default route - the one that matters most
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    ips = [ip for ip in ips if not ip.startswith("127.")]
    return ips or ["127.0.0.1"]


def public_ip(timeout=5):
    """Your internet (public) address, or "" if it can't be found."""
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip", "https://icanhazip.com"):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                ip = r.read().decode().strip()
                if ip and len(ip) < 46:
                    return ip
        except Exception:
            continue
    return ""


def port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def human_size(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------- page
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{ --bg:#14171c; --card:#1d2128; --line:#2a2f38; --text:#e6e9ef; --dim:#8b93a1; --acc:#3b82f6; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font-family:system-ui,-apple-system,"Segoe UI",Ubuntu,sans-serif; background:var(--bg); color:var(--text); }}
header {{ padding:18px 24px; border-bottom:1px solid var(--line); display:flex; align-items:center; gap:12px; flex-wrap:wrap; }}
header h1 {{ font-size:18px; margin:0; font-weight:600; }}
.crumbs a {{ color:var(--dim); text-decoration:none; }} .crumbs a:hover {{ color:var(--text); }}
main {{ max-width:960px; margin:20px auto; padding:0 16px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; overflow:hidden; }}
table {{ width:100%; border-collapse:collapse; }}
td {{ padding:11px 16px; border-bottom:1px solid var(--line); font-size:14px; }}
tr:last-child td {{ border-bottom:none; }}
tr:hover td {{ background:#232832; }}
td.n a {{ color:var(--text); text-decoration:none; display:block; word-break:break-all; }}
td.s, td.d {{ color:var(--dim); white-space:nowrap; text-align:right; width:1%; }}
.ic {{ display:inline-block; width:22px; }}
.bar {{ display:flex; gap:10px; margin-bottom:14px; flex-wrap:wrap; align-items:center; }}
.btn {{ background:var(--acc); color:#fff; border:none; border-radius:7px; padding:8px 14px; font-size:14px; text-decoration:none; cursor:pointer; }}
.btn.alt {{ background:#2a2f38; }}
.empty {{ padding:30px; text-align:center; color:var(--dim); }}
.msg {{ padding:10px 14px; border-radius:7px; background:#16351f; color:#9be3ad; margin-bottom:14px; }}
footer {{ text-align:center; color:var(--dim); font-size:12px; margin:24px 0; }}
@media (max-width:600px) {{ td.d {{ display:none; }} }}
</style></head><body>
<header><h1>&#128193; {share}</h1><div class="crumbs">{crumbs}</div></header>
<main>
{msg}
<div class="bar">
  <a class="btn alt" href="{zip_href}">&#11015; Download this folder (.zip)</a>
  {upload}
</div>
<div class="card"><table>{rows}</table></div>
</main>
<footer>Shared with WebShare</footer>
</body></html>"""

UPLOAD_FORM = """<form method="post" enctype="multipart/form-data" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
  <input type="file" name="file" multiple required style="color:var(--dim)">
  <button class="btn" type="submit">&#11014; Upload</button></form>"""


# ---------------------------------------------------------------- handler
class _Handler(BaseHTTPRequestHandler):
    server_version = "WebShare/1.0"
    protocol_version = "HTTP/1.1"

    # the ShareServer sets these on the class it creates
    root = ""
    password = ""
    allow_uploads = False
    log = staticmethod(lambda text: None)
    counter = None

    def log_message(self, fmt, *args):   # keep the console quiet; we log our own way
        pass

    def _say(self, text):
        ip = self.client_address[0]
        if ip.startswith("127.") and self.headers.get("CF-Connecting-IP"):   # came through the internet link
            ip = self.headers["CF-Connecting-IP"].strip() + " (internet)"
        self.log(f"{ip}  {text}")

    # ---------- helpers
    def _authorized(self):
        if not self.password:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _user, _, pw = b64decode(h[6:]).decode("utf-8", "replace").partition(":")
                if secrets.compare_digest(pw, self.password):
                    return True
            except Exception:
                pass
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="WebShare", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def _local_path(self):
        """Map the URL to a file inside the shared folder (never outside it). Returns (path, url_path)."""
        url_path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        parts = [p for p in url_path.split("/") if p not in ("", ".", "..")]
        path = os.path.realpath(os.path.join(self.root, *parts))
        root = os.path.realpath(self.root)
        if path != root and not path.startswith(root + os.sep):
            return None, url_path
        return path, "/" + "/".join(parts) + ("/" if url_path.endswith("/") and parts else "")

    def _send_text(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _error(self, code, text):
        self._send_text(code, f"<h2 style='font-family:sans-serif'>{code} - {html.escape(text)}</h2>")

    # ---------- GET / HEAD
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._authorized():
            return
        path, url_path = self._local_path()
        if path is None or not os.path.exists(path):
            self._error(404, "Not found")
            return
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if os.path.isdir(path):
            if not url_path.endswith("/"):
                self.send_response(301)
                self.send_header("Location", urllib.parse.quote(url_path + "/"))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if "zip" in query:
                self._send_zip(path, url_path)
            else:
                self._send_listing(path, url_path, query.get("msg", [""])[0])
            return
        self._send_file(path, url_path)

    def _send_file(self, path, url_path):
        try:
            size = os.path.getsize(path)
            f = open(path, "rb")
        except OSError:
            self._error(403, "Can't read that file")
            return
        with f:
            start, end = 0, size - 1
            rng = self.headers.get("Range", "")
            partial = False
            if rng.startswith("bytes=") and size:   # resume / video seeking
                try:
                    a, _, b = rng[6:].split(",")[0].partition("-")
                    if a:
                        start, end = int(a), (int(b) if b else size - 1)
                    else:
                        start, end = max(0, size - int(b)), size - 1
                    end = min(end, size - 1)
                    partial = start <= end
                except ValueError:
                    pass
            if rng and not partial and size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1 if size else 0))
            self.send_header("Last-Modified", formatdate(os.path.getmtime(path), usegmt=True))
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if not ctype.startswith(("text/", "image/", "video/", "audio/", "application/pdf")):
                name = urllib.parse.quote(os.path.basename(path))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{name}")
            self.end_headers()
            if self.command == "HEAD":
                return
            if not partial:
                self._say(f"downloading  {url_path}  ({human_size(size)})")
            f.seek(start)
            left = end - start + 1 if size else 0
            sent = 0
            try:
                while left > 0:
                    chunk = f.read(min(CHUNK, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
                    sent += len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return
            finally:
                if self.counter:
                    self.counter(sent)
            if not partial:
                self._say(f"finished     {url_path}")

    def _send_zip(self, path, url_path):
        name = (os.path.basename(path.rstrip(os.sep)) or "shared") + ".zip"
        self._say(f"zipping      {url_path}")
        buf = io.BytesIO()   # built in memory first so the browser gets a size and a progress bar
        tmp = None
        total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path) for f in fs
                    if os.path.isfile(os.path.join(d, f)))
        if total > 300 * 1024 * 1024:   # big folders: build on disk instead of in memory
            import tempfile
            tmp = tempfile.TemporaryFile()
            buf = tmp
        try:
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                for d, dirs, files in os.walk(path):
                    dirs.sort()
                    for fn in sorted(files):
                        full = os.path.join(d, fn)
                        if os.path.isfile(full):
                            try:
                                z.write(full, os.path.relpath(full, path))
                            except OSError:
                                pass
            size = buf.tell()
            buf.seek(0)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition",
                             f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}")
            self.end_headers()
            if self.command != "HEAD":
                while True:
                    chunk = buf.read(CHUNK)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                if self.counter:
                    self.counter(size)
            self._say(f"finished     {name}  ({human_size(size)})")
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if tmp:
                tmp.close()

    def _send_listing(self, path, url_path, msg=""):
        try:
            names = os.listdir(path)
        except OSError:
            self._error(403, "Can't open that folder")
            return
        names = [n for n in names if not n.startswith(".")]
        dirs = sorted((n for n in names if os.path.isdir(os.path.join(path, n))), key=str.lower)
        files = sorted((n for n in names if not os.path.isdir(os.path.join(path, n))), key=str.lower)
        rows = []
        if url_path != "/":
            rows.append('<tr><td class="n"><a href="../"><span class="ic">&#11169;</span>..</a></td>'
                        '<td class="s"></td><td class="d"></td></tr>')
        for n in dirs + files:
            full = os.path.join(path, n)
            is_dir = n in dirs
            href = urllib.parse.quote(n) + ("/" if is_dir else "")
            try:
                st = os.stat(full)
                size = "" if is_dir else human_size(st.st_size)
                date = time.strftime("%b %d, %Y", time.localtime(st.st_mtime))
            except OSError:
                size, date = "", ""
            icon = "&#128193;" if is_dir else _icon(n)
            rows.append(f'<tr><td class="n"><a href="{href}"><span class="ic">{icon}</span>{html.escape(n)}'
                        f'</a></td><td class="s">{size}</td><td class="d">{date}</td></tr>')
        if not dirs and not files:
            rows.append('<tr><td class="empty" colspan="3">This folder is empty.</td></tr>')
        crumbs, acc = ['<a href="/">Home</a>'], "/"
        for part in [p for p in url_path.split("/") if p]:
            acc += urllib.parse.quote(part) + "/"
            crumbs.append(f'<a href="{acc}">{html.escape(part)}</a>')
        share = os.path.basename(os.path.realpath(self.root)) or "Shared files"
        page = PAGE.format(title=html.escape(share), share=html.escape(share),
                           crumbs=" / ".join(crumbs), rows="\n".join(rows), zip_href="?zip=1",
                           upload=UPLOAD_FORM if self.allow_uploads else "",
                           msg=f'<div class="msg">{html.escape(msg)}</div>' if msg else "")
        if url_path == "/":
            self._say("opened the share page")
        self._send_text(200, page)

    # ---------- uploads
    def do_POST(self):
        if not self._authorized():
            return
        if not self.allow_uploads:
            self._error(403, "Uploads are turned off")
            return
        path, url_path = self._local_path()
        if path is None or not os.path.isdir(path):
            self._error(404, "Not found")
            return
        ctype = self.headers.get("Content-Type", "")
        if "boundary=" not in ctype:
            self._error(400, "Bad upload")
            return
        boundary = ctype.split("boundary=", 1)[1].split(";")[0].strip('"').encode()
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            saved = _save_multipart(self.rfile, length, boundary, path)
        except Exception as e:   # noqa: BLE001 - tell the visitor, keep serving
            self._say(f"upload failed: {e}")
            self._error(500, "Upload failed")
            return
        for name, size in saved:
            self._say(f"uploaded     {url_path.rstrip('/')}/{name}  ({human_size(size)})")
        msg = f"Uploaded {len(saved)} file(s)." if saved else "Nothing was uploaded."
        self.send_response(303)
        self.send_header("Location", urllib.parse.quote(url_path) + "?msg=" + urllib.parse.quote(msg))
        self.send_header("Content-Length", "0")
        self.end_headers()


def _icon(name):
    ext = os.path.splitext(name)[1].lower()
    groups = {"&#127916;": ".mp4 .mkv .avi .mov .webm .wmv .m4v",
              "&#127925;": ".mp3 .wav .flac .m4a .ogg .aac",
              "&#128444;": ".jpg .jpeg .png .gif .bmp .webp .svg .ico",
              "&#128230;": ".zip .rar .7z .tar .gz .xz .deb .exe .msi .iso",
              "&#128209;": ".pdf .doc .docx .txt .md .xls .xlsx .csv .ppt .pptx"}
    for icon, exts in groups.items():
        if ext and ext in exts.split():
            return icon
    return "&#128196;"


def _safe_name(name):
    name = os.path.basename(name.replace("\\", "/")).strip()
    name = "".join(c for c in name if c not in '\0<>:"|?*')
    return name if name not in ("", ".", "..") else ""


def _unique(folder, name):
    base, ext = os.path.splitext(name)
    candidate, n = name, 2
    while os.path.exists(os.path.join(folder, candidate)):
        candidate, n = f"{base} ({n}){ext}", n + 1
    return candidate


def _save_multipart(rfile, length, boundary, folder):
    """Stream a multipart/form-data body to disk (works for big files; nothing held in memory)."""
    delim = b"--" + boundary
    saved, remaining, buf = [], length, b""
    out, out_name, out_size = None, "", 0

    def more():
        nonlocal remaining, buf
        if remaining <= 0:
            return False
        chunk = rfile.read(min(CHUNK, remaining))
        if not chunk:
            remaining = 0
            return False
        remaining -= len(chunk)
        buf += chunk
        return True

    # skip the preamble up to the first boundary
    while delim not in buf and more():
        pass
    if delim not in buf:
        return saved
    buf = buf[buf.index(delim) + len(delim):]
    while True:
        while b"\r\n\r\n" not in buf and more():
            pass
        if buf.startswith(b"--") or b"\r\n\r\n" not in buf:
            break   # final boundary
        head, buf = buf.split(b"\r\n\r\n", 1)
        disp = ""
        for line in head.decode("utf-8", "replace").split("\r\n"):
            if line.lower().startswith("content-disposition"):
                disp = line
        fname = ""
        if "filename=" in disp:
            fname = disp.split("filename=", 1)[1].strip()
            fname = fname[1:fname.index('"', 1)] if fname.startswith('"') else fname.split(";")[0]
        fname = _safe_name(fname)
        if fname:
            out_name = _unique(folder, fname)
            out = open(os.path.join(folder, out_name + ".part"), "wb")
            out_size = 0
        marker = b"\r\n" + delim
        while True:
            i = buf.find(marker)
            if i >= 0:
                if out:
                    out.write(buf[:i])
                    out_size += i
                buf = buf[i + len(marker):]
                break
            keep = len(marker)
            if len(buf) > keep:
                if out:
                    out.write(buf[:-keep])
                    out_size += len(buf) - keep
                buf = buf[-keep:]
            if not more():
                if out:   # cut off mid-upload: throw the partial file away
                    out.close()
                    os.remove(os.path.join(folder, out_name + ".part"))
                return saved
        if out:
            out.close()
            os.replace(os.path.join(folder, out_name + ".part"), os.path.join(folder, out_name))
            saved.append((out_name, out_size))
            out = None
    while more():   # drain anything left so the connection stays clean
        buf = b""
    return saved


# ---------------------------------------------------------------- server
class ShareServer:
    def __init__(self, folder, port, password="", allow_uploads=False, log=print):
        self.folder, self.port = folder, port
        self.password, self.allow_uploads, self.log = password, allow_uploads, log
        self.bytes_sent = 0
        self._lock = threading.Lock()
        self._httpd = None
        self._thread = None

    def _count(self, n):
        with self._lock:
            self.bytes_sent += n

    def start(self):
        handler = type("Handler", (_Handler,), {
            "root": os.path.abspath(self.folder), "password": self.password,
            "allow_uploads": self.allow_uploads, "log": staticmethod(self.log),
            "counter": staticmethod(self._count)})
        ThreadingHTTPServer.allow_reuse_address = True
        self._httpd = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    @property
    def running(self):
        return self._httpd is not None
