import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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

    def test_foreign_host_blocked(self):
        self.assertEqual(self.request("GET", "/api/videos", Host="evil.example")[0].status, 403)


if __name__ == "__main__":
    unittest.main()
