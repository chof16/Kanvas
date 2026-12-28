import json
import os
import sqlite3
import subprocess
import sys
from collections import namedtuple
from contextlib import contextmanager

from kanvas_dispatch import flow_settings, naming
from kanvas_dispatch.flow_errors import FlowError, Refused


RunSpec = namedtuple("RunSpec", "key task_id role agent model effort cwd prompt result_path command")


def try_lock(path):
    db = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        db.close()
        return None
    return db


@contextmanager
def state_lock(path, timeout=600):
    db = sqlite3.connect(path, timeout=timeout, isolation_level=None)
    try:
        db.execute("BEGIN EXCLUSIVE")
        yield
    finally:
        db.close()


class Runner:
    def bind(self, run_id, caller):
        pass

    def start(self, spec):
        raise NotImplementedError

    def poll(self, handle, spec):
        raise NotImplementedError

    def reported(self, handle, spec):
        return True

    def alive(self, spec):
        return None

    def read(self, handle):
        return ""

    def close(self, handle):
        return True


SETTLED = ("succeeded", "failed")
OVER = (*SETTLED, "stopped")
ENDED_TURN = ("idle", "done")


class OrcaRunner(Runner):
    def __init__(self, call):
        self.call, self.run_id, self.caller = call, lambda: None, lambda: None

    def bind(self, run_id, caller):
        self.run_id, self.caller = run_id, caller

    def start(self, spec):
        run = self.run_id()
        caller = self.caller()
        if not run or not caller:
            raise Refused("There is no orchestration Run yet: the Orchestrator has not started")
        args = ["orchestration", "worker-start", "--environment", "local", "--run", run, "--from", caller,
                "--worktree", f"path:{spec.cwd}", "--agent", spec.agent,
                "--task-title", naming.role_name(spec.task_id, spec.role), "--spec", spec.prompt]
        if spec.model:
            args += ["--model", spec.model] + (["--effort", spec.effort] if spec.effort else [])
        result = self.call(args)
        if result.get("state") == "failed" or result.get("failedStage"):
            raise Refused(f"orca orchestration worker-start failed at {result.get('failedStage') or 'its start'}")
        if not result.get("dispatchId") or result.get("state") == "outcome_unknown":
            raise FlowError("orca orchestration worker-start did not confirm a worker")
        return result["dispatchId"]

    def _show(self, handle):
        return self.call(["orchestration", "worker-show", "--dispatch", handle, "--full"])

    def _state(self, handle):
        return (self._show(handle).get("worker") or {}).get("state")

    def poll(self, handle, spec):
        try:
            shown = self._show(handle)
        except FlowError:
            return "unknown"
        state = (shown.get("worker") or {}).get("state")
        seen = shown.get("projection") or {}
        liveness = (seen.get("liveness") or {}).get("verdict")
        if state in SETTLED:
            return "idle"
        if state == "stopped" or liveness == "exited":
            return "exited"
        if (shown.get("observation") or {}).get("agentWait"):
            return "waiting"
        if liveness == "unverifiable":
            return "unknown"
        return "idle" if (seen.get("stage") or {}).get("activity") in ENDED_TURN else "running"

    def reported(self, handle, spec):
        try:
            return self._state(handle) in SETTLED
        except FlowError:
            return False

    def alive(self, spec):
        run = self.run_id()
        if not run:
            return False
        try:
            workers = self.call(["orchestration", "worker-list", "--run", run, "--limit", "100"]).get("workers", [])
        except FlowError:
            return None
        return any(str(w.get("workspace", "")).partition("::")[2] == spec.cwd and w.get("liveness") != "exited"
                   and w.get("state") not in OVER for w in workers)

    def read(self, handle):
        try:
            result = self.call(["orchestration", "worker-read", "--dispatch", handle, "--limit", "100"])
        except FlowError:
            return ""
        messages = (result.get("transcript") or {}).get("messages") or []
        said = [str(block["text"]) for message in messages if message.get("role") != "user"
                for block in message.get("blocks") or [] if block.get("text")]
        return "\n".join(said or [str(line) for line in (result.get("terminal") or {}).get("tail") or []])

    def close(self, handle):
        try:
            verb = "worker-release" if self._state(handle) in OVER else "worker-stop"
            self.call(["orchestration", verb, "--dispatch", handle])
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
