import hashlib
import os
import sqlite3
import subprocess
import sys
import time

from kanvas_board.board import board_files, board_model
from kanvas_dispatch import flow_settings, run_store
from kanvas_dispatch.steps import (
    board_following, handovers, launch_requests, launching, merged_cleanup, orchestration, outcomes, planning,
    pull_request_steps, role_display, run_checks, skills, stages, summaries,
)
from kanvas_dispatch.adapters import agent_runners
from kanvas_board.errors import KanvasError
from kanvas_dispatch.flow_errors import FlowError


def send_back(board, ref, reason, by=flow_settings.NAME):
    task = board_model.find_task(board, ref)
    if task["state"] != "review":
        raise KanvasError(f"{task['id']} is {task['state']}; only a task in review can be sent back")
    board_model.add_note(task, f"Sent back: {reason}", by)
    task["state"] = "doing"
    task["started"] = {"at": board_model.now_iso(), "by": by}
    return task


class Dispatcher(skills.SkillChecks, summaries.SharedSummaries, role_display.RoleDisplay,
                 board_following.BoardFollowing, stages.Stages, planning.Planning, launching.Launching,
                 launch_requests.LaunchRequests, orchestration.Orchestration, run_checks.RunChecks, outcomes.Outcomes,
                 handovers.Handovers, pull_request_steps.PullRequestSteps, merged_cleanup.MergedCleanup):
    def __init__(self, config, board, repo, state_dir, workspaces, runners, clock=time.time, out=print,
                 config_path=None, library=None, host=None):
        self.board_path, self.repo, self.state_dir = board, repo, state_dir
        self.summaries = os.path.join(state_dir, "summaries")
        self.library = library or os.path.join(flow_settings.state_root(), "library")
        digest = hashlib.sha1(os.path.realpath(repo).encode("utf-8")).hexdigest()[:10]
        self.project = f"{os.path.basename(repo)}-{digest}"
        self.workspaces, self.runners, self.clock, self.out = workspaces, runners, clock, out
        self.config_path, self.config_stamp = config_path, self.stamp(config_path)
        self.config = self.checked(config)
        self.store = run_store.Store(state_dir)
        self.host, self.fetched = host, float("-inf")
        for runner in runners.values():
            runner.bind(self.orchestration_run, self.orchestration_caller)
        self.board = None
        self.named = {}
        os.makedirs(self.summaries, exist_ok=True)
        self.published = False
        self.retried = False
        self.say_ignored_settings()

    def close(self):
        self.store.close()

    def stamp(self, path):
        if not path or not os.path.isfile(path):
            return None
        status = os.stat(path)
        return status.st_mtime_ns, status.st_size

    def checked(self, config):
        for role in flow_settings.AGENT_ROLES:
            settings = config["roles"][role]
            if settings["runner"] not in self.runners:
                raise FlowError(f"Role {role}: no runner called '{settings['runner']}'")
        return config

    def reload_config(self):
        stamp = self.stamp(self.config_path)
        if stamp is None or stamp == self.config_stamp:
            return
        self.config_stamp = stamp
        try:
            self.config = self.checked(flow_settings.load_config(self.config_path))
        except FlowError as e:
            self.event("config", "not reloaded", str(e))
            return
        self.workspaces.base = self.config["base_branch"]
        self.workspaces.parent_setting = self.config["parent_worktree"]
        for runner in self.runners.values():
            runner.bind(self.orchestration_run, self.orchestration_caller)
        self.say_ignored_settings()
        self.publish()
        self.event("config", "reloaded")

    def say_ignored_settings(self):
        for key in self.config["ignored"]:
            self.event("config", "ignored", f"'{key}' is no longer a setting: the Orchestrator decides", once=True)

    def reload(self):
        self.board = board_files.load_board(self.board_path)

    def board_task(self, task_id):
        return board_model.task_map(self.board).get(task_id.upper())

    def cli(self, *args, text=None, by=flow_settings.NAME):
        command = [sys.executable, flow_settings.KANVAS_PY, "--board", self.board_path, "--as", by, *args]
        if text is not None:
            command.append("--stdin")
        proc = subprocess.run(command, input=(text or "").encode("utf-8"), capture_output=True)
        self.reload()
        if proc.returncode:
            raise FlowError(proc.stderr.decode("utf-8", "replace").strip())

    def send_back(self, task_id, reason):
        board_files.mutate(self.board_path, lambda board: send_back(board, task_id, reason))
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
        ours = [n.get("text") for n in self.notes(task_id) if n.get("by") == flow_settings.NAME]
        if ours[-1:] != [text]:
            board_files.mutate(self.board_path,
                               lambda board: board_model.add_note(board_model.find_task(board, task_id), text, flow_settings.NAME))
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
        if stage == "queued":
            self.store.write("DELETE FROM notices WHERE task_id = ? AND key LIKE 'ended:%'", task_id)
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
        with agent_runners.state_lock(os.path.join(self.state_dir, "flow.lock")):
            self.follow_all()

    def follow_all(self):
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
            self.guard(task["id"], self.forget_replaced, task["id"])
        for task in list(self.board["tasks"]):
            self.guard(task["id"], self.advance, task["id"])
        for place in self.working_places():
            self.guard(place[0], self.show_role, place)
        for wait in self.store.rows("SELECT * FROM waits"):
            self.guard(wait["task_id"], self.close_stale_wait, wait["run_key"])
        for row in self.store.rows("SELECT * FROM scratch"):
            self.guard(row["task_id"], self.sweep_planner, row["run_key"])
        for row in self.store.rows("SELECT * FROM tasks WHERE pr = 'pending'"):
            self.guard(row["task_id"], self.open_pull_request, row["task_id"])
        for row in self.store.rows("SELECT * FROM tasks WHERE stage = 'ready' AND worktree IS NOT NULL"):
            self.guard(row["task_id"], self.remove_merged, row["task_id"])
        self.guard(orchestration.LOG_NAME, lambda _: self.keep_orchestrator(), None)
        waiting = self.waiting()
        self.guard(orchestration.LOG_NAME, self.notify, waiting)

    def guard(self, task_id, step, argument):
        try:
            step(argument)
        except (FlowError, KanvasError, OSError, sqlite3.Error) as e:
            self.event(task_id, "error", str(e), once=True)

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
            except KanvasError as e:
                self.out(f"Board: {e}")
            time.sleep(self.config["poll_seconds"])
