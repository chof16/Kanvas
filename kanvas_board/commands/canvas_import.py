import json
import os
import re
from collections import Counter

from kanvas_board import text_files
from kanvas_board.commands import command_helpers
from kanvas_board.board import board_files, board_model
from kanvas_board.errors import KanvasError


CANVAS_STATES = {"6": "proposed", "1": "todo", "0": "todo", "2": "doing", "5": "review", "4": "done"}
CANVAS_TASK_RE = re.compile(r"^##\s+([A-Za-z][A-Za-z0-9]*)-(\d+)\s+(.*)$")
CANVAS_SKIP_IDS = {"legend", "canvas-errors", "canvas-warnings", "canvas-lint", "canvas-status"}


def import_canvas(canvas, title=""):
    """Convert an Obsidian Canvas board from Kanvas 0.x into a Kanvas board."""
    if not isinstance(canvas, dict):
        raise KanvasError('expected a JSON object with "nodes" and "edges"')
    nodes, edges = canvas.get("nodes", []), canvas.get("edges", [])
    for key, value in (("nodes", nodes), ("edges", edges)):
        if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
            raise KanvasError(f'"{key}" must be a list of objects')
    # Text and group nodes are read below; other nodes are skipped.
    for n in nodes:
        if n.get("type") not in ("text", "group"):
            continue
        if not isinstance(n.get("id"), str):
            raise KanvasError('every text and group node needs a string "id"')
        if not all(isinstance(n.get(k, 0), (int, float)) for k in ("x", "y", "width", "height")):
            raise KanvasError(f'node {n["id"]}: "x", "y", "width" and "height" must be numbers')
        if not isinstance(n.get("text") or "", str):
            raise KanvasError(f'node {n["id"]}: "text" must be a string')
    if not all(isinstance(e.get("fromNode"), str) and isinstance(e.get("toNode"), str) for e in edges):
        raise KanvasError('every edge needs a string "fromNode" and "toNode"')
    group_nodes = [n for n in nodes if n.get("type") == "group"]

    def container(n):
        cx = n.get("x", 0) + n.get("width", 0) / 2
        cy = n.get("y", 0) + n.get("height", 0) / 2
        best, area = None, float("inf")
        for g in group_nodes:
            gx, gy, gw, gh = g.get("x", 0), g.get("y", 0), g.get("width", 0), g.get("height", 0)
            if gx <= cx <= gx + gw and gy <= cy <= gy + gh and gw * gh < area:
                best, area = g, gw * gh
        return best

    items = {}
    for n in nodes:
        if n.get("type") != "text" or n.get("id") in CANVAS_SKIP_IDS:
            continue
        text = (n.get("text") or "").replace("\r\n", "\n")
        first, _, rest = text.partition("\n")
        m = CANVAS_TASK_RE.match(first.strip())
        if not m and (not first.startswith("## ") or n.get("color", "") in ("", "0")):
            continue
        g = container(n)
        items[n["id"]] = {
            "node": n["id"],
            "canvas_group": g["id"] if g else None,
            "id": f"{m.group(1).upper()}-{int(m.group(2)):02d}" if m else None,
            "prefix": m.group(1).upper() if m else None,
            "title": (m.group(3) if m else first.lstrip("#")).strip(),
            "desc": rest.strip(),
            "state": CANVAS_STATES.get(str(n.get("color", "1")), "todo"),
            "deps": [],
        }
    for e in edges:
        src, dst = e.get("fromNode"), e.get("toNode")
        if src in items and dst in items and src != dst and src not in items[dst]["deps"]:
            items[dst]["deps"].append(src)
    depth = board_model.chain_depths({k: it["deps"] for k, it in items.items()})

    def group_rank(g):
        member_depths = [depth[k] for k, it in items.items() if it["canvas_group"] == g["id"]]
        return (min(member_depths) if member_depths else float("inf"), g.get("x", 0), g.get("y", 0))

    # Upstream groups first, so the board reads left to right.
    board = board_files.new_board(title)
    groups = {}
    for gnode in sorted(group_nodes, key=group_rank):
        counts = Counter(it["prefix"] for it in items.values() if it["canvas_group"] == gnode["id"] and it["prefix"])
        prefix = counts.most_common(1)[0][0] if counts else None
        if prefix and (not board_model.PREFIX_RE.match(prefix) or any(g["id"] == prefix for g in board["groups"])):
            prefix = None
        groups[gnode["id"]], _ = board_model.add_group(board, gnode.get("label") or "Group", prefix)
    rank = {g["id"]: i for i, g in enumerate(board["groups"])}

    def group_id(it):
        g = groups.get(it["canvas_group"])
        return g["id"] if g else None

    def sort_key(it):
        head, _, num = (it["id"] or "~-0").rpartition("-")
        return (rank.get(group_id(it), len(rank)), depth[it["node"]], head, int(num))

    ordered = sorted(items.values(), key=sort_key)
    used = set()
    for it in ordered:
        if it["id"] in used:
            it["id"] = None
        elif it["id"]:
            used.add(it["id"])
    for it in ordered:
        if not it["id"]:
            prefix = group_id(it) or board_model.UNGROUPED_PREFIX
            taken = [int(u.rpartition("-")[2]) for u in used if u.rpartition("-")[0] == prefix]
            it["id"] = f"{prefix}-{max(taken + [0]) + 1:02d}"
            used.add(it["id"])
    ids = {it["node"]: it["id"] for it in ordered}
    for it in ordered:
        board["tasks"].append({
            "id": it["id"], "title": it["title"] or it["id"], "state": it["state"],
            "group": group_id(it), "deps": [ids[d] for d in it["deps"]], "desc": it["desc"], "notes": [],
        })
    return board


def cmd_import(args):
    try:
        canvas = json.loads(text_files.read_text_file(args.canvas))
    except (OSError, json.JSONDecodeError) as e:
        raise KanvasError(f"Cannot read {args.canvas}: {e}")
    out = os.path.abspath(args.output or os.path.join(os.path.dirname(os.path.abspath(args.canvas)), board_files.BOARD_FILE))
    title = os.path.splitext(os.path.basename(args.canvas))[0]
    try:
        board = import_canvas(canvas, title)
    except KanvasError as e:
        raise KanvasError(f"{args.canvas} is not an Obsidian canvas: {e}")
    if os.path.exists(out) and not args.force:
        existing = board_files.load_board(out)
        if existing["tasks"] or existing["groups"]:
            raise KanvasError(f"{command_helpers.rel(out)} already has tasks; pass --force to replace it")
    text_files.write_text_atomic(out, board_files.dumps(board))
    tasks = board_model.task_map(board)
    states = Counter(board_model.view_state(t, tasks) for t in board["tasks"])
    summary = ", ".join(f"{v} {k}" for k, v in states.items())
    print(f"Imported {len(board['tasks'])} tasks in {len(board['groups'])} groups into {command_helpers.rel(out)} ({summary})")
    print(f"{command_helpers.rel(args.canvas)} was left untouched; delete it once you are happy with the result.")
