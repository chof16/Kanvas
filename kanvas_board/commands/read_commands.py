from collections import Counter

from kanvas_board import installation
from kanvas_board.commands import command_helpers
from kanvas_board.board import board_files, board_model, image_files


# ---------------------------------------------------------------------------
# Read-only commands
# ---------------------------------------------------------------------------


def cmd_status(args):
    path = command_helpers.board_path(args)
    board = board_files.load_board(path)
    tasks = board_model.task_map(board)
    cover = board_model.yolo_cover(board)
    buckets = {k: [] for k in ("doing", "review", "todo", "blocked", "proposed", "done")}
    for t in board["tasks"]:
        buckets.setdefault(board_model.view_state(t, tasks), []).append(t)
    total = len(board["tasks"])
    print(f"{board.get('title') or board_files.board_name(path)}  ({command_helpers.rel(path)})")
    if not total:
        print("No tasks yet. Propose some with `propose` or `batch`.")
    else:
        names = {"todo": "ready"}
        counts = ", ".join(f"{len(v)} {names.get(k, k)}" for k, v in buckets.items() if v)
        print(f"{total} tasks: {counts}")
    if board["groups"]:
        parts = []
        for g in board["groups"]:
            members = [t for t in board["tasks"] if t.get("group") == g["id"]]
            done = sum(1 for t in members if t["state"] == "done")
            parts.append(f"{g['name']} [{g['id']}] {done}/{len(members)}")
        print("Groups: " + ", ".join(parts))
    yolo = [t["id"] for t in board["tasks"] if cover.get(t["id"].upper()) == t["id"]]
    if yolo:
        names = ", ".join(yolo)
        print(f"YOLO on {names}: tasks marked (YOLO) need no approval and finishing them marks them done; "
              f"{names} {'itself goes' if len(yolo) == 1 else 'themselves go'} to review.")
    stops = [t["id"] for t in board["tasks"] if board_model.yolo_stop(t) and t["state"] != "doing" and board_model.unfinished_before(tasks, t)]
    if stops:
        names = ", ".join(stops)
        print(f"YOLO before {names}: tasks marked (YOLO) need no approval and finishing them marks them done; "
              f"YOLO stops before {names}, so stop there and tell the human.")
    sections = (
        ("doing", "Doing"),
        ("review", "Waiting for human review"),
        ("todo", "Ready to start"),
        ("blocked", "Blocked"),
        ("proposed", "Proposed, awaiting human approval"),
    )
    for key, label in sections:
        rows = buckets[key]
        if not rows:
            continue
        print(f"\n{label} ({len(rows)})")
        w = command_helpers.id_width(rows)
        for t in rows:
            line = f"  {t['id']:<{w}}  {t['title']}"
            if key == "blocked":
                line += f"  (waiting on {', '.join(board_model.unmet_deps(t, tasks))})"
            line += command_helpers.started_mark(t) + command_helpers.yolo_mark(t, cover) + command_helpers.waiting_mark(t) + command_helpers.changes_mark(t, cover)
            print(line)
    errors, warnings = board_model.problems(board)
    if errors or warnings:
        print("\nProblems")
        for e in errors:
            print(f"  error: {e}")
        for w in warnings:
            print(f"  warning: {w}")
    if hint := installation.agent_copy_hint(path):
        print(f"\n{hint}")


def cmd_list(args):
    board = board_files.load_board(command_helpers.board_path(args))
    tasks = board_model.task_map(board)
    cover = board_model.yolo_cover(board)
    rows = board["tasks"]
    groups = list(board["groups"])
    flt = (args.filter or "").strip().lower()
    if flt:
        state = "todo" if flt == "ready" else flt
        if state in board_model.STATES or state == "blocked":
            rows = [t for t in rows if board_model.view_state(t, tasks) == state]
        else:
            g = board_model.find_group(board, args.filter)
            groups = [g]
            rows = [t for t in rows if t.get("group") == g["id"]]
    if not rows:
        print("No matching tasks.")
        return
    known = {g["id"] for g in board["groups"]}
    sections = [(f"{g['name']} [{g['id']}]", [t for t in rows if t.get("group") == g["id"]]) for g in groups]
    sections.append(("Ungrouped", [t for t in rows if t.get("group") not in known]))
    first = True
    for label, members in sections:
        if not members:
            continue
        if not first:
            print()
        first = False
        print(label)
        command_helpers.print_rows(members, tasks, cover=cover)


def cmd_show(args):
    board = board_files.load_board(command_helpers.board_path(args))
    command_helpers.print_task(board, board_model.find_task(board, args.id))


def cmd_ready(args):
    board = board_files.load_board(command_helpers.board_path(args))
    tasks = board_model.task_map(board)
    cover = board_model.yolo_cover(board)
    ready = [t for t in board["tasks"] if board_model.view_state(t, tasks) == "todo"]
    if ready:
        command_helpers.print_rows(ready, tasks, indent="", show_state=False, cover=cover)
        return
    states = Counter(board_model.view_state(t, tasks) for t in board["tasks"])
    hints = [f"{states[k]} {k}" for k in ("doing", "review", "blocked", "proposed") if states[k]]
    print("No tasks ready to start." + (f" ({', '.join(hints)})" if hints else ""))
    if states["proposed"]:
        print("Ask the human to approve proposals in the board.")
    elif states["review"]:
        print("Ask the human to review finished tasks.")


def cmd_blocked(args):
    board = board_files.load_board(command_helpers.board_path(args))
    tasks = board_model.task_map(board)
    blocked = [t for t in board["tasks"] if board_model.view_state(t, tasks) == "blocked"]
    if not blocked:
        print("No blocked tasks.")
        return
    for t in blocked:
        print(f"{t['id']}  {t['title']}")
        for dep in board_model.unmet_deps(t, tasks):
            d = tasks.get(dep.upper())
            print(f"  waiting on {dep}  " + (f"{d['title']}  ({board_model.view_state(d, tasks)})" if d else "(missing)"))


def cmd_check(args):
    path = command_helpers.board_path(args)
    board = board_files.load_board(path)
    errors, warnings = board_model.problems(board)
    warnings += image_files.image_problems(path, board)
    for e in errors:
        print(f"error: {e}")
    for w in warnings:
        print(f"warning: {w}")
    if not errors:
        print(f"OK: {len(board['tasks'])} tasks in {len(board['groups'])} groups ({command_helpers.rel(path)})")
    return 1 if errors else 0
