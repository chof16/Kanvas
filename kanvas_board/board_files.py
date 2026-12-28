import hashlib
import json
import os
import re
import time
from contextlib import contextmanager

from kanvas_board import installation, text_files
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Board file: discovery, parsing, canonical serialization, safe writes
# ---------------------------------------------------------------------------


FORMAT = 1
BOARD_FILE = "kanvas.json"
# Keys added after the first release go last: older versions write the keys they do not know after the ones they
# know, so they write the same file.
TASK_KEYS = ("id", "title", "state", "group", "deps", "yolo", "at", "by", "desc", "notes", "started", "yolo_before")
REQUIRED_TASK_KEYS = ("id", "title", "state")
GROUP_KEYS = ("id", "name")
NOTE_KEYS = ("at", "by", "edited", "text")
REQUIRED_NOTE_KEYS = ("at", "by", "text")
# A lock older than STALE_LOCK_AGE was left by a crashed process. Writers wait longer than that, so they break it
# and go on; a lock is only held while the board is read and written.
LOCK_TIMEOUT = 10.0
STALE_LOCK_AGE = 5.0
BARE_REPOSITORY_RE = re.compile(r"^\s*bare\s*=\s*true\s*$", re.IGNORECASE | re.MULTILINE)


def find_board(start=None):
    """Return the nearest kanvas.json in `start` or any parent directory.

    In a linked git worktree, the main checkout's board at the same folder comes before the worktree's own.
    """
    folders = list(folder_and_parents(start))
    twins = main_checkout_twins(folders)
    boards = (os.path.join(folder, BOARD_FILE) for d in folders for folder in (twins.get(d), d) if folder)
    return next(filter(os.path.isfile, boards), None)


def folder_and_parents(start=None):
    d = os.path.abspath(start or os.getcwd())
    while True:
        yield d
        parent = os.path.dirname(d)
        if parent == d:
            return
        d = parent


def main_checkout_twins(folders):
    for i, root in enumerate(folders):
        main = main_checkout(root)
        if main:
            return {d: os.path.normpath(os.path.join(main, os.path.relpath(d, root))) for d in folders[: i + 1]}
    return {}


def main_checkout(folder):
    link = read_git_file(os.path.join(folder, ".git"))
    if not link.startswith("gitdir:"):
        return None
    git_dir = os.path.join(folder, link[len("gitdir:") :].strip())
    common = read_git_file(os.path.join(git_dir, "commondir"))
    if not common:
        return None
    common = os.path.normpath(os.path.join(git_dir, common))
    if os.path.basename(common) != ".git" or BARE_REPOSITORY_RE.search(read_git_file(os.path.join(common, "config"))):
        return None
    return os.path.dirname(common)


def read_git_file(path):
    try:
        return text_files.read_text_file(path).strip()
    except (OSError, ValueError):
        return ""


def new_board(title=""):
    return {"kanvas": FORMAT, "title": title, "groups": [], "tasks": []}


def parse_board(text):
    try:
        board = json.loads(text)
    except json.JSONDecodeError as e:
        raise KanvasError(f"Board is not valid JSON: {e}")
    if not isinstance(board, dict):
        raise KanvasError("Board must be a JSON object")
    if isinstance(board.get("kanvas"), int) and board["kanvas"] > FORMAT:
        upgrade = "upgrade with `uv tool upgrade kanvas-board`" if installation.INSTALLED else "upgrade kanvas.py"
        raise KanvasError(f"Board was written by a newer version of Kanvas; {upgrade}")
    # Defaults follow JavaScript's truthiness and String(), as normalize() in kanvas.html does.
    board["title"] = _js_text(board.get("title"))
    for key in ("groups", "tasks"):
        board.setdefault(key, [])
        if not isinstance(board[key], list) or not all(isinstance(x, dict) for x in board[key]):
            raise KanvasError(f"Board '{key}' must be a list of objects")
    for g in board["groups"]:
        if not isinstance(g.get("id"), str):
            raise KanvasError("Every group needs a string 'id'")
        g["name"] = _js_str(g["name"]) if _js_truthy(g.get("name")) else g["id"]
    for t in board["tasks"]:
        if not isinstance(t.get("id"), str):
            raise KanvasError("Every task needs a string 'id'")
        t["title"] = _js_text(t.get("title"))
        t["state"] = t["state"] if _js_truthy(t.get("state")) else "todo"
        t["group"] = t["group"] if _js_truthy(t.get("group")) else None
        if not isinstance(t["state"], str):
            raise KanvasError(f"Task {t['id']}: 'state' must be a string")
        if t["group"] is not None and not isinstance(t["group"], str):
            raise KanvasError(f"Task {t['id']}: 'group' must be a string or null")
        t["desc"] = _js_text(t.get("desc"))
        deps = t.get("deps")
        t["deps"] = [_js_str(d) for d in deps] if isinstance(deps, list) else []
        for flag in ("yolo", "yolo_before"):
            if _js_truthy(t.get(flag)):
                t[flag] = True
            else:
                t.pop(flag, None)
        notes = t.get("notes")
        t["notes"] = [n for n in notes if isinstance(n, dict)] if isinstance(notes, list) else []
        if not all(isinstance(n.get("text", ""), str) for n in t["notes"]):
            raise KanvasError(f"Task {t['id']}: note 'text' must be a string")
    return board


def _js_truthy(v):
    if v is None or v is False or v == "":
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v == v and v != 0
    return True


def _js_str(v):
    """String(v) in JavaScript, for the values JSON can hold."""
    if isinstance(v, str):
        return v
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        text = _js_number(v)
        if text is None:
            return "NaN" if v != v else "Infinity" if v > 0 else "-Infinity"
        return text
    if isinstance(v, list):
        return ",".join("" if x is None else _js_str(x) for x in v)
    return "[object Object]"


def _js_text(v):
    """String(v || "") in JavaScript."""
    return _js_str(v) if _js_truthy(v) else ""


def _js_number(x):
    """A number as JavaScript prints it (shortest round trip), or None if it is not finite."""
    if isinstance(x, int) and abs(x) <= 2 ** 53:
        return str(x)
    try:
        x = float(x)
    except OverflowError:
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    mantissa, _, exp = repr(abs(x)).partition("e")
    whole, _, frac = mantissa.partition(".")
    digits = (whole + frac).lstrip("0")
    point = len(whole) + int(exp or 0) - (len(whole + frac) - len(digits))
    digits = digits.rstrip("0")
    if len(digits) <= point <= 21:
        return sign + digits + "0" * (point - len(digits))
    if 0 < point <= 21:
        return sign + digits[:point] + "." + digits[point:]
    if -6 < point <= 0:
        return sign + "0." + "0" * -point + digits
    e = point - 1
    return f"{sign}{digits[0]}{'.' + digits[1:] if len(digits) > 1 else ''}e{'+' if e > 0 else '-'}{abs(e)}"


def load_board(path):
    if not os.path.isfile(path):
        raise KanvasError(f"Board not found: {path}")
    return parse_board(text_files.read_text_file(path))


def is_board_file(path):
    """Whether the JSON file at `path` holds an object with a task list, as a board always does."""
    data = json.loads(text_files.read_text_file(path))
    return isinstance(data, dict) and "tasks" in data


def _ordered(obj, keys, keep=()):
    out = {}
    for k in keys:
        v = obj.get(k)
        if k in keep or v not in (None, "", []):
            out[k] = v if v is not None else ""
    for k, v in obj.items():
        if k not in keys:
            out[k] = v
    return out


def canonical(board):
    """Stable key order and no empty optional fields, so diffs stay small."""
    out = {"kanvas": FORMAT, "title": board.get("title") or ""}
    out["groups"] = [_ordered(g, GROUP_KEYS, GROUP_KEYS) for g in board.get("groups", [])]
    tasks = []
    for t in board.get("tasks", []):
        t = _ordered(t, TASK_KEYS, REQUIRED_TASK_KEYS)
        if "notes" in t:
            t["notes"] = [_ordered(n, NOTE_KEYS, REQUIRED_NOTE_KEYS) for n in t["notes"]]
        tasks.append(t)
    out["tasks"] = tasks
    for k, v in board.items():
        if k not in out:
            out[k] = v
    return out


# kanvas.html applies the same transformation, so files written from the
# browser and from the CLI are byte-identical.
_STR_ARRAY = re.compile(r'\[\n\s*("(?:[^"\\\n]|\\.)*"(?:,\n\s*"(?:[^"\\\n]|\\.)*")*)\n\s*\]')
_INDEX_KEY = re.compile(r"(?:0|[1-9][0-9]*)\Z")
LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _json(v, indent=""):
    """JSON.stringify(v, null, 2): integer-like keys first, numbers and lone surrogates as JavaScript writes them."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _js_number(v) or "null"
    if isinstance(v, str):
        return LONE_SURROGATE.sub(lambda m: "\\u%04x" % ord(m.group()), json.dumps(v, ensure_ascii=False))
    inner = indent + "  "
    if isinstance(v, list):
        items = [inner + _json(x, inner) for x in v]
    else:
        index = sorted((k for k in v if _INDEX_KEY.match(k) and int(k) < 2 ** 32 - 1), key=int)
        first = set(index)
        items = [f"{inner}{_json(k)}: {_json(v[k], inner)}" for k in index + [k for k in v if k not in first]]
    if not items:
        return "[]" if isinstance(v, list) else "{}"
    open_, close = "[]" if isinstance(v, list) else "{}"
    return f"{open_}\n" + ",\n".join(items) + f"\n{indent}{close}"


def dumps(board):
    text = _json(canonical(board))
    text = _STR_ARRAY.sub(lambda m: "[" + re.sub(r",\n\s*", ", ", m.group(1)) + "]", text)
    return text + "\n"


@contextmanager
def locked(path):
    """Cross-process lock so agents, the server and humans never lose writes."""
    # Lock the real file, so every link to a board shares its lock.
    lock = os.path.realpath(path) + ".lock"
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError) as e:
            # Windows also raises PermissionError while another process deletes the lock, so retry until the deadline.
            try:
                if time.time() - os.path.getmtime(lock) > STALE_LOCK_AGE:
                    os.remove(lock)
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                if isinstance(e, PermissionError) and not os.path.exists(lock):
                    raise KanvasError(f"Cannot create the lock file {lock}: permission denied. "
                                      "Check that you can write to the board's folder.")
                raise KanvasError(
                    f"Board is busy (lock file {lock}). "
                    "Delete that file if no other kanvas process is running."
                )
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def mutate(path, fn):
    """Load, apply `fn(board)`, and save atomically under the lock.

    Nothing is written when `fn` raises, so failed commands leave the board
    untouched.
    """
    with locked(path):
        board = load_board(path)
        result = fn(board)
        text_files.write_text_atomic(path, dumps(board))
    return result


def etag_of(data):
    return '"' + hashlib.sha1(data).hexdigest()[:20] + '"'


def board_name(path):
    """The name a board goes by in the URL: its project folder's, made safe for a path."""
    folder = os.path.basename(os.path.dirname(os.path.abspath(path)))
    return re.sub(r"[^\w.-]+", "-", folder).strip("-.") or "board"


def path_key(path):
    return os.path.normcase(os.path.realpath(path))


def same_file(a, b):
    return path_key(a) == path_key(b)
