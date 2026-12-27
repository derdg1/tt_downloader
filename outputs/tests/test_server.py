import http.client
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analyze
import analyzer
import server


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        root = base / "videos"
        (root / "Reise").mkdir(parents=True)
        (root / "Reise" / "Meer & Strand #1.MP4").write_bytes(b"0123456789")
        (root / "a.webm").write_bytes(b"")
        (root / "a.info.json").write_text('{"title": "Titel", "uploader": "anna"}')
        (root / "notiz.txt").write_text("geheim")
        self.likes = base / "likes.json"
        server.Handler.library = server.Library(root, self.likes)
        self.srv = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def request(self, method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def videos(self):
        return {v["author"]: v for v in json.loads(self.request("GET", "/api/videos")[1])["videos"]}

    def test_scan(self):
        videos = self.videos()
        self.assertEqual(set(videos), {"Reise", "anna"})
        self.assertEqual(videos["anna"]["title"], "Titel")
        self.assertEqual(videos["Reise"]["title"], "Meer & Strand #1")

    def test_ranges(self):
        url = "/media/" + self.videos()["Reise"]["id"]
        for header, status, body in [
            (None, 200, b"0123456789"), ("bytes=2-4", 206, b"234"), ("bytes=7-", 206, b"789"),
            ("bytes=-3", 206, b"789"), ("bytes=5-99", 206, b"56789"), ("bytes=10-", 416, b""),
        ]:
            response, data = self.request("GET", url, **({"Range": header} if header else {}))
            self.assertEqual((response.status, data), (status, body), header)

    def test_only_indexed_files(self):
        for path in ["/media/../notiz.txt", "/media/notiz.txt", "/../server.py", "/server.py"]:
            self.assertEqual(self.request("GET", path)[0].status, 404)

    def test_empty_file(self):
        response, data = self.request("GET", "/media/" + self.videos()["anna"]["id"])
        self.assertEqual((response.status, data), (200, b""))

    def test_like_persists(self):
        key = self.videos()["anna"]["id"]
        body = json.dumps({"id": key, "liked": True})
        self.assertEqual(self.request("POST", "/api/like", body)[0].status, 400)
        self.assertFalse(self.videos()["anna"]["liked"])
        ok = self.request("POST", "/api/like", body, **{"Content-Type": "application/json"})[0]
        self.assertEqual(ok.status, 200)
        self.assertTrue(self.videos()["anna"]["liked"])
        self.assertEqual(json.loads(self.likes.read_text()), [key])

    def test_analysis_next_to_video(self):
        video = server.Handler.library.root / "Reise" / "Meer & Strand #1.MP4"
        file = video.with_name(video.name + analyzer.SUFFIX)
        good = {"summary": "Am Meer.", "tags": ["Meer"], "transcript": None, "model": "m", "size": 10}
        self.assertIsNone(self.videos()["Reise"]["analysis"])
        file.write_text(json.dumps(good))
        self.assertEqual(self.videos()["Reise"]["analysis"],
                         {"summary": "Am Meer.", "tags": ["Meer"], "transcript": None, "model": "m"})
        for number, bad in enumerate([{**good, "size": 11}, {**good, "tags": [1]}, {**good, "summary": ""}, [], 5]):
            file.write_text(json.dumps(bad))
            os.utime(file, (number, number))
            self.assertIsNone(self.videos()["Reise"]["analysis"], bad)
        file.write_text("{kaputt")
        self.assertIsNone(self.videos()["Reise"]["analysis"])

    def test_foreign_host_blocked(self):
        self.assertEqual(self.request("GET", "/api/videos", Host="evil.example")[0].status, 403)
        self.assertFalse(server.host_allowed("evil.example", {"nas.local"}))
        self.assertTrue(server.host_allowed("NAS.local:8080", {"nas.local"}))


class FakeLLM(BaseHTTPRequestHandler):
    """Verhält sich wie ein OpenAI-kompatibler Server mit API-Key."""
    calls, models, strict = [], [], False

    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer geheim":
            return self.reply({}, 401)
        self.reply({"data": [{"id": m} for m in self.models]})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.strict and "chat_template_kwargs" in data:
            return self.reply({"detail": "unbekannt"}, 422)
        self.calls.append((self.path, data))
        content = '<think>{hm}</think>```json\n{"summary": " Ein Testbild. ", "tags": ["#Test", "Test", "Farben"]}\n```'
        self.reply({"choices": [{"message": {"content": content}}]})


FAKE_SSH = """#!/bin/sh
# Führt den Befehl lokal aus, so wie sshd ihn der Shell übergibt
[ -n "$FAKE_SSH_DOWN" ] && { echo "Connection refused" >&2; exit 255; }
for last; do :; done
case " $* " in *" -O exit "*|*" -N "*) exit 0;; esac
exec sh -c "$last"
"""


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
class AnalyzeTest(unittest.TestCase):
    NAMES = ["einfach.mp4.mkv", "-a%d.mkv", "Küche & Co/Omas 'beste' \"Pasta\" $HOME.mkv", "Zeile\numbruch.mkv"]

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sample = Path(cls.tmp.name, "sample.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=320x568",
                        "-f", "lavfi", "-i", "sine=d=2", str(cls.sample)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "Videos am NUC"
        for name in self.NAMES + [".versteckt/x.mkv"]:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.sample, self.root / name)
        (self.root / "einfach.mp4.info.json").write_text('{"title": "Titel aus yt-dlp"}')
        ssh = self.base / "bin" / "ssh"
        ssh.parent.mkdir()
        ssh.write_text(FAKE_SSH)
        ssh.chmod(0o755)
        env = {"PATH": "%s:%s" % (ssh.parent, os.environ["PATH"])}
        for patch in (unittest.mock.patch.dict(os.environ, env),
                      unittest.mock.patch.object(analyze, "BASE", self.base)):
            patch.start()
            self.addCleanup(patch.stop)
        FakeLLM.calls, FakeLLM.strict = [], False
        FakeLLM.models = ["Qwen3-8B-4bit", "Qwen3-VL-Embedding-2B", "Qwen3-VL-4B-Instruct-4bit"]
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.configure()

    def configure(self, **changes):
        config = {"llm_url": "http://127.0.0.1:%d/v1" % self.srv.server_port, "api_key": "geheim", **changes}
        (self.base / "config.json").write_text(json.dumps(config))

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = analyze.main(list(args), lambda path: "Hallo Welt")
        return code, out.getvalue()

    def results(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*" + analyzer.SUFFIX))

    def check_full_run(self, target):
        code, out = self.run_it(target, "--limit", "1")
        self.assertEqual((code, len(self.results())), (0, 1), out)
        code, out = self.run_it()  # Ordner ist gemerkt
        self.assertEqual(code, 0, out)
        self.assertIn("4 Videos, 3 davon offen", out)
        self.assertEqual(self.results(), sorted(n + analyzer.SUFFIX for n in self.NAMES))
        self.assertFalse(list(self.root.rglob("*.tmp")))
        videos = server.Library(self.root, self.base / "likes.json").scan()
        self.assertEqual([v["analysis"] for v in videos], [{
            "summary": "Ein Testbild.", "tags": ["Test", "Farben"], "transcript": "Hallo Welt",
            "model": "Qwen3-VL-4B-Instruct-4bit"}] * 4)
        prompts = [data["messages"][0]["content"] for _, data in FakeLLM.calls]
        self.assertEqual({len(p) for p in prompts}, {analyzer.FRAMES + 1})
        self.assertTrue(any("Titel aus yt-dlp" in p[-1]["text"] for p in prompts))
        code, out = self.run_it()
        self.assertIn("4 Videos, 0 davon offen", out)
        self.assertEqual(len(FakeLLM.calls), 4)

    def test_local(self):
        self.check_full_run(str(self.root))

    def test_ssh(self):
        self.check_full_run("ich@nuc:%s" % self.root)

    def test_changed_video_is_open_again(self):
        self.run_it("nuc:%s" % self.root)
        with open(self.root / "-a%d.mkv", "ab") as file:
            file.write(b"\0")
        self.assertIn("4 Videos, 1 davon offen", self.run_it()[1])

    def test_bad_video_does_not_stop(self):
        (self.root / "!kaputt.mp4").write_text("kaputt")
        FakeLLM.strict = True  # Server ohne Option zum Abschalten des Denkens
        code, out = self.run_it("nuc:%s" % self.root)
        self.assertEqual((code, len(self.results())), (1, 4), out)
        self.assertIn("4 analysiert, 1 fehlgeschlagen", out)

    def test_setup_problems_stop(self):
        target = "nuc:%s" % self.root
        for config, text in [({"llm_url": "http://127.0.0.1:1/v1"}, "nicht erreichbar"),
                             ({"api_key": None}, "API-Key"), ({"model": "weg"}, "weg gibt es")]:
            self.configure(**config)
            code, out = self.run_it(target)
            self.assertEqual(code, 1)
            self.assertIn(text, out)
        self.assertIn("nicht nutzbar", self.run_it("nuc:/gibt/es/nicht")[1])
        self.assertIn("nicht gefunden", self.run_it("/gibt/es/nicht")[1])
        with unittest.mock.patch.dict(os.environ, {"FAKE_SSH_DOWN": "1"}):
            self.assertIn("SSH-Verbindung zu nuc fehlgeschlagen: Connection refused", self.run_it(target)[1])
        self.assertEqual(self.results(), [])

    def test_incomplete_transfer_keeps_nothing(self):
        source = analyze.SshSource("nuc", str(self.root))
        self.addCleanup(source.close)
        run = source.run
        source.run = lambda command, stdin=b"", **more: run(command, stdin[:-1], **more)
        with self.assertRaises(analyzer.SetupError):
            source.write("x.mkv" + analyzer.SUFFIX, b"{}")
        self.assertEqual(self.results(), [])

    def test_thumbnail_is_cached(self):
        thumbs = server.Thumbnails(self.base / "thumbs")
        data = thumbs.get("k", self.sample)
        self.assertEqual(data[:2], b"\xff\xd8")
        with unittest.mock.patch.object(server, "thumbnail", side_effect=AssertionError):
            self.assertEqual(thumbs.get("k", self.sample), data)
        bad = self.base / "bad.mp4"
        bad.write_text("kaputt")
        self.assertIsNone(thumbs.get("b", bad))


if __name__ == "__main__":
    unittest.main()
