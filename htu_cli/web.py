"""以当前终端为生命周期的本机 HTML 入口。页面仅能访问显式列出的资源。"""

import argparse
import json
import secrets
import socket
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .transport import ClientError
from .web_runtime import Runtime


ASSETS = Path(__file__).with_name("webui")
FILES = {"/": ("index.html", "text/html"), "/ui.css": ("ui.css", "text/css"),
         "/ui.js": ("ui.js", "text/javascript"), "/network.js": ("network.js", "text/javascript"),
         "/columns.js": ("columns.js", "text/javascript"), "/debug.js": ("debug.js", "text/javascript"),
         "/bridge.js": ("bridge.js", "text/javascript")}
DEFAULT_PORT = 17826


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # 避免 HTTPServer.server_bind 对本机名做额外 DNS 查询。
        from socketserver import TCPServer
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def __init__(self, port=DEFAULT_PORT):
        super().__init__(("127.0.0.1", port), PageHandler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"
        self.nonce = secrets.token_urlsafe(32)
        self.runtime = Runtime()

    def server_close(self):
        if hasattr(self, "runtime"):
            self.runtime.close()
        super().server_close()

    def handle_error(self, request, client_address):
        # 用户关闭页面不会取消正在运行的任务。请求数据和凭据不得进入错误日志。
        pass


class PageHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *args):
        pass

    def _send(self, code, raw=b"", content="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", content + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; object-src 'none'; form-action 'none'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; script-src 'self'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.host] or self.path not in FILES:
            return self._send(404)
        filename, content = FILES[self.path]
        try:
            raw = (ASSETS / filename).read_bytes()
        except OSError:
            return self._send(404)
        if self.path == "/":
            raw = raw.replace(b"__REQUEST_KEY__", self.server.nonce.encode("ascii"))
        self._send(200, raw, content)

    def do_POST(self):
        if (self.path != "/api" or self.headers.get_all("Host") != [self.server.host]
                or self.headers.get_all("Origin") != [self.server.origin]
                or self.headers.get_all("X-Page-Key") != [self.server.nonce]
                or self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding")):
            self._send(403)
            # Windows 在请求正文还未送完时关闭套接字，可能使对端连 403 都收不到。
            # 先拒绝，再限量丢弃有明确长度的正文，不解析也不交给业务处理。
            length = self.headers.get("Content-Length", "")
            if (not self.headers.get("Transfer-Encoding") and length.isascii()
                    and length.isdecimal() and len(length) <= 6 and 0 < int(length) <= 256 * 1024):
                self.connection.settimeout(.25)
                try:
                    self.rfile.read(int(length))
                except OSError:
                    pass
            return
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 < size <= 256 * 1024:
                return self._send(413)
            try:
                args = json.loads(self.rfile.read(size).decode("utf-8"))
            except (ValueError, RecursionError):
                return self._send(400)
            if not isinstance(args, dict) or not isinstance(args.get("op"), str):
                return self._send(400)
            result = dict(ok=True, data=self.server.runtime.dispatch(args))
        except ClientError as exc:
            result = dict(ok=False, message=str(exc))
        except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
            result = dict(ok=False, message="操作参数或返回内容异常，请核对当前状态。")
        except Exception:
            result = dict(ok=False, message="操作未能完成。若已提交，请先核对已选记录。")
        self._send(200, json.dumps(result, ensure_ascii=True, allow_nan=False).encode("ascii"), "application/json")


def main():
    parser = argparse.ArgumentParser(description="选课助手 · 本机网页")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="本机监听端口，0 表示自动分配")
    parser.add_argument("--no-open", action="store_true", help="只显示地址，不自动打开浏览器")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("端口范围应为 0 至 65535")
    try:
        server = LocalServer(args.port)
    except OSError:
        print(f"本机端口 {args.port} 不可用。若已有选课助手在运行，请用原终端显示的地址重新打开。")
        return 1
    with server:
        url = server.origin + "/"
        print(f"\n  选课助手  |  {url}\n\n  关闭网页后脚本和监控继续运行。重新打开上面的地址即可返回。"
              "\n  关闭此终端或按 Ctrl+C 停止服务。已发出的请求无法撤回。\n", flush=True)
        if not args.no_open:
            try:
                webbrowser.open(url)
            except (OSError, webbrowser.Error):
                print("请在浏览器打开上面的地址。")
        try:
            server.serve_forever(poll_interval=.25)
        except KeyboardInterrupt:
            print("\n已停止本地服务。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
