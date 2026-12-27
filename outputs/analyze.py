#!/usr/bin/env python3
"""Videos auf dem Mac mit oMLX analysieren.

    ./analyze.sh homelab     beim ersten Mal, mit der Adresse von Clipfeed
    ./analyze.sh             danach

Holt jedes offene Video über Clipfeed, fasst es zusammen und schickt das Ergebnis zurück.
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from analyzer import LLM, AnalysisError, SetupError, Whisper, analyze, read_config, save_json

BASE = Path(__file__).resolve().parent
PORT = 8090  # Standard des Portainer-Stacks


def address(given):
    """Aus homelab, 192.168.1.5:9000 oder einer ganzen Adresse die Basisadresse machen."""
    full = re.match(r"(https?://[^/]+)", given)
    if full:
        return full.group(1)
    host = given.split("@")[-1].split("/")[0].rstrip(":")
    return "http://" + (host if ":" in host else "%s:%d" % (host, PORT))


class Clipfeed:
    def __init__(self, url):
        self.url = url
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def open(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.url + path, body, {"Content-Type": "application/json"})
        try:
            return self.opener.open(request, timeout=60)
        except urllib.error.HTTPError as error:
            raise AnalysisError("Clipfeed meldet Fehler %d: %s" % (
                error.code, error.read(200).decode("utf-8", "replace")))
        except OSError:
            raise SetupError("Clipfeed ist unter %s nicht erreichbar. Nimm die Adresse, unter der du es "
                             "im Browser öffnest, z. B. ./analyze.sh 192.168.1.50" % self.url)

    def videos(self):
        try:
            with self.open("/api/videos") as response:
                data = json.loads(response.read())
            if data["takes_analysis"]:
                return data["videos"]
        except (AnalysisError, ValueError, KeyError, TypeError) as error:
            if isinstance(error, SetupError):
                raise
        raise SetupError("Unter %s läuft kein aktuelles Clipfeed. In Portainer „Pull and redeploy“ mit "
                         "„Re-pull image“ ausführen." % self.url)

    def fetch(self, video, target):
        with self.open("/media/" + video["id"]) as response, open(target, "wb") as file:
            shutil.copyfileobj(response, file, 1024 * 1024)
            expected = int(response.headers["Content-Length"])
        if target.stat().st_size != expected:
            raise AnalysisError("Das Video wurde nicht vollständig übertragen.")

    def save(self, video, result):
        self.open("/api/analysis", {"id": video["id"], **result}).close()


def main(argv=None, transcribe=None):
    parser = argparse.ArgumentParser(description="Videos mit oMLX analysieren")
    parser.add_argument("clipfeed", nargs="?",
                        help="Adresse von Clipfeed, z. B. homelab (sonst wie beim letzten Mal)")
    parser.add_argument("--limit", type=int, help="höchstens so viele Videos")
    parser.add_argument("--force", action="store_true", help="auch bereits analysierte Videos")
    parser.add_argument("--model", help="Modell in oMLX, muss Bilder verstehen")
    parser.add_argument("--llm-url", help="Adresse von oMLX, sonst http://127.0.0.1:8000/v1")
    args = parser.parse_args(argv)

    config_file = BASE / "config.json"
    try:
        config = read_config(config_file)
    except SetupError as error:
        print("Fehler: %s" % error, file=sys.stderr)
        return 1
    url = address(args.clipfeed) if args.clipfeed else config.get("clipfeed")
    if not url:
        parser.error("Beim ersten Mal die Adresse von Clipfeed angeben, z. B. ./analyze.sh homelab")
    clipfeed = Clipfeed(url)
    llm = LLM(args.llm_url or config.get("llm_url"), args.model or config.get("model"),
              config.get("api_key"))
    transcribe = transcribe or Whisper()

    done = failed = 0
    try:
        videos = clipfeed.videos()
        if config.get("clipfeed") != url:
            save_json(config_file, {**config, "clipfeed": url})
        todo = [v for v in videos if args.force or not v["analysis"]]
        print("%d Videos, %d davon offen" % (len(videos), len(todo)))
        todo = todo[:args.limit]
        if not todo:
            return 0
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise SetupError("ffmpeg fehlt. Einrichten mit: ./setup.sh --ki")
        model = llm.pick_model()
        print("Modell: %s" % model, flush=True)
        for number, video in enumerate(todo, 1):
            name = " ".join(video["title"].split())[:60]
            print("[%d/%d] %s ... " % (number, len(todo), name), end="", flush=True)
            start = time.monotonic()
            try:
                with tempfile.TemporaryDirectory(prefix="clipfeed-") as tmp:
                    file = Path(tmp, "video")
                    clipfeed.fetch(video, file)
                    result = analyze(file, video["title"], model, llm, transcribe)
                clipfeed.save(video, result)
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
        if done or failed:
            print("%d analysiert, %d fehlgeschlagen" % (done, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
