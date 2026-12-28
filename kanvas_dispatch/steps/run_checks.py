import json
import os
import time

from kanvas_board import text_files
from kanvas_board.board import board_model
from kanvas_dispatch.steps import handovers, launching
from kanvas_dispatch.flow_errors import FlowError


END_STATES = {"ok": "succeeded", handovers.HANDOVER: handovers.HANDED_OVER}


class RunChecks:
    def read_result(self, run):
        path = run["result_path"]
        if not os.path.isfile(path):
            return None
        try:
            data = json.loads(text_files.read_text_file(path))
            if data["status"] not in ("ok", "fail", "ask", handovers.HANDOVER):
                raise ValueError("unknown status")
            checks = data.get("checks")
            summary, reading = (str(data.get(key) or "").replace("\r\n", "\n").strip()
                                for key in ("summary", "reading"))
            return data["status"], summary, checks if isinstance(checks, dict) else {}, reading, True
        except (OSError, ValueError, KeyError, TypeError) as e:
            if time.time() - os.path.getmtime(path) < 30:
                return None
            return "fail", f"The result file is not valid: {e}", {}, "", False

    def check_run(self, key):
        run = self.store.row("SELECT * FROM runs WHERE key = ?", key)
        if run["state"] not in ("starting", "running"):
            return
        runner = self.runners.get(run["runner"])
        if not runner:
            raise FlowError(f"No runner called '{run['runner']}'")
        result = self.read_result(run)
        if result:
            if self.report_due(run, runner):
                self.finish_run(run, *result)
            return
        spec, age = self.spec_of(run), self.clock() - run["started"]
        grace, timeout = self.config["start_grace_seconds"], self.config["run_timeout_seconds"]
        if not run["handle"]:
            if age > timeout or (age > grace and runner.alive(spec) is False):
                with self.store.atomic():
                    self.end_run(run, "lost", "its start was never confirmed")
                    self.ask_human(run["task_id"], f"The {run['role']} may not have started. Check that nothing "
                                                   f"runs for it. {launching.retry_hint(run['role'])}")
            return
        status = runner.poll(run["handle"], spec)
        if status in ("running", "idle", "waiting") and self.asked_by_orchestrator(run):
            return self.pause(run)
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

    def report_due(self, run, runner):
        if not run["handle"] or runner.reported(run["handle"], self.spec_of(run)):
            return True
        seen = run["result_seen"]
        if seen is None:
            seen = self.clock()
            self.store.update("runs", run["key"], result_seen=seen)
        waited, status = self.clock() - seen, runner.poll(run["handle"], self.spec_of(run))
        if not (status == "exited" or waited >= self.config["idle_grace_seconds"]
                or (status == "idle" and waited >= self.config["start_grace_seconds"])):
            return False
        self.event(run["task_id"], "no worker_done", f"The {run['role']} wrote its result but sent no end message.",
                   run["key"])
        return True

    def asked_by_orchestrator(self, run):
        asked = run["question"]
        return asked is not None and not any(n.get("by") == "human" for n in self.notes(run["task_id"])[asked:])

    def pause(self, run):
        self.store.update("runs", run["key"], idle_since=None)
        if not self.store.row("SELECT 1 FROM waits WHERE run_key = ?", run["key"]):
            self.store.write("INSERT INTO waits (run_key, task_id, since, notice) VALUES (?, ?, ?, '')",
                             run["key"], run["task_id"], self.clock())

    def start_wait(self, run):
        if self.store.row("SELECT 1 FROM waits WHERE run_key = ?", run["key"]):
            return
        notice = (f"The {run['role']} is waiting for a person. Answer it in Orca, in the worktree "
                  f"{os.path.basename(run['cwd'])} ({run['runner']} worker {run['handle']}). "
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
        question = task and board_model.open_question(task)
        if question and board_model.question_text(question) == wait["notice"]:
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

    def finish_run(self, run, status, summary, checks=None, reading="", reported=False):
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
            status, summary = self.apply_result(run, status, summary, checks or {}, reading, reported)
            self.end_run(run, END_STATES.get(status, "failed"), summary)
