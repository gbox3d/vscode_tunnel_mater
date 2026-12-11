"""Loopback-only control panel, authenticated without exposing CLI credentials."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

from .manager import Manager
from .settings import Settings

STATIC = Path(__file__).with_name("static")
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}


def make_server(settings, *, manager=None, port=None, token=None):
    access_token = settings.web_token() if token is None else token

    class Handler(BaseHTTPRequestHandler):
        server_version = "TunnelMaster"

        def log_message(self, *args):
            # Headers and device credentials never enter HTTP logs.
            pass

        def reply(self, status, body, content_type="application/json; charset=utf-8"):
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(body)

        def boundary(self, *, authenticated=False, mutation=False):
            port = self.server.server_port
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            host = self.headers.get("Host", "")
            if len(self.headers.get_all("Host", [])) != 1 or host not in hosts:
                self.reply(403, {"error": "로컬 주소로 접속하세요."})
                return False
            origin = self.headers.get("Origin")
            if ((origin is not None and origin != "http://" + host)
                    or (mutation and origin is None)
                    or self.headers.get("Sec-Fetch-Site") == "cross-site"):
                self.reply(403, {"error": "이 페이지에서 요청을 다시 실행하세요."})
                return False
            supplied = self.headers.get("Authorization", "")
            if authenticated and not hmac.compare_digest(supplied.encode(), ("Bearer " + access_token).encode()):
                self.reply(401, {"error": "관리 키를 확인하세요."})
                return False
            return True

        def backend(self):
            return manager if manager is not None else Manager(Settings.load(settings.home))

        def do_GET(self):
            path = urlsplit(self.path).path
            if not self.boundary(authenticated=path.startswith("/api/")):
                return
            if path == "/api/status":
                try:
                    self.reply(200, self.backend().status())
                except Exception:
                    self.reply(503, {"error": "상태를 읽지 못했습니다. 터미널에서 status 명령을 확인하세요."})
            elif path in ASSETS:
                name, content_type = ASSETS[path]
                self.reply(200, (STATIC / name).read_bytes(), content_type)
            else:
                self.reply(404, {"error": "없는 경로입니다."})

        def do_POST(self):
            if not self.boundary(authenticated=True, mutation=True):
                return
            if self.path != "/api/action":
                self.reply(404, {"error": "없는 경로입니다."})
                return
            length = self.headers.get("Content-Length", "")
            if (self.headers.get("Content-Type", "").split(";")[0] != "application/json"
                    or not length.isdecimal() or not 0 < int(length) <= 1024
                    or self.headers.get("Transfer-Encoding")):
                self.reply(400, {"error": "요청 형식이 올바르지 않습니다."})
                return
            try:
                value = json.loads(self.rfile.read(int(length)))
                if not isinstance(value, dict) or set(value) != {"action"} or value["action"] not in ("start", "stop", "restart"):
                    raise ValueError()
            except (ValueError, TypeError):
                self.reply(400, {"error": "지원하지 않는 작업입니다."})
                return
            try:
                result = self.backend().action(value["action"])
            except RuntimeError as error:
                self.reply(409, {"error": str(error)})
            except Exception:
                self.reply(503, {"error": "작업에 실패했습니다. 터미널에서 status 명령을 확인하세요."})
            else:
                self.reply(200, result)

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def get_request(self):
            connection, address = super().get_request()
            connection.settimeout(15)
            return connection, address

    return Server(("127.0.0.1", settings.web_port if port is None else port), Handler)


def serve(settings):
    with make_server(settings) as server:
        print(f"Tunnel Master: http://127.0.0.1:{server.server_port}", flush=True)
        print("관리 키 확인: ~/.local/bin/vscode-tunnel-master token", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
