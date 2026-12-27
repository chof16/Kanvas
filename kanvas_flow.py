#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
import unicodedata
from collections import namedtuple
from contextlib import contextmanager

import kanvas

HERE = os.path.dirname(os.path.abspath(__file__))
KANVAS_PY = os.path.join(HERE, "kanvas.py")
NAME = "kanvas-flow"
CONFIG_FILE = "kanvas-flow.json"
BRANCH_PREFIX = "tarea/"
SOURCE_FILE = "source.json"
SCRATCH_PREFIX = f"{NAME}/planner/"
NOT_CREATED, KEPT = "not created", "kept"
FRONTMATTER = re.compile(r"\A---\n.*?^---[ \t]*$", re.S | re.M)
ROLE_RULES = {
    "planner": 'End the description with a list under "## Tests to implement" and one under "## Flows to test". '
               "Change and commit nothing in your folder.",
    "coder": "Read a file yourself before you edit it, whatever a summary says.",
    "reviewer": "Read the actual diff of the branch against where it started yourself. Never judge it from a summary.",
    "simplifier": "Your reading summary says what each changed file does and what needs refactoring. "
                  "Read a file yourself before you edit it.",
}
SUMMARY_REQUIRED = ("planner", "simplifier")

STEPS_AFTER_CODER = (("reviewer", "the review"), ("simplifier", "the Simplifier"), ("retest", "the retest"))
NETWORK_TIMEOUT = 120
CREDENTIALS = re.compile(r"(?<=://)[^/\s]+@")
MISSING_PERMISSION = re.compile(r"not accessible by|required scopes|must be a collaborator|"
                                r"does not have the correct permissions|HTTP 403", re.I)
PERMISSION_HINT = ('The token that gh uses cannot open pull requests. It needs the permission '
                   '"Pull requests: Read and write" (a classic token needs the "repo" scope).')
TEMPLATE_PATHS = (".github/pull_request_template.md", "pull_request_template.md", "docs/pull_request_template.md")
TEMPLATE_HEADINGS = (("Not tested", re.compile(r"not tested|untested", re.I)),
                     ("Tests and flows", re.compile(r"\btest|\bverif", re.I)),
                     ("Summary", re.compile(r"summary|description|^what\b|^changes\b", re.I)))
HEADING_RE = re.compile(r"^#{1,6}\s+(.+)")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)

ACTIVE = ("worktree", "code", "review", "simplify", "retest")
ROLE_OF = {"code": "coder", "review": "reviewer", "simplify": "simplifier", "retest": "retest"}
AGENT_ROLES = ("planner", "coder", "reviewer", "simplifier")
ROLE_NAMES = (*AGENT_ROLES, "retest", "ready")
PARENT_SELECTORS = ("id:", "path:", "branch:", "name:", "issue:", "identity:", "folder:", "worktree:")

LIST_HEADINGS = (("T", "tests to implement"), ("F", "flows to test"))
ITEM_RE = re.compile(r"^ ?(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s*)?(\S.*)$")
NO_LISTS = ('Not started: the description needs two lists, under "Tests to implement" and "Flows to test". '
            "Add them and the dispatcher starts it.")

DEFAULT_ROLE = {"runner": "orca", "agent": "claude", "model": "claude-sonnet-5-6", "effort": "high",
                "reader": "claude-haiku-5-5"}
DEFAULTS = {
    "parallel": 2,
    "max_loops": 3,
    "base_branch": "origin/main",
    "poll_seconds": 5,
    "start_grace_seconds": 30,
    "idle_grace_seconds": 900,
    "run_timeout_seconds": 7200,
    "test_command": [],
    "share_summaries": False,
    "pull_requests": False,
    "skills_folder": "~/.agents/skills",
    "orca_command": "orca",
    "parent_worktree": None,
    "roles": {role: DEFAULT_ROLE for role in AGENT_ROLES},
}

RunSpec = namedtuple("RunSpec", "key task_id role agent model effort cwd prompt result_path command")


class FlowError(Exception):
    pass


class Refused(FlowError):
    pass


def load_config(path=None):
    config = json.loads(json.dumps(DEFAULTS))
    if path:
        try:
            data = json.loads(kanvas.read_text_file(path))
            roles = data.pop("roles", {})
            unknown = sorted(set(data) - set(config)) + sorted(set(roles) - set(AGENT_ROLES))
            unknown += sorted({key for settings in roles.values() for key in set(settings) - set(DEFAULT_ROLE)})
        except (OSError, ValueError, AttributeError, TypeError) as e:
            raise FlowError(f"Cannot read the config {path}: {e}")
        if unknown:
            raise FlowError(f"Unknown setting in {path}: {', '.join(unknown)}")
        config.update(data)
        for role, settings in roles.items():
            if settings.get("agent", DEFAULT_ROLE["agent"]) != DEFAULT_ROLE["agent"]:
                config["roles"][role].update(model="", effort="", reader="")
            config["roles"][role].update(settings)
    for key in ("parallel", "max_loops"):
        if not isinstance(config[key], int) or config[key] < 1:
            raise FlowError(f"'{key}' must be a whole number of 1 or more")
    for key in ("share_summaries", "pull_requests"):
        if not isinstance(config[key], bool):
            raise FlowError(f"'{key}' must be true or false")
    folder = config["skills_folder"]
    if not isinstance(folder, str) or not os.path.isabs(os.path.expanduser(folder)):
        raise FlowError("'skills_folder' must be an absolute path, or one that starts with ~")
    parent = config["parent_worktree"]
    if parent is not None and not names_a_worktree(parent):
        raise FlowError(f"'parent_worktree' in {path} must be 'none', an Orca worktree selector such as "
                        "'branch:main' or 'path:/folder', or an absolute path")
    for role, settings in config["roles"].items():
        if not all(isinstance(value, str) for value in settings.values()):
            raise FlowError(f"Role {role}: every setting must be text")
        if settings["effort"] and not settings["model"]:
            raise FlowError(f"Role {role}: 'effort' needs a 'model'")
    return config


def names_a_worktree(value):
    if not isinstance(value, str):
        return False
    if value.startswith(PARENT_SELECTORS):
        return value.partition(":")[2] != ""
    return value == "none" or os.path.isabs(os.path.expanduser(value))


def parent_selector(setting, started_from):
    if setting == "none":
        return None
    if setting is None:
        return f"id:{started_from}" if started_from else None
    return setting if setting.startswith(PARENT_SELECTORS) else f"path:{os.path.expanduser(setting)}"


def role_name(task_id, role):
    return f"{task_id} · {role.title()}"


def slugify(title, limit=40):
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:limit].strip("-") or "task"


def branch_name(task_id, title):
    return f"{BRANCH_PREFIX}{task_id}-{slugify(title)}"


def checklist(description):
    found = {prefix: [] for prefix, _ in LIST_HEADINGS}
    headings = {heading: prefix for prefix, heading in LIST_HEADINGS}
    section = None
    for line in description.splitlines():
        title = line.strip().strip("#*_ ").rstrip(":").strip("*_ ").lower()
        item = ITEM_RE.match(line)
        if title in headings:
            section = headings[title]
        elif item and section:
            found[section].append(item.group(1).strip())
        elif line.strip() and not line[0].isspace():
            section = None
    if not all(found.values()):
        return []
    return [(f"{prefix}{number}", text) for prefix, _ in LIST_HEADINGS
            for number, text in enumerate(found[prefix], 1)]


def git(cwd, *args):
    proc = subprocess.run(["git", "-C", cwd, *args], capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise FlowError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def revision_range(since, until):
    if not since or not until:
        raise FlowError("A git range needs both ends: git reads an empty one as HEAD")
    return "..".join((since, until))


def user_folder(windows_variable, variable, default):
    if os.name == "nt":
        root = os.environ.get(windows_variable) or os.path.expanduser("~")
    else:
        root = os.environ.get(variable) or os.path.expanduser(default)
    return os.path.join(root, NAME)


def state_root():
    if os.environ.get("KANVAS_FLOW_HOME"):
        return os.environ["KANVAS_FLOW_HOME"]
    return user_folder("LOCALAPPDATA", "XDG_STATE_HOME", "~/.local/state")


def board_key(board, repo):
    digest = hashlib.sha1(os.path.realpath(board).encode("utf-8")).hexdigest()[:10]
    return f"{os.path.basename(repo)}-{digest}"


def default_state_dir(board, repo):
    return os.path.join(state_root(), board_key(board, repo))


def user_config_path(board, repo):
    return os.path.join(user_folder("APPDATA", "XDG_CONFIG_HOME", "~/.config"), f"{board_key(board, repo)}.json")


def settings_path(explicit, board, repo):
    if explicit:
        return os.path.abspath(explicit)
    found = (os.path.join(repo, CONFIG_FILE), user_config_path(board, repo))
    return next((path for path in found if os.path.isfile(path)), None)


def try_lock(path):
    db = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        db.close()
        return None
    return db


def send_back(board, ref, reason, by=NAME):
    task = kanvas.find_task(board, ref)
    if task["state"] != "review":
        raise kanvas.KanvasError(f"{task['id']} is {task['state']}; only a task in review can be sent back")
    kanvas.add_note(task, f"Sent back: {reason}", by)
    task["state"] = "doing"
    task["started"] = {"at": kanvas.now_iso(), "by": by}
    return task


def external(cwd, args, text=""):
    program = shutil.which(args[0])
    if not program:
        raise FlowError(f"'{args[0]}' is not on PATH")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    try:
        proc = subprocess.run([program, *args[1:]], cwd=cwd, input=text, capture_output=True, encoding="utf-8",
                              errors="replace", env=env, timeout=NETWORK_TIMEOUT, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FlowError(f"{args[0]} gave no answer: {type(e).__name__}")
    if proc.returncode:
        raise Refused(CREDENTIALS.sub("", (proc.stderr.strip() or proc.stdout.strip())[-1500:]))
    return proc.stdout.strip()


def remote_and_branch(repo, base_branch):
    remotes = git(repo, "remote").split()
    for remote in remotes:
        if base_branch.startswith(f"{remote}/"):
            return remote, base_branch[len(remote) + 1:]
    if not remotes:
        raise FlowError("The repository has no git remote to push to")
    tracked = git(repo, "config", "--default", "", "--get", f"branch.{base_branch}.remote")
    preferred = next((remote for remote in (tracked, "origin") if remote in remotes), remotes[0])
    return preferred, base_branch


def push_branch(repo, remote, branch):
    try:
        external(repo, ["git", "push", "--no-follow-tags", "--recurse-submodules=no", remote,
                        f"refs/heads/{branch}:refs/heads/{branch}"])
    except FlowError as e:
        raise FlowError(f"The push of {branch} to {remote} failed:\n{e}")


def pull_request(repo, remote, base, branch, title, body):
    url = CREDENTIALS.sub("", git(repo, "remote", "get-url", "--push", remote))
    tip = git(repo, "rev-parse", f"refs/heads/{branch}")
    where = ["--repo", url, "--head", branch, "--base", base]
    try:
        listed = external(repo, ["gh", "pr", "list", *where, "--state", "all", "--json",
                                 "url,state,headRefOid,isCrossRepository"])
        for found in json.loads(listed):
            if not found["isCrossRepository"] and (found["state"] == "OPEN" or found["headRefOid"] == tip):
                return found["url"]
        return external(repo, ["gh", "pr", "create", *where, "--title", title, "--body-file", "-"], body).split()[-1]
    except (FlowError, ValueError, KeyError, TypeError, IndexError) as e:
        hint = f"\n{PERMISSION_HINT}" if MISSING_PERMISSION.search(str(e)) else ""
        raise FlowError(f"The pull request against {base} could not be opened:\n{e}{hint}")


def pull_request_template(repo, branch):
    files = {name.lower(): name for name in git(repo, "ls-tree", "-r", "--name-only", branch).splitlines()}
    name = next((files[path] for path in TEMPLATE_PATHS if path in files), None)
    return git(repo, "show", f"{branch}:{name}") if name else ""


def fill_template(template, contents):
    lines, pending = [], dict(contents)
    for line in HTML_COMMENT.sub("", template).splitlines():
        lines.append(line)
        heading = HEADING_RE.match(line)
        if heading:
            title = next((title for title, words in TEMPLATE_HEADINGS
                          if title in pending and words.search(heading.group(1))), None)
            if title:
                lines += ["", pending.pop(title), ""]
    for title, text in pending.items():
        lines += ["", f"## {title}", "", text]
    return "\n".join(lines).strip() + "\n"


class Workspaces:
    def __init__(self, repo, base_branch):
        self.repo, self.base = repo, base_branch

    def checkouts(self):
        path = None
        for line in git(self.repo, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                path = line[len("worktree "):]
            elif line.startswith("branch refs/heads/"):
                yield os.path.normpath(path), line[len("branch refs/heads/"):]

    def find(self, task_id):
        return next((c for c in self.checkouts() if c[1].startswith(f"{BRANCH_PREFIX}{task_id}-")), None)

    def at(self, branch):
        return next((path for path, name in self.checkouts() if name == branch), None)

    def remove(self, path):
        raise NotImplementedError

    def branches(self, task_id):
        out = git(self.repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{BRANCH_PREFIX}")
        return [b for b in out.splitlines() if b.startswith(f"{BRANCH_PREFIX}{task_id}-")]

    def create(self, branch):
        raise NotImplementedError

    def display_name(self, path):
        return None

    def rename(self, path, name):
        raise NotImplementedError


def orca_call(command, args, timeout=180):
    program = shutil.which(command)
    what = f"orca {' '.join(args[:2])}"
    if not program:
        raise Refused(f"'{command}' is not on PATH")
    try:
        proc = subprocess.run([program, *args, "--json"], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
        data = json.loads(proc.stdout)
        ok = data.get("ok")
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError) as e:
        raise FlowError(f"{what} gave no answer: {type(e).__name__}")
    if not ok:
        error = json.dumps(data.get("error"))[:500]
        unsure = "timeout" in error.lower() or "operationId" in error
        raise (FlowError if unsure else Refused)(f"{what} failed: {error}")
    return data.get("result") or {}


class OrcaWorkspaces(Workspaces):
    def __init__(self, repo, base_branch, call, parent_setting=None):
        super().__init__(repo, base_branch)
        self.call, self.parent_setting = call, parent_setting

    def create(self, branch):
        args = ["worktree", "create", "--repo", f"path:{self.repo}", "--name", branch.replace("/", "-"),
                "--branch", branch, "--base-branch", self.base]
        parent = parent_selector(self.parent_setting, os.environ.get("ORCA_WORKTREE_ID"))
        refusal = None
        if parent:
            try:
                self.call(args + ["--parent-worktree", parent])
                return None
            except Refused as e:
                if git(self.repo, "for-each-ref", f"refs/heads/{branch}"):
                    raise
                refusal = f"Created without the parent {parent}: {e}"
        self.call(args + ["--no-parent"])
        return refusal

    def display_name(self, path):
        worktree = self.call(["worktree", "show", "--worktree", f"path:{path}"]).get("worktree") or {}
        return worktree.get("displayName") or ""

    def rename(self, path, name):
        self.call(["worktree", "set", "--worktree", f"path:{path}", "--display-name", name])

    def remove(self, path):
        self.call(["worktree", "rm", "--worktree", f"path:{path}"])


class Runner:
    def start(self, spec):
        raise NotImplementedError

    def poll(self, handle, spec):
        raise NotImplementedError

    def alive(self, spec):
        return None

    def read(self, handle):
        return ""

    def close(self, handle):
        return True


class OrcaRunner(Runner):
    def __init__(self, call, command="orca"):
        self.call, self.command = call, command

    def start(self, spec):
        args = ["agent", "launch", "--agent", spec.agent, "--worktree", f"path:{spec.cwd}", "--surface", "terminal",
                "--prompt", spec.prompt]
        if spec.model:
            args += ["--model", spec.model] + (["--effort", spec.effort] if spec.effort else [])
        result = self.call(args)
        launch = result.get("launch") or result
        handle = (launch.get("outcome") or {}).get("handle") or result.get("agentTerminalHandle")
        if not handle:
            raise FlowError("orca agent launch returned no terminal handle")
        return handle

    def _terminals(self, cwd):
        return self.call(["terminal", "list", "--worktree", f"path:{cwd}"]).get("terminals", [])

    def poll(self, handle, spec):
        try:
            terminals = self._terminals(spec.cwd)
            terminal = next((t for t in terminals if t.get("handle") == handle), None)
            if not terminal:
                return "unknown" if any(t.get("agentIdentity") for t in terminals) else "exited"
            pane = f"{terminal.get('tabId')}:{terminal.get('leafId')}"
            agents = self.call(["agent", "list", "--worktree", f"path:{spec.cwd}"]).get("agents", [])
        except FlowError:
            return "unknown"
        agent = next((a for a in agents if a.get("paneKey") == pane), None)
        if not agent:
            return "running" if terminal.get("agentIdentity") else "idle"
        return {"blocked": "waiting", "waiting": "waiting", "done": "idle"}.get(agent.get("state"), "running")

    def alive(self, spec):
        try:
            return any(t.get("agentIdentity") for t in self._terminals(spec.cwd))
        except FlowError:
            return None

    def read(self, handle):
        try:
            proc = subprocess.run([shutil.which(self.command) or self.command, "terminal", "read", "--terminal", handle],
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return proc.stdout

    def close(self, handle):
        try:
            self.call(["terminal", "close", "--terminal", handle, "--tab"])
        except FlowError:
            return False
        return True


class CommandRunner(Runner):
    def __init__(self):
        self.procs = []

    def _lock(self, spec):
        return os.path.splitext(spec.result_path)[0] + ".lock"

    def start(self, spec):
        lock = self._lock(spec)
        args = [sys.executable, os.path.abspath(__file__), "_exec", spec.result_path, lock, spec.cwd, *spec.command]
        env = {k: v for k, v in os.environ.items() if k != "KANVAS_BOARD"}
        flags = {"start_new_session": True} if os.name != "nt" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **flags)
        self.procs = [p for p in self.procs if p.poll() is None] + [proc]
        return lock

    def poll(self, handle, spec):
        if not os.path.exists(handle):
            return "exited"
        lock = try_lock(handle)
        if lock is None:
            return "running"
        lock.close()
        return "exited"

    def alive(self, spec):
        lock = self._lock(spec)
        return os.path.exists(lock) and self.poll(lock, spec) == "running"

    def close(self, handle):
        return self.poll(handle, None) != "running"


def write_result(path, status, summary):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"status": status, "summary": summary}, f)
    os.replace(tmp, path)


def exec_command(argv):
    result, lock_path, cwd, command = argv[0], argv[1], argv[2], argv[3:]
    lock = sqlite3.connect(lock_path, timeout=30, isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    log = os.path.splitext(result)[0] + ".log"
    try:
        with open(log, "wb") as out:
            code = subprocess.call(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    except OSError as e:
        write_result(result, "fail", f"The test command did not start: {e}")
    else:
        with open(log, "rb") as f:
            tail = f.read()[-2000:].decode("utf-8", "replace")
        write_result(result, "ok" if code == 0 else "fail",
                     "Tests passed." if code == 0 else f"Tests failed (exit {code}):\n{tail}")
    lock.close()
    return 0


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, born TEXT NOT NULL, stage TEXT NOT NULL, branch TEXT, worktree TEXT,
    loops INTEGER NOT NULL DEFAULT 0, feedback TEXT NOT NULL DEFAULT '', mark INTEGER NOT NULL DEFAULT 0,
    started INTEGER NOT NULL DEFAULT 0, creating INTEGER NOT NULL DEFAULT 0, yolo_done INTEGER NOT NULL DEFAULT 0,
    reviewed INTEGER NOT NULL DEFAULT 0, merged_at REAL, pr TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    key TEXT PRIMARY KEY, task_id TEXT NOT NULL, born TEXT NOT NULL, role TEXT NOT NULL, state TEXT NOT NULL,
    runner TEXT NOT NULL, agent TEXT, model TEXT, effort TEXT, handle TEXT, cwd TEXT NOT NULL,
    result_path TEXT NOT NULL, summary TEXT, started REAL NOT NULL, idle_since REAL, ended REAL, head TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_run_per_task ON runs (task_id) WHERE state IN ('starting', 'running');
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at REAL, task_id TEXT, run_key TEXT, kind TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY, at REAL, run_key TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS waits (run_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, since REAL NOT NULL,
    notice TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scratch (run_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, branch TEXT NOT NULL, path TEXT,
    head TEXT, problem TEXT);
"""


class Store:
    def __init__(self, state_dir):
        os.makedirs(os.path.join(state_dir, "results"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(state_dir, "flow.db"), timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.depth = 0
        if "pr" not in [column["name"] for column in self.rows("PRAGMA table_info(tasks)")]:
            self.write("ALTER TABLE tasks ADD COLUMN pr TEXT")
            self.write("UPDATE tasks SET pr = 'before'")

    @contextmanager
    def atomic(self):
        self.depth += 1
        try:
            yield
        except BaseException:
            if self.depth == 1:
                self.db.rollback()
            raise
        else:
            if self.depth == 1:
                self.db.commit()
        finally:
            self.depth -= 1

    def rows(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def row(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def write(self, sql, *args):
        with self.atomic():
            self.db.execute(sql, args)

    def task(self, task_id):
        return self.row("SELECT * FROM tasks WHERE task_id = ?", task_id)

    def update(self, table, key, **values):
        column = "task_id" if table == "tasks" else "key"
        sets = ", ".join(f"{k} = ?" for k in values)
        self.write(f"UPDATE {table} SET {sets} WHERE {column} = ?", *values.values(), key)

    def active_run(self, task_id):
        return self.row("SELECT * FROM runs WHERE task_id = ? AND state IN ('starting', 'running')", task_id)

    def close(self):
        self.db.close()


def skill_name(role):
    return f"kanvas-{'reviewer' if role == 'retest' else role}"


def skill_path(folder, role):
    return os.path.join(os.path.expanduser(folder), skill_name(role), "SKILL.md")


def skill_body(path):
    try:
        text = kanvas.read_text_file(path).lstrip("\ufeff").replace("\r\n", "\n")
    except (OSError, ValueError, kanvas.KanvasError):
        return ""
    if text.startswith("---\n"):
        header = FRONTMATTER.match(text)
        text = text[header.end():] if header else ""
    return text.strip()


def retry_hint(role):
    return "Ask for changes on the proposal to try again." if role == "planner" else "Reply to try again."


class Dispatcher:
    def __init__(self, config, board, repo, state_dir, workspaces, runners, clock=time.time, out=print,
                 config_path=None, library=None):
        self.board_path, self.repo, self.state_dir = board, repo, state_dir
        self.summaries = os.path.join(state_dir, "summaries")
        self.library = library or os.path.join(state_root(), "library")
        digest = hashlib.sha1(os.path.realpath(repo).encode("utf-8")).hexdigest()[:10]
        self.project = f"{os.path.basename(repo)}-{digest}"
        self.workspaces, self.runners, self.clock, self.out = workspaces, runners, clock, out
        self.config_path, self.config_stamp = config_path, self.stamp(config_path)
        self.config = self.checked(config)
        self.store = Store(state_dir)
        self.board = None
        self.named = {}
        os.makedirs(self.summaries, exist_ok=True)
        self.published = False
        self.retried = False

    def close(self):
        self.store.close()

    def stamp(self, path):
        if not path or not os.path.isfile(path):
            return None
        status = os.stat(path)
        return status.st_mtime_ns, status.st_size

    def checked(self, config):
        for role, settings in config["roles"].items():
            if settings["runner"] not in self.runners:
                raise FlowError(f"Role {role}: no runner called '{settings['runner']}'")
        return config

    def skill(self, role):
        return skill_body(skill_path(self.config["skills_folder"], role))

    def require_skills(self):
        missing = [f"{skill_name(role)} (looked for {skill_path(self.config['skills_folder'], role)})"
                   for role in AGENT_ROLES if not self.skill(role)]
        if missing:
            raise FlowError("Missing or empty role skill, so nothing was started:\n  " + "\n  ".join(missing))

    def has_skill(self, task_id, role):
        if self.skill(role):
            return True
        name = skill_name(role)
        where = f"{self.config['skills_folder'].rstrip('/')}/{name}/SKILL.md"
        self.report(task_id, f"The skill {name} is missing or empty, so no {role} is started. Looked for {where}.")
        return False

    def reload_config(self):
        stamp = self.stamp(self.config_path)
        if stamp is None or stamp == self.config_stamp:
            return
        self.config_stamp = stamp
        try:
            self.config = self.checked(load_config(self.config_path))
        except FlowError as e:
            self.event("config", "not reloaded", str(e))
            return
        self.workspaces.base = self.config["base_branch"]
        self.workspaces.parent_setting = self.config["parent_worktree"]
        self.publish()
        self.event("config", "reloaded")

    def publish(self):
        self.published = True
        target = os.path.join(self.library, self.project)
        if not (self.config["share_summaries"] and self.config_path):
            shutil.rmtree(target, ignore_errors=True)
            return
        names = os.listdir(self.summaries)
        if not names:
            return
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, SOURCE_FILE), "w", encoding="utf-8") as f:
            json.dump({"config": self.config_path}, f)
        for name in names:
            shutil.copyfile(os.path.join(self.summaries, name), os.path.join(target, name))

    def shared_by_others(self):
        folders = []
        for name in sorted(os.listdir(self.library)) if os.path.isdir(self.library) else []:
            folder = os.path.join(self.library, name)
            try:
                source = json.loads(kanvas.read_text_file(os.path.join(folder, SOURCE_FILE)))["config"]
                if name != self.project and load_config(source)["share_summaries"]:
                    folders.append(folder)
            except (OSError, ValueError, KeyError, TypeError, FlowError):
                continue
        return folders

    def save_reading(self, run, reading):
        header = [f"# {run['task_id']} {run['role']}", "", f"- Project: {os.path.basename(self.repo)}",
                  f"- Repository: {self.repo}", f"- Commit: {run['head']}", "", reading, ""]
        with open(os.path.join(self.summaries, f"{run['task_id']}-{run['role']}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(header))
        self.publish()

    def reload(self):
        self.board = kanvas.load_board(self.board_path)

    def board_task(self, task_id):
        return kanvas.task_map(self.board).get(task_id.upper())

    def cli(self, *args, text=None):
        command = [sys.executable, KANVAS_PY, "--board", self.board_path, "--as", NAME, *args]
        if text is not None:
            command.append("--stdin")
        proc = subprocess.run(command, input=(text or "").encode("utf-8"), capture_output=True)
        self.reload()
        if proc.returncode:
            raise FlowError(proc.stderr.decode("utf-8", "replace").strip())

    def send_back(self, task_id, reason):
        kanvas.mutate(self.board_path, lambda board: send_back(board, task_id, reason))
        self.reload()

    def notes(self, task_id):
        task = self.board_task(task_id)
        return task.get("notes") or [] if task else []

    def note_once(self, task_id, text):
        if not any(n.get("text") == text for n in self.notes(task_id)):
            self.cli("note", task_id, text=text)

    def human_note(self, row, prefix=""):
        for note in reversed(self.notes(row["task_id"])[row["mark"]:]):
            if note.get("by") == "human" and str(note.get("text", "")).startswith(prefix):
                return str(note["text"])
        return None

    def note_accepted(self, task_id, text):
        ours = [n.get("text") for n in self.notes(task_id) if n.get("by") == NAME]
        if ours[-1:] != [text]:
            kanvas.mutate(self.board_path,
                          lambda board: kanvas.add_note(kanvas.find_task(board, task_id), text, NAME))
            self.reload()

    def event(self, task_id, kind, detail="", run=None, once=False):
        if once and self.store.row("SELECT 1 FROM events WHERE task_id = ? AND kind = ? AND detail = ?",
                                   task_id, kind, detail):
            return
        self.store.write("INSERT INTO events (at, task_id, run_key, kind, detail) VALUES (?, ?, ?, ?, ?)",
                         self.clock(), task_id, run, kind, detail)
        first = detail.splitlines()[0] if detail else ""
        self.out(f"{task_id}: {kind}" + (f" - {first}" if first else ""))

    def move(self, task_id, stage, **values):
        if stage == "code":
            values["reviewed"] = 0
        self.store.update("tasks", task_id, stage=stage, mark=len(self.notes(task_id)), **values)
        self.event(task_id, f"stage {stage}")

    def end_run(self, run, state, summary=""):
        self.store.update("runs", run["key"], state=state, summary=summary, ended=self.clock())
        self.event(run["task_id"], f"{run['role']} {state}", summary, run["key"])

    def cancel(self, task_id, why):
        run = self.store.active_run(task_id)
        if run:
            if run["handle"]:
                self.runners[run["runner"]].close(run["handle"])
            self.end_run(run, "cancelled", why)

    def tick(self):
        self.reload_config()
        self.reload()
        if not self.published:
            self.publish()
        if not self.retried:
            self.store.write("UPDATE tasks SET pr = 'pending' WHERE pr = 'failed'")
            self.retried = True
        for row in self.store.rows("SELECT * FROM tasks"):
            self.guard(row["task_id"], self.follow_board, row["task_id"])
            self.guard(row["task_id"], self.follow_acceptance, row["task_id"])
        for run in self.store.rows("SELECT * FROM runs WHERE state IN ('starting', 'running')"):
            self.guard(run["task_id"], self.check_run, run["key"])
        for task in list(self.board["tasks"]):
            self.guard(task["id"], self.claim, task["id"])
        for task in list(self.board["tasks"]):
            self.guard(task["id"], self.advance, task["id"])
        for task in list(self.board["tasks"]):
            self.guard(task["id"], self.plan, task["id"])
        for place in self.working_places():
            self.guard(place[0], self.show_role, place)
        for wait in self.store.rows("SELECT * FROM waits"):
            self.guard(wait["task_id"], self.close_stale_wait, wait["run_key"])
        for row in self.store.rows("SELECT * FROM scratch"):
            self.guard(row["task_id"], self.sweep_planner, row["run_key"])
        for row in self.store.rows("SELECT * FROM tasks WHERE pr = 'pending'"):
            self.guard(row["task_id"], self.open_pull_request, row["task_id"])

    def working_places(self):
        runs = self.store.rows("SELECT * FROM runs WHERE state IN ('starting', 'running')")
        ready = self.store.rows("SELECT * FROM tasks WHERE stage = 'ready' AND worktree IS NOT NULL")
        return ([(run["task_id"], run["cwd"], run["role"], run["key"]) for run in runs]
                + [(row["task_id"], row["worktree"], "ready", "ready") for row in ready])

    def show_role(self, place):
        task_id, path, role, moment = place
        if self.named.get(path) == moment or not os.path.isdir(path):
            return
        try:
            current = self.workspaces.display_name(path)
            wanted = role_name(task_id, role)
            if current not in (None, wanted) and current in self.replaceable_names(task_id, path):
                self.workspaces.rename(path, wanted)
        except FlowError as e:
            self.event(task_id, "role not shown", str(e), once=True)
            if not isinstance(e, Refused):
                return
        self.named[path] = moment

    def replaceable_names(self, task_id, path):
        branch = git(path, "rev-parse", "--abbrev-ref", "HEAD")
        automatic = ["", os.path.basename(path), branch, branch.replace("/", "-")]
        return automatic + [role_name(task_id, role) for role in ROLE_NAMES]

    def guard(self, task_id, step, argument):
        try:
            step(argument)
        except (FlowError, kanvas.KanvasError, OSError, sqlite3.Error) as e:
            self.event(task_id, "error", str(e), once=True)

    def slots_left(self):
        marks = ", ".join("?" * len(ACTIVE))
        busy = self.store.row(f"SELECT COUNT(*) AS n FROM tasks WHERE stage IN ({marks})", *ACTIVE)["n"]
        busy += self.store.row("SELECT COUNT(*) AS n FROM runs WHERE role = 'planner' "
                               "AND state IN ('starting', 'running')")["n"]
        return self.config["parallel"] - busy

    def is_merged(self, task_id):
        row = self.store.task(task_id)
        return bool(row and row["merged_at"])

    def claim(self, task_id):
        task = self.board_task(task_id)
        if not task:
            return
        row = self.store.task(task_id)
        born = str(task.get("at") or "")
        if row and row["born"] != born:
            if task["state"] != "todo":
                return
            self.store.write("DELETE FROM tasks WHERE task_id = ?", task_id)
            row = None
        if row and row["stage"] != "queued":
            return
        tasks = kanvas.task_map(self.board)
        if not row and (task["state"] != "todo" or self.store.active_run(task_id)):
            return
        if task["state"] == "todo":
            if kanvas.unmet_deps(task, tasks):
                return
            waiting = [d for d in task.get("deps", []) if not self.is_merged(d)]
            if waiting:
                self.event(task_id, "waiting for merge", ", ".join(waiting), once=True)
                return
        if not row:
            if not checklist(task.get("desc", "")):
                self.note_once(task_id, NO_LISTS)
                return
        if self.slots_left() < 1:
            return
        if not row:
            self.store.write("INSERT INTO tasks (task_id, born, stage) VALUES (?, ?, 'queued')", task_id, born)
            row = self.store.task(task_id)
        self.move(task_id, "code" if row["worktree"] else "worktree")

    def follow_board(self, task_id):
        with self.store.atomic():
            row = self.store.task(task_id)
            task = self.board_task(task_id)
            stage = row["stage"]
            if not task or str(task.get("at") or "") != row["born"]:
                if stage != "held":
                    self.hold(task_id, "the task left the board")
                return
            state, starter = task["state"], kanvas.started_by(task)
            sent_back = self.human_note(row, "Sent back:")
            reply = self.human_note(row) if stage == "needs_human" else None
            running = self.store.active_run(task_id)
            if state == "proposed":
                if stage != "held":
                    self.hold(task_id, "it is a proposal again")
            elif state == "todo":
                if sent_back or reply:
                    self.again(task_id, sent_back or reply)
                elif row["started"] and stage != "held":
                    self.hold(task_id, "it was moved back to To do")
            elif state == "doing":
                if reply:
                    self.again(task_id, reply)
                elif starter == "human" and stage != "held":
                    self.hold(task_id, "the human took it")
                elif stage in ("review", "simplify", "retest", "ready") and not running:
                    self.move(task_id, "code")
            elif state == "review":
                if stage == "code" and not running and row["started"]:
                    self.move(task_id, "review")
            elif state == "done" and not row["yolo_done"] and stage not in ("ready", "held"):
                if running and self.finished_by_us(task, running):
                    return
                if row["worktree"]:
                    self.cancel(task_id, "the human marked it done")
                    self.move(task_id, "ready")
                else:
                    self.hold(task_id, "it was done without the dispatcher")

    def follow_acceptance(self, task_id):
        row, task = self.store.task(task_id), self.board_task(task_id)
        if not task or str(task.get("at") or "") != row["born"]:
            return
        if task["state"] != "done":
            if row["pr"] or row["yolo_done"]:
                self.store.update("tasks", task_id, pr=None, yolo_done=0)
            return
        if row["pr"] or row["yolo_done"] or not row["branch"] or self.store.active_run(task_id):
            return
        if not self.config["pull_requests"]:
            decision = "off"
        elif row["reviewed"]:
            decision = "pending"
        else:
            self.note_accepted(task_id, f"No pull request: the task was marked done before "
                                        f"{self.missing_step(row)} had finished. The branch {row['branch']} "
                                        "was not pushed.")
            decision = "skipped"
        self.store.update("tasks", task_id, pr=decision)

    def last_success(self, row, role):
        return self.store.row("SELECT rowid, * FROM runs WHERE task_id = ? AND born = ? AND role = ? "
                              "AND state = 'succeeded' ORDER BY rowid DESC LIMIT 1", row["task_id"], row["born"], role)

    def missing_step(self, row):
        coder = self.last_success(row, "coder")
        if coder:
            for role, step in STEPS_AFTER_CODER:
                run = self.last_success(row, role)
                if not run or run["rowid"] < coder["rowid"]:
                    return step
        return "the Coder"

    def open_pull_request(self, task_id):
        row, task = self.store.task(task_id), self.board_task(task_id)
        if not self.config["pull_requests"] or not task or str(task.get("at") or "") != row["born"]:
            return
        branch = row["branch"]
        try:
            remote, base = remote_and_branch(self.repo, self.config["base_branch"])
            push_branch(self.repo, remote, branch)
            url = pull_request(self.repo, remote, base, branch, f"{task['title']} ({task['id']})",
                               self.pull_request_body(task, row))
        except (FlowError, OSError) as e:
            self.note_accepted(task_id, f"No pull request yet. {e}\nThe branch {branch} stays as it is. To try "
                                        f"again, restart the dispatcher or run `kanvas_flow.py resume {task['id']}`.")
            self.store.update("tasks", task_id, pr="failed")
            self.event(task_id, "pull request failed", str(e))
            return
        self.note_accepted(task_id, f"Pull request: {url}")
        self.store.update("tasks", task_id, pr="opened")
        self.event(task_id, "pull request", url)

    def pull_request_body(self, task, row):
        coder, reviewer, retest = (self.last_success(row, role) for role in ("coder", "reviewer", "retest"))
        summary = f"{task['title']} ({task['id']})\n\n{coder['summary'] if coder else ''}".strip()
        checked = "\n".join(f"- {key}: {item}" for key, item in checklist(task.get("desc", "")))
        command = " ".join("python" if part == "{python}" else part for part in self.config["test_command"])
        rerun = f"`{command}`" if command else "the Reviewer's retest"
        untested = []
        if reviewer and retest:
            for since, until, what, when in (
                    (reviewer["head"], retest["head"],
                     f"The review did not see these commits, and only {rerun} ran after them",
                     "between the review and the retest"),
                    (retest["head"], row["branch"], "Nothing tested these commits, made after the retest",
                     "after the retest")):
                if not since or not until:
                    untested.append(f"It is not recorded whether commits were made {when}.")
                    continue
                span = revision_range(since, until)
                subjects = git(self.repo, "log", "--reverse", "--format=%s", span).splitlines()
                if subjects:
                    untested.append(f"{what}: {'; '.join(subjects)}")
        untested.append("Kanvas Flow does not wait for or read CI.")
        return fill_template(pull_request_template(self.repo, row["branch"]), (
            ("Summary", summary),
            ("Tests and flows", f"Passed in review:\n{checked}"),
            ("Not tested", "\n".join(f"- {line}" for line in untested))))

    def finished_by_us(self, task, run):
        result = self.read_result(run)
        return bool(result and run["role"] == "coder" and any(
            n.get("by") == NAME and n.get("text") == (result[1] or "Done.") for n in task.get("notes") or []))

    def hold(self, task_id, why):
        self.cancel(task_id, why)
        self.move(task_id, "held")
        self.event(task_id, "held", why)

    def again(self, task_id, feedback):
        self.cancel(task_id, "the human sent the task back")
        self.move(task_id, "queued", loops=0, feedback=feedback, started=0, creating=0, reviewed=0, yolo_done=0)

    def advance(self, task_id):
        row = self.store.task(task_id)
        if not row or row["stage"] not in ACTIVE or self.store.active_run(task_id) or not self.board_task(task_id):
            return
        upcoming = ROLE_OF.get(row["stage"], "coder")
        if not (upcoming == "retest" and self.config["test_command"]) and not self.has_skill(task_id, upcoming):
            return
        if row["stage"] == "worktree":
            self.make_worktree(row)
            row = self.store.task(task_id)
            if row["stage"] != "code":
                return
        task = self.board_task(task_id)
        role = ROLE_OF[row["stage"]]
        if role == "coder":
            if not checklist(task.get("desc", "")):
                self.ask_human(task_id, NO_LISTS)
                return
            if task["state"] == "todo":
                if kanvas.unmet_deps(task, kanvas.task_map(self.board)):
                    self.move(task_id, "queued")
                    return
                self.cli("start", task["id"], text=f"Plan: {NAME} works on it in the branch {row['branch']}.")
                task = self.board_task(task_id)
            self.store.update("tasks", task_id, started=1, mark=len(self.notes(task_id)))
            row = self.store.task(task_id)
        self.launch(task, role, row["worktree"], row)

    def make_worktree(self, row):
        task_id = row["task_id"]
        found = self.workspaces.find(task_id)
        if found and self.store.row("SELECT 1 FROM runs WHERE task_id = ? AND born != ? AND cwd = ?",
                                    task_id, row["born"], found[0]):
            return self.ask_human(task_id, f"An earlier task with this ID left the worktree of {found[1]}. "
                                           "Remove it and its branch, then reply.")
        if not found:
            existing = self.workspaces.branches(task_id)
            if existing:
                return self.ask_human(task_id, f"The branch {existing[0]} already exists without a worktree. "
                                               "Remove it or check it out, then reply.")
            if row["creating"]:
                return self.ask_human(task_id, "Creating its worktree did not complete. "
                                               "Check Orca, then reply to try again.")
            self.store.update("tasks", task_id, creating=1)
            problem = ""
            try:
                self.create_worktree(task_id, branch_name(task_id, self.board_task(task_id)["title"]))
            except FlowError as e:
                problem = str(e)
                self.event(task_id, "error", problem)
            found = self.workspaces.find(task_id)
            if not found:
                return self.ask_human(task_id, "Its worktree could not be created. " + problem[:500] +
                                      "\nCheck Orca, then reply to try again.")
        self.move(task_id, "code", worktree=found[0], branch=found[1], creating=0)

    def create_worktree(self, task_id, branch):
        refusal = self.workspaces.create(branch)
        if refusal:
            self.event(task_id, "parent not set", refusal)

    def planner_key(self, task):
        if task["state"] != "proposed" or str(task.get("by") or "").endswith("-planner"):
            return None
        asked = sum(1 for n in task.get("notes") or []
                    if n.get("by") == "human" and str(n.get("text", "")).startswith(kanvas.CHANGES))
        return f"{task['id']}:planner:{task.get('at') or ''}:{asked}"

    def plan(self, task_id):
        task = self.board_task(task_id)
        key = task and self.planner_key(task)
        if not key or self.store.row("SELECT 1 FROM runs WHERE key = ?", key) or self.store.active_run(task["id"]):
            return
        scratch = self.scratch(key)
        if (scratch and scratch["problem"]) or self.slots_left() < 1 or not self.has_skill(task["id"], "planner"):
            return
        folder = self.planner_folder(task["id"], key)
        if folder:
            self.launch(task, "planner", folder, None, key)

    def scratch(self, key):
        return self.store.row("SELECT * FROM scratch WHERE run_key = ?", key)

    def planner_folder(self, task_id, key):
        known = self.scratch(key)
        if not known:
            digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
            self.store.write("INSERT INTO scratch (run_key, task_id, branch) VALUES (?, ?, ?)",
                             key, task_id, f"{SCRATCH_PREFIX}{task_id}-{digest}")
        branch = self.scratch(key)["branch"]
        path = (known and known["path"]) or self.workspaces.at(branch)
        problem = "Creating it did not complete."
        if not path and not known:
            try:
                self.create_worktree(task_id, branch)
            except FlowError as e:
                problem = str(e)
            path = self.workspaces.at(branch)
        if not path or not os.path.isdir(path):
            self.store.write("UPDATE scratch SET problem = ? WHERE run_key = ?", NOT_CREATED, key)
            self.report(task_id, f"The Planner's worktree could not be created. {problem[:500]}\n"
                                 "Check Orca, then ask for changes on the proposal to try again.")
            return None
        self.store.write("UPDATE scratch SET path = ?, head = COALESCE(head, ?) WHERE run_key = ?",
                         path, git(path, "rev-parse", "HEAD"), key)
        return path

    def sweep_planner(self, key):
        row = self.scratch(key)
        run = self.store.row("SELECT * FROM runs WHERE key = ?", key)
        if run:
            if run["state"] in ("starting", "running"):
                return
            if run["state"] == "lost" and self.runners[run["runner"]].alive(self.spec_of(run)) is not False:
                return
        else:
            task = self.board_task(row["task_id"])
            if not row["problem"] and task and self.planner_key(task) == key:
                return
        path = row["path"] or self.workspaces.at(row["branch"])
        if not path or not os.path.isdir(path):
            if row["problem"] == KEPT:
                self.store.write("DELETE FROM scratch WHERE run_key = ?", key)
            elif row["problem"] != NOT_CREATED:
                self.drop_scratch(row, row["head"])
            return
        if row["problem"] == KEPT:
            return
        head, changes = git(path, "rev-parse", "HEAD"), self.unexpected(row, path)
        if not changes:
            try:
                self.workspaces.remove(path)
            except FlowError as e:
                changes = f"It could not be removed: {str(e)[:500]}"
        if changes:
            self.keep_scratch(row, changes)
        else:
            self.drop_scratch(row, head)

    def unexpected(self, row, path):
        found = []
        if git(path, "status", "--porcelain", "--untracked-files=all"):
            found.append("uncommitted or untracked files")
        if git(path, "rev-parse", "--abbrev-ref", "HEAD") != row["branch"]:
            found.append("another branch checked out")
        start = row["head"] or git(path, "merge-base", "HEAD", self.config["base_branch"])
        if git(path, "rev-parse", "HEAD") != start:
            found.append("new commits")
        return f"It has {', '.join(found)}." if found else ""

    def drop_scratch(self, row, head):
        ref = f"refs/heads/{row['branch']}"
        tip = git(self.repo, "for-each-ref", "--format=%(objectname)", ref)
        if tip and tip != head:
            return self.keep_scratch(row, "Its branch has new commits.")
        if tip:
            git(self.repo, "update-ref", "-d", ref, tip)
        if row["problem"] != NOT_CREATED:
            self.store.write("DELETE FROM scratch WHERE run_key = ?", row["run_key"])

    def keep_scratch(self, row, why):
        self.report(row["task_id"], f"The Planner's worktree on the branch {row['branch']} was kept. {why} "
                                    "Check it, then remove the worktree and the branch yourself.")
        self.store.write("UPDATE scratch SET problem = ? WHERE run_key = ?", KEPT, row["run_key"])

    def report(self, task_id, text):
        task = self.board_task(task_id)
        if task and task["state"] != "done":
            self.note_once(task_id, text)
        self.event(task_id, "needs the human", text, once=True)

    def launch(self, task, role, cwd, row, key=None):
        born = str(task.get("at") or "")
        if not key:
            number = self.store.row("SELECT COUNT(*) AS n FROM runs WHERE task_id = ? AND born = ? AND role = ?",
                                    task["id"], born, role)["n"] + 1
            key = f"{task['id']}:{role}:{born}:{number}"
        result = os.path.join(self.state_dir, "results", re.sub(r"[^A-Za-z0-9._-]+", "-", key) + ".json")
        command = None
        if role == "retest" and self.config["test_command"]:
            runner, settings = "command", {"agent": "", "model": "", "effort": ""}
            command = [sys.executable if a == "{python}" else a for a in self.config["test_command"]]
        else:
            settings = self.config["roles"]["reviewer" if role == "retest" else role]
            runner = settings["runner"]
        spec = RunSpec(key, task["id"], role, settings["agent"], settings["model"], settings["effort"], cwd,
                       "" if command else self.prompt(task, role, settings, cwd, result, row), result, command)
        head = git(cwd, "rev-parse", "HEAD")
        if os.path.exists(result):
            os.remove(result)
        self.store.write("INSERT INTO runs (key, task_id, born, role, state, runner, agent, model, effort, cwd, "
                         "result_path, started, head) VALUES (?, ?, ?, ?, 'starting', ?, ?, ?, ?, ?, ?, ?, ?)",
                         key, task["id"], born, role, runner, spec.agent, spec.model, spec.effort, cwd, result,
                         self.clock(), head)
        self.event(task["id"], f"{role} starting", run=key)
        try:
            handle = self.runners[runner].start(spec)
        except Refused as e:
            with self.store.atomic():
                self.end_run(self.store.active_run(task["id"]), "failed", str(e))
                self.ask_human(task["id"], f"The {role} could not be started: {str(e)[:800]}\n{retry_hint(role)}")
            return
        except (FlowError, OSError) as e:
            self.event(task["id"], "start unconfirmed", str(e), key)
            return
        self.store.update("runs", key, state="running", handle=handle)

    def prompt(self, task, role, settings, cwd, result, row):
        name = "reviewer" if role == "retest" else role
        text = self.skill(name)
        if not text:
            raise FlowError(f"The skill {skill_name(name)} is missing or empty")
        command = f'"{sys.executable}" "{KANVAS_PY}" --board "{self.board_path}" --as {settings["agent"]}-{name}'
        task_id = task["id"]
        lines = [text, "", "## Your assignment", "", f"- Task: {task_id}, {task['title']}", f"- Folder: {cwd}"]
        if row:
            lines.append(f"- Branch: {row['branch']}, started from {self.config['base_branch']}")
        if role == "retest":
            lines.append("- This is the retest after Simplifier: run the tests and report. Change nothing.")
        lines += ["- Everything you need is here and on the board. Do not depend on a memory or chat service.",
                  "", "Description:", "", (task.get("desc") or "(none)")[:6000]]
        checks = checklist(task.get("desc", "")) if role in ("coder", "reviewer", "simplifier") else []
        if checks:
            lines += ["", "Approved tests and flows, by ID:", ""] + [f"- {key}: {item}" for key, item in checks]
        notes = [f"- {n.get('by')}: {n.get('text')}"[:1000] for n in (task.get("notes") or [])[-8:]]
        if notes:
            lines += ["", "Latest notes on the board:", ""] + notes
        if role == "coder" and row and row["feedback"]:
            lines += ["", "Fix this first:", "", row["feedback"][:4000]]
        lines += self.reading_lines(settings["reader"])
        lines += ["", "## Rules that always apply", "", f"- {ROLE_RULES[name]}"]
        lines += ["", "## Board", "", "Use exactly this command and this board, never another copy of the board.", "",
                  f"    {command} show {task_id}", f'    {command} note {task_id} "..."']
        if role == "planner":
            lines += [f'    {command} edit {task_id} --file DESCRIPTION.md -m "What changed"',
                      f'    {command} propose GROUP "Title" --file DESCRIPTION.md', "",
                      "Write DESCRIPTION.md outside the repository."]
        lines += ["", "Do not run start, finish or pause: the dispatcher moves the task.", "",
                  "## Result file", "", "When you are done, write this JSON to a temporary file and rename it to:", "",
                  f"    {result}", ""]
        if role == "reviewer":
            example = ", ".join(f'"{key}": "pass"' for key, _ in checks)
            lines += [f'    {{"status": "ok", "summary": "...", "reading": "...", "checks": {{{example}}}}}', "",
                      'Give every ID above "pass", "fail" or "not run". Only "pass" for all of them lets the task go on.']
        else:
            lines.append('    {"status": "ok", "summary": "...", "reading": "..."}')
        needed = "Required" if role in SUMMARY_REQUIRED else "Optional"
        lines += ['status is "ok", "fail", or "ask" (the summary is then your question for the human).',
                  f'reading is the Markdown summary of the files you read, naming each file. {needed}.', ""]
        return "\n".join(lines)

    def reading_lines(self, reader):
        lines = ["", "## Reading files", ""]
        if reader:
            lines.append(f"- When you need to read files, hand the reading to a subagent running {reader} and ask it "
                         "for a summary. If your tool cannot start subagents, read them yourself.")
        else:
            lines.append("- Read the files you need yourself.")
        lines += ["- A summary helps you find things. It is not proof.",
                  f"- Earlier summaries of this project: {self.summaries}"]
        others = self.shared_by_others()
        if others:
            lines.append("- Summaries that other projects share, to find code worth reusing:")
            lines += [f"    - {folder}" for folder in others]
        lines.append("- Each summary names the repository and commit it describes. It is out of date for a file that "
                     "changed since. Check with `git -C FOLDER diff --name-only COMMIT -- FILE`, where FOLDER is your "
                     "own folder for this project and the named repository for another one. If git does not know the "
                     "commit, it is out of date.")
        return lines

    def spec_of(self, run):
        return RunSpec(run["key"], run["task_id"], run["role"], run["agent"], run["model"], run["effort"], run["cwd"],
                       "", run["result_path"], None)

    def read_result(self, run):
        path = run["result_path"]
        if not os.path.isfile(path):
            return None
        try:
            data = json.loads(kanvas.read_text_file(path))
            if data["status"] not in ("ok", "fail", "ask"):
                raise ValueError("unknown status")
            checks = data.get("checks")
            summary, reading = (str(data.get(key) or "").replace("\r\n", "\n").strip()
                                for key in ("summary", "reading"))
            return data["status"], summary, checks if isinstance(checks, dict) else {}, reading
        except (OSError, ValueError, KeyError, TypeError) as e:
            if time.time() - os.path.getmtime(path) < 30:
                return None
            return "fail", f"The result file is not valid: {e}", {}, ""

    def check_run(self, key):
        run = self.store.row("SELECT * FROM runs WHERE key = ?", key)
        if run["state"] not in ("starting", "running"):
            return
        runner = self.runners.get(run["runner"])
        if not runner:
            raise FlowError(f"No runner called '{run['runner']}'")
        result = self.read_result(run)
        if result:
            return self.finish_run(run, *result)
        spec, age = self.spec_of(run), self.clock() - run["started"]
        grace, timeout = self.config["start_grace_seconds"], self.config["run_timeout_seconds"]
        if not run["handle"]:
            if age > timeout or (age > grace and runner.alive(spec) is False):
                with self.store.atomic():
                    self.end_run(run, "lost", "its start was never confirmed")
                    self.ask_human(run["task_id"], f"The {run['role']} may not have started. Check that nothing "
                                                   f"runs for it. {retry_hint(run['role'])}")
            return
        status = runner.poll(run["handle"], spec)
        if status == "waiting":
            self.store.update("runs", key, idle_since=None)
            return self.start_wait(run)
        if status in ("running", "idle"):
            self.end_wait(key)
            run = self.store.row("SELECT * FROM runs WHERE key = ?", key)
            age = self.clock() - run["started"]
        if status == "exited" and age >= grace:
            result = self.read_result(run)
            if result:
                return self.finish_run(run, *result)
            return self.finish_run(run, "fail", "It ended without writing a result file.")
        if status == "idle":
            since = run["idle_since"] if run["idle_since"] is not None else self.clock()
            self.store.update("runs", key, idle_since=since)
            if self.clock() - since >= self.config["idle_grace_seconds"]:
                return self.stop(run, runner, "It stopped without writing a result file.")
        elif status == "running" and run["idle_since"] is not None:
            self.store.update("runs", key, idle_since=None)
        if age > timeout and not self.store.row("SELECT 1 FROM waits WHERE run_key = ?", key):
            self.stop(run, runner, "It ran out of time.")

    def start_wait(self, run):
        if self.store.row("SELECT 1 FROM waits WHERE run_key = ?", run["key"]):
            return
        notice = (f"The {run['role']} is waiting for a person. Answer it in its terminal in the worktree "
                  f"{os.path.basename(run['cwd'])} ({run['runner']} terminal {run['handle']}). "
                  "A reply on this card does not reach it.")
        task = self.board_task(run["task_id"])
        if task and str(task.get("at") or "") == run["born"] and task["state"] != "done":
            self.cli("ask" if task["state"] == "doing" else "note", run["task_id"], text=notice)
        self.store.write("INSERT INTO waits (run_key, task_id, since, notice) VALUES (?, ?, ?, ?)",
                         run["key"], run["task_id"], self.clock(), notice)
        self.event(run["task_id"], "waiting for a person", notice, run["key"])

    def end_wait(self, key):
        wait = self.store.row("SELECT * FROM waits WHERE run_key = ?", key)
        if not wait:
            return
        task = self.board_task(wait["task_id"])
        question = task and kanvas.open_question(task)
        if question and kanvas.question_text(question) == wait["notice"]:
            self.cli("note", wait["task_id"], text="The agent no longer waits for a person.")
        with self.store.atomic():
            self.store.write("UPDATE runs SET started = started + ? WHERE key = ?", self.clock() - wait["since"], key)
            self.store.write("DELETE FROM waits WHERE run_key = ?", key)

    def close_stale_wait(self, key):
        if not self.store.row("SELECT 1 FROM runs WHERE key = ? AND state IN ('starting', 'running')", key):
            self.end_wait(key)

    def stop(self, run, runner, reason):
        if runner.close(run["handle"]):
            return self.finish_run(run, "fail", reason)
        with self.store.atomic():
            self.end_run(run, "lost", reason)
            self.ask_human(run["task_id"], f"{reason} Its {run['role']} could not be closed: close it, then reply.")

    def finish_run(self, run, status, summary, checks=None, reading=""):
        runner = self.runners[run["runner"]]
        log = ""
        if run["handle"]:
            log = runner.read(run["handle"])
            runner.close(run["handle"])
        with self.store.atomic():
            if log:
                self.store.write("INSERT INTO logs (at, run_key, text) VALUES (?, ?, ?)",
                                 self.clock(), run["key"], log[-20000:])
            if reading:
                self.save_reading(run, reading)
            status, summary = self.apply_result(run, status, summary, checks or {}, reading)
            self.end_run(run, "succeeded" if status == "ok" else "failed", summary)

    def apply_result(self, run, status, summary, checks, reading):
        task_id, role = run["task_id"], run["role"]
        task = self.board_task(task_id)
        if not task or str(task.get("at") or "") != run["born"]:
            return "fail", "The task left the board."
        if role == "planner":
            if status == "ask":
                self.ask_human(task_id, summary or "The planner has a question.")
            elif status == "ok" and task["state"] == "proposed":
                if not checklist(task.get("desc", "")):
                    status, summary = "fail", "The planner did not add both lists."
                    self.note_once(task_id, 'This proposal still lacks a list under "Tests to implement" or '
                                            '"Flows to test".')
                elif not reading:
                    status, summary = "fail", "The planner left no summary of what it read."
                    self.note_once(task_id, "The Planner left no summary of the code it read for this proposal.")
            return status, summary
        row = self.store.task(task_id)
        if status == "ok" and role == "reviewer":
            missed = [f"{key} ({checks.get(key, 'missing')})" for key, _ in checklist(task.get("desc", ""))
                      if checks.get(key) != "pass"]
            if missed:
                status, summary = "fail", f"Not passed: {', '.join(missed)}. {summary}".strip()
        if status == "ok" and role == "simplifier" and not reading:
            status, summary = "fail", "No summary of the files read was left in the result file."
        if status == "ok" and role in ("coder", "simplifier"):
            problem = self.git_problem(row, needs_commits=role == "coder")
            if problem:
                status, summary = "fail", problem
        if status == "ask":
            self.ask_human(task_id, summary or f"The {role} has a question.")
        elif status == "fail":
            self.failed_loop(row, role, summary or f"The {role} failed without saying why.")
        elif role == "coder":
            text = summary or "Done."
            if task["state"] == "doing":
                self.cli("finish", task_id, text=text)
                task = self.board_task(task_id)
            ours = any(n.get("by") == NAME and n.get("text") == text for n in task.get("notes") or [])
            self.move(task_id, "review", feedback="", yolo_done=int(task["state"] == "done" and ours))
        elif role == "reviewer":
            self.move(task_id, "simplify")
        elif role == "simplifier":
            self.move(task_id, "retest")
        else:
            if task["state"] == "review":
                after = ("Mark it done to accept it: its branch is then pushed and a pull request is opened. "
                         "Nothing is merged." if self.config["pull_requests"] else
                         "Mark it done to accept it; its branch is not pushed or merged yet.")
                self.cli("note", task_id, text=f"Reviewed, simplified and retested. {after}")
            self.move(task_id, "ready", reviewed=1)
        return status, summary

    def git_problem(self, row, needs_commits):
        try:
            dirty = git(row["worktree"], "status", "--porcelain")
            if dirty:
                return "Uncommitted files are left in the worktree:\n" + dirty[:800]
            if git(row["worktree"], "rev-parse", "--abbrev-ref", "HEAD") != row["branch"]:
                return f"The worktree left its branch {row['branch']}."
            if needs_commits and git(row["worktree"], "rev-list", "--count",
                                     revision_range(self.config["base_branch"], "HEAD")) == "0":
                return "Nothing was committed on the branch."
        except (FlowError, OSError) as e:
            return f"The worktree could not be checked: {e}"
        return None

    def failed_loop(self, row, role, reason):
        task_id, loops = row["task_id"], row["loops"] + 1
        if loops >= self.config["max_loops"]:
            self.ask_human(task_id, f"{loops} attempts failed. The last one, by the {role}: {reason[:1500]}\n"
                                    "Reply with what to change to let it try again.", loops)
            return
        if self.board_task(task_id)["state"] == "review":
            self.send_back(task_id, f"({role}) {reason[:3000]}")
        self.move(task_id, "code", loops=loops, feedback=f"{role}: {reason}")

    def ask_human(self, task_id, question, loops=None):
        task = self.board_task(task_id)
        row = self.store.task(task_id)
        if task and task["state"] == "review" and row:
            self.send_back(task_id, "The dispatcher needs you, see the question below.")
            task = self.board_task(task_id)
        if task and task["state"] == "doing":
            asked = kanvas.open_question(task)
            if not asked or self.store.row("SELECT 1 FROM waits WHERE notice = ?", kanvas.question_text(asked)):
                self.cli("ask", task_id, text=question)
        elif task and task["state"] != "done":
            self.note_once(task_id, question)
        self.event(task_id, "needs the human", question)
        if row:
            self.move(task_id, "needs_human", loops=row["loops"] if loops is None else loops)

    def resume(self, task_id):
        self.reload()
        row = self.store.task(task_id)
        if not row:
            raise FlowError(f"{task_id} is not tracked")
        if row["pr"] == "failed":
            self.store.update("tasks", row["task_id"], pr="pending")
            return
        if row["stage"] not in ("needs_human", "held"):
            raise FlowError(f"{task_id} is at stage '{row['stage']}'; only a stopped task can be resumed")
        self.move(row["task_id"], "queued", loops=0, started=0, creating=0)

    def run_forever(self):
        while True:
            try:
                self.tick()
            except kanvas.KanvasError as e:
                self.out(f"Board: {e}")
            time.sleep(self.config["poll_seconds"])


def resolve_board(path):
    value = path or os.environ.get("KANVAS_BOARD")
    if value and not os.path.isabs(value):
        raise FlowError(f"Give the board as an absolute path, not '{value}'")
    value = value or kanvas.find_board()
    if not value or not os.path.isfile(value):
        raise FlowError("No board found: set KANVAS_BOARD or pass --board with its absolute path")
    return value


def main_worktree(folder):
    return os.path.normpath(git(folder, "worktree", "list", "--porcelain").splitlines()[0][len("worktree "):])


def build(args):
    board = resolve_board(args.board)
    repo = main_worktree(args.repo or os.path.dirname(board))
    path = settings_path(args.config, board, repo)
    config = load_config(path)
    state = os.path.abspath(args.state or default_state_dir(board, repo))
    if (os.path.realpath(state) + os.sep).startswith(os.path.realpath(repo) + os.sep):
        raise FlowError("The state folder must be outside the repository")
    command = config["orca_command"]

    def call(arguments):
        return orca_call(command, arguments)

    runners = {"orca": OrcaRunner(call, command), "command": CommandRunner()}
    workspaces = OrcaWorkspaces(repo, config["base_branch"], call, config["parent_worktree"])
    return Dispatcher(config, board, repo, state, workspaces, runners, config_path=path)


def print_status(flow):
    print(f"State: {flow.state_dir}")
    for row in flow.store.rows("SELECT * FROM tasks ORDER BY task_id"):
        print(f"{row['task_id']}  {row['stage']}  loops {row['loops']}  {row['branch'] or ''}".rstrip())
    for run in flow.store.rows("SELECT * FROM runs WHERE state IN ('starting', 'running')"):
        print(f"running: {run['task_id']} {run['role']} ({run['agent'] or 'tests'})")
    for event in reversed(flow.store.rows("SELECT * FROM events ORDER BY id DESC LIMIT 15")):
        print(f"{time.strftime('%m-%d %H:%M', time.localtime(event['at']))}  {event['task_id']}  {event['kind']}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_exec"]:
        return exec_command(argv[1:])
    parser = argparse.ArgumentParser(
        prog="kanvas_flow.py",
        description="Run agents on approved Kanvas tasks, each in its own worktree and branch. "
                    "CI and merging are not automated, so a task with dependencies is not started.")
    parser.add_argument("--board", help="absolute path of the shared kanvas.json (default: $KANVAS_BOARD)")
    parser.add_argument("--repo", help="repository the worktrees belong to (default: the board's)")
    parser.add_argument("--config", help=f"settings (default: {CONFIG_FILE} in the repository, "
                                         "else your own file for this board)")
    parser.add_argument("--state", help="folder for the database and results (default: in your user state folder)")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    run = sub.add_parser("run", help="watch the board and dispatch")
    run.add_argument("--once", action="store_true", help="one pass, then exit")
    sub.add_parser("status", help="tasks, runs and the latest events")
    logs = sub.add_parser("logs", help="what a task's agents printed")
    logs.add_argument("id")
    resume = sub.add_parser("resume", help="let a stopped task try again")
    resume.add_argument("id")
    sub.add_parser("env", help="print the line that points a shell's agents at the shared board")
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1
    try:
        if args.command == "env":
            board = resolve_board(args.board)
            print(f"$env:KANVAS_BOARD = '{board}'" if os.name == "nt" else f"export KANVAS_BOARD={shlex.quote(board)}")
            return 0
        flow = build(args)
        try:
            if args.command == "run":
                flow.require_skills()
                lock = try_lock(os.path.join(flow.state_dir, "dispatcher.lock"))
                if not lock:
                    raise FlowError("Another dispatcher is already running for this board")
                defaults = f"built-in defaults (yours would be {user_config_path(flow.board_path, flow.repo)})"
                print(f"Board: {flow.board_path}\nState: {flow.state_dir}\n"
                      f"Config: {flow.config_path or defaults}", flush=True)
                try:
                    flow.tick() if args.once else flow.run_forever()
                except KeyboardInterrupt:
                    print("Stopped. Agents already started keep running; start again to collect them.")
                finally:
                    lock.close()
            elif args.command == "resume":
                flow.resume(args.id.upper())
            elif args.command == "status":
                print_status(flow)
            else:
                for row in flow.store.rows("SELECT * FROM logs WHERE run_key LIKE ? ORDER BY id",
                                           args.id.upper() + ":%"):
                    print(f"--- {row['run_key']}\n{row['text']}")
        finally:
            flow.close()
    except (FlowError, kanvas.KanvasError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
