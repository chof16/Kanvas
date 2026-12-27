import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def memory(number, title, content, project="demo", kind="decision", created="2026-01-05 10:00:00", topic=None):
    return {"id": number, "title": title, "content": content, "project": project, "type": kind,
            "scope": "project", "topic_key": topic, "created_at": created}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def answer(self, status, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except ConnectionError:
            pass

    def do_GET(self):
        daemon = self.server.daemon
        url = urlparse(self.path)
        query = {name: values[-1] for name, values in parse_qs(url.query).items()}
        daemon.requests.append((url.path, query))
        if daemon.delay:
            time.sleep(daemon.delay)
        if url.path in daemon.raw:
            return self.answer(*daemon.raw[url.path])
        if url.path == "/project/current":
            return self.answer(200, {"project": daemon.project, "cwd": query.get("cwd")})
        one = re.fullmatch(r"/observations/(\d+)", url.path)
        if one:
            found = [m for m in daemon.memories if m["id"] == int(one.group(1))]
            return self.answer(200, found[0]) if found else self.answer(404, {"error": "observation not found"})
        mine = [m for m in daemon.memories if m["project"] == query.get("project")]
        if not mine:
            return self.answer(404, {"code": "unknown_project", "error": "project not found"})
        mine.sort(key=lambda m: m["created_at"], reverse=True)
        if url.path == "/observations/recent":
            return self.answer(200, mine)
        if url.path == "/search":
            if not query.get("q"):
                return self.answer(400, {"error": "q parameter is required"})
            words = re.findall(r"\w+", query["q"].lower())
            return self.answer(200, [m for m in mine if query.get("type") in (None, m["type"])
                                     and all(word in (m["title"] + " " + m["content"]).lower() for word in words)])
        if url.path == "/timeline":
            focus = [m for m in mine if str(m["id"]) == query.get("observation_id")]
            if not focus:
                return self.answer(404, {"error": "observation not found in resolved project"})
            return self.answer(200, {"focus": focus[0], "before": daemon.memories, "after": None, "total_in_range": 2})
        if url.path == "/stats":
            return self.answer(200, {"total_observations": len(mine), "projects": [query["project"]]})
        return self.answer(404, {"error": "no such endpoint"})

    def do_POST(self):
        self.server.daemon.requests.append((self.path, {}))
        self.answer(201, {})

    do_PUT = do_DELETE = do_PATCH = do_POST


class FakeEngram:
    def __init__(self, memories=(), project="demo"):
        self.memories = list(memories)
        self.project = project
        self.requests = []
        self.raw = {}
        self.delay = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.daemon = self
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.stopped = False

    def stop(self):
        if not self.stopped:
            self.stopped = True
            self.server.shutdown()
            self.server.server_close()
