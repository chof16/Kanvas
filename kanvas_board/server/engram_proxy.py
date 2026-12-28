import http.client
import json
import os
import re
import socket
import urllib.error
from urllib.parse import parse_qs, urlencode, urlparse

from kanvas_board.server import running_server


ENGRAM_URL = "http://127.0.0.1:7437"
ENGRAM_TIMEOUT = 5.0
ENGRAM_MAX_ANSWER = 16 * 1024 * 1024
ENGRAM_ID_RE = re.compile(r"[0-9]{1,18}")


class EngramUnavailable(Exception):
    pass


def engram_read(parts):
    if parts == ["observations", "recent"]:
        return "/observations/recent", ("limit",)
    if parts == ["search"]:
        return "/search", ("q", "type", "limit")
    if parts == ["timeline"]:
        return "/timeline", ("observation_id", "before", "after")
    if parts == ["stats"]:
        return "/stats", ()
    if len(parts) == 2 and parts[0] == "observations" and ENGRAM_ID_RE.fullmatch(parts[1]):
        return f"/observations/{parts[1]}", ()
    return None


def engram_get(path, query):
    base = (os.environ.get("KANVAS_ENGRAM_URL") or ENGRAM_URL).rstrip("/")
    slow = f"Engram at {base} did not answer in time"
    down = f"Engram is not running at {base}"
    try:
        if urlparse(base).scheme not in ("http", "https"):
            raise EngramUnavailable(f"KANVAS_ENGRAM_URL is not an http address: {base}")
        try:
            with running_server.LOCAL.open(f"{base}{path}?{urlencode(query)}", timeout=ENGRAM_TIMEOUT) as r:
                status, data = r.status, r.read(ENGRAM_MAX_ANSWER)
        except urllib.error.HTTPError as e:
            with e:
                status, data = e.code, e.read(ENGRAM_MAX_ANSWER)
    except socket.timeout:
        raise EngramUnavailable(slow)
    except urllib.error.URLError as e:
        raise EngramUnavailable(slow if isinstance(e.reason, socket.timeout) else down)
    except (OSError, ValueError, http.client.HTTPException):
        raise EngramUnavailable(down)
    if status >= 500:
        raise EngramUnavailable(f"Engram at {base} failed with error {status}")
    try:
        return status, json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise EngramUnavailable(f"Engram at {base} answered with invalid JSON")


def engram_project(folder):
    status, answer = engram_get("/project/current", {"cwd": folder})
    project = answer.get("project") if status == 200 and isinstance(answer, dict) else None
    if not isinstance(project, str) or not project:
        raise EngramUnavailable("Engram cannot tell which project this board's folder belongs to")
    return project


def of_project(memories, project):
    if not isinstance(memories, (list, type(None))):
        raise EngramUnavailable("Engram answered with something other than a list of memories")
    return [m for m in memories or [] if isinstance(m, dict) and m.get("project") == project]


def only_project(path, data, project):
    if path in ("/observations/recent", "/search"):
        return of_project(data, project)
    if path == "/stats":
        return data
    memory = data.get("focus") if path == "/timeline" and isinstance(data, dict) else data
    if not of_project([memory], project):
        return None
    if path == "/timeline":
        return dict(data, before=of_project(data.get("before"), project), after=of_project(data.get("after"), project))
    return data


def nothing_remembered(path):
    if path in ("/observations/recent", "/search"):
        return []
    if path == "/stats":
        return {"total_sessions": 0, "total_observations": 0, "total_prompts": 0, "projects": []}
    return None


def read_memory(folder, parts, query_string):
    read = engram_read(parts)
    if read is None:
        return 404, {"error": "Not found"}
    path, allowed = read
    given = parse_qs(query_string)
    query = {name: given[name][-1] for name in allowed if name in given}
    try:
        project = engram_project(folder)
        status, data = engram_get(path, dict(query, project=project))
        error = data.get("error") if isinstance(data, dict) else None
        if status == 404 and isinstance(data, dict) and data.get("code") == "unknown_project":
            data = nothing_remembered(path)
        elif status != 200:
            return status, {"available": True, "error": str(error or f"Engram answered with error {status}")}
        else:
            data = only_project(path, data, project)
    except EngramUnavailable as e:
        return 200, {"available": False, "reason": str(e)}
    if data is None:
        return 404, {"available": True, "error": "No such memory in this project"}
    return 200, {"available": True, "project": project, "data": data}
