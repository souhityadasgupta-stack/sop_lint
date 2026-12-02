#!/usr/bin/env python3
"""Local HTTP API for sop_service.run_check."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from sop_service import run_check


class CheckHandler(BaseHTTPRequestHandler):
    def _send_json(self, status, result):
        body = json.dumps(result).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _check(self, params):
        sop_path = params.get("sop_path")
        ledger_path = params.get("ledger_path")
        client_ledger_path = params.get("client_ledger_path")
        if not isinstance(sop_path, str) or not sop_path:
            self._send_json(400, {"error": "sop_path is required and must be a non-empty string"})
            return
        if any(value is not None and not isinstance(value, str)
               for value in (ledger_path, client_ledger_path)):
            self._send_json(400, {"error": "ledger paths must be strings or null"})
            return

        self._send_json(200, run_check(sop_path, ledger_path, client_ledger_path))

    def do_GET(self):
        request = urlparse(self.path)
        if request.path != "/check":
            self._send_json(404, {"error": "not found"})
            return
        params = {key: values[0] for key, values in
                  parse_qs(request.query).items() if values}
        self._check(params)

    def do_POST(self):
        if urlparse(self.path).path != "/check":
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            params = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "request body must be valid JSON"})
            return
        if not isinstance(params, dict):
            self._send_json(400, {"error": "request body must be a JSON object"})
            return
        self._check(params)


def main():
    parser = argparse.ArgumentParser(description="Serve the SOP lint check API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    server = HTTPServer((args.host, args.port), CheckHandler)
    print("Serving SOP lint API at http://{}:{}/".format(*server.server_address))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
