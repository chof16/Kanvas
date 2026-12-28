import json
import os
import sys

from kanvas_board import installation
from kanvas_board.commands import command_helpers
from kanvas_board.board import board_files, board_model, image_files
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Agent write commands
# ---------------------------------------------------------------------------


def cmd_start(args):
    path = command_helpers.board_path(args)
    note = command_helpers.read_input(args.message, args.stdin, args.file, "note")

    def op(board):
        tasks = board_model.task_map(board)
        t = board_model.find_task(board, args.id)
        vs = board_model.view_state(t, tasks)
        # The human starts tasks in the board when they mean to do them; an agent they ask to do one takes it over.
        took = vs == "doing" and board_model.started_by(t) == "human"
        if vs == "blocked":
            raise KanvasError(f"{t['id']} is blocked by unfinished {', '.join(board_model.unmet_deps(t, tasks))}")
        if vs != "todo" and not took:
            by = board_model.started_by(t) if vs == "doing" else None
            raise KanvasError(f"{t['id']} cannot be started: {command_helpers.STATE_HINTS[vs]}" + (f" (started by {by})" if by else ""))
        t["state"] = "doing"
        t["started"] = {"at": board_model.now_iso(), "by": command_helpers.actor(args)}
        if note:
            board_model.add_note(t, note, command_helpers.actor(args))
        return board, t, took

    board, t, took = board_files.mutate(path, op)
    print(f"Took over {t['id']}, which the human started in the board\n" if took else f"Started {t['id']} (todo -> doing)\n")
    command_helpers.print_task(board, t)


def cmd_finish(args):
    path = command_helpers.board_path(args)
    summary = command_helpers.read_input(args.message, args.stdin, args.file, "summary")
    if not summary:
        raise KanvasError(
            "finish needs a summary of what you did, e.g. "
            f'`{installation.command_line("finish " + args.id)} -m "Added X; tests pass"` (or pipe it with --stdin)'
        )

    def op(board):
        t = board_model.find_task(board, args.id)
        if t["state"] != "doing":
            raise KanvasError(f"{t['id']} is {board_model.view_state(t, board_model.task_map(board))}; only tasks in progress can be finished")
        board_model.add_note(t, summary, command_helpers.actor(args))
        via = board_model.yolo_cover(board).get(t["id"].upper())
        t["state"] = "done" if via and via.upper() != t["id"].upper() else "review"
        tasks = board_model.task_map(board)
        reached = [s["id"] for s in board["tasks"] if board_model.yolo_stop(s) and s["state"] != "doing"
                   and t["id"].upper() in board_model.upstream(tasks, s) and not board_model.unfinished_before(tasks, s)]
        return t, via, board_model.yolo_stop(tasks[via.upper()]) if via else False, reached

    t, via, before, reached = board_files.mutate(path, op)
    if t["state"] == "done":
        print(f"Finished {t['id']} (doing -> done). YOLO covers it {'before' if before else 'through'} {via}, so it skips review.")
        if reached:
            names, one = ", ".join(reached), len(reached) == 1
            print(f"Everything {names} {'depends' if one else 'depend'} on is done, and YOLO stops before {'it' if one else 'them'}: "
                  f"stop here and tell the human.")
    elif via:
        print(f"Finished {t['id']} (doing -> review). YOLO is set on it, so a human reviews it; its YOLO chain is complete.")
    else:
        print(f"Finished {t['id']} (doing -> review). A human will review it.")


def cmd_pause(args):
    path = command_helpers.board_path(args)
    note = command_helpers.read_input(args.message, args.stdin, args.file, "note")

    def op(board):
        t = board_model.find_task(board, args.id)
        if t["state"] != "doing":
            raise KanvasError(f"{t['id']} is {board_model.view_state(t, board_model.task_map(board))}; only tasks in progress can be paused")
        t["state"] = "todo"
        t.pop("started", None)
        if note:
            board_model.add_note(t, note, command_helpers.actor(args))
        return t

    t = board_files.mutate(path, op)
    print(f"Paused {t['id']} (doing -> todo)")


def cmd_note(args):
    path = command_helpers.board_path(args)
    text = command_helpers.read_input(args.text, args.stdin, args.file, "note")
    if not text:
        raise KanvasError("Note text is empty")

    def op(board):
        t = board_model.find_task(board, args.id)
        if t["state"] == "done":
            raise KanvasError(f"{t['id']} is done; propose a follow-up task instead")
        waited, requested = board_model.open_question(t), board_model.change_request(t)
        board_model.add_note(t, text, command_helpers.actor(args))
        return t, waited, requested

    t, waited, requested = board_files.mutate(path, op)
    count = len(t["notes"])
    print(f"Added a note to {t['id']} ({count} note{'' if count == 1 else 's'})")
    if waited and not board_model.open_question(t):
        print(f"{t['id']} no longer waits for the human.")
    if requested and not board_model.change_request(t):
        print(f"This note answers the human's request for changes on {t['id']}.")


def cmd_attach(args):
    path = command_helpers.board_path(args)
    text = command_helpers.read_input(args.message, args.stdin, args.file, "note")
    files, images = [], []
    for name in args.images:
        try:
            with open(name, "rb") as f:
                data = f.read(image_files.MAX_IMAGE + 1)
        except OSError as e:
            raise KanvasError(f"Cannot read {name}: {e}")
        try:
            ref = f"{image_files.FILES_DIR}/{image_files.image_name(data)}"
        except KanvasError as e:
            raise KanvasError(f"{name}: {e}")
        files.append(data)
        alt = os.path.splitext(os.path.basename(name))[0].replace("[", "(").replace("]", ")")
        images.append(f"![{alt}]({ref})")
    note = "\n\n".join(([text] if text else []) + images)

    def op(board):
        t = board_model.find_task(board, args.id)
        if t["state"] == "done":
            raise KanvasError(f"{t['id']} is done; propose a follow-up task instead")
        # The images are kept only once the note can go in, so a refused command leaves no file behind.
        for data in files:
            image_files.store_image(path, data)
        waited, requested = board_model.open_question(t), board_model.change_request(t)
        board_model.add_note(t, note, command_helpers.actor(args))
        return t, waited, requested

    t, waited, requested = board_files.mutate(path, op)
    count = len(images)
    print(f"Attached {count} image{'' if count == 1 else 's'} to {t['id']} in a note. To show "
          f"{'it' if count == 1 else 'them'} in a description too, use: {' '.join(images)}")
    if waited and not board_model.open_question(t):
        print(f"{t['id']} no longer waits for the human.")
    if requested and not board_model.change_request(t):
        print(f"This note answers the human's request for changes on {t['id']}.")


def cmd_ask(args):
    path = command_helpers.board_path(args)
    text = command_helpers.read_input(args.text, args.stdin, args.file, "question")
    if text.startswith(board_model.QUESTION):
        text = text[len(board_model.QUESTION):].strip()
    if not text:
        raise KanvasError("The question is empty")

    def op(board):
        t = board_model.find_task(board, args.id)
        if t["state"] != "doing":
            raise KanvasError(f"{t['id']} is {board_model.view_state(t, board_model.task_map(board))}; ask on a task you are working on, "
                              "or only in the conversation")
        board_model.add_note(t, f"{board_model.QUESTION} {text}", command_helpers.actor(args))
        return t

    t = board_files.mutate(path, op)
    print(f"{t['id']} now shows the human that you wait for their reply. Ask the same question in the conversation "
          f"and stop. When they reply, record the answer with `{installation.command_line('note ' + t['id'])}`, which ends the wait.")


def cmd_propose(args):
    path = command_helpers.board_path(args)
    desc = command_helpers.read_input(args.desc, args.stdin, args.file, "description")

    def op(board):
        group = None if args.group in ("-", "") else board_model.find_group(board, args.group)
        return board_model.add_task(board, args.title, group, desc, args.deps or [], by=command_helpers.actor(args))

    t = board_files.mutate(path, op)
    deps = f", depends on {', '.join(t['deps'])}" if t["deps"] else ""
    print(f"Proposed {t['id']}: {t['title']}{deps}. A human must approve it before work starts.")


def cmd_add_group(args):
    path = command_helpers.board_path(args)
    g, created = board_files.mutate(path, lambda board: board_model.add_group(board, args.name, args.prefix))
    if created:
        print(f"Created group {g['name']} (task IDs {g['id']}-01, {g['id']}-02, ...)")
    else:
        print(f"Group {g['name']} [{g['id']}] already exists")


def resolve_ref(board, ref, batch_titles):
    ref = str(ref).strip()
    t = board_model.task_map(board).get(ref.upper())
    if t:
        return t["id"]
    if ref.lower() in batch_titles:
        return batch_titles[ref.lower()]
    matches = [t for t in board["tasks"] if t["title"].lower() == ref.lower()]
    if len(matches) == 1:
        return matches[0]["id"]
    if len(matches) > 1:
        raise KanvasError(f"Dependency '{ref}' matches several tasks; use an ID ({', '.join(t['id'] for t in matches)})")
    raise KanvasError(f"Dependency '{ref}' not found (use a task ID, or the title of an earlier task in this batch)")


def batch_items(spec):
    """The groups of a batch as (name, prefix) and its tasks as dicts, after checking the shape of every field."""
    if isinstance(spec, list):
        spec = {"tasks": spec}
    if not isinstance(spec, dict):
        raise KanvasError('Batch must be a JSON object: {"groups": [...], "tasks": [...]}')
    groups, items = spec.get("groups", []), spec.get("tasks", [])
    if not isinstance(groups, list):
        raise KanvasError('Batch "groups" must be a list of group names or {"name": ..., "prefix": ...} objects')
    if not isinstance(items, list):
        raise KanvasError('Batch "tasks" must be a list of task objects, such as {"title": ..., "group": ...}')
    if not groups and not items:
        raise KanvasError('The batch has no groups or tasks: give {"groups": [...], "tasks": [...]}')
    out_groups, out_tasks = [], []
    for i, g in enumerate(groups, 1):
        if isinstance(g, str):
            g = {"name": g}
        if not isinstance(g, dict):
            raise KanvasError(f'Group #{i} in the batch must be a name or a {{"name": ..., "prefix": ...}} object')
        name, prefix = g.get("name"), g.get("prefix")
        if not isinstance(name, str) or not name.strip():
            raise KanvasError(f'Group #{i} in the batch needs a "name" (a string)')
        if prefix is not None and not isinstance(prefix, str):
            raise KanvasError(f'Group \'{name}\': "prefix" must be a string, such as "QA"')
        out_groups.append((name, prefix))
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise KanvasError(f'Task #{i} in the batch must be an object, such as {{"title": ..., "group": ...}}')
        title = item.get("title")
        if title is not None and not isinstance(title, str):
            raise KanvasError(f'Task #{i} in the batch: "title" must be a string')
        if not (title or "").strip():
            raise KanvasError(f"Task #{i} in the batch has no title")
        desc_key = "description" if "description" in item and "desc" not in item else "desc"
        deps_key = "depends_on" if "depends_on" in item and "deps" not in item else "deps"
        desc, group, deps = item.get(desc_key), item.get("group"), item.get(deps_key)
        if desc is not None and not isinstance(desc, str):
            raise KanvasError(f"Task '{title}': \"{desc_key}\" must be a string")
        if group is not None and not isinstance(group, str):
            raise KanvasError(f"Task '{title}': \"group\" must be a string, the name or prefix of a group")
        if isinstance(deps, str):
            deps = [deps]
        if deps is not None and not (isinstance(deps, list) and all(isinstance(r, str) for r in deps)):
            raise KanvasError(f"Task '{title}': \"{deps_key}\" must be a task ID or title, or a list of them")
        out_tasks.append({"title": title, "group": group or "", "desc": desc or "", "deps": deps or []})
    return out_groups, out_tasks


def cmd_batch(args):
    path = command_helpers.board_path(args)
    if not args.file and sys.stdin.isatty():
        raise KanvasError("Pipe the batch JSON into stdin, or pass --file PATH")
    raw = command_helpers.read_input(None, use_stdin=not args.file, file_path=args.file, what="batch")
    try:
        spec = json.loads(raw)
    except json.JSONDecodeError as e:
        raise KanvasError(f"Batch is not valid JSON: {e}")
    groups, items = batch_items(spec)

    def op(board):
        new_groups, new_tasks, titles = [], [], {}
        for name, prefix in groups:
            group, created = board_model.add_group(board, name, prefix)
            if created:
                new_groups.append(group)
        for item in items:
            try:
                group = board_model.find_group(board, item["group"]) if item["group"] else None
                deps = [resolve_ref(board, r, titles) for r in item["deps"]]
            except KanvasError as e:
                raise KanvasError(f"Task '{item['title']}': {e}")
            t = board_model.add_task(board, item["title"], group, item["desc"], deps, by=command_helpers.actor(args))
            titles[t["title"].lower()] = t["id"]
            new_tasks.append(t)
        return new_groups, new_tasks

    new_groups, new_tasks = board_files.mutate(path, op)
    for g in new_groups:
        print(f"+ group {g['name']} [{g['id']}]")
    for t in new_tasks:
        deps = f"  (after {', '.join(t['deps'])})" if t["deps"] else ""
        print(f"+ {t['id']}  {t['title']}{deps}")
    one = len(new_tasks) == 1
    print(f"Proposed {len(new_tasks)} task{'' if one else 's'}. A human must approve {'it' if one else 'them'} before work starts.")


def cmd_depend(args):
    path = command_helpers.board_path(args)

    def op(board):
        t = board_model.find_task(board, args.id)
        if t["state"] == "done":
            raise KanvasError(f"{t['id']} is done; dependencies can no longer change")
        before = board_model.yolo_cover(board)
        added = []
        for ref in args.on:
            d = board_model.find_task(board, ref)
            if d["id"] in t["deps"]:
                continue
            if board_model.depends_on(board, d["id"], t["id"]):
                raise KanvasError(f"{t['id']} cannot depend on {d['id']}: that would create a circular dependency")
            t["deps"].append(d["id"])
            added.append(d["id"])
        cover = board_model.yolo_cover(board)
        joined = [x["id"] for x in board["tasks"]
                  if x["state"] == "proposed" and x["id"].upper() in cover and x["id"].upper() not in before]
        return t, added, board_model.view_state(t, board_model.task_map(board)), joined

    t, added, vs, joined = board_files.mutate(path, op)
    if not added:
        print(f"{t['id']} already depends on {', '.join(args.on)}")
        return
    print(f"{t['id']} now depends on {', '.join(added)}" + (" (blocked until they are done)" if vs == "blocked" else ""))
    if joined:
        print(f"YOLO does not approve proposals linked into its chain: ask the human to approve {', '.join(joined)} in the board.")


def find_proposal(board, ref):
    """A task agents may still change: one that is still proposed."""
    t = board_model.find_task(board, ref)
    if t["state"] != "proposed":
        raise KanvasError(f"{t['id']} is approved ({t['state']}); only a human can change it now, in the board")
    return t


def cmd_edit(args):
    path = command_helpers.board_path(args)
    has_desc = args.new_desc is not None or args.stdin or bool(args.file)
    desc = command_helpers.read_input(args.new_desc, args.stdin, args.file, "description") if has_desc else None
    note = command_helpers.read_input(args.message, what="note") if args.message else ""
    if args.title is None and args.group is None and not has_desc:
        raise KanvasError("Nothing to change: give --title, --group, or a description (--desc, --stdin or --file)")

    def op(board):
        t = find_proposal(board, args.id)
        requested = board_model.change_request(t)
        changed = []
        if args.title is not None:
            title = " ".join(args.title.split())
            if not title:
                raise KanvasError("Task title is empty")
            if title != t["title"]:
                t["title"] = title
                changed.append("title")
        if args.group is not None:
            gid = None if args.group in ("-", "") else board_model.find_group(board, args.group)["id"]
            if gid != t.get("group"):
                t["group"] = gid
                changed.append("group")
        if desc is not None and desc != t.get("desc", ""):
            t["desc"] = desc
            changed.append("description")
        if note:
            board_model.add_note(t, note, command_helpers.actor(args))
        return t, changed, requested

    t, changed, requested = board_files.mutate(path, op)
    what = " and ".join([", ".join(changed[:-1]), changed[-1]] if len(changed) > 1 else changed) or "nothing (it already read that way)"
    print(f"Revised {t['id']}: {what}{', with a note' if note else ''}")
    if requested and board_model.change_request(t):
        print(f"The human's request for changes on {t['id']} stays open until you say what you changed: "
              f"`{installation.command_line('note ' + t['id'])} \"...\"`, or -m with your next edit.")
    elif requested:
        print(f"This answers the human's request for changes on {t['id']}.")


def cmd_withdraw(args):
    path = command_helpers.board_path(args)

    def op(board):
        gone = []
        for ref in args.ids:
            t = find_proposal(board, ref)
            if t["id"] not in gone:
                gone.append(t["id"])
        keys = {g.upper() for g in gone}
        for t in board["tasks"]:
            if t["id"].upper() in keys:
                continue
            waiting = [d for d in t.get("deps", []) if d.upper() in keys]
            if waiting and t["state"] != "proposed":
                raise KanvasError(f"{t['id']} is approved and depends on {', '.join(waiting)}; "
                                  "ask the human to remove that dependency first")
        rewired = []
        for t in board["tasks"]:
            kept = [d for d in t.get("deps", []) if d.upper() not in keys]
            if len(kept) != len(t.get("deps", [])):
                t["deps"] = kept
                rewired.append(t["id"])
        board["tasks"] = [t for t in board["tasks"] if t["id"].upper() not in keys]
        rewired = [r for r in rewired if r.upper() not in keys]
        return gone, rewired

    gone, rewired = board_files.mutate(path, op)
    print(f"Withdrew {', '.join(gone)}" + (f"; {', '.join(rewired)} no longer depend on them" if rewired else ""))


def cmd_undepend(args):
    path = command_helpers.board_path(args)

    def op(board):
        t = find_proposal(board, args.id)
        keys = {str(r).strip().upper() for r in args.on}
        removed = [d for d in t["deps"] if d.upper() in keys]
        missing = [r for r in args.on if str(r).strip().upper() not in {d.upper() for d in t["deps"]}]
        if missing:
            raise KanvasError(f"{t['id']} does not depend on {', '.join(missing)}")
        t["deps"] = [d for d in t["deps"] if d.upper() not in keys]
        return t, removed

    t, removed = board_files.mutate(path, op)
    print(f"{t['id']} no longer depends on {', '.join(removed)}")
