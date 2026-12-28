import json
import os
import socket
import urllib.error
import urllib.request
from urllib.parse import quote

from kanvas_board.commands import command_helpers
from kanvas_board.board import board_files
from kanvas_board.errors import KanvasError


DEFAULT_PORT = 8765
# Proxy settings must not send requests for this computer elsewhere.
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def port_free(host, port):
    with socket.socket() as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def find_running(port, host="127.0.0.1"):
    """Return (url, version) of a Kanvas already serving boards on one of the ports `serve` tries, or None."""
    for p in range(port, port + 20):
        # A Kanvas may hold a later port after the ones below it were freed. Only taken ports are
        # probed, since connecting to a closed port takes seconds on Windows.
        if port_free(host, p):
            continue
        try:
            with LOCAL.open(f"http://{host}:{p}/api/boards", timeout=1) as r:
                info = json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(info, dict) and isinstance(info.get("kanvas"), str):
            return f"http://{host}:{p}/", info["kanvas"]
    return None


def join_running(url, path):
    """Open the board at `path` in the Kanvas running at `url`; return the board's URL there,
    and its URLs for phones on Tailscale (empty without Tailscale)."""
    body = json.dumps({"path": os.path.abspath(path)}).encode("utf-8")
    req = urllib.request.Request(url + "api/boards", body, {"Content-Type": "application/json"}, method="POST")
    try:
        with LOCAL.open(req, timeout=5) as r:
            info = json.loads(r.read().decode("utf-8"))
            return url + info["url"].lstrip("/"), info.get("phone") or []
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read().decode("utf-8"))["error"]
        except (ValueError, KeyError, OSError):
            message = str(e)
        raise KanvasError(f"The Kanvas running at {url} did not open the board: {message}")
    except (OSError, ValueError, KeyError) as e:
        raise KanvasError(f"The Kanvas running at {url} did not answer: {e}")


def cmd_close(args):
    path = command_helpers.board_path(args, must_exist=False)
    running = find_running(args.port)
    if not running:
        print("Kanvas is not running; the board is not open.")
        return
    url, _ = running
    try:
        with LOCAL.open(url + "api/boards", timeout=5) as r:
            boards = json.loads(r.read().decode("utf-8"))["boards"]
        found = next((b for b in boards if isinstance(b.get("path"), str) and board_files.same_file(b["path"], path)), None)
        if not found:
            print(f"{path} is not open in Kanvas.")
            return
        req = urllib.request.Request(url + "api/boards/" + quote(found["name"], safe=""), b"{}",
                                     {"Content-Type": "application/json"}, method="DELETE")
        with LOCAL.open(req, timeout=5) as r:
            info = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise KanvasError(f"Kanvas could not close the board (HTTP {e.code}); check that the server is up to date")
    except (OSError, ValueError, KeyError) as e:
        raise KanvasError(f"The Kanvas running at {url} did not answer: {e}")
    print(f"Closed {found['name']}. Its board file was kept.")
    if info.get("stopping"):
        print("That was the last board. Kanvas is stopping.")


def ask_running(url):
    try:
        with LOCAL.open(url, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError) as e:
        raise KanvasError(f"Kanvas did not answer at {url}: {e}")


def running_boards(url):
    return ask_running(url + "api/boards")["boards"]


def tailscale_links(url, name):
    return ask_running(f"{url}{quote(name)}/api/phone")["urls"]
