import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from kanvas_board.board import board_files
from kanvas_board.errors import KanvasError


ORCA_ARGS = ("worktree", "ps", "--limit", "10000", "--json")
ORCA_TIMEOUT = 5.0
ORCA_MAX_AGE = 2.0
WORKTREE_FIELDS = ("worktreeId", "branch", "displayName", "linkedPR", "parentWorktreeId", "childWorktreeIds")
AGENT_FIELDS = ("paneKey", "parentPaneKey", "state", "stateStartedAt", "agentType", "taskTitle", "toolName",
                "lastAssistantMessage")
SUBAGENT_FIELDS = ("id", "state", "startedAt", "agentType")


class ActivityError(Exception):
    pass


def command_output(name, args, timeout):
    exe = shutil.which(name)
    if not exe:
        raise ActivityError(f"{name} is not installed or not on the PATH")
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                                  timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ActivityError(f"{name} took more than {timeout:g} s")
        except OSError as e:
            raise ActivityError(f"{name} could not be run: {e.strerror}")
        if proc.returncode:
            raise ActivityError(f"{name} failed with exit code {proc.returncode}")
        out.seek(0)
        return out.read()


def dict_items(value):
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def orca_worktrees():
    output = command_output("orca", ORCA_ARGS, ORCA_TIMEOUT)
    try:
        result = json.loads(output.decode("utf-8"))["result"]
        rows = result["worktrees"]
        truncated = bool(result.get("truncated"))
    except (ValueError, KeyError, TypeError):
        rows = None
    if not isinstance(rows, list):
        raise ActivityError("orca did not answer with a list of worktrees")
    return dict_items(rows), truncated


class OrcaReader:
    def __init__(self):
        self.lock = threading.Lock()
        self.read_at = None
        self.answer = None
        self.reason = None

    def read(self):
        with self.lock:
            if self.read_at is None or time.monotonic() - self.read_at >= ORCA_MAX_AGE:
                try:
                    self.answer, self.reason = orca_worktrees(), None
                except ActivityError as e:
                    self.reason = str(e)
                self.read_at = time.monotonic()
            if self.reason is not None:
                raise ActivityError(self.reason)
            return self.answer


def repository_worktrees(folder):
    try:
        output = command_output("git", ("-C", folder, "worktree", "list", "--porcelain"), ORCA_TIMEOUT)
    except ActivityError as e:
        raise ActivityError(f"Could not list the worktrees of the board's repository: {e}")
    prefix = b"worktree "
    return {board_files.path_key(os.fsdecode(line[len(prefix):])) for line in output.splitlines() if line.startswith(prefix)}


def linked_tasks(task_ids, names):
    names = [n for n in names if isinstance(n, str)]
    return [tid for tid in task_ids
            if any(re.search(rf"(?<![A-Za-z0-9]){re.escape(tid)}(?![A-Za-z0-9])", n) for n in names)]


def agent_activity(agent):
    out = {key: agent.get(key) for key in AGENT_FIELDS}
    out["subagents"] = [{key: s.get(key) for key in SUBAGENT_FIELDS} for s in dict_items(agent.get("subagents"))]
    out["children"] = [agent_activity(child) for child in dict_items(agent.get("children"))]
    return out


def worktree_activity(row, task_ids):
    out = {key: row.get(key) for key in WORKTREE_FIELDS}
    out["tasks"] = linked_tasks(task_ids, (row.get("branch"), row.get("displayName")))
    out["agents"] = [agent_activity(agent) for agent in dict_items(row.get("agents"))]
    return out


def board_activity(board, reader):
    try:
        rows, truncated = reader.read()
        own = repository_worktrees(os.path.dirname(os.path.abspath(board)))
    except ActivityError as e:
        return {"available": False, "reason": str(e)}
    try:
        task_ids = [t["id"] for t in board_files.load_board(board)["tasks"]]
    except (KanvasError, OSError):
        task_ids = []
    worktrees = [worktree_activity(row, task_ids) for row in rows
                 if row.get("hostId", "local") == "local"
                 and isinstance(row.get("path"), str) and board_files.path_key(row["path"]) in own]
    return {"available": True, "truncated": truncated, "worktrees": worktrees}
