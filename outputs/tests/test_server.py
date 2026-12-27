import http.client
import contextlib
import io
import json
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

    def test_analysis(self):
        clip = self.videos()["Reise"]
        good = {"id": clip["id"], "summary": "Am Meer.", "tags": ["Meer"], "transcript": None, "model": "m"}
        send = lambda data: self.request("POST", "/api/analysis", json.dumps(data),
                                         **{"Content-Type": "application/json"})[0].status
        for bad in [{**good, "tags": [1]}, {**good, "summary": " "}, {**good, "transcript": 5}, {"id": "x"}, [], 5]:
            self.assertEqual(send(bad), 400, bad)
        self.assertEqual(send({**good, "id": "weg"}), 404)
        # Nur ankündigen: Der Server lehnt sofort ab, das Senden bräche sonst manchmal ab.
        too_big = {"Content-Type": "application/json", "Content-Length": "1100000"}
        self.assertEqual(self.request("POST", "/api/analysis", **too_big)[0].status, 400)
        self.assertIsNone(self.videos()["Reise"]["analysis"])
        self.assertEqual(send(good), 200)
        expected = {"summary": "Am Meer.", "tags": ["Meer"], "transcript": None, "model": "m"}
        self.assertEqual(self.videos()["Reise"]["analysis"], expected)
        root = server.Handler.library.root
        server.Handler.library = server.Library(root, self.likes)  # Neustart
        (root / "Reise" / "Meer & Strand #1.MP4").rename(root / "Meer & Strand #1.MP4")
        self.assertEqual(self.videos()["videos"]["analysis"], expected)
        (root / "Meer & Strand #1.MP4").write_bytes(b"anderes Video")
        self.assertIsNone(self.videos()["videos"]["analysis"])

    def test_foreign_host_blocked(self):
        self.assertEqual(self.request("GET", "/api/videos", Host="evil.example")[0].status, 403)
        self.assertFalse(server.host_allowed("evil.example", {"nas.local"}))
        for host in ("NAS.local:8080", "homelab:8090", "192.168.1.5", "[::1]:80", "localhost"):
            self.assertTrue(server.host_allowed(host), host)
        for host in ("", "evil.example:8090", "local.evil.example"):
            self.assertFalse(server.host_allowed(host), host)
        self.assertTrue(server.host_allowed("clips.example.org", {"clips.example.org"}))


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


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
class AnalyzeTest(unittest.TestCase):
    NAMES = ["-a%d.mkv", "Küche/Omas 'beste' Pasta #1.mkv", "7344668169237318944.mkv"]

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sample = Path(cls.tmp.name, "sample.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=320x568",
                        "-f", "lavfi", "-i", "sine=d=2", str(cls.sample)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def serve(self, srv):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return "127.0.0.1:%d" % srv.server_port

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "videos"
        for name in self.NAMES + ["._7344668169237318944.mkv"]:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.sample, self.root / name)
        self.before = self.files()
        server.Handler.library = server.Library(self.root, self.base / "likes.json")
        self.clipfeed = self.serve(server.Server(("127.0.0.1", 0), server.Handler))
        for patch in (unittest.mock.patch.object(analyze, "BASE", self.base),
                      unittest.mock.patch.dict("os.environ", {"HOME": str(self.base)})):
            patch.start()
            self.addCleanup(patch.stop)
        FakeLLM.calls, FakeLLM.strict = [], False
        FakeLLM.models = ["Qwen3-8B-4bit", "Qwen3-VL-Embedding-2B", "Qwen3-VL-4B-Instruct-4bit"]
        self.llm = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM))
        self.configure()

    def files(self):
        return sorted(str(p) for p in self.root.rglob("*"))

    def configure(self, **changes):
        config = {"llm_url": "http://%s/v1" % self.llm, "api_key": "geheim", **changes}
        (self.base / "config.json").write_text(json.dumps(config))

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = analyze.main(list(args), lambda path: "Hallo Welt")
        return code, out.getvalue()

    def results(self):
        return [v["analysis"] for v in server.Handler.library.scan() if v["analysis"]]

    def test_full_run(self):
        code, out = self.run_it(self.clipfeed, "--limit", "1")
        self.assertEqual((code, len(self.results())), (0, 1), out)
        code, out = self.run_it()  # Adresse ist gemerkt
        self.assertEqual(code, 0, out)
        self.assertIn("3 Videos, 2 davon offen", out)
        self.assertEqual(self.results(), [{"summary": "Ein Testbild.", "tags": ["Test", "Farben"],
                                           "transcript": "Hallo Welt", "model": "Qwen3-VL-4B-Instruct-4bit"}] * 3)
        for _, data in FakeLLM.calls:
            self.assertEqual(len(data["messages"][0]["content"]), analyzer.FRAMES + 1)
        self.assertIn("3 Videos, 0 davon offen", self.run_it()[1])
        self.assertEqual(len(FakeLLM.calls), 3)
        self.assertEqual(self.files(), self.before)  # Videoordner unberührt
        self.assertIn("3 analysiert", self.run_it("--force")[1])

    def test_bad_video_does_not_stop(self):
        (self.root / "rename.sh.mp4").write_text("kaputt")
        FakeLLM.strict = True  # Server ohne Option zum Abschalten des Denkens
        code, out = self.run_it(self.clipfeed)
        self.assertEqual((code, len(self.results())), (1, 3), out)
        self.assertIn("3 analysiert, 1 fehlgeschlagen", out)

    def test_setup_problems_stop(self):
        for config, text in [({"llm_url": "http://127.0.0.1:1/v1"}, "oMLX ist unter"),
                             ({"api_key": None}, "API-Key"), ({"model": "weg"}, "weg gibt es")]:
            self.configure(**config)
            code, out = self.run_it(self.clipfeed)
            self.assertEqual(code, 1)
            self.assertIn(text, out)
        self.assertIn("Clipfeed ist unter http://127.0.0.1:1 nicht erreichbar", self.run_it("127.0.0.1:1")[1])
        self.assertIn("kein aktuelles Clipfeed", self.run_it(self.llm)[1])
        self.assertEqual(self.results(), [])

    def test_key_from_omlx(self):
        settings = self.base / ".omlx" / "settings.json"
        settings.parent.mkdir()
        for content, key, expected in [
                ('{"auth": {"api_key": "geheim"}}', None, "Modell: Qwen3-VL"),
                ('{"auth": {"api_key": "geheim"}}', "falsch", "Modell: Qwen3-VL"),
                ('{"auth": {"api_key": "geheim"}}', "„geheim“", "Modell: Qwen3-VL"),
                ('{"auth": {"api_key": "alt"}}', 12345, "lehnt den API-Key ab"),
                ("{kaputt", "falsch", "lehnt den API-Key ab"),
                ("[]", None, "verlangt einen API-Key")]:
            settings.write_text(content)
            self.configure(api_key=key)
            out = self.run_it(self.clipfeed, "--force", "--limit", "1")[1]
            self.assertIn(expected, out)
            self.assertNotIn("geheim", out)
        settings.write_text('{"auth": {"api_key": "geheim"}}')
        self.assertEqual(analyzer.LLM("http://192.168.1.9:8000/v1").keys, [])  # fremder Rechner

    def test_broken_config(self):
        for content, expected in [('{\n"clipfeed": "x"\n"api_key": "y"}', "Fehler in Zeile 3"),
                                  ('{}\n"api_key": "y"', "Fehler in Zeile 2"), ("[]", "{ }")]:
            (self.base / "config.json").write_text(content)
            code, out = self.run_it(self.clipfeed)
            self.assertEqual(code, 1)
            self.assertIn(expected, out)

    def test_address(self):
        for given, url in [("homelab", "http://homelab:8090"), ("192.168.1.5:9000", "http://192.168.1.5:9000"),
                           ("http://homelab:8090/", "http://homelab:8090"), ("https://a.de/x", "https://a.de"),
                           ("ich@homelab:/mnt/extssd/video", "http://homelab:8090")]:
            self.assertEqual(analyze.address(given), url)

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
