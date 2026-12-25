#!/usr/bin/env python3
"""Clipfeed: spielt Videos aus einem lokalen Ordner als vertikalen Feed ab.

Benötigt nur die Python-Standardbibliothek (ab 3.8).
"""
import argparse
import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from analyzer import LLM, LLM_URL, Analyzer, save_json

BASE = Path(__file__).resolve().parent
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
}
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".ogv": "video/ogg",
}
CHUNK = 256 * 1024


def text(value):
    return value.strip() if isinstance(value, str) else ""


def read_sidecar(video):
    """Titel und Autor aus einer yt-dlp-Datei `<name>.info.json`, falls vorhanden."""
    try:
        data = json.loads(video.with_suffix(".info.json").read_text("utf-8"))
    except (OSError, ValueError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    title = text(data.get("description")) or text(data.get("title"))
    return title, text(data.get("uploader")) or text(data.get("channel"))


class Library:
    def __init__(self, root, likes_file, analyzer):
        self.root = Path(root).expanduser().resolve()
        self.likes_file = Path(likes_file)
        self.analyzer = analyzer
        self.lock = threading.Lock()
        self.files = {}
        try:
            self.likes = set(json.loads(self.likes_file.read_text("utf-8")))
        except FileNotFoundError:
            self.likes = set()

    def scan(self):
        files, videos = {}, []
        for folder, dirs, names in os.walk(self.root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                path = Path(folder, name)
                if name.startswith(".") or path.suffix.lower() not in VIDEO_TYPES:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue  # gerade gelöscht oder defekter Link
                rel = path.relative_to(self.root)
                key = hashlib.sha1(os.fsencode(rel.as_posix())).hexdigest()[:16]
                title, author = read_sidecar(path)
                parent = "" if rel.parent == Path(".") else rel.parent.as_posix()
                title = printable(title or path.stem)
                files[key] = (path, title)
                videos.append({
                    "id": key,
                    "title": title,
                    "author": printable(author or rel.parent.name or self.root.name),
                    "folder": printable(parent),
                    "mtime": stat.st_mtime,
                    "analysis": self.analyzer.get(key, stat.st_mtime),
                })
        videos.sort(key=lambda v: v["mtime"], reverse=True)
        with self.lock:
            self.files = files
            for video in videos:
                video["liked"] = video["id"] in self.likes
        return videos

    def path(self, key):
        with self.lock:
            return self.files.get(key, (None,))[0]

    def analyze(self, key):
        with self.lock:
            if key not in self.files:
                return False
            job = (key, *self.files[key])
        self.analyzer.add([job])
        return True

    def analyze_missing(self):
        missing = [v["id"] for v in self.scan() if not v["analysis"]]
        with self.lock:
            jobs = [(key, *self.files[key]) for key in missing if key in self.files]
        self.analyzer.add(jobs)

    def like(self, key, liked):
        with self.lock:
            if key not in self.files:
                return False
            (self.likes.add if liked else self.likes.discard)(key)
            save_json(self.likes_file, sorted(self.likes))
            return True


def printable(value):
    """Dateinamen mit ungültigen Bytes JSON-/UTF-8-tauglich machen."""
    return value.encode("utf-8", "replace").decode("utf-8")


def parse_range(header, size):
    """(start, ende) inklusiv; None = ganze Datei; ValueError = nicht erfüllbar."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if first:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        if last and int(last) < start:
            return None
    else:
        start, end = max(size - int(last), 0), size - 1
    if start >= size or end < start:
        raise ValueError("range")
    return start, end


def host_allowed(header):
    """Schutz vor DNS-Rebinding: nur IP-Adressen und eigene Rechnernamen."""
    try:
        host = urlsplit("//" + (header or "")).hostname or ""
    except ValueError:
        return False
    own = socket.gethostname().lower()
    if host in {"localhost", own, own.split(".")[0] + ".local"}:
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    library = None

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", ctype="text/plain; charset=utf-8", **headers):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, status=200):
        self.reply(status, json.dumps(data).encode(), "application/json")

    def do_GET(self):
        if not host_allowed(self.headers.get("Host")):
            return self.reply(403, b"Host nicht erlaubt")
        path = urlsplit(self.path).path
        if path in STATIC:
            name, ctype = STATIC[path]
            return self.reply(200, (BASE / "static" / name).read_bytes(), ctype)
        if path == "/api/videos":
            return self.json({"root": printable(str(self.library.root)),
                              "videos": self.library.scan()})
        if path == "/api/analysis":
            since = parse_qs(urlsplit(self.path).query).get("since", ["0"])[0]
            return self.json(self.library.analyzer.status(int(since) if since.isdecimal() else 0))
        if path.startswith("/media/"):
            return self.media(path[len("/media/"):])
        self.reply(404, b"Nicht gefunden")

    do_HEAD = do_GET

    def media(self, key):
        path = self.library.path(key)
        if path is None and not self.library.files:
            self.library.scan()  # Server neu gestartet, Seite noch offen
            path = self.library.path(key)
        try:
            file = open(path, "rb") if path else None
        except OSError:
            file = None
        if file is None:
            return self.reply(404, b"Nicht gefunden")
        with file:
            size = os.fstat(file.fileno()).st_size
            try:
                span = parse_range(self.headers.get("Range"), size)
            except ValueError:
                return self.reply(416, Content_Range="bytes */%d" % size)
            start, end = span or (0, size - 1)
            self.send_response(206 if span else 200)
            self.send_header("Content-Type", VIDEO_TYPES[path.suffix.lower()])
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if span:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            if self.command == "HEAD":
                return
            file.seek(start)
            left = end - start + 1
            try:
                while left:
                    data = file.read(min(CHUNK, left))
                    if not data:
                        self.close_connection = True
                        break
                    self.wfile.write(data)
                    left -= len(data)
            except OSError:
                self.close_connection = True  # Browser hat weitergewischt

    def do_POST(self):
        # Der JSON-Typ verhindert, dass fremde Webseiten Likes absenden können.
        is_json = self.headers.get_content_type() == "application/json"
        length = self.headers.get("Content-Length", "")
        if (not host_allowed(self.headers.get("Host")) or not is_json
                or not length.isdigit() or int(length) > 4096):
            self.close_connection = True
            return self.reply(400, b"Ungueltige Anfrage")
        raw = self.rfile.read(int(length))
        if self.path not in ("/api/like", "/api/analyze"):
            return self.reply(404, b"Nicht gefunden")
        try:
            data = json.loads(raw)
            if self.path == "/api/analyze":
                return self.analyze(data)
            key, liked = data["id"], data["liked"]
            if not isinstance(key, str) or not isinstance(liked, bool):
                raise TypeError
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, b"Ungueltige Anfrage")
        if not self.library.like(key, liked):
            return self.reply(404, b"Nicht gefunden")
        self.json({"liked": liked})


    def analyze(self, data):
        """{"id": ...} = ein Video (auch erneut), {"all": true} = alle fehlenden,
        {"cancel": true} = Warteschlange leeren"""
        if data.get("cancel") is True:
            self.library.analyzer.cancel()
        elif data.get("all") is True:
            self.library.analyze_missing()
        elif not self.library.analyze(str(data["id"])):
            return self.reply(404, b"Nicht gefunden")
        self.json({"ok": True})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("192.0.2.1", 9))  # sendet nichts, wählt nur die Schnittstelle
            return sock.getsockname()[0]
        except OSError:
            return socket.gethostname()


def main():
    parser = argparse.ArgumentParser(description="Lokale Videos als vertikaler Feed")
    parser.add_argument("--dir", help="Videoordner (sonst aus config.json oder ./videos)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--lan", action="store_true",
                        help="im Heimnetz freigeben, z. B. fürs Handy")
    parser.add_argument("--model", help="oMLX-Modell für die Analyse, muss Bilder verstehen "
                        "(sonst aus config.json oder automatisch)")
    parser.add_argument("--llm-url", help="Adresse von oMLX (sonst aus config.json oder %s)" % LLM_URL)
    args = parser.parse_args()

    try:
        config = json.loads((BASE / "config.json").read_text("utf-8"))
    except FileNotFoundError:
        config = {}
    folder = args.dir or config.get("video_dir") or BASE / "videos"
    llm = LLM(args.llm_url or config.get("llm_url"), args.model or config.get("model"),
              config.get("api_key"))
    library = Library(folder, BASE / "likes.json", Analyzer(BASE / "analysis.json", llm))
    if not library.root.is_dir():
        sys.exit("Videoordner nicht gefunden: %s" % library.root)
    Handler.library = library

    try:
        server = Server(("0.0.0.0" if args.lan else "127.0.0.1", args.port), Handler)
    except OSError as error:
        sys.exit("Port %d nicht nutzbar (%s). Anderen Port mit --port wählen."
                 % (args.port, error.strerror))
    print("Videoordner: %s (%d Videos)" % (printable(str(library.root)), len(library.scan())))
    print("Am PC:       http://localhost:%d" % args.port)
    if args.lan:
        print("Am Handy:    http://%s:%d  (jeder im selben Netz hat Zugriff)"
              % (lan_ip(), args.port))
    print("Beenden mit Strg+C", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
