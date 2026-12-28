import ipaddress
import json
import os
import time
from html import escape
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, quote, unquote, urlparse

from kanvas_board import installation, release, text_files
from kanvas_board.server import engram_proxy, qr_codes
from kanvas_board.board import board_files, board_model, image_files
from kanvas_board.activity import git_changes, orca_activity
from kanvas_board.errors import KanvasError
from kanvas_board.activity.git_changes import GitError, Refused


MAX_UPLOAD = 20 * 1024 * 1024


def page(title, body):
    return ("<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{escape(title)}</title><style>:root {{ color-scheme: light dark; font: 15px/1.5 system-ui, sans-serif; }}"
            " body { max-width: 640px; margin: 56px auto; padding: 0 20px; } h1 { font-size: 22px; }"
            " a.board { display: block; margin: 8px 0; padding: 10px 14px; border: 1px solid #8885; border-radius: 9px; color: inherit; text-decoration: none; }"
            " a.board:hover { border-color: #6366f1; } small { display: block; opacity: .6; } code { font-size: 13px; }</style>"
            f"<body>{body}</body></html>").encode("utf-8")


LOCAL_NAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})


class BoardHandler(BaseHTTPRequestHandler):
    server_version = "Kanvas/" + release.VERSION

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None):
        self._skip_body()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        headers = dict(headers or {})
        self.send_header("Cache-Control", headers.pop("Cache-Control", "no-store"))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _error(self, code, message):
        self._send(code, json.dumps({"error": message}).encode("utf-8"))

    def _skip_body(self):
        """Reads a request body that the answer leaves unread. Closing the connection with the body unread makes
        Windows reset it, and the client can lose the answer."""
        if getattr(self, "_body_read", False):
            return
        self._body_read = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if 0 < length <= MAX_UPLOAD:
            self.rfile.read(length)

    def _redirect(self, location):
        self._send(302, headers={"Location": location})

    def _host_name(self):
        host = (self.headers.get("Host") or "").strip().lower()
        name = host.split("]")[0] + "]" if host.startswith("[") else host.rsplit(":", 1)[0]
        return name.rstrip(".")

    def _host_allowed(self):
        # Rejecting foreign Host headers blocks DNS-rebinding attacks from web pages.
        return not self.server.check_host or self._host_name() in self.server.hosts

    def _from_this_computer(self):
        """Whether the request comes from this computer by one of its local names, with no proxy between.
        Phones, other devices and `tailscale serve`, which passes requests on by this computer's Tailscale
        name and adds X-Forwarded headers, do not."""
        try:
            loopback = ipaddress.ip_address(self.client_address[0]).is_loopback
        except ValueError:
            return False
        forwarded = any(self.headers.get(h) for h in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host"))
        return loopback and not forwarded and self._host_name() in LOCAL_NAMES

    def _may_manage(self):
        """Whether the request may open boards and open or close Kanvas to phones, which stay with
        the computer: only the main server does that, and only for this computer."""
        return self.server.opens_boards and self._from_this_computer()

    def _board_list(self):
        """The open boards, with where each one lives for this computer only."""
        boards = self.server.board_list()
        if self._from_this_computer():
            return boards
        return [{"name": b["name"], "title": b["title"]} for b in boards]

    def _route(self):
        """The request path as a list of parts: "/a/b/" gives ["a", "b", ""]."""
        return unquote(urlparse(self.path).path).split("/")[1:]

    def _read_json(self):
        """The request body, or None after answering with an error."""
        # Requiring JSON forces a CORS preflight, so other sites cannot write.
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._error(415, "Expected application/json")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            return self._error(400, "Expected the length of the body in bytes in Content-Length")
        if length > MAX_UPLOAD:
            return self._error(413, "Too large")
        self._body_read = True
        try:
            return self.rfile.read(length).decode("utf-8")
        except UnicodeDecodeError:
            return self._error(400, "Expected UTF-8")

    def do_GET(self):
        if not self._host_allowed():
            return self._error(403, "Host not allowed")
        parts = self._route()
        if parts in ([""], ["index.html"]):
            boards = self._board_list()
            if len(boards) == 1:
                return self._redirect(f"/{quote(boards[0]['name'])}/")
            links = "".join(f'<a class="board" href="/{quote(b["name"])}/">{escape(b["title"])}'
                            + (f'<small>{escape(b["path"])}</small>' if "path" in b else "") + "</a>" for b in boards)
            body = (f"<h1>Kanvas</h1>{links}" if boards else "<h1>Kanvas</h1><p>No boards are open. Run <code>kanvas serve</code> in a project to open its board here.</p>")
            if boards:
                body += "<p><small>Run <code>kanvas serve</code> in a project to open its board here.</small></p>"
            return self._send(200, page("Kanvas", body), "text/html; charset=utf-8")
        if parts == ["api", "boards"]:
            info = {"kanvas": release.VERSION, "boards": self._board_list(), "manage": self._may_manage()}
            return self._send(200, json.dumps(info, ensure_ascii=False).encode("utf-8"))
        name, rest = parts[0], parts[1:]
        path = self.server.board_path(name)
        if path is None:
            if rest[:1] == ["api"]:
                return self._error(404, f"No board called {name} is open here; run `kanvas serve` in its project")
            body = (f"<h1>No board called {escape(name)} is open</h1><p>Run <code>kanvas serve</code> in its project, then reload this page."
                    ' If it was open here before, its project folder may have been moved or renamed.</p><p><a href="/">Open boards</a></p>')
            return self._send(404, page("Kanvas", body), "text/html; charset=utf-8")
        if not rest:
            return self._redirect(f"/{quote(name)}/")
        if rest == ["api", "phone"]:
            return self._phone(name)
        if rest[:2] == ["api", "memory"]:
            return self._memory(path, rest[2:])
        if rest in ([""], ["index.html"]):
            try:
                with open(installation.HTML_FILE, "rb") as f:
                    body = f.read()
            except OSError:
                return self._error(500, "kanvas.html is missing next to kanvas.py")
            return self._send(200, body, "text/html; charset=utf-8")
        if rest == ["api", "events"]:
            return self._events(path)
        if rest == ["api", "board"]:
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                return self._error(404, "Board file is missing")
            tag = board_files.etag_of(data)
            if self.headers.get("If-None-Match") == tag:
                return self._send(304, headers={"ETag": tag})
            return self._send(200, data, headers={"ETag": tag})
        if rest == ["api", "activity"]:
            return self._send(200, json.dumps(orca_activity.board_activity(path, self.server.orca)).encode("utf-8"))
        if rest in (["api", "changes"], ["api", "diff"]):
            return self._changes(path, rest[1])
        if len(rest) == 2 and rest[0] == image_files.FILES_DIR:
            return self._image(path, f"{image_files.FILES_DIR}/{rest[1]}")
        return self._error(404, "Not found")

    def _changes(self, board, kind):
        query = {key: values[0] for key, values in parse_qs(urlparse(self.path).query).items()}
        task, reader = query.get("task", ""), self.server.orca
        try:
            if kind == "changes":
                answer = git_changes.task_changes(board, task, reader)
            else:
                answer = git_changes.file_diff(board, task, query.get("worktree", ""), query.get("path", ""), reader)
        except Refused as e:
            return self._error(e.status, str(e))
        except GitError as e:
            return self._error(503, str(e))
        except OSError as e:
            return self._error(503, e.strerror or "The worktree could not be read")
        self._send(200, json.dumps(answer).encode("utf-8"))

    def _memory(self, board, parts):
        code, answer = engram_proxy.read_memory(os.path.dirname(board), parts, urlparse(self.path).query)
        self._send(code, json.dumps(answer).encode("utf-8"))

    def _image(self, board, ref):
        """An image of the board. Its name is a hash of its bytes, so it never changes and browsers keep it."""
        data = image_files.read_image(board, ref)
        if data is None:
            return self._error(404, "Not found")
        self._send(200, data, image_files.IMAGE_TYPES[ref.rsplit(".", 1)[1]], headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        })

    def _upload_image(self, board):
        """Keeps an image sent as the raw request body. An image type is not one a form can send, so the browser asks
        before another site sends one, and Kanvas does not allow it."""
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() not in image_files.IMAGE_TYPES.values():
            return self._error(415, "Expected a PNG, JPEG, GIF or WebP image")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0:
            return self._error(400, "Expected the length of the body in bytes in Content-Length")
        if length > image_files.MAX_IMAGE:
            return self._error(413, f"Images can be {image_files.MAX_IMAGE // (1024 * 1024)} MB at most")
        self._body_read = True
        data = self.rfile.read(length)
        try:
            ref = image_files.store_image(board, data)
        except KanvasError as e:
            return self._error(400, str(e))
        except OSError as e:
            return self._error(500, f"Cannot save the image: {e}")
        self._send(200, json.dumps({"path": ref}).encode("utf-8"))

    def _phone(self, name):
        """The board's addresses for phones on Tailscale, with a QR code of the first; none while closed to phones.
        `manage` says whether this request may open or close Kanvas to phones."""
        urls = [f"{base}{quote(name)}/" for base in self.server.main.phone]
        info = {"urls": urls, "qr": qr_codes.qr_svg(urls[0]) if urls else None, "manage": self._may_manage()}
        self._send(200, json.dumps(info).encode("utf-8"))

    def _events(self, board):
        try:
            after = int(parse_qs(urlparse(self.path).query).get("after", ["0"])[0])
        except ValueError:
            after = 0
        recorder = self.server.main.recorder
        info = recorder.log(board).after(after) if recorder else {"last": 0, "events": []}
        self._send(200, json.dumps(info).encode("utf-8"))

    def do_POST(self):
        """Opens another project's board here, for `kanvas serve` in that project, or opens the boards to phones."""
        if not self._host_allowed():
            return self._error(403, "Host not allowed")
        parts = self._route()
        if parts[1:] == ["api", "files"] and self.server.board_path(parts[0]) is not None:
            return self._upload_image(self.server.board_path(parts[0]))
        if parts[1:] == ["api", "phone"] and self.server.board_path(parts[0]) is not None:
            if not self._may_manage():
                return self._error(403, "Only the computer running Kanvas can open it to phones")
            if self._read_json() is None:
                return
            try:
                fresh = not self.server.phone
                urls = self.server.open_to_phone()
            except KanvasError as e:
                return self._error(503, str(e))
            if fresh and not self.server.quiet:
                print(f"[{time.strftime('%H:%M:%S')}] opened to phones on Tailscale: {'  or  '.join(urls)}", flush=True)
            return self._phone(parts[0])
        if parts != ["api", "boards"]:
            return self._error(404, "Not found")
        if not self._may_manage():
            return self._error(403, "Boards open only from the computer running Kanvas")
        text = self._read_json()
        if text is None:
            return
        try:
            path = json.loads(text).get("path")
            if not isinstance(path, str) or not os.path.isabs(path):
                raise KanvasError("Expected the board's absolute path")
            # A board always has its task list, so another JSON file is not taken for one.
            if not board_files.is_board_file(path):
                raise KanvasError(f"{path} is not a Kanvas board")
            board_files.load_board(path)
        except (KanvasError, ValueError, AttributeError, OSError) as e:
            return self._error(400, str(e))
        try:
            name = self.server.add_board(path)
        except KanvasError as e:
            return self._error(503, str(e))
        if not self.server.quiet:
            print(f"[{time.strftime('%H:%M:%S')}] opened {name}: {path}", flush=True)
        info = {"name": name, "url": f"/{quote(name)}/"}
        if self.server.phone:
            info["phone"] = [f"{base}{quote(name)}/" for base in self.server.phone]
        self._send(200, json.dumps(info, ensure_ascii=False).encode("utf-8"))

    def do_DELETE(self):
        """Close a board, or close Kanvas to phones again, from this computer only."""
        if not self._host_allowed():
            return self._error(403, "Host not allowed")
        parts = self._route()
        if len(parts) == 3 and parts[:2] == ["api", "boards"]:
            if not self._may_manage():
                return self._error(403, "Boards close only from the computer running Kanvas")
            if self._read_json() is None:
                return
            with self.server.boards_lock:
                if not self.server.remove_board(parts[2]):
                    return self._error(404, "That board is not open in Kanvas")
                info = {"boards": self._board_list(), "stopping": not self.server.boards}
            return self._send(200, json.dumps(info, ensure_ascii=False).encode("utf-8"))
        if parts[1:] != ["api", "phone"] or self.server.board_path(parts[0]) is None:
            return self._error(404, "Not found")
        if not self._may_manage():
            return self._error(403, "Only the computer running Kanvas can close it to phones")
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._error(415, "Expected application/json")
        if self.server.phone:
            self.server.close_to_phone()
            if not self.server.quiet:
                print(f"[{time.strftime('%H:%M:%S')}] closed to phones", flush=True)
        self._phone(parts[0])

    def do_PUT(self):
        if not self._host_allowed():
            return self._error(403, "Host not allowed")
        parts = self._route()
        path = self.server.board_path(parts[0]) if parts[1:] == ["api", "board"] else None
        if path is None:
            return self._error(404, "Not found")
        text = self._read_json()
        if text is None:
            return
        expected = self.headers.get("If-Match")
        if not expected:
            return self._error(428, "Expected If-Match with the ETag of the board this changes; load the board first")
        try:
            board = board_files.parse_board(text)
            # parse_board fills in a missing task list, which would empty the board.
            if "tasks" not in json.loads(text):
                raise KanvasError("Expected a board with its task list")
        except KanvasError as e:
            return self._error(400, str(e))
        errors = board_model.structural_errors(board)
        if errors:
            return self._error(400, "; ".join(errors))
        data = board_files.dumps(board).encode("utf-8")
        try:
            with board_files.locked(path):
                with open(path, "rb") as f:
                    current = f.read()
                current_tag = board_files.etag_of(current)
                if expected != current_tag:
                    return self._send(409, current, headers={"ETag": current_tag})
                if data != current:
                    text_files.write_text_atomic(path, data.decode("utf-8"))
                    if not self.server.quiet:
                        print(f"[{time.strftime('%H:%M:%S')}] saved {parts[0]} from the browser", flush=True)
        except (KanvasError, OSError) as e:
            # The reason names the board's folder or its lock file.
            return self._error(503, str(e) if self._from_this_computer() else "The computer running Kanvas could not save the board")
        self._send(200, data, headers={"ETag": board_files.etag_of(data)})
