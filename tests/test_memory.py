import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from kanvas_board.server import board_server, engram_proxy, running_server  # noqa: E402
from fake_engram import FakeEngram, memory  # noqa: E402

MINE = memory(1, "Pull requests (TR-02)", "TR-02 opens them")
EARLIER = memory(2, "Skills are global", "one copy", kind="config", created="2026-01-04 09:00:00")
THEIRS = memory(3, "Another project's secret", "TR-02 elsewhere", project="other")
READS = ("observations/recent", "search?q=TR-02", "observations/1", "timeline?observation_id=1", "stats")


class MemoryServerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp(prefix="kanvas-memory-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.folder = os.path.join(folder, "demo")
        os.mkdir(self.folder)
        path = os.path.join(self.folder, "kanvas.json")
        shutil.copyfile(os.path.join(ROOT, "examples", "sample.json"), path)
        self.engram = FakeEngram([MINE, EARLIER, THEIRS])
        self.addCleanup(self.engram.stop)
        environment = mock.patch.dict(os.environ, KANVAS_ENGRAM_URL=self.engram.url)
        environment.start()
        self.addCleanup(environment.stop)
        server = board_server.start_server(path, "127.0.0.1", 0, quiet=True)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{server.server_address[1]}/demo/api/memory/"

    def request(self, read, method="GET", headers=None):
        request = urllib.request.Request(self.base + read, method=method, headers=headers or {},
                                         data=b"{}" if method in ("POST", "PUT", "DELETE", "PATCH") else None)
        try:
            with running_server.LOCAL.open(request, timeout=10) as answer:
                status, body = answer.status, answer.read()
        except urllib.error.HTTPError as e:
            with e:
                status, body = e.code, e.read()
        try:
            return status, json.loads(body.decode("utf-8"))
        except ValueError:
            return status, None

    def data_of(self, read):
        status, answer = self.request(read)
        self.assertEqual((status, answer["available"], answer["project"]), (200, True, "demo"), answer)
        return answer["data"]

    def asked(self):
        return [(path, query) for path, query in self.engram.requests if path != "/project/current"]

    def test_t1_each_read_passes_the_project_and_returns_the_answer(self):
        self.assertEqual(self.data_of("observations/recent?limit=5"), [MINE, EARLIER])
        self.assertEqual(self.data_of("search?q=TR-02&type=decision&limit=7"), [MINE])
        self.assertEqual(self.data_of("observations/1"), MINE)
        timeline = self.data_of("timeline?observation_id=1&before=2&after=3")
        self.assertEqual((timeline["focus"], timeline["total_in_range"]), (MINE, 2))
        self.assertEqual(self.data_of("stats"), {"total_observations": 2, "projects": ["demo"]})
        self.assertEqual(self.asked(), [
            ("/observations/recent", {"limit": "5", "project": "demo"}),
            ("/search", {"q": "TR-02", "type": "decision", "limit": "7", "project": "demo"}),
            ("/observations/1", {"project": "demo"}),
            ("/timeline", {"observation_id": "1", "before": "2", "after": "3", "project": "demo"}),
            ("/stats", {"project": "demo"})])
        folders = {query["cwd"] for path, query in self.engram.requests if path == "/project/current"}
        self.assertEqual(folders, {self.folder})

    def test_t1_a_project_with_no_memories_is_empty_and_a_missing_one_is_not_found(self):
        self.engram.project = "brand-new"
        self.assertEqual(self.request("observations/recent")[1]["data"], [])
        self.assertEqual(self.request("search?q=x")[1]["data"], [])
        self.assertEqual(self.request("stats")[1]["data"]["total_observations"], 0)
        self.assertEqual(self.request("observations/999")[0], 404)
        status, answer = self.request("timeline?observation_id=1")
        self.assertEqual((status, answer["available"]), (404, True))

    def test_t2_other_paths_are_refused_without_reaching_the_daemon(self):
        for read in ("", "observations", "observations/", "observations/abc", "observations/1/", "observations/1/delete",
                     "search/", "sessions", "stats/all", "export", "project/current", "observations/recent/..",
                     "..%2Fsessions", "observations/%D9%A1", "observations/1%0A", "prompts/recent"):
            self.assertEqual(self.request(read)[0], 404, read)
        self.assertEqual(self.engram.requests, [])

    def test_t2_other_methods_are_refused_without_reaching_the_daemon(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
            for read in READS:
                status, _ = self.request(read, method, {"Content-Type": "application/json"})
                self.assertGreaterEqual(status, 400, (method, read))
        self.assertEqual(self.engram.requests, [])

    def test_t3_a_memory_of_another_project_is_refused(self):
        for read in ("observations/3", "timeline?observation_id=3"):
            status, answer = self.request(read)
            self.assertEqual(status, 404, read)
            self.assertNotIn("secret", json.dumps(answer))
        self.assertNotIn("secret", json.dumps(self.data_of("timeline?observation_id=1")))
        leaked = (200, [MINE, THEIRS])
        self.engram.raw.update({"/observations/recent": leaked, "/search": leaked})
        self.assertEqual(self.data_of("observations/recent"), [MINE])
        self.assertEqual(self.data_of("search?q=TR-02"), [MINE])

    def test_t3_a_foreign_host_header_is_refused(self):
        self.assertEqual(self.request("observations/recent", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.engram.requests, [])

    def test_t4_a_query_cannot_replace_the_project_or_change_the_path(self):
        self.data_of("observations/recent?project=other&all_projects=true&scope=personal&cwd=/elsewhere")
        self.data_of("search?q=a%26project%3Dother%23%2F..%2Fsessions&project=other&limit=2%26project%3Dother")
        self.data_of("observations/1?project=other")
        self.data_of("search?q=x&%70roject=other")
        for path, query in self.asked():
            self.assertIn(path, ("/observations/recent", "/search", "/observations/1"))
            self.assertEqual(query["project"], "demo")
            self.assertFalse({"all_projects", "scope", "cwd"} & set(query))
        self.assertEqual(self.asked()[1][1]["q"], "a&project=other#/../sessions")
        self.assertEqual(self.asked()[1][1]["limit"], "2&project=other")

    def unavailable(self, read="observations/recent"):
        status, answer = self.request(read)
        self.assertEqual((status, answer["available"]), (200, False), answer)
        self.assertNotIn("data", answer)
        return answer["reason"]

    def test_t5_a_daemon_that_is_down_gives_a_reason(self):
        self.engram.stop()
        for read in READS:
            self.assertEqual(self.unavailable(read), f"Engram is not running at {self.engram.url}")

    def test_t5_a_slow_daemon_gives_a_reason(self):
        self.engram.delay = 1
        with mock.patch.object(engram_proxy, "ENGRAM_TIMEOUT", 0.2):
            self.assertEqual(self.unavailable(), f"Engram at {self.engram.url} did not answer in time")

    def test_t5_a_daemon_that_answers_badly_gives_a_reason(self):
        for path, status, body, reason in (
                ("/project/current", 200, b"<html>nope", "invalid JSON"),
                ("/project/current", 200, b'{"project": ""}', "cannot tell which project"),
                ("/project/current", 200, b"[]", "cannot tell which project"),
                ("/observations/recent", 200, b"{not json", "invalid JSON"),
                ("/observations/recent", 200, b"\xff\xfe", "invalid JSON"),
                ("/observations/recent", 200, b'{"a": 1}', "other than a list"),
                ("/observations/recent", 500, b'{"error": "boom"}', "failed with error 500")):
            self.engram.raw = {path: (status, body)}
            self.assertIn(reason, self.unavailable(), body)

    def test_t5_an_address_that_is_not_http_gives_a_reason(self):
        for address in ("file:///etc", "127.0.0.1:7437", "http://[", "http://127.0.0.1:notaport"):
            with mock.patch.dict(os.environ, KANVAS_ENGRAM_URL=address):
                self.unavailable()


if __name__ == "__main__":
    unittest.main()
