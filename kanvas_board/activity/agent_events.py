import hashlib
import json
import os
import re
import sys
import threading
import time

from kanvas_board import text_files, user_state
from kanvas_board.board import board_files, board_model
from kanvas_board.activity import orca_activity
from kanvas_board.activity.orca_activity import ActivityError


RECORD_EVERY = 5.0
RECORD_TICK = 0.5
EVENTS_KEPT = 500
LOST_AGENT_KEPT = 86400
STUCK_STATES = ("blocked", "waiting")
ROLE_NAME = re.compile(r"^(\S+) · ([A-Za-z]+)$")
KNOWN_FIELDS = ("state", "sub", "parent", "parent_name", "name", "type", "where", "tasks", "title")
EVENT_FIELDS = ("seq", "at", "kind", "state", "name", "type", "top", "parent_name", "where", "tasks", "title")


def short_text(value):
    return value[:200] if isinstance(value, str) else ""


def worktree_label(worktree):
    branch = short_text(worktree.get("branch")).replace("refs/heads/", "")
    return short_text(worktree.get("displayName")) or branch or "worktree"


def worktree_role(worktree):
    match = ROLE_NAME.match(short_text(worktree.get("displayName")))
    return match.group(2) if match and match.group(1) in worktree["tasks"] else None


def listed_agents(worktrees):
    queue = [(agent, i, None) for i, worktree in enumerate(worktrees) for agent in worktree["agents"]]
    found = {}
    for agent, i, above in queue:
        pane = str(agent.get("paneKey") or f"{worktrees[i].get('worktreeId') or i}:{len(found)}")
        if pane not in found:
            parent = agent.get("parentPaneKey") or above
            found[pane] = (agent, i, str(parent) if parent else None)
        queue.extend((child, i, pane) for child in agent["children"])
    return found


def inherited_tasks(worktrees, agents):
    by_id = {w["worktreeId"]: i for i, w in enumerate(worktrees) if w.get("worktreeId")}
    above = {}
    for i, worktree in enumerate(worktrees):
        parent = by_id.get(worktree.get("parentWorktreeId"))
        if parent is None or parent == i:
            bosses = [agents[boss][1] for _, (_, at, boss) in sorted(agents.items()) if at == i and boss in agents]
            parent = next((b for b in bosses if b != i), None)
        above[i] = parent

    def tasks_of(i):
        seen = set()
        while i is not None and i not in seen:
            if worktrees[i]["tasks"]:
                return worktrees[i]["tasks"]
            seen.add(i)
            i = above[i]
        return []
    return [tasks_of(i) for i in range(len(worktrees))]


def agent_entries(worktrees):
    agents = listed_agents(worktrees)
    tasks = inherited_tasks(worktrees, agents)
    names = {}
    for pane, (agent, i, parent) in agents.items():
        outside = parent not in agents or agents[parent][1] != i
        role = worktree_role(worktrees[i]) if outside else None
        names[pane] = " · ".join(filter(None, (role, short_text(agent.get("agentType")) or "agent")))
    entries = {}
    for pane, (agent, i, parent) in agents.items():
        parent = parent if parent in agents and parent != pane else None
        shared = {"where": worktree_label(worktrees[i]), "tasks": tasks[i], "title": short_text(agent.get("taskTitle"))}
        entries[pane] = dict(shared, state=short_text(agent.get("state")), sub=False, parent=parent,
                             parent_name=names.get(parent), name=names[pane],
                             type=short_text(agent.get("agentType")) or "agent")
        for n, sub in enumerate(agent["subagents"]):
            kind = short_text(sub.get("agentType")) or "agent"
            entries[f"{pane}/{sub.get('id') or n}"] = dict(
                shared, state=short_text(sub.get("state")), sub=True, parent=pane, parent_name=names[pane],
                name=f"{kind} subagent", type=kind)
    return entries


def appearance_changes(entry):
    if entry["state"] == "done":
        return []
    first = "child" if entry["parent"] else "started"
    return [first, "blocked"] if entry["state"] in STUCK_STATES else [first]


def state_changes(was, state):
    if state in STUCK_STATES:
        return [] if was in STUCK_STATES else ["blocked"]
    if state == "working":
        return ["resumed"] if was in STUCK_STATES else ["started"] if was == "done" else []
    return ["finished"] if state == "done" and was != "done" else []


def departure_change(entry, current, known):
    if entry["state"] == "done":
        return None
    if entry["sub"]:
        parent = known.get(entry["parent"])
        if entry["parent"] in current or entry["state"] == "idle" or (parent and parent["state"] == "done"):
            return "finished"
    return "disappeared"


def compare_agents(known, current, trusted, now):
    changes, merged = [], {}
    for key, entry in current.items():
        before = known.get(key)
        if before and not entry["parent"] and before["parent"]:
            entry = dict(entry, parent=before["parent"], parent_name=before["parent_name"])
        never_ran = not before or "never_ran" in before
        kinds = appearance_changes(entry) if never_ran else state_changes(before["state"], entry["state"])
        changes.extend((kind, entry) for kind in kinds)
        merged[key] = {field: entry[field] for field in KNOWN_FIELDS}
        if never_ran and entry["state"] == "done":
            merged[key]["never_ran"] = True
    for key, entry in known.items():
        if key in current:
            continue
        if "lost" in entry or not trusted:
            lost = entry.get("lost", now)
            if now - lost < LOST_AGENT_KEPT:
                merged[key] = dict(entry, lost=lost)
            continue
        kind = departure_change(entry, current, known)
        if kind:
            changes.append((kind, entry))
    return changes, merged


def read_agent_log(path):
    try:
        data = json.loads(text_files.read_text_file(path))
        seq, known, events = (data[k] for k in ("seq", "known", "events"))
        sound = (type(seq) is int
                 and all(set(KNOWN_FIELDS) <= set(e) and isinstance(e["tasks"], list)
                         and isinstance(e.get("lost", 0), (int, float)) for e in known.values())
                 and all(set(EVENT_FIELDS) <= set(e) and type(e["seq"]) is int and isinstance(e["tasks"], list)
                         for e in events))
        if sound:
            return seq, known, events[-EVENTS_KEPT:]
    except FileNotFoundError:
        return 0, {}, []
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    print(f"Could not read the agent events in {path}; starting a new list", file=sys.stderr, flush=True)
    return 0, {}, []


class AgentLog:

    def __init__(self, path, board):
        self.path = path
        self.board = board
        self.lock = threading.Lock()
        self.interrupted = True
        self.seq, self.known, self.events = read_agent_log(path)

    def observe(self, activity):
        with self.lock:
            if not activity["available"]:
                self.interrupted = True
                return
            trusted = not activity["truncated"] and not self.interrupted
            changes, known = compare_agents(self.known, agent_entries(activity["worktrees"]), trusted, time.time())
            changed = bool(changes) or known != self.known
            self.interrupted, self.known = False, known
            for kind, entry in changes:
                self.seq += 1
                event = {field: entry.get(field) for field in EVENT_FIELDS}
                event.update(seq=self.seq, at=board_model.now_iso(), kind=kind, top=not entry["sub"] and not entry["parent"])
                self.events.append(event)
            del self.events[:-EVENTS_KEPT]
            if changed:
                self.save()

    def save(self):
        data = {"board": self.board, "seq": self.seq, "known": self.known, "events": self.events}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            text_files.write_text_atomic(self.path, json.dumps(data) + "\n")
        except OSError as e:
            print(f"Could not keep the agent events in {self.path}: {e}", file=sys.stderr, flush=True)

    def after(self, seq):
        with self.lock:
            return {"last": self.seq, "events": [e for e in self.events if e["seq"] > seq]}


class AgentRecorder:

    def __init__(self, server):
        self.server = server
        self.folder = os.path.join(os.path.dirname(user_state.state_file()), "events")
        self.lock = threading.Lock()
        self.logs = {}
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def log(self, board):
        with self.lock:
            if board not in self.logs:
                name = hashlib.sha1(os.fsencode(board_files.path_key(board))).hexdigest()[:20]
                self.logs[board] = AgentLog(os.path.join(self.folder, f"{name}.json"), board)
            return self.logs[board]

    def run(self):
        seen = None
        while not self.stopped.wait(RECORD_TICK):
            try:
                seen = self.record(seen)
            except Exception as e:
                print(f"Could not record the agent events: {e!r}", file=sys.stderr, flush=True)

    def record(self, seen):
        with self.server.boards_lock:
            boards = list(self.server.boards.values())
        with self.lock:
            for board in set(self.logs) - set(boards):
                del self.logs[board]
        if not boards:
            return seen
        reader = self.server.orca
        if reader.read_at is None or time.monotonic() - reader.read_at >= RECORD_EVERY:
            try:
                reader.read()
            except ActivityError:
                pass
        read_at = reader.read_at
        if read_at != seen:
            for board in boards:
                self.log(board).observe(orca_activity.board_activity(board, reader))
        return read_at

    def stop(self):
        self.stopped.set()
        self.thread.join(orca_activity.ORCA_TIMEOUT * 2)
