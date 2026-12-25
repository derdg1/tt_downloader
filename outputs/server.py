#!/usr/bin/env python3
"""Clipfeed: spielt Videos aus einem lokalen Ordner als vertikalen Feed ab.

Benötigt nur die Python-Standardbibliothek (ab 3.8).
"""
import argparse
import gzip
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

from analyzer import LLM, AnalysisError, Analyzer, contact_sheet, save_json, thumbnail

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


class Thumbnails:
    """Bilder einmal mit ffmpeg erzeugen und im Datenordner behalten."""

    def __init__(self, folder, make=None):
        self.folder = Path(folder)
        self.make = make or thumbnail
        self.slots = threading.Semaphore(2)  # den Rechner nicht überlasten
        self.lock = threading.Lock()
        self.busy = {}
        self.failed = set()

    def get(self, key, path):
        """JPEG-Daten oder None, wenn sich kein Bild erzeugen lässt."""
        name = "%s-%d.jpg" % (key, path.stat().st_mtime_ns)
        target = self.folder / name
        with self.lock:
            own = self.busy.setdefault(name, threading.Lock())
        with own:
            try:
                return target.read_bytes()
            except FileNotFoundError:
                if name in self.failed:
                    return None
            try:
                with self.slots:
                    data = self.make(path)
            except AnalysisError:
                data = None
            if not data:
                self.failed.add(name)
                return None
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
            return data


class Library:
    def __init__(self, root, likes_file, analyzer):
        self.root = Path(root).expanduser().resolve()
        self.likes_file = Path(likes_file)
        self.analyzer = analyzer
        self.thumbs = Thumbnails(self.likes_file.parent / "thumbs")
        self.sheets = Thumbnails(self.likes_file.parent / "sheets", contact_sheet)
        self.sidecars = {}  # Pfad -> (Änderungszeit, Titel, Autor)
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
            present = set(names)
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
                title, author = self.sidecar(path) if path.stem + ".info.json" in present else ("", "")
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
                    "ready": self.analyzer.ready(key, stat.st_mtime),
                })
        videos.sort(key=lambda v: v["mtime"], reverse=True)
        with self.lock:
            self.files = files
            for video in videos:
                video["liked"] = video["id"] in self.likes
        return videos

    def sidecar(self, video):
        """Wie read_sidecar, liest unveränderte Dateien aber nicht erneut."""
        try:
            mtime = video.with_suffix(".info.json").stat().st_mtime_ns
        except OSError:
            return "", ""
        known = self.sidecars.get(video)
        if not known or known[0] != mtime:
            known = self.sidecars[video] = (mtime, *read_sidecar(video))
        return known[1:]

    def warm_up(self):
        """Vorschaubilder im Hintergrund erzeugen, neueste zuerst."""
        with self.lock:
            files = list(self.files.items())
        for key, (path, _) in files:
            try:
                self.thumbs.get(key, path)
            except OSError:
                continue

    def path(self, key):
        with self.lock:
            return self.files.get(key, (None,))[0]

    def analyze(self, key):
        with self.lock:
            if key not in self.files:
                return False
            job = (key, *self.files[key])
        self.analyzer.add_first(job)
        return True

    def item(self, key):
        """(Pfad, Titel) oder (None, "")"""
        with self.lock:
            return self.files.get(key, (None, ""))

    def analyze_missing(self):
        missing = [v["id"] for v in self.scan() if not v["analysis" if self.analyzer.llm else "ready"]]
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


def host_allowed(header, extra=()):
    """Schutz vor DNS-Rebinding: nur IP-Adressen, eigene und freigegebene Namen."""
    try:
        host = urlsplit("//" + (header or "")).hostname or ""
    except ValueError:
        return False
    own = socket.gethostname().lower()
    if host in {"localhost", own, own.split(".")[0] + ".local"} or host in extra:
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    disable_nagle_algorithm = True  # sonst warten Antworten bis zu 40 ms
    library = None
    hosts = frozenset()  # zusätzlich erlaubte Rechnernamen

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", ctype="text/plain; charset=utf-8",
              cache="no-cache", **headers):
        if (len(body) > 1000 and not ctype.startswith("image/jpeg")
                and "gzip" in self.headers.get("Accept-Encoding", "")):
            body = gzip.compress(body, 5)
            headers["Content_Encoding"] = "gzip"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, status=200):
        self.reply(status, json.dumps(data).encode(), "application/json")

    def do_GET(self):
        if not host_allowed(self.headers.get("Host"), self.hosts):
            return self.reply(403, b"Host nicht erlaubt")
        path = urlsplit(self.path).path
        if path in STATIC:
            name, ctype = STATIC[path]
            return self.reply(200, (BASE / "static" / name).read_bytes(), ctype)
        if path == "/api/videos":
            return self.json({"root": printable(str(self.library.root)),
                              "phone": self.library.analyzer.llm is None,
                              "videos": self.library.scan()})
        if path == "/api/analysis":
            since = parse_qs(urlsplit(self.path).query).get("since", ["0"])[0]
            return self.json(self.library.analyzer.status(int(since) if since.isdecimal() else 0))
        if path.startswith("/media/"):
            return self.media(path[len("/media/"):])
        if path.startswith("/thumb/"):
            return self.image(self.library.thumbs, path[len("/thumb/"):])
        if path.startswith("/api/phone/"):
            return self.phone(path[len("/api/phone/"):])
        self.reply(404, b"Nicht gefunden")

    do_HEAD = do_GET

    def phone(self, rest):
        """Für den Kurzbefehl: <id>/prompt, <id>/prompt-ohne-bild, <id>/bild.jpg"""
        key, _, what = rest.partition("/")
        path, title = self.library.item(key)
        if path and what in ("prompt", "prompt-ohne-bild"):
            text = self.library.analyzer.prompt(key, title, what == "prompt")
            return self.reply(200, text.encode())
        if path and what == "bild.jpg":
            return self.image(self.library.sheets, key)
        self.reply(404, b"Nicht gefunden")

    def phone_answer(self, key, data):
        path = self.library.path(key)
        if path is None:
            return self.reply(404, b"Nicht gefunden")
        try:
            self.library.analyzer.finish(key, path.stat().st_mtime, data["text"])
        except AnalysisError as error:
            return self.reply(422, str(error).encode())
        except OSError:
            return self.reply(500, b"Ergebnis nicht gespeichert")
        self.reply(200, b"Gespeichert. Zurueck zu Clipfeed.")

    def image(self, store, key):
        path = self.library.path(key)
        try:
            data = store.get(key, path) if path else None
        except OSError:
            data = None
        if data is None:
            return self.reply(404, b"Kein Vorschaubild")
        # Die Adresse enthält die Änderungszeit, das Bild darf also lange im Cache bleiben.
        self.reply(200, data, "image/jpeg", "private, max-age=31536000, immutable")

    def media(self, key):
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
            self.send_header("Cache-Control", "private, max-age=86400")
            self.send_header("Content-Length", str(end - start + 1))
            if span:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            if self.command == "HEAD":
                return
            count = end - start + 1
            try:
                # Kopiert direkt im Kernel, ohne Umweg über Python
                if count and self.connection.sendfile(file, start, count) < count:
                    self.close_connection = True
            except OSError:
                self.close_connection = True  # Browser hat weitergewischt

    def do_POST(self):
        # Der JSON-Typ verhindert, dass fremde Webseiten Likes absenden können.
        is_json = self.headers.get_content_type() == "application/json"
        length = self.headers.get("Content-Length", "")
        if (not host_allowed(self.headers.get("Host"), self.hosts) or not is_json
                or not length.isdigit() or int(length) > 65536):
            self.close_connection = True
            return self.reply(400, b"Ungueltige Anfrage")
        raw = self.rfile.read(int(length))
        phone = re.fullmatch(r"/api/phone/(\w+)/ergebnis", self.path)
        if not phone and self.path not in ("/api/like", "/api/analyze"):
            return self.reply(404, b"Nicht gefunden")
        try:
            data = json.loads(raw)
            if phone:
                if not isinstance(data["text"], str):
                    raise TypeError
                return self.phone_answer(phone.group(1), data)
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


def env(name):
    """Einstellung aus der Umgebung, z. B. CLIPFEED_MODEL (für Container)."""
    return os.environ.get("CLIPFEED_" + name)


def main():
    parser = argparse.ArgumentParser(description="Lokale Videos als vertikaler Feed")
    parser.add_argument("--dir", help="Videoordner (sonst aus config.json oder ./videos)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--lan", action="store_true",
                        help="im Heimnetz freigeben, z. B. fürs Handy")
    parser.add_argument("--model", help="oMLX-Modell für die Analyse, muss Bilder verstehen "
                        "(sonst aus config.json oder automatisch)")
    parser.add_argument("--llm-url", help="Analyse mit oMLX statt auf dem iPhone, "
                        "z. B. http://127.0.0.1:8000/v1 (sonst aus config.json)")
    parser.add_argument("--data", default=env("DATA") or BASE,
                        help="Ordner für config.json, Likes und Analysen")
    parser.add_argument("--hosts", default=env("HOSTS") or "",
                        help="weitere erlaubte Rechnernamen, mit Komma getrennt, z. B. nas.local")
    args = parser.parse_args()
    data = Path(args.data).expanduser().resolve()
    Handler.hosts = frozenset(h.strip().lower() for h in args.hosts.split(",") if h.strip())

    try:
        config = json.loads((data / "config.json").read_text("utf-8"))
    except FileNotFoundError:
        config = {}
    folder = args.dir or env("DIR") or config.get("video_dir") or BASE / "videos"
    llm_url = args.llm_url or env("LLM_URL") or config.get("llm_url")
    llm = LLM(llm_url, args.model or env("MODEL") or config.get("model"),
              env("API_KEY") or config.get("api_key")) if llm_url else None
    library = Library(folder, data / "likes.json", Analyzer(data / "analysis.json", llm))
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
    threading.Thread(target=library.warm_up, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
