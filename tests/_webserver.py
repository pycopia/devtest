"""
Tiny web app for unit testing.

Routes:
  GET  /                 index page with links and a test form
  GET  /ping             plain-text "ok"
  GET  /stop             plain-text "ok", stops the server.
  GET  /json             JSON with request details.
  GET  /status/<code>    responds with the given HTTP status code
  GET  /delay/<secs>     waits <secs> seconds (max 30), then responds
"""

import argparse
import threading
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

INDEX_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Test App</title>
<style>body{font-family:system-ui,sans-serif;max-width:640px;margin:2rem auto;line-height:1.5}
code{background:#eee;padding:0 .3em}</style></head>
<body>
<h1>Test App</h1>
<ul>
  <li><a href="/ping">/ping</a></li>
  <li><a href="/stop">/stop</a></li>
  <li><a href="/json?a=1&amp;b=2">/json?a=1&amp;b=2</a></li>
  <li><a href="/status/418">/status/418</a></li>
  <li><a href="/delay/2">/delay/2</a></li>
</ul>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "TestApp/1.0"
    protocol_version = "HTTP/1.0"

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    def _send(self, status, body, ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, indent=2) + "\n", "application/json")

    def _request_info(self, body=b""):
        parts = urlsplit(self.path)
        return {
            "method": self.command,
            "path": parts.path,
            "query": parse_qs(parts.query),
            "headers": dict(self.headers),
            "body": body.decode("utf-8", "replace"),
            "client": self.client_address[0],
        }

    def _dispatch(self):
        path = urlsplit(self.path).path
        try:
            if path == "/":
                return self._send(200, INDEX_HTML, "text/html; charset=utf-8")
            if path == "/stop":
                self._send(200, "ok\n")
                self.server.shutdown()
            if path == "/ping":
                return self._send(200, "ok\n")
            if path.startswith("/json"):
                return self._json(200, self._request_info(self._body()))
            if path.startswith("/status/"):
                code = int(path.rsplit("/", 1)[1])
                if not 100 <= code <= 599:
                    raise ValueError("Invalid code range.")
                return self._send(code, f"status {code}\n")
            if path.startswith("/delay/"):
                secs = min(float(path.rsplit("/", 1)[1]), 30.0)
                time.sleep(max(secs, 0))
                return self._send(200, f"waited {secs}s\n")
            self._send(404, f"not found: {path}\n")
        except ValueError as err:
            self._send(400, f"bad request: {err.args[0]}\n")

    def log_message(self, *args):
        pass  # no logging for unit test server.

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _dispatch


class SimpleWebServer:

    def __init__(self, host, port):
        self.base_url = f"http://{host}:{port}"
        self._t = threading.Thread(target=self._run_server, args=(host, port))
        self._httpd = None

    def __del__(self):
        self.stop()

    def _run_server(self, host, port):
        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._httpd.serve_forever()

    def start(self):
        self._t.start()

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._t.join()
            self._httpd = None

    def run(self):
        """Run until stopped by client or signal."""
        self.start()
        try:
            self._t.join()
        except KeyboardInterrupt:
            pass


def run_server(host="127.0.0.1", port=8888):
    server = SimpleWebServer(host, port)
    server.run()


def main():
    p = argparse.ArgumentParser(description="Unit test web app.")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8888)
    a = p.parse_args()
    print(f"Serving http://{a.host}:{a.port}")
    run_server(a.host, a.port)


if __name__ == "__main__":
    main()
