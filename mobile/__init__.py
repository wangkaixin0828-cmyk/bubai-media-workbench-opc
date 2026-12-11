"""Optional same-LAN access to a running local workbench."""
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .lan import interfaces
from .qr import png_uri

ASSETS = Path(__file__).resolve().parent
COOKIE = "student_workbench_phone"
SESSION_AGE = 30 * 24 * 60 * 60
MAX_UPLOAD = 16 * 1024**3
READS = frozenset({
    "/", "/app.js", "/styles.css", "/api/session", "/api/overview", "/api/workday", "/api/writing",
    "/api/note", "/api/media", "/api/tasks", "/api/deliveries/download", "/api/brand/logo",
})
WRITES = frozenset({
    "/api/handbook", "/api/writing-rule/adopt", "/api/deliveries/published", "/api/deliveries/visibility",
    "/api/notes/visibility", "/api/scripts/save", "/api/topics/rewrite", "/api/editing/upload",
    "/api/editing/submit", "/api/editing/dispatch", "/api/scripts/review", "/api/topics/keep",
    "/api/scripts/decision", "/api/workday/plan", "/api/writing/sync", "/api/writing/rewrite",
    "/api/writing/adopt",
})


def render_html():
    return (ASSETS / "settings.html").read_bytes()


def settings_js():
    return (ASSETS / "settings.js").read_bytes()


class LanServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(120)
        return sock, address


class MobileAccess:
    def __init__(self, data_dir, desktop_port, port=18648):
        self.key_path = Path(data_dir) / "mobile" / "pairing.key"
        self.desktop_port = int(desktop_port)
        self.port = int(port)
        self.lock = threading.RLock()
        self.servers = {}
        self.key = ""
        self.message = ""

    def _load_key(self):
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.key_path.exists():
            try:
                with self.key_path.open("x", encoding="ascii") as out:
                    out.write(secrets.token_urlsafe(24))
            except FileExistsError:
                pass
        key = self.key_path.read_text(encoding="ascii").strip()
        if re.fullmatch("[A-Za-z0-9_-]{32}", key) is None:
            raise ValueError("本机连接码文件损坏，请点「重设连接码」后重新开启。")
        self.key = key

    def rotate(self):
        with self.lock:
            self.key_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.key_path.with_name("pairing-" + secrets.token_hex(8) + ".tmp")
            try:
                temporary.write_text(secrets.token_urlsafe(24), encoding="ascii")
                os.replace(temporary, self.key_path)
            finally:
                temporary.unlink(missing_ok=True)
            self._load_key()
            self.message = "连接码已重设，请用新链接重新配对。"
            return self.status()

    def issue_session(self, code):
        with self.lock:
            if not self.key or not hmac.compare_digest(self.key, code):
                return None
            value = f"{int(time.time()) + SESSION_AGE}.{secrets.token_urlsafe(12)}"
            signature = hmac.digest(self.key.encode(), value.encode(), "sha256").hex()
            return f"{value}.{signature}"

    def valid_session(self, value):
        parts = value.split(".")
        if len(parts) != 3 or not re.fullmatch(r"[0-9]{1,12}", parts[0]) or int(parts[0]) < time.time():
            return False
        if not re.fullmatch(r"[0-9a-zA-Z_-]{16}", parts[1]) or not re.fullmatch(r"[0-9a-f]{64}", parts[2]):
            return False
        with self.lock:
            sign = hmac.digest(self.key.encode(), ".".join(parts[:2]).encode(), "sha256").hex()
            return bool(self.key) and hmac.compare_digest(sign, parts[2])

    def refresh(self):
        """Explicitly enable or reconcile LAN listeners after a network change."""
        with self.lock:
            self._load_key()
            try:
                found = interfaces()
            except OSError as error:
                self.stop()
                self.message = str(error)
                return self.status()
            for address in list(self.servers):
                if address not in found or found[address][0].network != self.servers[address].network:
                    self._drop(address)
            errors = []
            for address, (interface, label) in found.items():
                if address in self.servers:
                    continue
                try:
                    server = LanServer((address, self.port), PhoneHandler)
                except OSError:
                    errors.append(f"{label} 的手机端口不可用，请检查端口占用。")
                    continue
                server.access = self
                server.network = interface.network
                server.label = label
                server.authority = f"{address}:{server.server_port}"
                self.servers[address] = server
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
            self.message = " ".join(errors) if found else "请接入 Wi-Fi 或插上网线，再点开启或刷新。"
            return self.status()

    def _drop(self, address):
        server = self.servers.pop(address)
        server.shutdown()
        server.server_close()

    def stop(self):
        with self.lock:
            for address in list(self.servers):
                self._drop(address)
            self.message = "手机访问已关闭。"
            return self.status()

    close = stop

    def status(self):
        with self.lock:
            connections = []
            for server in self.servers.values():
                link = f"http://{server.authority}/connect#code={self.key}"
                connections.append({"label": server.label, "address": server.authority, "link": link, "qr": png_uri(link)})
            return {"enabled": bool(connections), "connections": connections, "message": self.message}


class PhoneHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        # Pairing credentials and user's filenames stay out of access logs.
        return

    def reply(self, status, data, mime="text/plain; charset=utf-8", headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, message):
        self.reply(status, json.dumps({"error": message}, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        self.handle_route()

    def do_POST(self):
        self.handle_route()

    def handle_route(self):
        if (self.headers.get("Host") != self.server.authority
                or ipaddress.ip_address(self.client_address[0]) not in self.server.network):
            return self.error(403, "请从同一局域网打开工作台链接。")
        target = urlsplit(self.path)
        if target.scheme or target.netloc or not self.path.startswith("/"):
            return self.error(400, "无效的请求地址。")
        if self.command == "POST" and self.headers.get("Origin") != "http://" + self.server.authority:
            return self.error(403, "请在手机工作台内完成操作。")
        if self.command == "POST" and target.path == "/mobile/session":
            return self.pair()
        if self.command == "GET" and target.path in ("/connect", "/pair.js", "/pair.css"):
            return self.pair_asset(target.path)
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except (ValueError, CookieError):
            return self.error(401, "请重新扫码配对。")
        token = cookie.get(COOKIE)
        if not token or not self.server.access.valid_session(token.value):
            if self.command == "GET" and target.path == "/":
                return self.pair_asset("/connect")
            return self.error(401, "请重新扫码配对。")
        allowed = READS if self.command == "GET" else WRITES
        preview = self.command == "GET" and re.fullmatch(r"/editing-previews/0[1-6]\.jpg", target.path)
        if target.path not in allowed and not preview:
            return self.error(403, "请在电脑端使用此功能。")
        return self.proxy(target.path)

    def pair_asset(self, path):
        if path == "/connect":
            return self.reply(200, (ASSETS / "pair.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/pair.css":
            return self.reply(200, (ASSETS / "pair.css").read_bytes(), "text/css; charset=utf-8")
        return self.reply(200, (ASSETS / "pair.js").read_bytes(), "text/javascript; charset=utf-8")

    def body_length(self, limit):
        length = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]{1,12}", length):
            self.error(400, "请求长度无效。")
            return None
        if int(length) > limit:
            self.error(413, "上传内容超过允许大小。")
            return None
        return int(length)

    def pair(self):
        if self.headers.get_content_type() != "text/plain":
            return self.error(400, "连接码格式有误。")
        length = self.body_length(64)
        if length is None:
            return
        raw = self.rfile.read(length)
        code = raw.decode("ascii") if re.fullmatch(rb"[A-Za-z0-9_-]{32}", raw) else ""
        session = self.server.access.issue_session(code)
        if not session:
            return self.error(403, "连接码无效，请扫描电脑上的最新二维码。")
        self.reply(200, b"OK", headers={"Set-Cookie": f"{COOKIE}={session}; Path=/; Max-Age={SESSION_AGE}; HttpOnly; SameSite=Strict"})

    def proxy(self, path):
        port = self.server.access.desktop_port
        headers = {"Host": f"127.0.0.1:{port}"}
        for key in ("Range", "Content-Type", "X-Workbench-Token"):
            if key in self.headers:
                headers[key] = self.headers[key]
        body = None
        if self.command == "POST":
            length = self.body_length(MAX_UPLOAD if path == "/api/editing/upload" else 4_000_000)
            if length is None:
                return
            headers["Content-Length"] = str(length)
            headers["Origin"] = "http://" + headers["Host"]
            body = self.chunks(length)
        upstream = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        started = False
        try:
            upstream.request(self.command, self.path, body=body, headers=headers)
            result = upstream.getresponse()
            self.send_response(result.status)
            for key, value in result.getheaders():
                if key.lower() in {"content-type", "content-length", "content-range", "content-disposition",
                                   "accept-ranges", "content-security-policy", "x-content-type-options"}:
                    self.send_header(key, value)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            started = True
            shutil.copyfileobj(result, self.wfile, length=128 * 1024)
        except (OSError, http.client.HTTPException):
            if not started:
                self.error(502, "电脑端工作台暂时无法连接。")
        finally:
            upstream.close()

    def chunks(self, remaining):
        while remaining:
            chunk = self.rfile.read(min(128 * 1024, remaining))
            if not chunk:
                raise ConnectionError("上传已中断")
            remaining -= len(chunk)
            yield chunk
