import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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
        server.Handler.library = server.Library(
            root, self.likes, analyzer.Analyzer(base / "analysis.json"))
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

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
    def test_phone_round_trip(self):
        library = server.Handler.library
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=360x640", "-f", "lavfi",
                        "-i", "sine=d=2", str(library.root / "clip.mkv")], check=True)
        library.analyzer.transcribe = lambda path: "Hallo Welt"
        clip = lambda: next(v for v in json.loads(self.request("GET", "/api/videos")[1])["videos"]
                            if v["title"] == "clip")
        self.assertFalse(clip()["ready"])
        library.analyze(clip()["id"])
        for _ in range(100):
            if clip()["ready"]:
                break
            time.sleep(0.05)
        self.assertTrue(clip()["ready"])
        self.assertIsNone(clip()["analysis"])
        base = "/api/phone/" + clip()["id"]
        self.assertIn("Hallo Welt", self.request("GET", base + "/prompt")[1].decode())
        text = self.request("GET", base + "/prompt-ohne-bild")[1].decode()
        self.assertIn("nicht sehen", text)
        self.assertTrue(text.endswith("enthalten:\n"))
        self.assertEqual(self.request("GET", base + "/bild.jpg")[1][:2], b"\xff\xd8")
        send = lambda text, url=base: self.request("POST", url + "/ergebnis", json.dumps({"text": text}),
                                                   **{"Content-Type": "application/json"})[0].status
        self.assertEqual(send('Gern: {"summary": "Bunt.", "tags": ["Farbe"]}'), 200)
        self.assertEqual((clip()["analysis"]["summary"], clip()["analysis"]["tags"]), ("Bunt.", ["Farbe"]))
        self.assertEqual(clip()["analysis"]["transcript"], "Hallo Welt")
        self.assertEqual(send("Nur Text ohne JSON."), 200)
        self.assertEqual(clip()["analysis"]["summary"], "Nur Text ohne JSON.")
        self.assertEqual(send(""), 422)
        self.assertEqual(send(5), 400)
        self.assertEqual(send("x", "/api/phone/weg"), 404)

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


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
class AnalyzerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.video = self.base / "-a%d.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=320x568",
                        "-f", "lavfi", "-i", "sine=d=2", "file:%s" % self.video], check=True)
        FakeLLM.calls, FakeLLM.strict = [], False
        FakeLLM.models = ["Qwen3-8B-4bit", "Qwen3-VL-Embedding-2B", "Qwen3-VL-4B-Instruct-4bit"]
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = "http://127.0.0.1:%d/v1" % self.srv.server_port

    def analyzer(self, url=None, model=None, key="geheim"):
        return analyzer.Analyzer(self.base / "analysis.json", analyzer.LLM(url or self.url, model, key),
                                 lambda path: "Hallo Welt")

    def wait(self, a, count):
        for _ in range(200):
            status = a.status(0)
            if len(status["events"]) >= count and not status["waiting"]:
                return status["events"]
            time.sleep(0.05)
        self.fail("Zeitüberschreitung")

    def test_result_is_stored(self):
        a = self.analyzer()
        a.add([("k", self.video, "Titel")])
        event = self.wait(a, 1)[0]
        self.assertIsNone(event["error"])
        self.assertEqual(event["analysis"], {"summary": "Ein Testbild.", "tags": ["Test", "Farben"],
                                             "transcript": "Hallo Welt",
                                             "model": "Qwen3-VL-4B-Instruct-4bit"})
        path, data = FakeLLM.calls[-1]
        self.assertEqual(path, "/v1/chat/completions")
        *images, prompt = data["messages"][0]["content"]
        self.assertEqual(len({i["image_url"]["url"] for i in images}), analyzer.FRAMES)
        self.assertIn("Hallo Welt", prompt["text"])
        mtime = self.video.stat().st_mtime
        self.assertEqual(self.analyzer().get("k", mtime), event["analysis"])
        self.assertIsNone(self.analyzer().get("k", mtime + 1))

    def test_thumbnail_is_cached(self):
        thumbs = server.Thumbnails(self.base / "thumbs")
        data = thumbs.get("k", self.video)
        self.assertEqual(data[:2], b"\xff\xd8")
        with unittest.mock.patch.object(server, "thumbnail", side_effect=AssertionError):
            self.assertEqual(thumbs.get("k", self.video), data)
        bad = self.base / "bad.mp4"
        bad.write_text("kaputt")
        self.assertIsNone(thumbs.get("b", bad))

    def test_single_request_goes_first(self):
        a = self.analyzer()
        gate = threading.Event()
        a.analyze = lambda path, title: gate.wait(5) and None
        a.add([(k, self.video, "") for k in "abc"])
        a.add_first(("c", self.video, ""))
        gate.set()
        order = [e["id"] for e in self.wait(a, 3)]
        self.assertLess(order.index("c"), order.index("b"))
        self.assertEqual(sorted(order), ["a", "b", "c"])

    def test_bad_file_does_not_stop_queue(self):
        bad = self.base / "bad.mp4"
        bad.write_text("kaputt")
        a = self.analyzer()
        a.add([("x", bad, ""), ("weg", self.base / "weg.mp4", ""), ("k", self.video, "")])
        events = self.wait(a, 3)
        self.assertEqual([bool(e["error"]) for e in events], [True, True, False])

    def test_server_without_thinking_option(self):
        FakeLLM.strict = True
        a = self.analyzer()
        a.add([("k", self.video, "")])
        self.assertIsNone(self.wait(a, 1)[0]["error"])

    def test_setup_problems_stop_queue(self):
        for options, text in [({"url": "http://127.0.0.1:1/v1"}, "nicht erreichbar"),
                              ({"key": None}, "API-Key"), ({"model": "weg"}, "weg gibt es")]:
            a = self.analyzer(**options)
            a.add([(str(i), self.video, "") for i in range(5)])
            events = self.wait(a, 1)
            time.sleep(0.2)
            self.assertIn(text, events[0]["error"])
            self.assertEqual(len(a.status(0)["events"]), 1)


if __name__ == "__main__":
    unittest.main()
