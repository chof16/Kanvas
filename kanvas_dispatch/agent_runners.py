import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections import namedtuple

from kanvas_dispatch import flow_settings
from kanvas_dispatch.flow_errors import FlowError


RunSpec = namedtuple("RunSpec", "key task_id role agent model effort cwd prompt result_path command")


def try_lock(path):
    db = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        db.close()
        return None
    return db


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
        args = [sys.executable, flow_settings.FLOW_PY, "_exec", spec.result_path, lock, spec.cwd, *spec.command]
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
