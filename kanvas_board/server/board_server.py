import errno
import json
import os
import re
import socketserver
import sys
import threading
import time
from http.server import ThreadingHTTPServer

from kanvas_board import text_files
from kanvas_board.server import request_handler, running_server, tailnet
from kanvas_board.board import board_files
from kanvas_board.activity import agent_events, orca_activity
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Local server for the browser board
# ---------------------------------------------------------------------------


MISSING_BOARD_GRACE = 2.0
EMPTY_SERVER_GRACE = 2.0


class BoardServer(ThreadingHTTPServer):
    """Serves every open board, each at /<name>/."""

    daemon_threads = True
    # On Windows SO_REUSEADDR lets two servers share a port.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, path=None, hosts=request_handler.LOCAL_NAMES, quiet=False, share=None, remember=None):
        """`hosts` are the names allowed in the Host header, or None for any. A server made with
        `share` serves the boards of that one and cannot open boards itself. With `remember`, a
        file path, the open boards and whether phones may connect are kept there for the next start."""
        # TCPServer.__init__ calls server_close when the port is busy, before the rest is set up.
        self.phone_listener = None
        self.recorder = None
        super().__init__(address, request_handler.BoardHandler)
        self.hosts = hosts
        self.quiet = quiet
        self.remember = remember
        self.main = share or self
        self.opens_boards = share is None
        self.phone = []  # base URLs of the Tailscale listener, by name and by address
        self.phone_lock = threading.Lock()
        self.boards = share.boards if share else {}  # name -> path, in the order the boards were opened
        self.orca = share.orca if share else orca_activity.OrcaReader()
        # A closed URL must never point at another file: old tabs can still read and replay writes to it.
        self.board_names = share.board_names if share else {}  # name -> original canonical path, including closed boards
        self.boards_lock = share.boards_lock if share else threading.RLock()
        self.missing_boards = {}  # name -> first time the file was absent
        self.stop_at = None
        self.stopping = False
        if path:
            self.add_board(path)

    @property
    def check_host(self):
        return self.hosts is not None

    def open_to_phone(self):
        """Serve the boards on this computer's Tailscale address too, on the same port; return the
        base URLs a phone can open."""
        with self.phone_lock:
            if self.phone:
                return self.phone
            ip, name, magic = tailnet.tailscale_self()
            names = tailnet.tailscale_names(ip, name)
            port = self.server_address[1]
            try:
                listener = BoardServer((ip, port), hosts=frozenset(names), quiet=self.quiet, share=self)
            except OSError as e:
                raise KanvasError(f"Could not listen on the Tailscale address {ip}:{port}: {e}")
            threading.Thread(target=listener.serve_forever, daemon=True).start()
            self.phone_listener = listener
            # `tailscale serve` passes these names on to this computer's own address.
            if self.hosts is not None:
                self.hosts = self.hosts | names
            self.phone_names = names
            self.phone = [f"http://{h}:{port}/" for h in ([name] if magic else []) + [ip]]
        self.save_state()
        return self.phone

    def open_to_phone_soon(self, tries=20, wait=15):
        """Open to phones in the background, retrying while Tailscale is still starting, as after a login."""
        def run():
            for i in range(tries):
                try:
                    urls = self.open_to_phone()
                except KanvasError as e:
                    if i == tries - 1:
                        print(f"Could not open Kanvas to your phone: {e}", file=sys.stderr, flush=True)
                    time.sleep(wait)
                    continue
                if not self.quiet:
                    print(f"[{time.strftime('%H:%M:%S')}] opened to phones on Tailscale: {'  or  '.join(urls)}", flush=True)
                return
        threading.Thread(target=run, daemon=True).start()

    def close_to_phone(self):
        with self.phone_lock:
            self._stop_phone()
            if self.hosts is not None:
                self.hosts = self.hosts - getattr(self, "phone_names", set()) | request_handler.LOCAL_NAMES
            self.phone = []
        self.save_state()

    def _stop_phone(self):
        if self.phone_listener:
            self.phone_listener.shutdown()
            self.phone_listener.server_close()
            self.phone_listener = None

    def record_events(self):
        self.recorder = agent_events.AgentRecorder(self)
        self.recorder.thread.start()

    def server_close(self):
        if self.recorder:
            self.recorder.stop()
        self._stop_phone()
        super().server_close()

    def server_bind(self):
        # HTTPServer.server_bind looks up the host's full name with socket.getfqdn,
        # which can take half a minute on macOS. Nothing here uses that name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def add_board(self, path, save=True):
        """Open the board at `path` and return its name. A board that is already open keeps its name."""
        path = os.path.abspath(path)
        with self.boards_lock:
            if self.stopping:
                raise KanvasError("Kanvas is stopping after its last board closed; run `kanvas serve` again")
            self.stop_at = None
            name = self._reserve_board_name(path)
            if name in self.boards:
                return name
            self.boards[name] = path
            if save:
                self.save_state()
        return name

    def _reserve_board_name(self, path):
        """Called under boards_lock. Keep the same URL when the original file is reopened."""
        identity = os.path.normcase(os.path.realpath(path))
        for name, known in self.board_names.items():
            if known == identity:
                return name
        base = name = board_files.board_name(path)
        n = 2
        while name in self.board_names or name == "api":
            name, n = f"{base}-{n}", n + 1
        self.board_names[name] = identity
        return name

    def remove_board(self, name):
        """Forget an open board without touching its file; stop after the last one closes."""
        with self.boards_lock:
            if name not in self.boards:
                return False
            del self.boards[name]
            self.missing_boards.pop(name, None)
            self.save_state()
            if not self.boards:
                # Let the DELETE response and other tabs' next poll arrive before exiting.
                self.stop_at = time.monotonic() + EMPTY_SERVER_GRACE
            return True

    def service_actions(self):
        """Notice deleted/moved boards even when no browser is polling."""
        if not self.opens_boards:
            return
        now = time.monotonic()
        with self.boards_lock:
            for name, path in list(self.boards.items()):
                try:
                    os.stat(path)
                except (FileNotFoundError, NotADirectoryError):
                    since = self.missing_boards.setdefault(name, now)
                    if now - since >= MISSING_BOARD_GRACE:
                        self.remove_board(name)
                        if not self.quiet:
                            print(f"Closed {name}: its board file is missing", flush=True)
                except OSError:
                    # Permission and temporary I/O errors do not mean the file was deleted.
                    self.missing_boards.pop(name, None)
                else:
                    self.missing_boards.pop(name, None)
            if self.stop_at is not None and now >= self.stop_at and not self.boards and not self.stopping:
                self.stopping = True
                if not self.quiet:
                    print("No boards remain open. Stopping Kanvas.", flush=True)
                # shutdown() must run outside the serve_forever thread.
                threading.Thread(target=self.shutdown, daemon=True).start()

    def save_state(self):
        if not self.remember:
            return
        with self.boards_lock:
            state = {"boards": list(self.boards.values()), "phone": bool(self.phone), "names": self.board_names}
            try:
                os.makedirs(os.path.dirname(self.remember), exist_ok=True)
                text_files.write_text_atomic(self.remember, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
            except OSError as e:
                print(f"Could not remember the open boards in {self.remember}: {e}", file=sys.stderr)

    def restore(self):
        """Open the boards remembered from the last run that are still boards; return whether phones could connect then."""
        try:
            state = json.loads(text_files.read_text_file(self.remember))
        except (OSError, ValueError):
            return False
        boards = state.get("boards") if isinstance(state, dict) else None
        names = state.get("names") if isinstance(state, dict) else None
        with self.boards_lock:
            for name, path in names.items() if isinstance(names, dict) else []:
                if (re.fullmatch(r"[\w.-]+", name) and name.strip("-.") and name != "api"
                        and isinstance(path, str) and os.path.isabs(path) and "\0" not in path):
                    self.board_names[name] = os.path.normcase(os.path.abspath(path))
            # Older state files have only the ordered paths. Reserve even missing boards' names,
            # so skipping one cannot move a later project into an old tab's URL after a restart.
            for path in boards if isinstance(boards, list) else []:
                if isinstance(path, str):
                    try:
                        self._reserve_board_name(path)
                    except (OSError, ValueError):
                        continue
        for path in boards if isinstance(boards, list) else []:
            try:
                if isinstance(path, str) and board_files.is_board_file(path):
                    board_files.load_board(path)
                    self.add_board(path, save=False)
            except (KanvasError, OSError, ValueError):
                continue
        self.save_state()
        return isinstance(state, dict) and state.get("phone") is True

    def board_path(self, name):
        with self.boards_lock:
            return self.boards.get(name)

    def board_list(self):
        with self.boards_lock:
            boards = list(self.boards.items())
        out = []
        for name, path in boards:
            try:
                title = board_files.load_board(path)["title"] or name
            except (KanvasError, OSError):
                title = name
            out.append({"name": name, "title": title, "path": path})
        return out


def start_server(path, host="127.0.0.1", port=running_server.DEFAULT_PORT, quiet=False, remember=None):
    """Serve the board at `path` (or none) on the first free port from `port` on. With `remember`,
    the boards open last time come back first, and `phone_wanted` says whether phones could connect."""
    hosts = request_handler.LOCAL_NAMES if host in ("127.0.0.1", "localhost") else None
    last_error = None
    for p in range(port, port + 20):
        try:
            server = BoardServer((host, p), None, hosts, quiet, remember=remember)
            server.phone_wanted = server.restore() if remember else False
            if path:
                server.add_board(path)
            return server
        except OSError as e:
            busy = (errno.EADDRINUSE, errno.EACCES, getattr(errno, "WSAEADDRINUSE", -1), getattr(errno, "WSAEACCES", -1))
            if e.errno not in busy:
                raise
            last_error = e
    raise KanvasError(f"No free port between {port} and {port + 19}: {last_error}")
