import argparse
import atexit
import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from kanvas_board import errors  # noqa: E402
from kanvas_board.board import board_files, board_model  # noqa: E402
from kanvas_dispatch import checklists, dispatcher, flow_cli, flow_errors, flow_settings, naming  # noqa: E402
from kanvas_dispatch.steps import skills  # noqa: E402
from kanvas_dispatch.adapters import agent_runners, git_commands, pull_requests, worktrees  # noqa: E402
from test_kanvas import task, write_board  # noqa: E402

FLOW_HOME = tempfile.mkdtemp(prefix="kanvas-flow-home-")
os.environ["KANVAS_FLOW_HOME"] = FLOW_HOME
os.environ.pop("ORCA_WORKTREE_ID", None)
atexit.register(shutil.rmtree, FLOW_HOME, True)
FLOW = os.path.join(ROOT, "kanvas_flow.py")
DEFAULT_SKILLS = flow_settings.DEFAULTS["skills_folder"]
STUB = os.path.join(ROOT, "tests", "stub_orca.py")
STUB_GH = os.path.join(ROOT, "tests", "stub_gh.py")
DESC = """What it does.

## Tests to implement
- adds two numbers (unit): proves the sum

## Flows to test
- Run it: it prints the sum
"""


def git(cwd, *args):
    return git_commands.git(cwd, *args)


def launch_all(d):
    for task_id, role, _ in d.waiting():
        d.guard(task_id, lambda found, role=role: d.launch_step(found, role), task_id)


def stand_in_orchestrator(tick=dispatcher.Dispatcher.tick):
    def run(d):
        tick(d)
        if d.host is None:
            launch_all(d)

    return mock.patch.object(dispatcher.Dispatcher, "tick", run)


def write_skills(folder, roles=flow_settings.ROLES, mark="Temporary"):
    for role in roles:
        os.makedirs(os.path.join(folder, f"kanvas-{role}"), exist_ok=True)
        with open(os.path.join(folder, f"kanvas-{role}", "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(f"---\nname: kanvas-{role}\ndescription: Test role.\ndisable-model-invocation: true\n---\n\n"
                    f"# {role.title()}\n\n{mark} {role} skill.\n")


def make_repo(folder):
    repo = os.path.join(folder, "repo")
    os.makedirs(repo)
    git(repo, "init", "-q")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        git(repo, "config", key, value)
    with open(os.path.join(repo, ".gitignore"), "w", encoding="utf-8") as f:
        f.write("kanvas.json\n*.lock\n__pycache__/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "start")
    return repo


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def write_script(path, body):
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"#!/bin/sh\n{body}\n")
    os.chmod(path, 0o755)
    return path


class FakeWorkspaces(worktrees.Workspaces):
    def __init__(self, repo, folder):
        super().__init__(repo, "main")
        self.folder, self.created, self.removed, self.broken = folder, [], [], False

    def create(self, branch):
        if self.broken:
            raise flow_errors.Refused("no room for a worktree")
        self.created.append(branch)
        git(self.repo, "worktree", "add", "-q", "-b", branch, os.path.join(self.folder, branch.replace("/", "-")),
            self.base)

    def remove(self, path, delete_branch=False):
        git(self.repo, "worktree", "remove", path)
        self.removed.append(path)


class FakeRunner(agent_runners.Runner):
    def __init__(self):
        self.started, self.closed, self.states, self.error = [], [], {}, None
        self.may_be_alive, self.closes = None, True

    def start(self, spec):
        if self.error:
            raise self.error
        self.started.append(spec)
        return f"fake-{len(self.started)}"

    def poll(self, handle, spec):
        return self.states.get(handle, "running")

    def alive(self, spec):
        return self.may_be_alive

    def close(self, handle):
        self.closed.append(handle)
        return self.closes


class FlowCase(unittest.TestCase):
    orchestrated = True

    def setUp(self):
        if self.orchestrated:
            patcher = stand_in_orchestrator()
            patcher.start()
            self.addCleanup(patcher.stop)
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="kanvas-flow-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.repo = make_repo(self.dir)
        self.board_path = os.path.join(self.repo, "kanvas.json")
        self.state = os.path.join(self.dir, "state")
        self.runner, self.now = FakeRunner(), 1000.0
        self.skills = os.path.join(self.dir, "skills")
        write_skills(self.skills)
        config_home = os.path.join(self.dir, "config-home")
        for patcher in (mock.patch.dict(flow_settings.DEFAULTS, {"skills_folder": self.skills}),
                        mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": config_home, "APPDATA": config_home})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.workspaces = FakeWorkspaces(self.repo, os.path.join(self.dir, "worktrees"))
        self.config = flow_settings.load_config()
        self.config.update(base_branch="main", start_grace_seconds=0, idle_grace_seconds=10, run_timeout_seconds=100)
        for settings in self.config["roles"].values():
            settings["runner"] = "fake"
        self.dispatchers = []
        self.addCleanup(lambda: [d.close() for d in self.dispatchers])

    def add_origin(self):
        remote = os.path.join(self.dir, "remote.git")
        os.makedirs(remote)
        git(remote, "init", "-q", "--bare")
        git(self.repo, "remote", "add", "origin", remote)
        git(self.repo, "push", "-q", "origin", "main")
        return remote

    def put(self, *tasks):
        groups = [{"id": "DV", "name": "Development"}]
        write_board(self.board_path, {"kanvas": 1, "title": "Test", "groups": groups, "tasks": list(tasks)})

    def ready(self, tid, deps=(), **extra):
        return task(tid, extra.pop("state", "todo"), "DV", deps, desc=extra.pop("desc", DESC), **extra)

    def dispatcher(self, runners=None, host=None):
        made = dispatcher.Dispatcher(self.config, self.board_path, self.repo, self.state, self.workspaces,
                               runners or {"fake": self.runner, "command": agent_runners.CommandRunner()},
                               clock=lambda: self.now, out=lambda line: None,
                               library=os.path.join(self.dir, "library"), host=host)
        self.dispatchers.append(made)
        return made

    def get(self, tid):
        return board_model.find_task(board_files.load_board(self.board_path), tid)

    def notes(self, tid):
        return [n["text"] for n in self.get(tid).get("notes", [])]

    def human(self, tid, state=None, note=None, **fields):
        def op(board):
            t = board_model.find_task(board, tid)
            if state == "doing" and t["state"] != "doing":
                t["started"] = {"at": board_model.now_iso(), "by": "human"}
            elif state in ("todo", "proposed"):
                t.pop("started", None)
            if state:
                t["state"] = state
            t.update(fields)
            if note:
                board_model.add_note(t, note, "human")

        board_files.mutate(self.board_path, op)

    def stage(self, d, tid):
        row = d.store.task(tid)
        return row and row["stage"]

    def roles(self, tid=None):
        return [s.role for s in self.runner.started if tid in (None, s.task_id)]

    def spec(self, tid):
        return [s for s in self.runner.started if s.task_id == tid][-1]

    def commit(self, cwd, name="work.txt"):
        with open(os.path.join(cwd, name), "a", encoding="utf-8") as f:
            f.write("work\n")
        git(cwd, "add", "-A")
        git(cwd, "commit", "-qm", "work")

    def report(self, spec, status="ok", summary="Done.", checks=None, reading="What already exists."):
        if checks is None:
            checks = {key: "pass" for key, _ in checklists.checklist(self.get(spec.task_id).get("desc", ""))}
        with open(spec.result_path, "w", encoding="utf-8") as f:
            json.dump({"status": status, "summary": summary, "checks": checks, "reading": reading}, f)

    def play(self, d, tid, status="ok", **kw):
        spec = self.spec(tid)
        if spec.role == "coder" and status == "ok":
            self.commit(spec.cwd)
        self.report(spec, status, **kw)
        d.tick()
        return spec

    def to_review(self, d, tid):
        d.tick()
        self.play(d, tid)


class UnitTests(unittest.TestCase):
    def test_01_slug_and_branch_name(self):
        self.assertEqual(naming.branch_name("DV-02", "Añadir  búsqueda: ¿rápida?"), "tarea/DV-02-anadir-busqueda-rapida")
        self.assertEqual(naming.branch_name("DV-02", "🚀 ??? //"), "tarea/DV-02-task")
        self.assertEqual(naming.branch_name("G-01", "../..~^:*[x].lock"), "tarea/G-01-x-lock")
        long = naming.branch_name("DV-02", "word " * 40)
        self.assertLessEqual(len(long), len("tarea/DV-02-") + 40)
        self.assertFalse(long.endswith("-"))

    def test_02_config(self):
        folder = tempfile.mkdtemp(prefix="kanvas-flow-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, "kanvas-flow.json")

        def load(data):
            with open(path, "w", encoding="utf-8") as f:
                f.write(data if isinstance(data, str) else json.dumps(data))
            return flow_settings.load_config(path)

        default = flow_settings.load_config()
        self.assertEqual(default["max_loops"], 3)
        for role in flow_settings.AGENT_ROLES:
            settings = default["roles"][role]
            self.assertEqual((settings["agent"], settings["model"], settings["effort"]),
                             ("claude", "claude-sonnet-5-6", "high"))
        roles = load({"models": ["other"] + default["models"],
                      "roles": {"coder": {"model": "other"}, "reviewer": {"agent": "codex"}}})["roles"]
        self.assertEqual((roles["coder"]["agent"], roles["coder"]["model"], roles["coder"]["effort"]),
                         ("claude", "other", "high"))
        self.assertEqual((roles["reviewer"]["agent"], roles["reviewer"]["model"], roles["reviewer"]["effort"]),
                         ("codex", "", ""))
        shipped = flow_settings.load_config(os.path.join(ROOT, "kanvas-flow.json"))
        self.assertEqual(set(shipped["roles"]), set(flow_settings.ROLES))
        for bad in ({"max_loops": "3"}, {"paralel": 2}, {"roles": {"tester": {}}},
                    {"roles": {"coder": {"modle": "x"}}}, {"roles": {"coder": {"model": "", "effort": "high"}}},
                    "{not json", "[]"):
            with self.subTest(bad=bad), self.assertRaises(flow_errors.FlowError):
                load(bad)

    def test_03_relative_board_refused(self):
        with mock.patch.dict(os.environ, {"KANVAS_BOARD": "kanvas.json"}), self.assertRaisesRegex(flow_errors.FlowError, "absolute"):
            flow_cli.resolve_board(None)
        with self.assertRaisesRegex(flow_errors.FlowError, "absolute"):
            flow_cli.resolve_board(os.path.join("..", "kanvas.json"))
        folder = tempfile.mkdtemp(prefix="kanvas flow ")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        board = os.path.join(folder, "kanvas.json")
        write_board(board, board_files.new_board())
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(flow_cli.main(["--board", board, "env"]), 0)
        self.assertIn("KANVAS_BOARD", out.getvalue())
        self.assertIn(board if os.name == "nt" else shlex.quote(board), out.getvalue())

    def test_04_orca_adapter(self):
        calls, answers = [], {}

        def call(args):
            calls.append(args)
            value = answers[" ".join(args[:2])]
            if isinstance(value, Exception):
                raise value
            return value

        runner = agent_runners.OrcaRunner(call)
        spec = agent_runners.RunSpec("k", "DV-01", "coder", "claude", "m", "high", "/w", "Do it", "/r.json", None)
        with self.assertRaises(flow_errors.Refused):
            runner.start(spec)
        self.assertEqual(calls, [])
        runner.bind(lambda: "run_1", lambda: "term_1")
        answers["orchestration worker-start"] = {"dispatchId": "ctx_1", "state": "ready"}
        self.assertEqual(runner.start(spec), "ctx_1")
        self.assertEqual(calls[-1], ["orchestration", "worker-start", "--environment", "local", "--run", "run_1",
                                     "--from", "term_1", "--worktree", "path:/w", "--agent", "claude", "--task-title", "DV-01 · Coder",
                                     "--spec", "Do it", "--model", "m", "--effort", "high"])
        runner.start(spec._replace(model="", effort=""))
        self.assertNotIn("--model", calls[-1])
        for answer, kind in (({}, flow_errors.FlowError), ({"dispatchId": "c", "state": "outcome_unknown"},
                              flow_errors.FlowError), ({"failedStage": "launch"}, flow_errors.Refused)):
            answers["orchestration worker-start"] = answer
            with self.subTest(answer=answer), self.assertRaises(flow_errors.FlowError) as caught:
                runner.start(spec)
            self.assertIs(type(caught.exception), kind)

        def shown(state, activity="working", liveness="live", wait=None):
            answers["orchestration worker-show"] = {
                "worker": {"state": state}, "observation": {"agentWait": wait},
                "projection": {"liveness": {"verdict": liveness}, "stage": {"activity": activity}}}

        for expected, settled, show in (
                ("running", False, ("ready",)), ("idle", False, ("ready", "idle")), ("idle", False, ("ready", "done")),
                ("waiting", False, ("ready", "idle", "live", {"kind": "permission"})),
                ("unknown", False, ("ready", "working", "unverifiable")),
                ("exited", False, ("ready", "working", "exited")), ("exited", False, ("stopped",)),
                ("idle", True, ("succeeded", "idle")), ("idle", True, ("failed", "unknown", "exited"))):
            shown(*show)
            with self.subTest(show=show):
                self.assertEqual((runner.poll("ctx_1", spec), runner.reported("ctx_1", spec)), (expected, settled))
        answers["orchestration worker-release"] = answers["orchestration worker-stop"] = {}
        for state, verb in (("succeeded", "worker-release"), ("stopped", "worker-release"), ("ready", "worker-stop")):
            shown(state)
            self.assertTrue(runner.close("ctx_1"))
            self.assertEqual(calls[-1], ["orchestration", verb, "--dispatch", "ctx_1"])
        answers["orchestration worker-stop"] = flow_errors.Refused("stop_unknown")
        self.assertFalse(runner.close("ctx_1"))
        worker = {"workspace": "repo::/w", "state": "ready", "liveness": "live"}
        answers["orchestration worker-list"] = {"workers": [worker]}
        self.assertIs(runner.alive(spec), True)
        answers["orchestration worker-list"] = {"workers": [dict(worker, state="succeeded")]}
        self.assertIs(runner.alive(spec), False)
        answers["orchestration worker-show"] = answers["orchestration worker-list"] = flow_errors.FlowError("down")
        self.assertEqual((runner.poll("ctx_1", spec), runner.reported("ctx_1", spec)), ("unknown", False))
        self.assertIsNone(runner.alive(spec))
        answers["orchestration worker-read"] = {"transcript": {"messages": [
            {"role": "user", "blocks": [{"text": "the prompt"}]},
            {"role": "assistant", "blocks": [{"text": "Added a note."}, {"type": "tool"}]}]}}
        self.assertEqual(runner.read("ctx_1"), "Added a note.")
        workspaces = worktrees.OrcaWorkspaces("/repo", "main", call)
        answers["worktree rm"] = {}
        workspaces.remove("/w")
        self.assertEqual(calls[-1], ["worktree", "rm", "--worktree", "path:/w"])
        workspaces.remove("/w", delete_branch=True)
        self.assertEqual(calls[-1], ["worktree", "rm", "--worktree", "path:/w", "--delete-branch"])
        answers["agent list"] = {"agents": [{"state": "done"}]}
        self.assertFalse(workspaces.busy("/w"))
        for found in ({"agents": [{"state": "working"}]}, flow_errors.FlowError("down")):
            answers["agent list"] = found
            self.assertTrue(workspaces.busy("/w"))
        answers["worktree create"] = {}
        worktrees.OrcaWorkspaces("/repo", "origin/main", call).create("tarea/DV-01-x")
        self.assertEqual(calls[-1], ["worktree", "create", "--repo", "path:/repo", "--name", "tarea-DV-01-x",
                                     "--branch", "tarea/DV-01-x", "--base-branch", "origin/main", "--no-parent"])
        with self.assertRaises(flow_errors.Refused):
            worktrees.orca_call("no-such-program-here", ["agent", "list"])
        replies = (('{"ok": false, "error": {"code": "repo_not_found"}}', flow_errors.Refused),
                   ('{"ok": false, "error": {"code": "runtime_timeout"}}', flow_errors.FlowError),
                   ("garbage", flow_errors.FlowError))
        for stdout, kind in replies:
            with self.subTest(stdout=stdout), mock.patch("shutil.which", return_value="orca"), \
                    mock.patch("subprocess.run", return_value=mock.Mock(stdout=stdout)):
                with self.assertRaises(flow_errors.FlowError) as caught:
                    worktrees.orca_call("orca", ["agent", "launch"])
                self.assertIs(type(caught.exception), kind)

    def test_05_test_list_reader(self):
        self.assertEqual(checklists.checklist(DESC), [("T1", "adds two numbers (unit): proves the sum"),
                                                ("F1", "Run it: it prints the sum")])
        other = ("**Tests to implement:**\n\n1. one\n   more about one\n2) two\n\n"
                 "**Flows to test**:\n- [ ] walk\n- [x] run\n\nAfterwards:\n- not a flow")
        self.assertEqual([key for key, _ in checklists.checklist(other)], ["T1", "T2", "F1", "F2"])
        for missing in ("", "## Tests to implement\n- one\n", "## Flows to test\n- one\n",
                        "## Tests to implement\n\n## Flows to test\n- one\n",
                        "## Tests to implement\n- one\n## Flows to test\nnone yet\n"):
            with self.subTest(desc=missing):
                self.assertEqual(checklists.checklist(missing), [])

    def test_25_each_role_has_a_reader_model_setting(self):
        config = flow_settings.load_config()
        self.assertEqual({s["reader"] for s in config["roles"].values()}, {"claude-haiku-5-5"})
        self.assertEqual(flow_settings.load_config(os.path.join(ROOT, "kanvas-flow.json"))["roles"], config["roles"])
        self.assertFalse(config["share_summaries"])
        folder = tempfile.mkdtemp(prefix="kanvas-flow-config-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, "config.json")

        def load(data):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            return flow_settings.load_config(path)

        roles = load({"roles": {"coder": {"agent": "codex"}, "planner": {"agent": "codex", "reader": "small"}}})["roles"]
        self.assertEqual((roles["coder"]["reader"], roles["planner"]["reader"]), ("", "small"))
        for wrong in ({"roles": {"coder": {"reader": 1}}}, {"share_summaries": "yes"}):
            with self.assertRaises(flow_errors.FlowError):
                load(wrong)


class PipelineTests(FlowCase):
    def test_06_one_shared_board_from_a_worktree(self):
        self.put(self.ready("DV-01"))
        other = os.path.join(self.dir, "other")
        git(self.repo, "worktree", "add", "-q", "-b", "side", other)
        local = os.path.join(other, "kanvas.json")
        shutil.copyfile(self.board_path, local)
        with open(local, "rb") as f:
            before = f.read()
        env = dict(os.environ, KANVAS_BOARD=self.board_path)
        subprocess.run([sys.executable, os.path.join(ROOT, "kanvas.py"), "start", "DV-01", "-m", "from a worktree"],
                       cwd=other, env=env, check=True, capture_output=True)
        self.assertEqual(self.get("DV-01")["state"], "doing")
        with open(local, "rb") as f:
            self.assertEqual(f.read(), before)
        self.human("DV-01", "todo")
        d = self.dispatcher()
        d.tick()
        self.assertIn(f'--board "{self.board_path}"', self.spec("DV-01").prompt)

    def test_07_pipeline(self):
        self.put(self.ready("DV-01", title="Sum two numbers"))
        d = self.dispatcher()
        d.tick()
        spec = self.spec("DV-01")
        self.assertEqual((spec.role, self.get("DV-01")["state"]), ("coder", "doing"))
        self.assertEqual(git(spec.cwd, "rev-parse", "--abbrev-ref", "HEAD"), "tarea/DV-01-sum-two-numbers")
        for expected in ("T1: adds two numbers", "F1: Run it", "Do not run start, finish or pause", spec.result_path):
            self.assertIn(expected, spec.prompt)
        self.play(d, "DV-01", summary="It sums.")
        self.assertEqual((self.spec("DV-01").role, self.get("DV-01")["state"]), ("reviewer", "review"))
        self.play(d, "DV-01")
        self.play(d, "DV-01")
        self.play(d, "DV-01")
        self.assertEqual(self.roles(), ["coder", "reviewer", "simplifier", "retest"])
        self.assertIn("retest after Simplifier", self.spec("DV-01").prompt)
        self.assertEqual((self.stage(d, "DV-01"), self.get("DV-01")["state"]), ("ready", "review"))
        self.assertIn("It sums.", self.notes("DV-01"))
        self.assertTrue(any(n.startswith("Reviewed, simplified and retested") for n in self.notes("DV-01")))
        d.tick()
        self.assertEqual(len(self.runner.started), 4)

    def test_08_restart_never_starts_the_same_work_twice(self):
        self.put(self.ready("DV-01"))
        first = self.dispatcher()
        with mock.patch.object(dispatcher.Dispatcher, "launch", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                first.tick()
        self.assertEqual((self.get("DV-01")["state"], self.runner.started), ("doing", []))
        second = self.dispatcher()
        second.tick()
        self.assertEqual((self.roles(), self.workspaces.created), (["coder"], ["tarea/DV-01-task-dv-01"]))
        third = self.dispatcher()
        third.tick()
        third.tick()
        self.assertEqual(self.roles(), ["coder"])
        self.commit(self.spec("DV-01").cwd)
        self.report(self.spec("DV-01"))
        with mock.patch.object(dispatcher.Dispatcher, "move", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                third.tick()
        self.assertEqual(self.get("DV-01")["state"], "review")
        fourth = self.dispatcher()
        fourth.tick()
        fourth.tick()
        self.assertEqual(self.roles(), ["coder", "reviewer"])
        self.assertEqual(self.notes("DV-01").count("Done."), 1)

    def test_08_an_unconfirmed_launch_is_waited_for_not_repeated(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        self.runner.error = flow_errors.FlowError("no answer")
        d.tick()
        self.runner.error = None
        self.now += 5
        d.tick()
        self.dispatcher().tick()
        self.assertEqual(self.runner.started, [])
        self.assertEqual(d.store.active_run("DV-01")["state"], "starting")
        self.runner.may_be_alive = False
        d.tick()
        d.tick()
        self.assertEqual((self.runner.started, self.stage(d, "DV-01")), ([], "needs_human"))
        self.assertIn("may not have started", self.notes("DV-01")[-1])

    def test_08_a_worktree_made_before_a_crash_is_reused(self):
        self.put(self.ready("DV-01"))
        first = self.dispatcher()
        with mock.patch.object(dispatcher.Dispatcher, "move", autospec=True, side_effect=self.die_after_worktree):
            with self.assertRaises(KeyboardInterrupt):
                first.tick()
        second = self.dispatcher()
        second.tick()
        self.assertEqual((len(self.workspaces.created), self.roles()), (1, ["coder"]))

    def die_after_worktree(self, d, task_id, stage, **values):
        if "worktree" in values:
            raise KeyboardInterrupt
        d.store.update("tasks", task_id, stage=stage, **values)

    def test_09_a_second_dispatcher_is_refused(self):
        self.put()
        config = os.path.join(self.dir, "config.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"base_branch": "main"}, f)
        args = ["--board", self.board_path, "--state", self.state, "--config", config, "run", "--once"]
        os.makedirs(self.state)
        held = agent_runners.try_lock(os.path.join(self.state, "dispatcher.lock"))
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(flow_cli.main(args), 1)
        self.assertIn("Another dispatcher", err.getvalue())
        held.close()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(flow_cli.main(args), 0)
        first = flow_settings.default_state_dir(self.board_path, self.repo)
        self.assertEqual(first, flow_settings.default_state_dir(os.path.join(self.repo, ".", "kanvas.json"), self.repo))
        inside = ["--board", self.board_path, "--state", os.path.join(self.repo, "state"), "status"]
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(flow_cli.main(inside), 1)
        self.assertIn("outside the repository", err.getvalue())

    def test_11_one_worktree_and_branch_per_task(self):
        self.put(self.ready("DV-01", title="First"))
        d = self.dispatcher()
        d.tick()
        first = self.spec("DV-01").cwd
        self.play(d, "DV-01")
        self.human("DV-01", title="Renamed")
        self.play(d, "DV-01", "fail", summary="no")
        self.assertEqual((self.spec("DV-01").role, self.spec("DV-01").cwd), ("coder", first))
        self.assertEqual(self.workspaces.created, ["tarea/DV-01-first"])
        branches = git(self.repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/tarea/").splitlines()
        self.assertEqual(branches, ["tarea/DV-01-first"])

    def test_11_a_leftover_branch_or_worktree_stops_and_asks(self):
        git(self.repo, "branch", "tarea/DV-01-old")
        self.put(self.ready("DV-01"), self.ready("DV-02", at="2026-01-01T00:00:00Z"))
        d = self.dispatcher()
        d.tick()
        self.assertEqual((self.stage(d, "DV-01"), self.roles("DV-01")), ("needs_human", []))
        self.assertIn("tarea/DV-01-old already exists", self.notes("DV-01")[-1])
        self.assertEqual(self.roles("DV-02"), ["coder"])
        d.tick()
        self.assertEqual(len(self.notes("DV-01")), 1)
        self.put(self.ready("DV-02", at="2026-02-02T00:00:00Z"))
        d.tick()
        d.tick()
        self.assertEqual(self.roles("DV-02"), ["coder"])
        self.assertIn("An earlier task with this ID", self.notes("DV-02")[-1])

    def test_12_three_failed_loops_stop_and_a_note_restarts(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        for _ in range(3):
            self.play(d, "DV-01")
            self.play(d, "DV-01", "fail", summary="Wrong sum")
        self.assertEqual(self.roles(), ["coder", "reviewer"] * 3)
        self.assertIn("reviewer: Wrong sum", self.runner.started[2].prompt)
        self.assertEqual((self.stage(d, "DV-01"), self.get("DV-01")["state"]), ("needs_human", "doing"))
        self.assertIsNotNone(board_model.open_question(self.get("DV-01")))
        self.assertIn("3 attempts failed", self.notes("DV-01")[-1])
        d.tick()
        self.dispatcher().tick()
        self.assertEqual(len(self.runner.started), 6)
        self.human("DV-01", note="Use integers")
        d.tick()
        d.tick()
        self.assertEqual((self.roles()[6:], d.store.task("DV-01")["loops"]), (["coder"], 0))
        self.assertIn("Use integers", self.spec("DV-01").prompt)

    def test_13_git_is_checked(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        self.report(self.spec("DV-01"))
        d.tick()
        self.assertEqual((self.roles(), d.store.task("DV-01")["loops"]), (["coder", "coder"], 1))
        self.assertIn("Nothing was committed", self.spec("DV-01").prompt)
        self.commit(self.spec("DV-01").cwd)
        with open(os.path.join(self.spec("DV-01").cwd, "scratch.txt"), "w", encoding="utf-8") as f:
            f.write("left over")
        self.report(self.spec("DV-01"))
        d.tick()
        self.assertIn("Uncommitted files", self.spec("DV-01").prompt)
        os.remove(os.path.join(self.spec("DV-01").cwd, "scratch.txt"))
        git(self.spec("DV-01").cwd, "checkout", "-q", "-b", "elsewhere")
        self.report(self.spec("DV-01"))
        d.tick()
        self.assertEqual(self.stage(d, "DV-01"), "needs_human")
        self.assertIn("left its branch", self.notes("DV-01")[-1])

    def test_14_agents_and_runners_swap_per_role(self):
        other = FakeRunner()
        path = os.path.join(self.dir, "config.json")

        def save(coder):
            with open(path, "w", encoding="utf-8") as f:
                roles = {role: {"runner": "fake"} for role in flow_settings.AGENT_ROLES}
                roles["coder"] = coder
                json.dump({"base_branch": "main", "roles": roles}, f)

        save({"runner": "fake"})
        self.put(self.ready("DV-01"))
        d = dispatcher.Dispatcher(flow_settings.load_config(path), self.board_path, self.repo, self.state, self.workspaces,
                            {"fake": self.runner, "other": other}, out=lambda line: None, config_path=path)
        self.dispatchers.append(d)
        d.tick()
        save({"runner": "other", "agent": "codex"})
        self.put(*board_files.load_board(self.board_path)["tasks"], self.ready("DV-02"))
        d.tick()
        self.assertEqual([(s.task_id, s.agent) for s in other.started], [("DV-02", "codex")])
        self.assertEqual(([s.task_id for s in self.runner.started], self.runner.closed), (["DV-01"], []))
        self.assertIn("--as codex-coder", other.started[0].prompt)
        save({"runner": "nowhere"})
        d.tick()
        self.assertEqual(d.config["roles"]["coder"]["runner"], "other")

    def test_15_send_back_is_for_the_dispatcher_only(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        self.to_review(d, "DV-01")
        self.assertEqual(self.get("DV-01")["state"], "review")
        with open(self.board_path, "rb") as f:
            before = f.read()
        for args in (["start", "DV-01"], ["finish", "DV-01", "-m", "x"], ["pause", "DV-01"], ["send-back", "DV-01"],
                     ["ask", "DV-01", "x"]):
            with self.subTest(command=args[0]):
                proc = subprocess.run([sys.executable, os.path.join(ROOT, "kanvas.py"), "--board", self.board_path,
                                       *args], capture_output=True)
                self.assertNotEqual(proc.returncode, 0)
        with open(self.board_path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.play(d, "DV-01", "fail", summary="Fix the sum")
        sent = self.get("DV-01")
        self.assertEqual((sent["state"], sent["started"]["by"]), ("doing", "kanvas-flow"))
        self.assertIn("Sent back: (reviewer) Fix the sum", self.notes("DV-01"))
        for state in ("proposed", "todo", "doing", "done"):
            with self.subTest(state=state), self.assertRaises(errors.KanvasError):
                dispatcher.send_back({"tasks": [task("DV-09", state)]}, "DV-09", "no")

    def test_16_done_is_not_merged(self):
        self.put(self.ready("DV-01", state="done"), self.ready("DV-02", ["DV-01"]), self.ready("DV-03", yolo=True),
                 self.ready("DV-04", ["DV-03"], yolo=True))
        d = self.dispatcher()
        self.to_review(d, "DV-03")
        self.assertEqual((self.get("DV-03")["state"], d.store.task("DV-03")["yolo_done"]), ("done", 1))
        self.assertEqual(self.roles("DV-03"), ["coder", "reviewer"])
        for _ in range(3):
            self.play(d, "DV-03")
        d.tick()
        self.assertEqual(self.stage(d, "DV-03"), "ready")
        self.assertEqual((self.roles("DV-02"), self.roles("DV-04")), ([], []))
        self.assertEqual((self.get("DV-02")["state"], self.get("DV-04")["state"]), ("todo", "todo"))
        waiting = d.store.rows("SELECT task_id FROM events WHERE kind = 'waiting for merge' ORDER BY task_id")
        self.assertEqual([r["task_id"] for r in waiting], ["DV-02", "DV-04"])

    def test_17_the_dispatcher_follows_the_human(self):
        def running():
            self.put(self.ready("DV-01"))
            self.runner = FakeRunner()
            shutil.rmtree(self.state, ignore_errors=True)
            d = self.dispatcher()
            d.tick()
            return d

        for name, act, stage in (
                ("proposal", lambda: self.human("DV-01", "proposed"), "held"),
                ("to do", lambda: self.human("DV-01", "todo"), "held"),
                ("taken", lambda: (self.human("DV-01", "todo"), self.human("DV-01", "doing")), "held"),
                ("done", lambda: self.human("DV-01", "done"), "ready"),
                ("deleted", lambda: self.put(), "held")):
            with self.subTest(move=name):
                d = running()
                act()
                d.tick()
                d.tick()
                replanned = ["planner"] if name == "proposal" else []
                self.assertEqual((self.stage(d, "DV-01"), self.runner.closed, self.roles()),
                                 (stage, ["fake-1"], ["coder", *replanned]))
                d.close()
                self.dispatchers.remove(d)
                git(self.repo, "worktree", "remove", "--force", self.workspaces.find("DV-01")[0])
                git(self.repo, "branch", "-q", "-D", "tarea/DV-01-task-dv-01")
        with self.subTest(move="send back"):
            d = running()
            cwd = self.spec("DV-01").cwd
            self.play(d, "DV-01")
            self.human("DV-01", "todo", "Sent back: round the sum")
            d.tick()
            d.tick()
            self.assertEqual((self.spec("DV-01").role, self.spec("DV-01").cwd), ("coder", cwd))
            self.assertIn("round the sum", self.spec("DV-01").prompt)
            self.assertEqual(self.get("DV-01")["state"], "doing")
        with self.subTest(move="resume after to do"):
            self.human("DV-01", "todo")
            d.tick()
            self.assertEqual(self.stage(d, "DV-01"), "held")
            with self.assertRaises(flow_errors.FlowError):
                d.resume("DV-09")
            d.resume("DV-01")
            d.tick()
            self.assertEqual((self.stage(d, "DV-01"), self.get("DV-01")["state"]), ("code", "doing"))

    def test_18_planner(self):
        self.put(task("DV-01", "proposed", "DV", desc="An idea"), task("DV-02", "proposed", "DV", by="claude-planner"))
        d = self.dispatcher()
        d.tick()
        d.tick()
        self.assertEqual((self.roles("DV-01"), self.roles("DV-02")), (["planner"], []))
        spec = self.spec("DV-01")
        self.assertNotEqual(spec.cwd, self.repo)
        for expected in ("## Tests to implement", "## Flows to test", " edit DV-01 ", " propose GROUP"):
            self.assertIn(expected, spec.prompt)
        self.human("DV-01", desc=DESC)
        self.play(d, "DV-01")
        d.tick()
        self.assertEqual(self.roles("DV-01"), ["planner"])
        self.human("DV-01", note="Changes requested: smaller", desc="Smaller")
        d.tick()
        self.assertEqual(self.roles("DV-01"), ["planner", "planner"])
        self.play(d, "DV-01")
        self.assertIn("still lacks a list", self.notes("DV-01")[-1])
        failed = d.store.rows("SELECT summary FROM runs WHERE state = 'failed'")
        self.assertEqual([r["summary"] for r in failed], ["The planner did not add both lists."])
        d.tick()
        self.assertEqual(self.roles("DV-01"), ["planner", "planner"])

    def test_19_no_lists_no_coder(self):
        self.put(self.ready("DV-01", desc="Just an idea"))
        d = self.dispatcher()
        d.tick()
        d.tick()
        self.assertEqual((self.runner.started, self.workspaces.created, self.stage(d, "DV-01")), ([], [], None))
        self.assertEqual((self.notes("DV-01"), self.get("DV-01")["state"]), ([checklists.NO_LISTS], "todo"))
        self.human("DV-01", desc=DESC)
        d.tick()
        self.assertEqual(self.roles(), ["coder"])
        self.human("DV-01", desc="Lists removed")
        self.play(d, "DV-01", "fail", summary="x")
        self.assertEqual((self.roles(), self.stage(d, "DV-01")), (["coder"], "needs_human"))

    def test_20_reviewer_must_pass_every_item(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        self.to_review(d, "DV-01")
        for number, checks in enumerate(({"T1": "pass"}, {"T1": "pass", "F1": "not run"}), 1):
            self.play(d, "DV-01", checks=checks)
            self.assertEqual((self.spec("DV-01").role, d.store.task("DV-01")["loops"]), ("coder", number))
            self.assertIn("Not passed: F1", self.spec("DV-01").prompt)
            self.play(d, "DV-01")
        self.play(d, "DV-01", checks={"T1": "pass", "F1": "pass"})
        self.assertEqual(self.spec("DV-01").role, "simplifier")

    def test_21_retest_runs_detached(self):
        runs, fail = os.path.join(self.dir, "runs.txt"), os.path.join(self.dir, "fail")
        code = ("import os, sys, time\nopen(sys.argv[1], 'a').write('run\\n')\ntime.sleep(1)\n"
                "assert 'KANVAS_BOARD' not in os.environ\nsys.exit(os.path.exists(sys.argv[2]))")
        self.config["test_command"] = ["{python}", "-c", code, runs, fail]
        self.config["start_grace_seconds"] = 20
        self.put(self.ready("DV-01"))
        open(fail, "w").close()
        d = self.dispatcher()
        with mock.patch.dict(os.environ, {"KANVAS_BOARD": self.board_path}):
            self.to_review(d, "DV-01")
            self.play(d, "DV-01")
            self.play(d, "DV-01")
        self.assertEqual(self.stage(d, "DV-01"), "retest")
        restarted = self.dispatcher()
        self.wait(restarted, "DV-01", "simplify")
        self.assertIn("retest: Tests failed (exit 1)", self.spec("DV-01").prompt)
        self.assertEqual(self.spec("DV-01").role, "simplifier")
        os.remove(fail)
        self.play(restarted, "DV-01")
        self.wait(restarted, "DV-01", "ready")
        with open(runs, encoding="utf-8") as f:
            self.assertEqual(f.read().split(), ["run", "run"])

    def wait(self, d, tid, stage):
        deadline = time.monotonic() + 30
        while self.stage(d, tid) != stage:
            self.assertLess(time.monotonic(), deadline, f"{tid} stayed at {self.stage(d, tid)}")
            time.sleep(0.1)
            d.tick()

    def test_22_exit_idle_and_timeout_never_leave_two_agents(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        self.runner.states["fake-1"] = "exited"
        self.now += 1
        d.tick()
        self.assertEqual((self.roles(), self.runner.closed, d.store.task("DV-01")["loops"]),
                         (["coder", "coder"], ["fake-1"], 1))
        self.runner.states["fake-2"] = "idle"
        d.tick()
        self.now += 9
        d.tick()
        self.assertEqual(len(self.runner.started), 2)
        self.now += 2
        d.tick()
        self.assertEqual((self.runner.closed[-1], len(self.runner.started)), ("fake-2", 3))
        self.runner.states["fake-3"] = "waiting"
        d.tick()
        self.now += 1000
        d.tick()
        self.assertEqual((len(self.runner.started), self.stage(d, "DV-01")), (3, "code"))
        self.runner.states["fake-3"] = "running"
        d.tick()
        self.runner.closes = False
        self.now += 101
        d.tick()
        d.tick()
        self.assertEqual((len(self.runner.started), self.stage(d, "DV-01")), (3, "needs_human"))
        self.assertIn("could not be closed", self.notes("DV-01")[-1])

    def test_22_a_refused_launch_asks_and_is_not_retried(self):
        self.put(self.ready("DV-01"), self.ready("DV-02"))
        self.workspaces.broken = True
        d = self.dispatcher()
        d.tick()
        d.tick()
        self.assertIn("no room for a worktree", self.notes("DV-01")[-1])
        self.assertEqual((self.stage(d, "DV-01"), len(self.notes("DV-01"))), ("needs_human", 1))
        self.workspaces.broken = False
        self.runner.error = flow_errors.Refused("no such agent")
        self.human("DV-01", note="try again")
        d.tick()
        d.tick()
        self.assertEqual((self.stage(d, "DV-01"), self.runner.started), ("needs_human", []))
        self.assertIn("could not be started: no such agent", self.notes("DV-01")[-1])
        self.runner.error = None
        self.human("DV-01", note="fixed")
        d.tick()
        d.tick()
        self.assertEqual(self.roles("DV-01"), ["coder"])


class ReaderTests(FlowCase):
    def configured(self, share, repo=None, board=None, folder=None, runner=None):
        folder = folder or self.dir
        path = os.path.join(folder, "config.json")
        self.save_config(path, share)
        workspaces = FakeWorkspaces(repo, os.path.join(folder, "worktrees")) if repo else self.workspaces
        made = dispatcher.Dispatcher(flow_settings.load_config(path), board or self.board_path, repo or self.repo,
                               os.path.join(folder, "state"), workspaces,
                               {"fake": runner or self.runner, "command": agent_runners.CommandRunner()},
                               clock=lambda: self.now, out=lambda line: None, config_path=path,
                               library=os.path.join(self.dir, "library"))
        self.dispatchers.append(made)
        return made

    def save_config(self, path, share):
        roles = {role: {"runner": "fake"} for role in flow_settings.AGENT_ROLES}
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"base_branch": "main", "start_grace_seconds": 0, "share_summaries": share, "roles": roles}, f)

    def second_project(self):
        folder = os.path.join(self.dir, "second")
        os.makedirs(folder)
        repo = make_repo(folder)
        board = os.path.join(repo, "kanvas.json")
        write_board(board, {"kanvas": 1, "title": "Second", "groups": [{"id": "DV", "name": "Development"}],
                            "tasks": [self.ready("DV-01")]})
        runner = FakeRunner()
        self.configured(False, repo, board, folder, runner).tick()
        return runner.started[0].prompt

    def summary(self, name):
        with open(os.path.join(self.state, "summaries", name), encoding="utf-8") as f:
            return f.read()

    def every_role(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc="An idea"))
        d = self.dispatcher()
        d.tick()
        planner = self.play(d, "DV-02", reading="Planner read the tree.")
        coder = self.play(d, "DV-01", reading="Coder read the tree.")
        reviewer = self.play(d, "DV-01", reading="")
        simplifier = self.play(d, "DV-01", reading="Simplifier read the tree.")
        self.assertEqual([s.role for s in (planner, coder, reviewer, simplifier)],
                         ["planner", "coder", "reviewer", "simplifier"])
        return planner, coder, reviewer, simplifier

    def test_26_every_role_delegates_its_reading(self):
        specs = self.every_role()
        for spec in specs:
            self.assertIn("hand the reading to an Orca worker on the model claude-haiku-5-5", spec.prompt, spec.role)
            self.assertIn(os.path.join(self.state, "summaries"), spec.prompt, spec.role)
        self.assertIn("what each changed file does and what needs refactoring", specs[3].prompt)

    def test_27_summaries_are_kept_by_project_and_task(self):
        self.every_role()
        for name, text in (("DV-02-planner.md", "Planner read the tree."), ("DV-01-coder.md", "Coder read the tree."),
                           ("DV-01-simplifier.md", "Simplifier read the tree.")):
            saved = self.summary(name)
            self.assertIn(text, saved)
            self.assertIn(f"- Repository: {self.repo}", saved)

    def test_28_who_must_leave_a_summary(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc=DESC))
        d = self.dispatcher()
        d.tick()
        self.play(d, "DV-02", reading="")
        self.assertIn("The Planner left no summary", self.notes("DV-02")[-1])
        self.play(d, "DV-01", reading="")
        self.assertEqual(self.get("DV-01")["state"], "review")
        self.play(d, "DV-01", reading="")
        self.assertEqual(self.spec("DV-01").role, "simplifier")
        self.play(d, "DV-01", reading="")
        self.assertEqual(self.roles("DV-01"), ["coder", "reviewer", "simplifier", "simplifier"])
        self.assertIn("No summary of the files read", self.spec("DV-01").prompt)

    def test_29_sharing_is_off_until_a_project_turns_it_on(self):
        self.put(self.ready("DV-01"))
        first = self.configured(False)
        self.to_review(first, "DV-01")
        library = os.path.join(self.dir, "library")
        self.assertNotIn(library, self.second_project())

    def test_29_a_shared_project_is_offered_until_turned_off(self):
        self.put(self.ready("DV-01"))
        first = self.configured(True)
        self.to_review(first, "DV-01")
        shared = os.path.join(self.dir, "library", first.project)
        self.assertEqual(sorted(os.listdir(shared)), ["DV-01-coder.md", "source.json"])
        self.assertNotIn(shared, self.spec("DV-01").prompt)
        self.assertIn(shared, self.second_project())
        dispatcher.Dispatcher(self.config, self.board_path, self.repo, first.state_dir, self.workspaces,
                        {"fake": self.runner}, library=first.library).close()
        self.assertTrue(os.path.isdir(shared))
        shutil.rmtree(shared)
        self.configured(True).tick()
        self.assertTrue(os.path.isdir(shared))
        self.save_config(first.config_path, False)
        shutil.rmtree(os.path.join(self.dir, "second"))
        self.assertNotIn(shared, self.second_project())
        first.tick()
        self.assertFalse(os.path.exists(shared))

    def test_30_without_a_reader_model_agents_read_for_themselves(self):
        self.config["roles"]["coder"]["reader"] = ""
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        self.assertIn("Read the files you need yourself.", self.spec("DV-01").prompt)
        self.assertNotIn("subagent", self.spec("DV-01").prompt)
        self.play(d, "DV-01")
        self.assertEqual(self.get("DV-01")["state"], "review")

    def test_31_summaries_never_replace_reading_what_you_judge_or_edit(self):
        _, coder, reviewer, simplifier = self.every_role()
        self.assertIn("Read the actual diff of the branch against where it started yourself.", reviewer.prompt)
        self.assertIn("Never judge it from a summary.", reviewer.prompt)
        for spec in (coder, simplifier):
            self.assertIn("Read a file yourself before you edit it", spec.prompt, spec.role)

    def test_32_a_summary_records_the_commit_it_describes(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        before = git(self.spec("DV-01").cwd, "rev-parse", "HEAD")
        spec = self.play(d, "DV-01")
        self.assertIn(f"- Commit: {before}", self.summary("DV-01-coder.md"))
        self.assertEqual(git(spec.cwd, "diff", "--name-only", before, "--", "work.txt").strip(), "work.txt")
        for expected in ("It is out of date for a file that changed since", "diff --name-only COMMIT -- FILE"):
            self.assertIn(expected, self.spec("DV-01").prompt)


class StuckAndPlannerTests(FlowCase):
    def announced(self, tid):
        return [text for text in self.notes(tid) if "is waiting for a person" in text]

    def asking(self, tid):
        return bool(board_model.open_question(self.get(tid)))

    def proposals(self, *ids):
        self.put(*[task(tid, "proposed", "DV", desc="An idea") for tid in ids])

    def test_33_a_waiting_agent_is_announced_once(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        self.runner.states["fake-1"] = "waiting"
        d.tick()
        d.tick()
        [notice] = self.announced("DV-01")
        for expected in ("Question: The coder", "tarea-DV-01-task-dv-01", "fake worker fake-1"):
            self.assertIn(expected, notice)
        self.assertTrue(self.asking("DV-01"))
        d.close()
        d = self.dispatcher()
        self.now += 1000
        d.tick()
        self.assertEqual((len(self.announced("DV-01")), self.runner.closed, self.roles()), (1, [], ["coder"]))
        self.runner.states["fake-1"] = "running"
        d.tick()
        self.assertFalse(self.asking("DV-01"))
        self.now += 50
        d.tick()
        self.assertEqual(self.runner.closed, [])
        self.runner.states["fake-1"] = "waiting"
        d.tick()
        self.assertEqual(len(self.announced("DV-01")), 2)

    def test_33_every_card_state_gets_the_notice(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc="An idea"))
        d = self.dispatcher()
        d.tick()
        self.play(d, "DV-01")
        for handle in ("fake-2", "fake-3"):
            self.runner.states[handle] = "waiting"
        d.tick()
        d.tick()
        for tid, role in (("DV-01", "reviewer"), ("DV-02", "planner")):
            [notice] = self.announced(tid)
            self.assertTrue(notice.startswith(f"The {role} is waiting"), notice)

    def test_33_a_run_that_ends_while_waiting_leaves_no_stale_question(self):
        self.put(self.ready("DV-01"), self.ready("DV-02"))
        self.config["max_loops"] = 2
        d = self.dispatcher()
        d.tick()
        self.runner.states["fake-1"] = "waiting"
        d.tick()
        self.play(d, "DV-01", "fail", summary="No luck.")
        d.tick()
        self.assertEqual((self.roles("DV-01"), self.asking("DV-01")), (["coder", "coder"], False))
        self.runner.states[f"fake-{len(self.runner.started)}"] = "waiting"
        d.tick()
        self.play(d, "DV-01", "fail", summary="Still no luck.")
        d.tick()
        self.assertIn("2 attempts failed", board_model.open_question(self.get("DV-01"))["text"])

    def test_34_the_planner_has_its_own_temporary_worktree(self):
        self.proposals("DV-01")
        d = self.dispatcher()
        d.tick()
        spec = self.spec("DV-01")
        branch = git(spec.cwd, "rev-parse", "--abbrev-ref", "HEAD")
        self.assertNotEqual(os.path.realpath(spec.cwd), self.repo)
        self.assertTrue(branch.startswith("kanvas-flow/planner/DV-01-"), branch)
        self.assertEqual((self.workspaces.find("DV-01"), self.workspaces.branches("DV-01")), (None, []))
        d.close()
        d = self.dispatcher()
        d.tick()
        self.assertEqual((self.workspaces.created, self.roles()), ([branch], ["planner"]))
        self.human("DV-01", desc=DESC)
        self.play(d, "DV-01")
        self.assertFalse(os.path.exists(spec.cwd))
        self.assertEqual(git(self.repo, "branch", "--list", branch), "")
        self.assertEqual(d.store.rows("SELECT * FROM scratch"), [])
        self.assertEqual(git(self.repo, "status", "--porcelain", "--untracked-files=no"), "")

    def test_34_a_restart_before_the_launch_reuses_or_removes_the_worktree(self):
        self.proposals("DV-01", "DV-02")
        d = self.dispatcher()
        with mock.patch.object(dispatcher.Dispatcher, "launch", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                d.tick()
        d.close()
        d = self.dispatcher()
        d.tick()
        self.assertEqual(len(self.workspaces.created), 2)
        self.assertEqual(self.roles(), ["planner", "planner"])
        self.proposals("DV-03")
        with mock.patch.object(dispatcher.Dispatcher, "launch", side_effect=KeyboardInterrupt):
            for tid in ("DV-01", "DV-02"):
                d.store.write("UPDATE runs SET state = 'failed' WHERE task_id = ?", tid)
            with self.assertRaises(KeyboardInterrupt):
                d.tick()
        folder = self.workspaces.at(d.store.rows("SELECT branch FROM scratch WHERE task_id = 'DV-03'")[0]["branch"])
        self.human("DV-03", "todo", desc=DESC)
        d.close()
        d = self.dispatcher()
        d.tick()
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(d.store.rows("SELECT * FROM scratch"), [])

    def test_34_a_worktree_that_was_not_created_is_reported_once(self):
        self.proposals("DV-01")
        self.workspaces.broken = True
        d = self.dispatcher()
        d.tick()
        d.tick()
        self.assertEqual((self.roles(), len(self.notes("DV-01"))), ([], 1))
        self.assertIn("worktree could not be created", self.notes("DV-01")[0])
        self.workspaces.broken = False
        d.tick()
        self.assertEqual(self.roles(), [])
        self.human("DV-01", note="Changes requested: try again")
        d.tick()
        self.assertEqual(self.roles(), ["planner"])

    def test_34_a_planner_that_may_still_run_keeps_its_worktree(self):
        self.proposals("DV-01")
        d = self.dispatcher()
        d.tick()
        folder = self.spec("DV-01").cwd
        self.runner.closes = False
        self.now += 101
        d.tick()
        d.tick()
        self.assertTrue(os.path.isdir(folder))
        self.runner.may_be_alive = False
        d.tick()
        self.assertFalse(os.path.exists(folder))

    def test_35_unexpected_changes_are_kept_and_reported(self):
        ids = ("DV-01", "DV-02", "DV-03", "DV-04")
        self.proposals(*ids)
        d = self.dispatcher()
        d.tick()
        folders = {tid: self.spec(tid).cwd for tid in ids}
        with open(os.path.join(folders["DV-01"], "left.txt"), "w", encoding="utf-8") as f:
            f.write("left over")
        self.commit(folders["DV-02"])
        git(folders["DV-03"], "checkout", "-q", "-b", "elsewhere")
        real = self.workspaces.remove

        def refusing(path):
            if path == folders["DV-04"]:
                raise flow_errors.Refused("still in use")
            real(path)

        with mock.patch.object(self.workspaces, "remove", refusing):
            for tid in ids:
                self.human(tid, desc=DESC)
                self.play(d, tid)
        d.close()
        d = self.dispatcher()
        d.tick()
        reasons = ("uncommitted or untracked files", "new commits", "another branch checked out", "still in use")
        for tid, reason in zip(ids, reasons):
            self.assertTrue(os.path.isdir(folders[tid]), tid)
            kept = [text for text in self.notes(tid) if "was kept" in text]
            self.assertEqual(len(kept), 1, self.notes(tid))
            self.assertIn(reason, kept[0])
        with open(os.path.join(folders["DV-01"], "left.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "left over")
        notes = self.notes("DV-01")
        git(self.repo, "worktree", "remove", "--force", folders["DV-01"])
        d.tick()
        self.assertEqual(self.notes("DV-01"), notes)
        self.assertEqual(len(d.store.rows("SELECT * FROM scratch")), 3)


class RoleSkillTests(FlowCase):
    def rewrite(self, role, text):
        with open(os.path.join(self.skills, f"kanvas-{role}", "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def missing(self, tid, role):
        return [text for text in self.notes(tid) if f"skill kanvas-{role} is missing or empty" in text]

    def test_37_each_role_is_loaded_from_the_global_folder(self):
        self.assertEqual(DEFAULT_SKILLS, "~/.agents/skills")
        home = os.path.join(self.dir, "home")
        write_skills(os.path.join(home, ".agents", "skills"), mark="Global")
        self.config["skills_folder"] = DEFAULT_SKILLS
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            specs = ReaderTests.every_role(self)
        for spec in specs:
            self.assertTrue(spec.prompt.startswith(f"# {spec.role.title()}\n\nGlobal {spec.role} skill.\n\n## "),
                            spec.prompt[:200])
            self.assertNotIn("disable-model-invocation", spec.prompt)
            self.assertNotIn("\n---\n", spec.prompt)

    def test_38_another_folder_can_be_set_in_the_config(self):
        other = os.path.join(self.dir, "other-skills")
        write_skills(other, mark="Other")
        path = os.path.join(self.dir, "config.json")

        def load(folder):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"skills_folder": folder}, f)
            return flow_settings.load_config(path)["skills_folder"]

        self.assertEqual(load(other), other)
        self.assertEqual(load("~/elsewhere"), "~/elsewhere")
        self.assertEqual(skills.skill_path("~/elsewhere", "retest"),
                         os.path.join(os.path.expanduser("~/elsewhere"), "kanvas-reviewer", "SKILL.md"))
        for wrong in ("skills", "", 5):
            with self.assertRaises(flow_errors.FlowError):
                load(wrong)
        self.assertEqual(skills.skill_body(skills.skill_path(other, "coder")), "# Coder\n\nOther coder skill.")
        for text, body in (("No frontmatter.\n", "No frontmatter."), ("---\nname: x\nnever closed\n", ""),
                           ("---\r\nname: x\r\n---\r\nBody\r\n", "Body"), ("---\nname: x\n---", "")):
            self.rewrite("coder", text)
            self.assertEqual(skills.skill_body(skills.skill_path(self.skills, "coder")), body, repr(text))

    def test_39_a_missing_or_empty_skill_stops_before_any_agent(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc="An idea"))
        shutil.rmtree(os.path.join(self.skills, "kanvas-coder"))
        self.rewrite("reviewer", "---\nname: kanvas-reviewer\n---\n\n")
        config = os.path.join(self.dir, "config.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"base_branch": "main", "orca_command": os.path.join(self.dir, "no-orca")}, f)
        with open(self.board_path, "rb") as f:
            before = f.read()
        args = ["--board", self.board_path, "--state", self.state, "--config", config, "run", "--once"]
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(flow_cli.main(args), 1)
        for role in ("coder", "reviewer"):
            self.assertIn(f"kanvas-{role} (looked for {skills.skill_path(self.skills, role)})", err.getvalue())
        self.assertNotIn("kanvas-planner", err.getvalue())
        with open(self.board_path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)
        self.assertEqual(self.dispatcher().store.rows("SELECT * FROM runs"), [])

    def test_40_a_skill_that_goes_missing_stops_only_its_role(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc="An idea"))
        for role in ("planner", "reviewer"):
            shutil.rmtree(os.path.join(self.skills, f"kanvas-{role}"))
        d = self.dispatcher()
        d.tick()
        self.play(d, "DV-01")
        d.tick()
        d.tick()
        self.assertEqual((self.roles(), self.stage(d, "DV-01")), (["coder"], "review"))
        self.assertEqual((len(self.workspaces.created), d.store.rows("SELECT * FROM scratch")), (1, []))
        for tid, role in (("DV-01", "reviewer"), ("DV-02", "planner")):
            [note] = self.missing(tid, role)
            self.assertIn(f"{self.skills}/kanvas-{role}/SKILL.md", note)
        write_skills(self.skills, ("planner", "reviewer"))
        d.tick()
        self.assertEqual(sorted(self.roles()), ["coder", "planner", "reviewer"])
        shutil.rmtree(os.path.join(self.skills, "kanvas-coder"))
        self.put(*board_files.load_board(self.board_path)["tasks"], self.ready("DV-03"))
        d.tick()
        d.tick()
        self.assertEqual((self.roles("DV-03"), self.get("DV-03")["state"]), ([], "todo"))
        self.assertEqual(len(self.missing("DV-03", "coder")), 1)
        write_skills(self.skills, ("coder",))
        d.tick()
        self.assertEqual(self.roles("DV-03"), ["coder"])

    def test_41_an_edited_skill_applies_to_the_next_run(self):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        d.tick()
        first = self.spec("DV-01").prompt
        write_skills(self.skills, ("coder",), mark="Edited")
        self.put(*board_files.load_board(self.board_path)["tasks"], self.ready("DV-02"))
        d.tick()
        self.assertIn("Edited coder skill.", self.spec("DV-02").prompt)
        self.assertNotIn("Edited", first)
        self.assertEqual((self.roles("DV-01"), self.spec("DV-01").prompt, self.runner.closed), (["coder"], first, []))

    def test_42_parent_worktree_setting(self):
        path = os.path.join(self.dir, "config.json")

        def load(value):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"parent_worktree": value}, f)
            return flow_settings.load_config(path)["parent_worktree"]

        for good in ("none", "branch:main", "path:/w", "id:repo::/w", "name:Board", "/w", "~/w"):
            with self.subTest(value=good):
                self.assertEqual(load(good), good)
        for bad in ("", "None ", "main", "../w", "path:", 3, False, ["none"]):
            with self.subTest(value=bad), self.assertRaises(flow_errors.FlowError) as caught:
                load(bad)
            self.assertIn(path, str(caught.exception))
        self.assertIsNone(flow_settings.load_config()["parent_worktree"])
        self.assertEqual(naming.parent_selector(None, "repo::/w"), "id:repo::/w")
        self.assertIsNone(naming.parent_selector(None, None))
        self.assertIsNone(naming.parent_selector("none", "repo::/w"))
        self.assertEqual(naming.parent_selector("branch:main", "repo::/w"), "branch:main")
        self.assertEqual(naming.parent_selector("~/w", None), f"path:{os.path.expanduser('~/w')}")


class OrcaDisplayTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.calls, self.names, self.parents, self.refuse, self.down = [], {}, {}, set(), set()
        self.workspaces = worktrees.OrcaWorkspaces(self.repo, "main", self.orca)

    def orca(self, args):
        command = " ".join(args[:2])
        options = dict(zip(args[2::2], args[3::2]))
        self.calls.append(args)
        if command in self.down:
            raise flow_errors.FlowError(f"{command} gave no answer")
        if command in self.refuse or ("parent" in self.refuse and "--parent-worktree" in args):
            raise flow_errors.Refused(f"{command} failed: refused by the test")
        if command == "worktree create":
            path = os.path.join(self.dir, "worktrees", options["--name"])
            git(self.repo, "worktree", "add", "-q", "-b", options["--branch"], path, "main")
            self.names[path] = options["--name"]
            self.parents[path] = options.get("--parent-worktree")
            return {}
        path = options["--worktree"][len("path:"):]
        if command == "worktree set":
            self.names[path] = options["--display-name"]
            return {}
        return {"worktree": {"displayName": self.names.get(path, "")}}

    def called(self, command):
        return [args for args in self.calls if " ".join(args[:2]) == command]

    def shown(self, tid="DV-01"):
        return self.names[self.workspaces.find(tid)[0]]

    def started(self, **environment):
        self.put(self.ready("DV-01"))
        d = self.dispatcher()
        with mock.patch.dict(os.environ, environment):
            d.tick()
        return d

    def test_43_a_worktree_is_a_child_of_where_the_dispatcher_started(self):
        self.started(ORCA_WORKTREE_ID="repo::/here")
        [create] = self.called("worktree create")
        self.assertEqual(create[-2:], ["--parent-worktree", "id:repo::/here"])
        self.assertNotIn("--no-parent", create)

    def test_43_the_planner_worktree_has_the_same_parent(self):
        self.put(task("DV-01", "proposed", "DV", desc="An idea"))
        with mock.patch.dict(os.environ, {"ORCA_WORKTREE_ID": "repo::/here"}):
            self.dispatcher().tick()
        self.assertEqual(list(self.parents.values()), ["id:repo::/here"])
        self.assertEqual(list(self.names.values()), ["DV-01 · Planner"])

    def test_43_the_setting_names_another_parent_and_reloads(self):
        path = os.path.join(self.dir, "config.json")

        def save(parent):
            with open(path, "w", encoding="utf-8") as f:
                roles = {role: {"runner": "fake"} for role in flow_settings.AGENT_ROLES}
                json.dump({"base_branch": "main", "parent_worktree": parent, "roles": roles}, f)

        save("none")
        self.put(self.ready("DV-01"))
        d = dispatcher.Dispatcher(flow_settings.load_config(path), self.board_path, self.repo, self.state, self.workspaces,
                            {"fake": self.runner}, out=lambda line: None, config_path=path)
        self.dispatchers.append(d)
        save("branch:main")
        d.tick()
        self.assertEqual(list(self.parents.values()), ["branch:main"])

    def test_44_no_parent_when_set_to_none_or_outside_orca(self):
        for name, setting, environment in (("none", "none", {"ORCA_WORKTREE_ID": "repo::/here"}),
                                           ("outside Orca", None, {})):
            with self.subTest(case=name):
                self.calls.clear()
                self.workspaces.parent_setting = setting
                branch = f"tarea/DV-09-{len(self.names)}"
                with mock.patch.dict(os.environ, environment):
                    self.assertIsNone(self.workspaces.create(branch))
                [create] = self.called("worktree create")
                self.assertEqual(create[-1], "--no-parent")
                self.assertNotIn("--parent-worktree", create)

    def test_45_the_name_follows_every_role(self):
        d = self.started()
        seen = [self.shown()]
        for _ in range(4):
            self.play(d, "DV-01")
            seen.append(self.shown())
        self.assertEqual(seen, [f"DV-01 · {role}" for role in
                                ("Coder", "Reviewer", "Simplifier", "Retest", "Ready")])
        self.human("DV-01", "todo", "Sent back: again")
        d.tick()
        d.tick()
        self.assertEqual(self.shown(), "DV-01 · Coder")

    def test_45_a_task_marked_done_early_is_ready(self):
        d = self.started()
        self.human("DV-01", "done")
        d.tick()
        self.assertEqual((self.stage(d, "DV-01"), self.shown()), ("ready", "DV-01 · Ready"))

    def test_46_a_name_somebody_changed_is_kept_and_no_comment_is_written(self):
        d = self.started()
        path = self.workspaces.find("DV-01")[0]
        self.names[path] = "my own name"
        for _ in range(4):
            self.play(d, "DV-01")
            self.assertEqual(self.names[path], "my own name")
        self.dispatcher().tick()
        self.assertEqual(self.names[path], "my own name")
        self.assertEqual(len(self.called("worktree set")), 1)
        self.assertFalse([args for args in self.calls if "--comment" in args])

    def test_46_an_automatic_name_is_replaced(self):
        d = self.started()
        path = self.workspaces.find("DV-01")[0]
        for automatic in ("", "tarea/DV-01-task-dv-01"):
            self.names[path] = automatic
            d.named.clear()
            d.tick()
            self.assertEqual(self.names[path], "DV-01 · Coder", repr(automatic))

    def test_47_a_refused_parent_is_logged_and_one_worktree_is_made(self):
        self.refuse.add("parent")
        d = self.started(ORCA_WORKTREE_ID="repo::/gone")
        self.assertEqual((self.roles(), self.stage(d, "DV-01")), (["coder"], "code"))
        self.assertEqual([args[-1] for args in self.called("worktree create")], ["id:repo::/gone", "--no-parent"])
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 2)
        [event] = d.store.rows("SELECT * FROM events WHERE kind = 'parent not set'")
        self.assertIn("refused by the test", event["detail"])

    def test_47_an_unclear_create_is_not_repeated(self):
        self.down.add("worktree create")
        d = self.started(ORCA_WORKTREE_ID="repo::/here")
        self.assertEqual((len(self.called("worktree create")), self.stage(d, "DV-01")), (1, "needs_human"))

    def test_47_a_refused_name_is_logged_and_the_task_goes_on(self):
        self.refuse.add("worktree set")
        d = self.started()
        self.play(d, "DV-01")
        d.tick()
        self.assertEqual(self.roles(), ["coder", "reviewer"])
        self.assertEqual(len(self.called("worktree create")), 1)
        self.assertEqual(len(self.called("worktree set")), 2)
        [event] = d.store.rows("SELECT * FROM events WHERE kind = 'role not shown'")
        self.assertIn("refused by the test", event["detail"])

    def test_47_an_unanswered_name_is_tried_again(self):
        self.down.add("worktree show")
        d = self.started()
        d.tick()
        self.down.clear()
        d.tick()
        d.tick()
        self.assertEqual((self.shown(), len(self.called("worktree show"))), ("DV-01 · Coder", 3))

    def test_48_a_restart_shows_the_running_role(self):
        d = self.started()
        self.commit(self.spec("DV-01").cwd)
        self.report(self.spec("DV-01"))
        self.refuse.add("worktree set")
        d.tick()
        self.assertEqual(self.shown(), "DV-01 · Coder")
        d.close()
        self.refuse.clear()
        self.dispatcher().tick()
        self.assertEqual((self.roles(), self.shown()), (["coder", "reviewer"], "DV-01 · Reviewer"))


class SettingsTests(FlowCase):
    def built(self, config=None):
        made = flow_cli.build(argparse.Namespace(board=self.board_path, repo=None, config=config, state=self.state))
        self.dispatchers.append(made)
        return made

    def test_42_pull_requests_are_off_by_default_and_only_true_or_false(self):
        self.assertIs(flow_settings.load_config()["pull_requests"], False)
        path = os.path.join(self.dir, "config.json")
        for value in (True, False):
            self.assertIs(flow_settings.load_config(write_json(path, {"pull_requests": value}))["pull_requests"], value)
        for wrong in ("true", 1, 0, None, []):
            with self.subTest(value=wrong), self.assertRaisesRegex(flow_errors.FlowError, "pull_requests"):
                flow_settings.load_config(write_json(path, {"pull_requests": wrong}))

    def test_43_the_settings_file_is_chosen_in_order(self):
        self.put()
        user = flow_settings.user_config_path(self.board_path, self.repo)
        self.assertEqual(os.path.dirname(user), os.path.join(self.dir, "config-home", "kanvas-flow"))
        self.assertEqual(os.path.basename(user), os.path.basename(flow_settings.default_state_dir(self.board_path, self.repo))
                         + ".json")
        def chosen(explicit=None):
            made = self.built(explicit)
            return made.config_path, made.config["max_loops"]

        self.assertEqual(chosen(), (None, 3))
        write_json(user, {"max_loops": 5})
        self.assertEqual(chosen(), (user, 5))
        in_repo = write_json(os.path.join(self.repo, "kanvas-flow.json"), {"poll_seconds": 4})
        self.assertEqual(chosen(), (in_repo, 3))
        given = write_json(os.path.join(self.dir, "given.json"), {"max_loops": 6})
        self.assertEqual(chosen(given), (given, 6))
        for path, argument in ((given, given), (in_repo, None), (user, None)):
            with self.subTest(file=path):
                if path == user:
                    os.remove(in_repo)
                write_json(path, {"pull_request": True})
                with self.assertRaises(flow_errors.FlowError) as caught:
                    self.built(argument)
                self.assertIn(f"Unknown setting in {path}: pull_request", str(caught.exception))

    def test_44_the_base_branch_names_its_remote(self):
        for name in ("origin", "other"):
            git(self.repo, "remote", "add", name, os.path.join(self.dir, name))
        self.assertEqual(pull_requests.remote_and_branch(self.repo, "other/main"), ("other", "main"))
        self.assertEqual(pull_requests.remote_and_branch(self.repo, "someone/a-branch"), ("origin", "someone/a-branch"))
        git(self.repo, "config", "branch.main.remote", "other")
        self.assertEqual(pull_requests.remote_and_branch(self.repo, "main"), ("other", "main"))

    def test_45_a_template_keeps_its_headings_and_gets_every_section(self):
        contents = (("Summary", "what"), ("Tests and flows", "checked"), ("Not tested", "unchecked"))
        filled = pull_requests.fill_template("<!--\n## Summary\n-->\n## Description\n\n## How was it tested?\n\n- [ ] by hand\n",
                                    contents)
        self.assertNotIn("<!--", filled)
        order = [filled.index(part) for part in ("## Description", "what", "## How was it tested?", "checked",
                                                 "- [ ] by hand", "## Not tested", "unchecked")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(pull_requests.fill_template("", contents),
                         "## Summary\n\nwhat\n\n## Tests and flows\n\nchecked\n\n## Not tested\n\nunchecked\n")
        latest = pull_requests.fill_template("## Latest changes\n\n## Verification\n", contents)
        self.assertIn("## Verification\n\nchecked", latest)


@unittest.skipIf(os.name == "nt", "the stub gh program is a shell script")
class PullRequestTests(FlowCase):
    BRANCH = "tarea/DV-01-sum-two-numbers"
    URL = "https://github.test/owner/repo/pull/1"

    def setUp(self):
        super().setUp()
        self.remote = self.add_origin()
        self.hub = os.path.join(self.dir, "hub")
        bin_folder = os.path.join(self.dir, "bin")
        os.makedirs(self.hub)
        os.makedirs(bin_folder)
        write_script(os.path.join(bin_folder, "gh"), f'exec "{sys.executable}" "{STUB_GH}" "$@"')
        patcher = mock.patch.dict(os.environ, {"STUB_GH_DIR": self.hub,
                                               "PATH": os.pathsep.join([bin_folder, os.environ["PATH"]])})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config["pull_requests"] = True
        self.put(self.ready("DV-01", title="Sum two numbers"))

    def hook(self):
        path = os.path.join(self.remote, "hooks", "pre-receive")
        write_script(path, 'echo "this branch is protected, see https://someone:s3cret@example.test/x" >&2\nexit 1')
        return path

    def stored(self, name, data=None):
        path = os.path.join(self.hub, name)
        if data is not None:
            write_json(path, data)
        if not os.path.isfile(path):
            return []
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def calls(self, command="pr create"):
        return [call for call in self.stored("calls.json") if call["command"] == command]

    def remote_refs(self):
        out = git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split() for line in out.splitlines())

    def pr_notes(self, tid="DV-01"):
        return [text for text in self.notes(tid) if text.startswith(("Pull request:", "No pull request"))]

    def retested(self, d, tidy=False):
        d.tick()
        for _ in range(2):
            self.play(d, "DV-01", summary="It sums.")
        if tidy:
            self.commit(self.spec("DV-01").cwd, "tidy.txt")
        self.play(d, "DV-01")
        self.play(d, "DV-01")
        self.assertEqual(self.stage(d, "DV-01"), "ready")

    def accept(self, d):
        self.human("DV-01", "done")
        d.tick()

    def test_46_accepting_pushes_only_the_task_branch_and_opens_one_pull_request(self):
        d = self.dispatcher()
        self.retested(d)
        self.assertIn("then pushed and a pull request is opened", self.notes("DV-01")[-1])
        git(self.repo, "commit", "-qm", "local only", "--allow-empty")
        git(self.repo, "tag", "-a", "-m", "tag", "v1", self.BRANCH)
        git(self.repo, "config", "push.followTags", "true")
        git(self.repo, "branch", "side")
        before = self.remote_refs()
        self.assertEqual(self.calls(), [])
        self.accept(d)
        tip = git(self.repo, "rev-parse", self.BRANCH)
        self.assertEqual(self.remote_refs(), dict(before, **{f"refs/heads/{self.BRANCH}": tip}))
        self.assertEqual(self.pr_notes(), [f"Pull request: {self.URL}"])
        [create] = self.calls()
        for option, value in (("--repo", self.remote), ("--head", self.BRANCH), ("--base", "main"),
                              ("--title", "Sum two numbers (DV-01)")):
            self.assertEqual(create["args"][create["args"].index(option) + 1], value, option)
        for expected in ("## Summary", "It sums.", "- T1: adds two numbers", "- F1: Run it", "## Not tested",
                         "does not wait for or read CI"):
            self.assertIn(expected, create["body"])
        self.assertNotIn("The review did not see", create["body"])
        d.tick()
        self.dispatcher().tick()
        self.assertEqual((len(self.calls()), len(self.pr_notes())), (1, 1))

    def test_47_the_body_follows_the_template_and_names_what_nothing_checked(self):
        os.makedirs(os.path.join(self.repo, ".github"))
        with open(os.path.join(self.repo, ".github", "PULL_REQUEST_TEMPLATE.md"), "w", encoding="utf-8") as f:
            f.write("## What changes\n\n## Checklist\n\n- [ ] changelog\n")
        git(self.repo, "add", ".github")
        git(self.repo, "commit", "-qm", "template")
        d = self.dispatcher()
        self.retested(d, tidy=True)
        self.commit(self.workspaces.at(self.BRANCH), "late.txt")
        git(self.workspaces.at(self.BRANCH), "commit", "--amend", "-qm", "a late fix")
        self.accept(d)
        body = self.calls()[0]["body"]
        self.assertTrue(body.startswith("## What changes\n\nSum two numbers (DV-01)"), body)
        self.assertIn("- [ ] changelog", body)
        self.assertIn("The review did not see these commits, and only the Reviewer's retest ran after them: work", body)
        self.assertIn("Nothing tested these commits, made after the retest: a late fix", body)

    def test_47_a_retest_recorded_without_its_commit_names_no_commits(self):
        d = self.dispatcher()
        self.retested(d, tidy=True)
        d.store.write("UPDATE runs SET head = '' WHERE role = 'retest'")
        git(self.repo, "commit", "-qm", "unrelated local work", "--allow-empty")
        self.accept(d)
        body = self.calls()[0]["body"]
        self.assertIn("It is not recorded whether commits were made between the review and the retest.", body)
        self.assertIn("It is not recorded whether commits were made after the retest.", body)
        for claim in ("The review did not see", "Nothing tested these commits", "unrelated local work"):
            self.assertNotIn(claim, body)

    def test_48_with_the_setting_off_nothing_is_pushed(self):
        self.config["pull_requests"] = False
        d = self.dispatcher()
        self.retested(d)
        self.assertEqual(self.notes("DV-01")[-1], "Reviewed, simplified and retested. Mark it done to accept it; "
                                                  "its branch is not pushed or merged yet.")
        before, notes = self.remote_refs(), self.notes("DV-01")
        self.accept(d)
        self.config["pull_requests"] = True
        d.tick()
        self.dispatcher().tick()
        self.assertEqual((self.remote_refs(), self.notes("DV-01"), self.stored("calls.json")), (before, notes, []))

    def test_49_done_before_the_retest_names_the_missing_step(self):
        before = self.remote_refs()
        for number, step in enumerate(("the Coder", "the review", "the Simplifier", "the retest")):
            with self.subTest(step=step):
                tid = f"DV-1{number}"
                self.put(self.ready(tid))
                d = self.dispatcher()
                d.tick()
                for _ in range(number):
                    self.play(d, tid)
                self.human(tid, "done")
                d.tick()
                d.tick()
                self.dispatcher().tick()
                self.assertEqual(self.pr_notes(tid),
                                 [f"No pull request: the task was marked done before {step} had finished. The branch "
                                  f"tarea/{tid}-task-{tid.lower()} was not pushed."])
        self.assertEqual((self.remote_refs(), self.stored("calls.json")), (before, []))

    def test_49_work_after_a_retest_needs_another_retest(self):
        d = self.dispatcher()
        self.retested(d)
        self.human("DV-01", "todo", "Sent back: more")
        d.tick()
        d.tick()
        self.assertEqual(self.spec("DV-01").role, "coder")
        self.accept(d)
        self.assertIn("before the Coder had finished", self.pr_notes()[-1])
        self.assertEqual(self.stored("calls.json"), [])

    def test_50_a_refused_push_leaves_one_note_and_a_restart_retries(self):
        hook = self.hook()
        d = self.dispatcher()
        self.retested(d)
        tip, before = git(self.repo, "rev-parse", self.BRANCH), self.remote_refs()
        self.accept(d)
        d.tick()
        self.dispatcher().tick()
        [note] = self.pr_notes()
        for expected in (f"The push of {self.BRANCH} to origin failed", "this branch is protected",
                         "resume DV-01"):
            self.assertIn(expected, note)
        self.assertIn("https://example.test/x", note)
        self.assertNotIn("s3cret", note)
        self.assertEqual((self.remote_refs(), git(self.repo, "rev-parse", self.BRANCH)), (before, tip))
        self.assertEqual(self.stored("calls.json"), [])
        os.remove(hook)
        d.tick()
        self.assertEqual(self.stored("calls.json"), [])
        restarted = self.dispatcher()
        restarted.tick()
        restarted.tick()
        self.assertEqual((len(self.calls()), self.pr_notes()[-1]), (1, f"Pull request: {self.URL}"))

    def test_50_a_refused_pull_request_names_the_permission_and_resume_retries(self):
        self.stored("refuse.json", {"pr create": "pull request create failed: GraphQL: Resource not accessible by "
                                                 "personal access token (createPullRequest)"})
        d = self.dispatcher()
        self.retested(d)
        self.accept(d)
        d.tick()
        d.resume("DV-01")
        d.tick()
        [note] = self.pr_notes()
        for expected in ("Resource not accessible", '"Pull requests: Read and write"'):
            self.assertIn(expected, note)
        self.assertIn(f"refs/heads/{self.BRANCH}", self.remote_refs())
        self.stored("refuse.json", {})
        d.resume("DV-01")
        d.tick()
        d.tick()
        self.dispatcher().tick()
        self.assertEqual((len(self.stored("pulls.json")), self.pr_notes()[1:]), (1, [f"Pull request: {self.URL}"]))

    def test_51_a_restart_between_the_push_and_the_note_never_opens_a_second_one(self):
        d = self.dispatcher()
        self.retested(d)
        with mock.patch.object(pull_requests, "pull_request", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.accept(d)
        self.assertIn(f"refs/heads/{self.BRANCH}", self.remote_refs())
        self.assertEqual(self.pr_notes(), [])
        with mock.patch.object(dispatcher.Dispatcher, "note_accepted", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.dispatcher().tick()
        self.dispatcher().tick()
        self.assertEqual((len(self.calls()), self.pr_notes()), (1, [f"Pull request: {self.URL}"]))

    def test_52_an_existing_pull_request_is_reused(self):
        d = self.dispatcher()
        self.retested(d)
        existing = "https://github.test/owner/repo/pull/7"
        self.stored("pulls.json", [{"url": existing, "head": self.BRANCH, "base": "main", "state": "OPEN",
                                    "headRefOid": "0" * 40, "isCrossRepository": False}])
        self.accept(d)
        self.assertEqual((self.calls(), self.pr_notes()), ([], [f"Pull request: {existing}"]))
        self.human("DV-01", "review")
        d.tick()
        self.commit(self.workspaces.at(self.BRANCH), "more.txt")
        self.accept(d)
        self.assertEqual((self.calls(), self.pr_notes()), ([], [f"Pull request: {existing}"]))
        self.assertEqual(self.remote_refs()[f"refs/heads/{self.BRANCH}"], git(self.repo, "rev-parse", self.BRANCH))

    def test_53_yolo_and_tasks_accepted_before_the_upgrade_get_none(self):
        self.put(self.ready("DV-01", title="Sum two numbers"), self.ready("DV-02", yolo=True),
                 self.ready("DV-03", ["DV-02"], yolo=True))
        d = self.dispatcher()
        self.retested(d)
        for _ in range(4):
            self.play(d, "DV-02")
        self.assertEqual((self.stage(d, "DV-02"), self.get("DV-02")["state"]), ("ready", "done"))
        self.human("DV-01", "done")
        for statement in ("CREATE TABLE old AS SELECT task_id, born, stage, branch, worktree, loops, feedback, "
                          "mark, started, creating, yolo_done, reviewed, merged_at FROM tasks",
                          "DROP TABLE tasks", "ALTER TABLE old RENAME TO tasks"):
            d.store.write(statement)
        d.close()
        upgraded = self.dispatcher()
        upgraded.tick()
        upgraded.tick()
        self.assertEqual((self.stored("calls.json"), self.pr_notes("DV-01"), self.pr_notes("DV-02")), ([], [], []))
        self.human("DV-02", "review")
        upgraded.tick()
        self.human("DV-02", "done")
        upgraded.tick()
        self.assertEqual((len(self.calls()), self.pr_notes("DV-02")), (1, [f"Pull request: {self.URL}"]))


@unittest.skipIf(os.name == "nt", "the stub orca program is a shell script")
class EndToEndTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.stub = os.path.join(self.dir, "stub")
        self.bin = os.path.join(self.dir, "bin")
        os.makedirs(self.stub)
        os.makedirs(self.bin)
        self.orca = self.script("orca", f'exec "{sys.executable}" "{STUB}" "$@"')
        self.settings = os.path.join(self.dir, "config.json")
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({"base_branch": "main", "orca_command": self.orca, "start_grace_seconds": 5,
                       "skills_folder": self.skills,
                       "test_command": ["{python}", "-c", "pass"]}, f)

    def script(self, name, body):
        return write_script(os.path.join(self.bin, name), body)

    def flow(self, *args, env=None):
        full = dict(env or os.environ, STUB_ORCA_DIR=self.stub)
        full.pop("KANVAS_BOARD", None)
        proc = subprocess.run([sys.executable, FLOW, "--board", self.board_path, "--state", self.state, "--config",
                               self.settings, *args], capture_output=True, encoding="utf-8", env=full, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def until_ready(self, env=None):
        deadline = time.monotonic() + 60
        while True:
            self.flow("run", "--once", env=env)
            status = self.flow("status", env=env)
            if "DV-01  ready" in status:
                return status
            self.assertLess(time.monotonic(), deadline, status)
            time.sleep(0.2)

    def launches(self):
        with open(os.path.join(self.stub, "launches.log"), encoding="utf-8") as f:
            return [line.split() for line in f]

    def test_23_run_status_logs_resume_against_a_stub_orca(self):
        self.put(self.ready("DV-01"))
        status = self.until_ready()
        self.assertIn("tarea/DV-01-task-dv-01", status)
        self.assertEqual([line[2] for line in self.launches() if line[0] == "start"],
                         ["coder", "reviewer", "simplifier"])
        self.assertEqual(self.get("DV-01")["state"], "review")
        self.assertIn("coder for DV-01: ok", self.flow("logs", "dv-01"))
        self.human("DV-01", "todo")
        self.flow("run", "--once")
        self.assertIn("DV-01  held", self.flow("status"))
        self.flow("resume", "DV-01")
        self.assertIn("DV-01  queued", self.flow("status"))
        self.until_ready()

    def test_49_parent_and_role_through_a_stub_orca(self):
        self.put(self.ready("DV-01"))
        self.until_ready(dict(os.environ, ORCA_WORKTREE_ID="repo::/here"))
        with open(os.path.join(self.stub, "state.json"), encoding="utf-8") as f:
            data = json.load(f)
        own, worktree = sorted(data["worktrees"].items(), key=lambda item: "orchestrator" not in item[0])
        self.assertEqual(own[1]["parent"], "id:repo::/here")
        self.assertEqual((worktree[1]["parent"], worktree[1]["displayName"]), (f"id:repo::{own[0]}", "DV-01 · Ready"))
        self.assertEqual([args[args.index("--display-name") + 1] for args in data["sets"]],
                         [f"DV-01 · {role}" for role in ("Coder", "Reviewer", "Simplifier", "Retest", "Ready")])

    def test_54_settings_in_the_user_folder_leave_the_repository_unchanged(self):
        remote, hub = self.add_origin(), os.path.join(self.dir, "hub")
        os.makedirs(hub)
        self.script("gh", f'exec "{sys.executable}" "{STUB_GH}" "$@"')
        self.put(self.ready("DV-01"))
        with open(self.settings, encoding="utf-8") as f:
            data = dict(json.load(f), pull_requests=True)
        self.settings = write_json(flow_settings.user_config_path(self.board_path, self.repo), data)
        before = git(self.repo, "rev-parse", "main"), git(self.repo, "status", "--porcelain")
        env = dict(os.environ, STUB_GH_DIR=hub, STUB_ORCA_DIR=self.stub,
                   PATH=os.pathsep.join([self.bin, os.environ["PATH"]]))
        env.pop("KANVAS_BOARD", None)

        def run():
            proc = subprocess.run([sys.executable, FLOW, "--board", self.board_path, "--state", self.state, "run",
                                   "--once"], capture_output=True, encoding="utf-8", env=env, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            return proc.stdout

        self.assertIn(f"Config: {self.settings}", run())
        deadline = time.monotonic() + 60
        while not any(n.startswith("Reviewed, simplified") for n in self.notes("DV-01")):
            self.assertLess(time.monotonic(), deadline, self.notes("DV-01"))
            time.sleep(0.2)
            run()
        self.human("DV-01", "done")
        run()
        self.assertEqual(self.notes("DV-01")[-1], "Pull request: https://github.test/owner/repo/pull/1")
        self.assertEqual((git(self.repo, "rev-parse", "main"), git(self.repo, "status", "--porcelain")), before)
        self.assertEqual(git(remote, "rev-parse", "main"), before[0])

    def test_24_nothing_depends_on_engram(self):
        calls = os.path.join(self.dir, "engram-calls")
        folders = [f for f in os.environ["PATH"].split(os.pathsep)
                   if f and not os.path.exists(os.path.join(f, "engram"))]
        absent = dict(os.environ, PATH=os.pathsep.join([self.bin, *folders]),
                      ENGRAM_CLOUD_SERVER="https://unreachable.invalid", ENGRAM_URL="http://127.0.0.1:1",
                      ENGRAM_PORT="1")
        self.assertIsNone(shutil.which("engram", path=absent["PATH"]))
        for name, env in (("not installed", absent), ("unreachable", absent)):
            with self.subTest(engram=name):
                if name == "unreachable":
                    self.script("engram", f'echo "$@" >> "{calls}"\necho "connection refused" >&2\nexit 1')
                shutil.rmtree(self.state, ignore_errors=True)
                if self.workspaces.find("DV-01"):
                    git(self.repo, "worktree", "remove", "--force", self.workspaces.find("DV-01")[0])
                    git(self.repo, "branch", "-q", "-D", "tarea/DV-01-task-dv-01")
                self.put(self.ready("DV-01"))
                self.until_ready(env)
        self.assertFalse(os.path.exists(calls))


if __name__ == "__main__":
    unittest.main()
