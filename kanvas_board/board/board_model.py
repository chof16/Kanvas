import re
from datetime import datetime, timezone

from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Board model
# ---------------------------------------------------------------------------


STATES = ("proposed", "todo", "doing", "review", "done")
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*-\d+$")
PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{0,5}$")
UNGROUPED_PREFIX = "G"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def task_map(board):
    return {t["id"].upper(): t for t in board["tasks"]}


def find_task(board, ref):
    task = task_map(board).get(str(ref).strip().upper())
    if not task:
        raise KanvasError(f"Task '{ref}' not found")
    return task


def find_group(board, ref):
    key = str(ref).strip().lower()
    for g in board["groups"]:
        if g["id"].lower() == key or g["name"].lower() == key:
            return g
    known = ", ".join(f"{g['name']} [{g['id']}]" for g in board["groups"]) or "none yet"
    raise KanvasError(f"Group '{ref}' not found (groups: {known}). Create it with add-group.")


def group_label(board, gid):
    for g in board["groups"]:
        if g["id"] == gid:
            return f"{g['name']} [{g['id']}]"
    return "Ungrouped" if not gid else f"{gid} (unknown group)"


def unmet_deps(task, tasks):
    """Dependency IDs that are not done yet. Missing tasks count as unmet."""
    out = []
    for dep in task.get("deps", []):
        d = tasks.get(dep.upper())
        if d is None or d.get("state") != "done":
            out.append(dep)
    return out


def yolo_active(task):
    """A YOLO mark counts until its task goes to review: the chain is finished then."""
    return bool(task.get("yolo")) and task.get("state") not in ("review", "done")


def yolo_stop(task):
    """A task YOLO stops before counts until it goes to review, like a YOLO task."""
    return bool(task.get("yolo_before")) and task.get("state") not in ("review", "done")


def yolo_cover(board):
    """Map task ID (upper case) -> ID of the YOLO task covering it.

    A human sets `yolo` on a task; until that task goes to review, it covers
    itself and everything it transitively depends on, and finishing a covered
    task marks it done without review. Setting YOLO approves the chain's
    proposals (yoloOn in kanvas.html); a proposal linked into the chain later
    stays a proposal until a human approves it.
    Only the last YOLO task of a chain goes to review: a YOLO task that another
    one depends on is covered by it like the rest of the chain.
    A task with `yolo_before` covers what it depends on in the same way, and no
    chain covers it, so agents stop before it until the human says otherwise.
    """
    tasks = task_map(board)
    stops = [t for t in board["tasks"] if yolo_stop(t)]
    out = {t["id"].upper() for t in stops}
    reach = [(t, upstream(tasks, t)) for t in board["tasks"] if yolo_active(t) and t["id"].upper() not in out]
    held = [(t, upstream(tasks, t)) for t in stops]
    inside = set().union(*(up for _, up in reach + held))
    cover = {}
    for t, up in reach:
        if t["id"].upper() in inside:
            continue
        cover.setdefault(t["id"].upper(), t["id"])
        for k in up - out:
            cover.setdefault(k, t["id"])
    for t, up in held:
        for k in up - out:
            cover.setdefault(k, t["id"])
    return cover


def unfinished_before(tasks, task):
    return any(d and d["state"] != "done" for d in map(tasks.get, upstream(tasks, task)))


def upstream(tasks, task):
    """Upper-case IDs of everything `task` transitively depends on."""
    seen, stack = set(), [x.upper() for x in task.get("deps", [])]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        d = tasks.get(cur)
        if d:
            stack.extend(x.upper() for x in d.get("deps", []))
    return seen


def view_state(task, tasks):
    """Stored state, with 'blocked' derived for to-do tasks waiting on deps."""
    state = task.get("state", "todo")
    if state == "todo" and unmet_deps(task, tasks):
        return "blocked"
    return state


def depends_on(board, task_id, target_id):
    """True if `task_id` is or transitively depends on `target_id`."""
    tasks = task_map(board)
    target = target_id.upper()
    seen, stack = set(), [task_id.upper()]
    while stack:
        cur = stack.pop()
        if cur == target:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        t = tasks.get(cur)
        if t:
            stack.extend(d.upper() for d in t.get("deps", []))
    return False


def next_id(board, prefix):
    prefix = prefix.upper()
    highest = 0
    for t in board["tasks"]:
        head, _, num = t["id"].rpartition("-")
        if head.upper() == prefix and num.isascii() and num.isdigit():
            highest = max(highest, int(num))
    return f"{prefix}-{highest + 1:02d}"


def suggest_prefix(name, taken):
    """Short, readable ID prefix for a group: Research -> RS, Report Writing -> RW."""
    taken = {p.upper() for p in taken}
    words = [w.upper() for w in re.findall(r"[A-Za-z0-9]+", name)]
    candidates = []
    if len(words) >= 2:
        candidates.append("".join(w[0] for w in words[:3]))
    if words:
        w = words[0]
        candidates += [w[0] + c for c in w[1:] if c not in "AEIOU"]
        candidates += [w[:2], w[:3]]
    for c in candidates:
        if PREFIX_RE.match(c) and c not in taken:
            return c
    letter = next((ch for w in words for ch in w if ch.isalpha()), UNGROUPED_PREFIX)
    n = 2
    while f"{letter}{n}" in taken:
        n += 1
    return f"{letter}{n}"


def add_group(board, name, prefix=None):
    """Create a group, or return the existing one with that name."""
    name = " ".join(str(name or "").split())
    if not name:
        raise KanvasError("Group name is empty")
    for g in board["groups"]:
        if g["name"].lower() == name.lower():
            return g, False
    taken = [g["id"] for g in board["groups"]]
    if prefix:
        prefix = prefix.strip().upper()
        if not PREFIX_RE.match(prefix):
            raise KanvasError(f"Invalid prefix '{prefix}': use 1-6 letters or digits, starting with a letter")
        if prefix in taken:
            raise KanvasError(f"Prefix '{prefix}' is already used by another group")
    else:
        prefix = suggest_prefix(name, taken)
    group = {"id": prefix, "name": name}
    board["groups"].append(group)
    return group, True


def add_task(board, title, group=None, desc="", deps=(), state="proposed", by=None):
    title = " ".join(str(title or "").split())
    if not title:
        raise KanvasError("Task title is empty")
    tasks = task_map(board)
    dep_ids = []
    for ref in deps:
        d = tasks.get(str(ref).strip().upper())
        if d is None:
            raise KanvasError(f"Dependency '{ref}' not found")
        if d["id"] not in dep_ids:
            dep_ids.append(d["id"])
    task = {
        "id": next_id(board, group["id"] if group else UNGROUPED_PREFIX),
        "title": title,
        "state": state,
        "group": group["id"] if group else None,
        "deps": dep_ids,
        "at": now_iso() if by else None,
        "by": by,
        "desc": (desc or "").strip(),
        "notes": [],
    }
    board["tasks"].append(task)
    return task


def add_note(task, text, by):
    text = (text or "").strip()
    if not text:
        raise KanvasError("Note text is empty")
    task.setdefault("notes", []).append({"at": now_iso(), "by": by, "text": text})


def started_by(task):
    """Who started the task's current run: an agent, "human" for a start in the board, or None for a run started
    before Kanvas recorded it (mirrored in kanvas.html)."""
    started = task.get("started")
    by = started.get("by") if isinstance(started, dict) else None
    return by if isinstance(by, str) and by else None


QUESTION = "Question:"
WAITING = "Waiting:"


def is_status(note):
    """A note that says why a task waits. It answers no question and no request (mirrored in kanvas.html)."""
    return note.get("by") != "human" and str(note.get("text", "")).startswith(WAITING)


def open_question(task):
    """The note in which the agent working on `task` asked the human something in its chat, while it waits.

    The next note, from anyone, ends the wait unless it is a status, and so does the task leaving doing (mirrored in kanvas.html).
    """
    notes = [n for n in task.get("notes") or [] if not is_status(n)]
    last = notes[-1] if task.get("state") == "doing" and notes else None
    if last and last.get("by") != "human" and str(last.get("text", "")).startswith(QUESTION):
        return last
    return None


def question_text(note):
    return str(note.get("text", ""))[len(QUESTION):].strip()


CHANGES = "Changes requested:"


def change_request(task):
    """The note in which the human asked for changes to a proposal, until an agent answers it.

    A note from an agent after it answers it unless it is a status, and so does the task leaving proposed (mirrored in kanvas.html).
    """
    if task.get("state") != "proposed":
        return None
    for note in reversed(task.get("notes") or []):
        if is_status(note):
            continue
        if note.get("by") != "human":
            return None
        if str(note.get("text", "")).startswith(CHANGES):
            return note
    return None


def change_text(note):
    return str(note.get("text", ""))[len(CHANGES):].strip()


def find_cycles(board):
    """Each dependency cycle once, as a list of IDs (A depends on B depends on ...)."""
    tasks = task_map(board)
    white, gray, black = 0, 1, 2
    color = dict.fromkeys(tasks, white)
    cycles, seen = [], set()

    def deps(key):
        return iter([d.upper() for d in tasks[key].get("deps", [])])

    for root in tasks:
        if color[root] != white:
            continue
        color[root] = gray
        path, stack = [root], [(root, deps(root))]
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = black
                stack.pop()
                path.pop()
            elif nxt not in tasks:
                continue
            elif color[nxt] == gray:
                cycle = path[path.index(nxt):]
                if len(cycle) > 1 and frozenset(cycle) not in seen:
                    seen.add(frozenset(cycle))
                    cycles.append([tasks[k]["id"] for k in cycle])
            elif color[nxt] == white:
                color[nxt] = gray
                path.append(nxt)
                stack.append((nxt, deps(nxt)))
    return cycles


def structural_errors(board):
    """Problems that make the board unusable for the CLI."""
    errors, seen = [], set()
    group_ids = set()
    for g in board["groups"]:
        if not PREFIX_RE.match(g["id"]):
            errors.append(f"Group '{g['name']}' has an invalid id '{g['id']}'")
        elif g["id"] in group_ids:
            errors.append(f"Duplicate group id {g['id']}")
        group_ids.add(g["id"])
    for t in board["tasks"]:
        tid = t["id"]
        if not ID_RE.match(tid):
            errors.append(f"Invalid task id '{tid}' (expected PREFIX-NN, e.g. DV-03)")
        elif tid.upper() in seen:
            errors.append(f"Duplicate task id {tid}")
        seen.add(tid.upper())
        if t.get("state") not in STATES:
            errors.append(f"{tid}: unknown state '{t.get('state')}' (use one of {', '.join(STATES)})")
    return errors


def problems(board):
    """Return (errors, warnings) describing everything wrong with the board."""
    errors = structural_errors(board)
    warnings = []
    tasks = task_map(board)
    group_ids = {g["id"] for g in board["groups"]}
    for t in board["tasks"]:
        tid = t["id"]
        if t.get("group") and t["group"] not in group_ids:
            warnings.append(f"{tid}: unknown group '{t['group']}'")
        for dep in t.get("deps", []):
            if dep.upper() == tid.upper():
                errors.append(f"{tid} depends on itself")
            elif dep.upper() not in tasks:
                errors.append(f"{tid} depends on missing task {dep}")
        if t.get("state") in ("doing", "review", "done"):
            pending = [d for d in unmet_deps(t, tasks) if d.upper() in tasks]
            if pending:
                warnings.append(f"{tid} is {t['state']} but depends on unfinished {', '.join(pending)}")
    for cycle in find_cycles(board):
        errors.append("Circular dependency: " + " -> ".join(cycle + [cycle[0]]))
    return errors, warnings


def chain_depths(deps):
    """Longest dependency chain below each node of {node: [dep, ...]} (cycle-safe)."""
    depth = {}
    for root in deps:
        stack, on_path = [(root, False)], set()
        while stack:
            key, expanded = stack.pop()
            if expanded:
                on_path.discard(key)
                depth[key] = max([depth[d] + 1 for d in deps[key] if d in depth] + [0])
            elif key not in depth and key not in on_path:
                on_path.add(key)
                stack.append((key, True))
                stack.extend((d, False) for d in deps[key] if d in deps and d not in depth)
    return depth
