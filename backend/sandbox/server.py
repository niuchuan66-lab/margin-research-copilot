"""Private sandbox HTTP worker; only deployed on an internal Docker network."""

import asyncio
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sandbox_runtime import run_code

slots = threading.BoundedSemaphore(2)
token = os.getenv("SANDBOX_TOKEN", "")
require_token = os.getenv("SANDBOX_REQUIRE_TOKEN", "0") == "1"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply(
            200 if self.path == "/health" else 404,
            {
                "status": "ok",
                "isolated": os.getenv("SANDBOX_CHROOTED") == "1",
            },
        )

    def do_POST(self):
        if self.path != "/execute":
            return self.reply(404, {})
        supplied = self.headers.get("X-Margin-Sandbox-Token", "")
        if (require_token and not token) or (
            token and not hmac.compare_digest(supplied.encode(), token.encode())
        ):
            return self.reply(403, {"ok": False, "summary": "计算服务鉴权失败"})
        if not slots.acquire(blocking=False):
            return self.reply(429, {"ok": False, "summary": "计算服务繁忙"})
        try:
            self.connection.settimeout(5)
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 160000:
                return self.reply(413, {})
            data = json.loads(self.rfile.read(size))
            code, stdin = data.get("code"), data.get("stdin", "")
            if not isinstance(code, str) or not 1 <= len(code) <= 20000:
                return self.reply(400, {})
            if not isinstance(stdin, str) or len(stdin) > 8000:
                return self.reply(400, {})
            self.reply(200, asyncio.run(run_code(code, stdin)))
        except (ValueError, TimeoutError, OSError):
            self.reply(400, {"ok": False, "summary": "无效的计算请求"})
        finally:
            slots.release()

    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8081"))), Handler).serve_forever()
