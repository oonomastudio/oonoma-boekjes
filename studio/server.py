#!/usr/bin/env python3
"""oonoma studio: een eenvoudige interface bovenop MoneyPrinterTurbo.

Serveert de interface (static/) en de verhalen (stories.json), en stuurt
/api/*, /tasks/* en /ping door naar de MoneyPrinterTurbo-API. Zo hoef je
in MoneyPrinterTurbo geen CORS in te stellen en blijft een eventuele
API-sleutel op je eigen computer.

Starten:
    python3 studio/server.py

Instellingen (omgevingsvariabelen):
    MPT_URL       adres van de MoneyPrinterTurbo-API (standaard http://127.0.0.1:8080)
    MPT_API_KEY   de app.api_key uit config.toml van MoneyPrinterTurbo, als die is ingesteld
    STUDIO_PORT   poort van deze interface (standaard 8090)
    STUDIO_HOST   standaard 127.0.0.1 (alleen deze computer)

Alleen de Python-standaardbibliotheek is nodig.
"""
from __future__ import annotations

import http.client
import json
import mimetypes
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
STORIES = HERE / "stories.json"

MPT_URL = os.environ.get("MPT_URL", "http://127.0.0.1:8080").rstrip("/")
MPT_API_KEY = os.environ.get("MPT_API_KEY", "")
PORT = int(os.environ.get("STUDIO_PORT", "8090"))
HOST = os.environ.get("STUDIO_HOST", "127.0.0.1")

_mpt = urllib.parse.urlsplit(MPT_URL)
PROXY_PREFIXES = ("/api/", "/tasks/", "/ping")
FORWARD_REQUEST_HEADERS = ("content-type", "range", "accept")
FORWARD_RESPONSE_HEADERS = (
    "content-type", "content-length", "content-range", "accept-ranges",
    "content-disposition", "last-modified", "etag",
)


class Handler(BaseHTTPRequestHandler):
    server_version = "oonoma-studio"

    def log_message(self, fmt, *args):  # rustiger log
        if not self.path.startswith(("/api/v1/tasks/", "/ping")):
            sys.stderr.write("· " + fmt % args + "\n")

    # ---- routes -----------------------------------------------------------
    def do_GET(self):
        self._route()

    def do_POST(self):
        self._route()

    def do_DELETE(self):
        self._route()

    def _route(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith(PROXY_PREFIXES):
            return self._proxy()
        if self.command != "GET":
            return self._send(405, b"method not allowed", "text/plain")
        if path == "/studio/config":
            body = json.dumps({"mpt_url": MPT_URL, "api_key_set": bool(MPT_API_KEY)})
            return self._send(200, body.encode(), "application/json")
        if path == "/stories.json":
            return self._file(STORIES)
        if path in ("", "/"):
            path = "/index.html"
        target = (STATIC / path.lstrip("/")).resolve()
        if STATIC not in target.parents or not target.is_file():
            return self._send(404, b"niet gevonden", "text/plain")
        return self._file(target)

    # ---- helpers ----------------------------------------------------------
    def _send(self, status: int, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, file: Path):
        ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, file.read_bytes(), ctype)

    def _proxy(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k in FORWARD_REQUEST_HEADERS if (v := self.headers.get(k))}
        if MPT_API_KEY:
            headers["x-api-key"] = MPT_API_KEY
        conn_cls = http.client.HTTPSConnection if _mpt.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(_mpt.hostname, _mpt.port, timeout=600)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
        except OSError as exc:
            msg = json.dumps({
                "status": 502,
                "message": f"MoneyPrinterTurbo is niet bereikbaar op {MPT_URL} ({exc}). "
                           "Draait de API (python main.py)?",
            })
            return self._send(502, msg.encode(), "application/json")
        try:
            self.send_response(resp.status)
            for key in FORWARD_RESPONSE_HEADERS:
                if (value := resp.getheader(key)):
                    self.send_header(key, value)
            self.end_headers()
            while chunk := resp.read(64 * 1024):
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # browser stopte met afspelen of laden
        finally:
            conn.close()


def main():
    if not STORIES.exists():
        print("stories.json ontbreekt; draai eerst: python3 studio/extract_stories.py")
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"oonoma studio draait op http://{HOST}:{PORT}  →  MoneyPrinterTurbo: {MPT_URL}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
