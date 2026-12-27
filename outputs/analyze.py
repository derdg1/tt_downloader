#!/usr/bin/env python3
"""Videos auf dem Mac mit oMLX analysieren, auch wenn sie auf einem anderen Rechner liegen.

    ./analyze.sh nutzer@nuc:/mnt/ssd/videos     beim ersten Mal
    ./analyze.sh                                danach

Das Ergebnis landet als `<Videodatei>.clipfeed.json` neben dem Video. Clipfeed liest es dort.
"""
import argparse
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from analyzer import LLM, SUFFIX, AnalysisError, SetupError, Whisper, analyze, parse_result, save_json
from server import VIDEO_TYPES, printable, read_sidecar

BASE = Path(__file__).resolve().parent


def info_name(path):
    """Name der yt-dlp-Datei mit Titel und Autor"""
    return os.path.splitext(path)[0] + ".info.json"


class LocalSource:
    def __init__(self, folder):
        self.root = Path(folder).expanduser().resolve()

    def check(self):
        if not self.root.is_dir():
            raise SetupError("Ordner nicht gefunden: %s" % self.root)
        if not os.access(self.root, os.W_OK):
            raise SetupError("Kein Schreibrecht in %s" % self.root)

    def list(self):
        """{relativer Pfad: Größe} aller Dateien, ohne versteckte"""
        files = {}
        for folder, dirs, names in os.walk(self.root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                path = Path(folder, name)
                if not name.startswith(".") and path.is_file():
                    files[path.relative_to(self.root).as_posix()] = path.stat().st_size
        return files

    def read_many(self, paths):
        return {p: (self.root / p).read_bytes() for p in paths}

    def fetch(self, path, size, info, tmp):
        return self.root / path

    def write(self, path, data):
        target = self.root / path
        tmp = target.with_name(target.name + ".tmp")
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        except OSError as error:
            raise SetupError("Ergebnis nicht gespeichert: %s" % error)

    def close(self):
        pass


class SshSource:
    """Zugriff über das ssh des Systems; Schlüssel und ~/.ssh/config gelten wie gewohnt."""

    def __init__(self, host, folder):
        self.host = host
        # Hinter Anführungszeichen löst die Shell ~ nicht auf; relativ heißt ohnehin: im Home.
        self.root = re.sub(r"^~(/+|$)", "", folder) or "."
        # Kurzer Pfad, weil Sockets auf dem Mac höchstens 104 Zeichen lang sein dürfen
        self.control = tempfile.mkdtemp(prefix="cf-", dir="/tmp")
        self.options = ["-o", "ControlPath=%s/s" % self.control, "-o", "ConnectTimeout=10",
                        "-o", "ServerAliveInterval=15"]

    def connect(self):
        """Eine Verbindung für alle Befehle öffnen, damit höchstens einmal ein Passwort nötig ist."""
        # Fehler in eine Datei: Eine Pipe hielte die Hintergrundverbindung bei älterem ssh
        # offen, und das Warten auf ihr Ende hinge fest.
        with open(self.control + "/log", "w+", encoding="utf-8", errors="replace") as log:
            try:
                code = subprocess.run(["ssh", *self.options, "-o", "ControlMaster=yes", "-o",
                                       "ControlPersist=600", "-f", "-N", "--", self.host],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=log).returncode
            except FileNotFoundError:
                raise SetupError("ssh ist nicht installiert.")
            log.seek(0)
            if code:
                raise SetupError("SSH-Verbindung zu %s fehlgeschlagen: %s" % (self.host, log.read().strip()))

    def run(self, command, stdin=b"", stdout=subprocess.PIPE):
        """Befehl im Videoordner ausführen; liefert (Rückgabewert, Ausgabe, Fehlertext)."""
        command = "cd %s && %s" % (shlex.quote(self.root), command)
        done = subprocess.run(["ssh", *self.options, "--", self.host, command],
                              input=stdin, stdout=stdout, stderr=subprocess.PIPE)
        error = done.stderr.decode("utf-8", "replace").strip()
        if done.returncode == 255:  # so meldet ssh eigene Fehler
            raise SetupError("SSH-Verbindung zu %s fehlgeschlagen: %s" % (self.host, error))
        return done.returncode, done.stdout, error

    def check(self):
        self.connect()
        code, _, error = self.run("test -w .")
        if code and error:
            raise SetupError("Ordner %s auf %s nicht nutzbar: %s" % (self.root, self.host, error))
        if code:
            raise SetupError("Der SSH-Benutzer hat kein Schreibrecht in %s auf %s." % (self.root, self.host))

    def list(self):
        code, out, error = self.run("find . -name '.?*' -prune -o -type f -printf '%s %P\\0'")
        if code and not out:
            raise SetupError("Auflisten auf %s fehlgeschlagen: %s" % (self.host, error))
        files = {}
        for entry in filter(None, out.split(b"\0")):
            size, _, path = entry.partition(b" ")
            files[os.fsdecode(path)] = int(size)
        return files

    def read_many(self, paths):
        if not paths:
            return {}
        names = b"".join(b"./" + os.fsencode(p) + b"\0" for p in paths)
        _, out, error = self.run("tar -cf - --null -T -", names)
        try:
            with tarfile.open(fileobj=io.BytesIO(out), encoding="utf-8", errors="surrogateescape") as tar:
                return {m.name[2:]: tar.extractfile(m).read() for m in tar if m.isfile()}
        except tarfile.TarError:
            raise SetupError("Vorhandene Ergebnisse nicht lesbar: %s" % error)

    def fetch(self, path, size, info, tmp):
        video = tmp / ("video" + os.path.splitext(path)[1])
        for source, target in [(path, video)] + ([(info, tmp / "video.info.json")] if info else []):
            with open(target, "wb") as file:
                code, _, error = self.run("cat %s" % shlex.quote("./" + source), stdout=file)
            if code:
                raise AnalysisError("Nicht lesbar: %s" % error)
        if video.stat().st_size != size:
            raise AnalysisError("Die Datei hat sich während des Kopierens verändert.")
        return video

    def write(self, path, data):
        target = shlex.quote("./" + path)
        tmp = shlex.quote("./" + path + ".tmp")
        # Reißt die Verbindung ab, endet cat scheinbar normal: daher erst die Länge prüfen.
        code, _, error = self.run(
            "umask 022 && cat > %s && test $(wc -c < %s) -eq %d && mv -f %s %s"
            % (tmp, tmp, len(data), tmp, target), data)
        if code:
            raise SetupError("Ergebnis nicht gespeichert: %s" % (error or "unvollständig übertragen"))

    def close(self):
        subprocess.run(["ssh", *self.options, "-O", "exit", "--", self.host],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(self.control, ignore_errors=True)


def open_source(target):
    match = re.match(r"([^/:\s-][^/:\s]*):(.*)", target, re.S)
    return SshSource(*match.groups()) if match else LocalSource(target)


def find_open(source, force):
    """(offene Videos als [(Pfad, Größe, info.json oder None)], Anzahl aller Videos)"""
    files = source.list()
    videos = [p for p in files if os.path.splitext(p)[1].lower() in VIDEO_TYPES]
    done = {} if force else source.read_many([p + SUFFIX for p in videos if p + SUFFIX in files])
    todo = [(p, files[p], info_name(p) if info_name(p) in files else None) for p in sorted(videos)
            if not parse_result(done.get(p + SUFFIX, b""), files[p])]
    return todo, len(videos)


def process(source, video, model, llm, transcribe):
    path, size, info = video
    with tempfile.TemporaryDirectory(prefix="clipfeed-") as tmp:
        file = source.fetch(path, size, info, Path(tmp))
        title = read_sidecar(file)[0] or os.path.splitext(os.path.basename(path))[0]
        result = analyze(file, printable(title), model, llm, transcribe)
    result["size"] = size
    source.write(path + SUFFIX, json.dumps(result, ensure_ascii=False).encode("utf-8", "replace"))


def main(argv=None, transcribe=None):
    parser = argparse.ArgumentParser(description="Videos mit oMLX analysieren")
    parser.add_argument("source", nargs="?",
                        help="nutzer@rechner:/pfad oder lokaler Ordner (sonst wie beim letzten Mal)")
    parser.add_argument("--limit", type=int, help="höchstens so viele Videos")
    parser.add_argument("--force", action="store_true", help="auch bereits analysierte Videos")
    parser.add_argument("--model", help="Modell in oMLX, muss Bilder verstehen")
    parser.add_argument("--llm-url", help="Adresse von oMLX, sonst http://127.0.0.1:8000/v1")
    args = parser.parse_args(argv)

    config_file = BASE / "config.json"
    try:
        config = json.loads(config_file.read_text("utf-8"))
    except FileNotFoundError:
        config = {}
    target = args.source or config.get("source")
    if not target:
        parser.error("Beim ersten Mal den Videoordner angeben, z. B. nutzer@nuc:/mnt/ssd/videos")
    llm = LLM(args.llm_url or config.get("llm_url"), args.model or config.get("model"),
              config.get("api_key"))
    transcribe = transcribe or Whisper()

    source = open_source(target)
    done = failed = 0
    try:
        source.check()
        if config.get("source") != target:
            if isinstance(source, LocalSource):
                target = str(source.root)
            save_json(config_file, {**config, "source": target})
        todo, total = find_open(source, args.force)
        print("%d Videos, %d davon offen" % (total, len(todo)))
        todo = todo[:args.limit]
        if not todo:
            return 0
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise SetupError("ffmpeg fehlt. Einrichten mit: ./setup.sh --ki")
        model = llm.pick_model()
        print("Modell: %s" % model, flush=True)
        for number, video in enumerate(todo, 1):
            print("[%d/%d] %s ... " % (number, len(todo), printable(video[0])), end="", flush=True)
            start = time.monotonic()
            try:
                process(source, video, model, llm, transcribe)
            except SetupError:
                print("abgebrochen")
                raise
            except (AnalysisError, OSError) as error:
                failed += 1
                print("Fehler: %s" % error, flush=True)
                continue
            done += 1
            print("%d s" % (time.monotonic() - start), flush=True)
    except SetupError as error:
        print("Fehler: %s" % error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nAbgebrochen. Ein neuer Start macht hier weiter.")
        return 130
    finally:
        source.close()
        if done or failed:
            print("%d analysiert, %d fehlgeschlagen" % (done, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
