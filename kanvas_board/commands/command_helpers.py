import os
import sys

from kanvas_board import installation, text_files
from kanvas_board.board import board_files, board_model
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------


def board_path(args, must_exist=True):
    path = getattr(args, "board", None) or os.environ.get("KANVAS_BOARD") or board_files.find_board()
    if not path:
        raise KanvasError(
            f"No {board_files.BOARD_FILE} found here or in any parent directory. "
            f"Create one with `{installation.command_line('init')}`, or pass --board PATH."
        )
    path = os.path.abspath(path)
    if must_exist and not os.path.isfile(path):
        raise KanvasError(f"Board not found: {path}")
    return path


def actor(args):
    return getattr(args, "as_name", None) or os.environ.get("KANVAS_AGENT") or "agent"


def read_input(value, use_stdin=False, file_path=None, what="text"):
    """Text from an argument, stdin, or a file.

    stdin and files are decoded as UTF-8 on every platform, and they avoid
    shells that mangle multi-line arguments (notably on Windows).
    """
    if sum([value is not None, bool(use_stdin), bool(file_path)]) > 1:
        raise KanvasError(f"Give the {what} only once: as an argument, with --stdin, or with --file")
    if use_stdin:
        text = sys.stdin.buffer.read().decode("utf-8-sig")
    elif file_path:
        try:
            text = text_files.read_text_file(file_path)
        except OSError as e:
            raise KanvasError(f"Cannot read {file_path}: {e}")
    else:
        text = value or ""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def rel(path):
    try:
        r = os.path.relpath(path)
    except ValueError:
        return path
    return path if r.startswith("..") else r


def id_width(tasks):
    return max([len(t["id"]) for t in tasks] + [5])


def yolo_mark(task, cover):
    if board_model.yolo_stop(task):
        return "  (YOLO stops here)" if task["state"] != "doing" else ""
    return "  (YOLO)" if cover and task["state"] in ("todo", "doing") and task["id"].upper() in cover else ""


def _gist(text):
    first = text.split("\n", 1)[0]
    return first[:57].rstrip() + "..." if len(first) > 60 else first


def waiting_mark(task):
    q = board_model.open_question(task)
    return f"  (waiting for the human: {_gist(board_model.question_text(q))})" if q else ""


def changes_mark(task, cover):
    r = board_model.change_request(task) if task["id"].upper() not in cover else None
    return f"  (changes requested: {_gist(board_model.change_text(r))})" if r else ""


def started_line(task):
    by = board_model.started_by(task) if task["state"] in ("doing", "review", "done") else None
    if not by:
        return ""
    at = task["started"].get("at")
    when = f" {_when(at)}" if isinstance(at, str) and at else ""
    if by == "human" and task["state"] == "doing":
        return (f", started by the human in the board{when}; if they ask you to work on it, "
                f"`{installation.command_line('start ' + task['id'])}` takes it over")
    return f", started by {'the human' if by == 'human' else by}{when}"


def started_mark(task):
    by = board_model.started_by(task) if task["state"] == "doing" else None
    return f"  (started by {'the human' if by == 'human' else by})" if by else ""


def print_rows(rows, tasks_by_id, indent="  ", show_state=True, cover=None):
    w = id_width(rows)
    for t in rows:
        state = f"{board_model.view_state(t, tasks_by_id):<10}" if show_state else ""
        print(f"{indent}{t['id']:<{w}}  {state}{t['title']}{yolo_mark(t, cover)}")


def print_task(board, task):
    tasks = board_model.task_map(board)
    cover = board_model.yolo_cover(board)
    print(f"{task['id']}  {task['title']}")
    print(f"State:  {board_model.view_state(task, tasks)}{started_line(task)}")
    if q := board_model.open_question(task):
        print(f"Waits:  for the human to reply to the question {q.get('by') or 'agent'} asked; "
              f"the next note ends the wait, unless it starts with '{board_model.WAITING}'")
    if changes_mark(task, cover):
        print(f"Revise: the human asked for changes (see the notes); change the proposal with "
              f"`{installation.command_line('edit ' + task['id'])}` and say what you changed with -m, which answers the request")
    print(f"Group:  {board_model.group_label(board, task.get('group'))}")
    if task.get("by"):
        print(f"By:     {task['by']}" + (f", {task['at']}" if task.get("at") else ""))
    via = cover.get(task["id"].upper())
    before = bool(via) and board_model.yolo_stop(tasks[via.upper()])
    if board_model.yolo_stop(task) and task["state"] != "doing":
        print("YOLO:   stops here: YOLO covers what this task depends on; start this task only when the human asks you to")
    elif via and task["state"] == "proposed":
        print(f"YOLO:   joins the chain {'before' if before else 'of'} {via} once a human approves it")
    elif via and task["state"] not in ("review", "done"):
        if via == task["id"]:
            print("YOLO:   set on this task; you may start it without approval, and finishing sends it to review")
        else:
            chain = f"up to {via}, where it stops" if before else f"through {via}"
            print(f"YOLO:   {chain}; you may start it without approval, and finishing marks it done (no review)")
    if task.get("deps"):
        print("Depends on:")
        for dep in task["deps"]:
            d = tasks.get(dep.upper())
            if d is None:
                print(f"  [?] {dep}  (missing)")
            else:
                mark = "x" if d["state"] == "done" else " "
                print(f"  [{mark}] {d['id']}  {d['title']}  ({board_model.view_state(d, tasks)}){yolo_mark(d, cover)}")
    blocks = [t for t in board["tasks"] if task["id"].upper() in (d.upper() for d in t.get("deps", []))]
    if blocks:
        print("Blocks:")
        for t in blocks:
            print(f"  {t['id']}  {t['title']}  ({board_model.view_state(t, tasks)}){yolo_mark(t, cover)}")
    print("\nDescription:")
    print(_indent(task.get("desc") or "(none)"))
    if task.get("notes"):
        print("\nNotes:")
        for n in task["notes"]:
            edited = f", edited {_when(n['edited'])}" if n.get("edited") else ""
            print(f"  {_when(n.get('at', ''))}  {n.get('by', '?')}{edited}:")
            print(_indent(n.get("text", ""), "    "))


def _when(iso):
    return str(iso).replace("T", " ").replace("Z", " UTC")


def _indent(text, prefix="  "):
    return "\n".join(prefix + line if line else line for line in text.split("\n"))


STATE_HINTS = {
    "proposed": "it is a proposal; a human must approve it first",
    "doing": "it is already in progress",
    "review": "it is waiting for human review",
    "done": "it is done",
    "blocked": "it is blocked",
}
