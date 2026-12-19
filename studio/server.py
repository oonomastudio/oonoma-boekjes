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
    PIXABAY_API_KEY  je Pixabay-sleutel (kan ook in de studio zelf worden ingevuld)

Pixabay-koppeling: de studio zoekt zelf op Pixabay, downloadt de gekozen
clips en levert ze als eigen materiaal aan MoneyPrinterTurbo. De sleutel
blijft op deze computer (in .settings.json, niet in git).

Alleen de Python-standaardbibliotheek is nodig.
"""
from __future__ import annotations

import http.client
import json
import mimetypes
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
STORIES = HERE / "stories.json"
SETTINGS = HERE / ".settings.json"

MPT_URL = os.environ.get("MPT_URL", "http://127.0.0.1:8080").rstrip("/")
MPT_API_KEY = os.environ.get("MPT_API_KEY", "")
PORT = int(os.environ.get("STUDIO_PORT", "8090"))
HOST = os.environ.get("STUDIO_HOST", "127.0.0.1")

PIXABAY_API = os.environ.get("PIXABAY_API_URL", "https://pixabay.com/api/videos/")
_settings_lock = threading.Lock()
_pixabay_hits: dict[int, dict] = {}  # id -> laatst geziene zoekresultaat


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    with _settings_lock:
        SETTINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
        try:
            os.chmod(SETTINGS, 0o600)
        except OSError:
            pass


def pixabay_key() -> str:
    return load_settings().get("pixabay_api_key") or os.environ.get("PIXABAY_API_KEY", "")


class StudioError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def pixabay_get(params: dict) -> dict:
    key = pixabay_key()
    if not key:
        raise StudioError(400, "Er is nog geen Pixabay-sleutel ingesteld.")
    url = PIXABAY_API + "?" + urllib.parse.urlencode({"key": key, **params})
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        if exc.code in (400, 401, 403) and "key" in detail.lower():
            raise StudioError(400, "Pixabay weigert de sleutel. Controleer je API-sleutel.") from None
        if exc.code == 429:
            raise StudioError(429, "Pixabay: te veel verzoeken, probeer het zo opnieuw.") from None
        raise StudioError(502, f"Pixabay gaf fout {exc.code}: {detail}") from None
    except (OSError, ValueError) as exc:
        raise StudioError(502, f"Pixabay is niet bereikbaar ({exc}).") from None


def simplify_hit(hit: dict) -> dict:
    v = hit.get("videos", {})
    tiny, small = v.get("tiny", {}), v.get("small", {})
    best = v.get("medium") or v.get("large") or small
    thumb = tiny.get("thumbnail") or small.get("thumbnail") or \
        f"https://i.vimeocdn.com/video/{hit.get('picture_id')}_295x166.jpg"
    return {
        "id": hit["id"], "tags": hit.get("tags", ""), "duration": hit.get("duration", 0),
        "width": best.get("width", 0), "height": best.get("height", 0),
        "thumbnail": thumb, "preview": tiny.get("url") or small.get("url"),
        "page": hit.get("pageURL", ""), "user": hit.get("user", ""),
    }


def pixabay_search(query: dict) -> dict:
    q = (query.get("q") or [""])[0].strip()
    if not q:
        raise StudioError(400, "Geef een zoekterm op.")
    params = {
        "q": q[:100], "safesearch": "true", "video_type": "film",
        "per_page": min(max(int((query.get("per_page") or ["24"])[0]), 3), 60),
        "page": max(int((query.get("page") or ["1"])[0]), 1),
        "lang": (query.get("lang") or ["en"])[0],
        "order": (query.get("order") or ["popular"])[0],
    }
    data = pixabay_get(params)
    hits = data.get("hits", [])
    for h in hits:
        _pixabay_hits[h["id"]] = h
    return {"total": data.get("totalHits", 0), "hits": [simplify_hit(h) for h in hits]}


def pixabay_download_url(video_id: int) -> str:
    hit = _pixabay_hits.get(video_id)
    if not hit:
        found = pixabay_get({"id": video_id}).get("hits", [])
        if not found:
            raise StudioError(404, f"Pixabay-video {video_id} niet gevonden.")
        hit = _pixabay_hits[video_id] = found[0]
    v = hit.get("videos", {})
    for quality in ("medium", "large", "small"):  # medium ≈ 1280px: scherp genoeg, niet te zwaar
        if v.get(quality, {}).get("url"):
            url = v[quality]["url"]
            host = urllib.parse.urlsplit(url).hostname or ""
            if not (host == "pixabay.com" or host.endswith(".pixabay.com")) and "PIXABAY_API_URL" not in os.environ:
                raise StudioError(502, "Onverwacht downloadadres van Pixabay.")
            return url
    raise StudioError(502, f"Pixabay-video {video_id} heeft geen downloadbare versie.")


def mpt_request(method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    headers = dict(headers or {})
    if MPT_API_KEY:
        headers["x-api-key"] = MPT_API_KEY
    conn_cls = http.client.HTTPSConnection if _mpt.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(_mpt.hostname, _mpt.port, timeout=600)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    except OSError as exc:
        raise StudioError(502, f"MoneyPrinterTurbo is niet bereikbaar op {MPT_URL} ({exc}).") from None
    finally:
        conn.close()


def import_pixabay(video_id: int) -> str:
    """Downloadt één Pixabay-clip en uploadt hem als eigen materiaal naar MPT."""
    url = pixabay_download_url(video_id)
    req = urllib.request.Request(url, headers={"User-Agent": "oonoma-studio"})
    with tempfile.TemporaryFile() as tmp:
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                while chunk := r.read(256 * 1024):
                    tmp.write(chunk)
        except (OSError, urllib.error.URLError) as exc:
            raise StudioError(502, f"Downloaden van Pixabay-clip {video_id} mislukt ({exc}).") from None
        tmp.seek(0)
        boundary = uuid.uuid4().hex
        head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"pixabay-{video_id}.mp4\"\r\nContent-Type: video/mp4\r\n\r\n").encode()
        body = head + tmp.read() + f"\r\n--{boundary}--\r\n".encode()
    status, raw = mpt_request("POST", "/api/v1/video_materials", body,
                              {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        data = json.loads(raw)
    except ValueError:
        data = {}
    if status >= 400 or not data.get("data", {}).get("file"):
        raise StudioError(502, f"MoneyPrinterTurbo weigerde clip {video_id}: {data.get('message', status)}")
    return data["data"]["file"]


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
        if path.startswith("/studio/"):
            try:
                return self._json(200, self._studio(path))
            except StudioError as exc:
                return self._json(exc.status, {"message": str(exc)})
            except (ValueError, KeyError, TypeError) as exc:
                return self._json(400, {"message": f"Ongeldig verzoek ({exc})."})
        if self.command != "GET":
            return self._send(405, b"method not allowed", "text/plain")
        if path == "/stories.json":
            return self._file(STORIES)
        if path in ("", "/"):
            path = "/index.html"
        target = (STATIC / path.lstrip("/")).resolve()
        if STATIC not in target.parents or not target.is_file():
            return self._send(404, b"niet gevonden", "text/plain")
        return self._file(target)

    # ---- studio-eigen endpoints -------------------------------------------
    def _studio(self, path: str) -> dict:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if path == "/studio/config" and self.command == "GET":
            key = pixabay_key()
            return {"mpt_url": MPT_URL, "api_key_set": bool(MPT_API_KEY),
                    "pixabay": {"set": bool(key), "hint": key[-4:] if key else ""}}
        if path == "/studio/settings" and self.command == "POST":
            body = self._body_json()
            settings = load_settings()
            if "pixabay_api_key" in body:
                key = str(body["pixabay_api_key"] or "").strip()
                if key:
                    settings["pixabay_api_key"] = key
                    save_settings(settings)
                    try:  # meteen testen of de sleutel werkt
                        pixabay_get({"q": "nature", "per_page": 3})
                    except StudioError as exc:
                        settings.pop("pixabay_api_key", None)
                        save_settings(settings)
                        raise exc
                else:
                    settings.pop("pixabay_api_key", None)
                    save_settings(settings)
            key = pixabay_key()
            return {"pixabay": {"set": bool(key), "hint": key[-4:] if key else ""}}
        if path == "/studio/pixabay/search" and self.command == "GET":
            return pixabay_search(query)
        if path == "/studio/pixabay/import" and self.command == "POST":
            ids = [int(i) for i in self._body_json().get("ids", [])][:30]
            if not ids:
                raise StudioError(400, "Geen clips gekozen.")
            return {"files": [import_pixabay(i) for i in ids]}
        raise StudioError(404, "Onbekende studio-route.")

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}") if length else {}

    def _json(self, status: int, obj: dict):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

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
