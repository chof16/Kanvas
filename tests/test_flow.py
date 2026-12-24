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
import kanvas  # noqa: E402
import kanvas_flow as flow  # noqa: E402
from test_kanvas import task, write_board  # noqa: E402

FLOW = os.path.join(ROOT, "kanvas_flow.py")
STUB = os.path.join(ROOT, "tests", "stub_orca.py")
DESC = """What it does.

## Tests to implement
- adds two numbers (unit): proves the sum

## Flows to test
- Run it: it prints the sum
"""


def git(cwd, *args):
    return flow.git(cwd, *args)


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


class FakeWorkspaces(flow.Workspaces):
    def __init__(self, repo, folder):
        super().__init__(repo, "main")
        self.folder, self.created, self.broken = folder, [], False

    def create(self, branch):
        if self.broken:
            raise flow.Refused("no room for a worktree")
        self.created.append(branch)
        git(self.repo, "worktree", "add", "-q", "-b", branch, os.path.join(self.folder, branch.replace("/", "-")),
            self.base)


class FakeRunner(flow.Runner):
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
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="kanvas-flow-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.repo = make_repo(self.dir)
        self.board_path = os.path.join(self.repo, "kanvas.json")
        self.state = os.path.join(self.dir, "state")
        self.runner, self.now = FakeRunner(), 1000.0
        self.workspaces = FakeWorkspaces(self.repo, os.path.join(self.dir, "worktrees"))
        self.config = flow.load_config()
        self.config.update(base_branch="main", start_grace_seconds=0, idle_grace_seconds=10, run_timeout_seconds=100)
        for settings in self.config["roles"].values():
            settings["runner"] = "fake"
        self.dispatchers = []
        self.addCleanup(lambda: [d.close() for d in self.dispatchers])

    def put(self, *tasks):
        groups = [{"id": "DV", "name": "Development"}]
        write_board(self.board_path, {"kanvas": 1, "title": "Test", "groups": groups, "tasks": list(tasks)})

    def ready(self, tid, deps=(), **extra):
        return task(tid, extra.pop("state", "todo"), "DV", deps, desc=extra.pop("desc", DESC), **extra)

    def dispatcher(self, runners=None):
        made = flow.Dispatcher(self.config, self.board_path, self.repo, self.state, self.workspaces,
                               runners or {"fake": self.runner, "command": flow.CommandRunner()},
                               clock=lambda: self.now, out=lambda line: None)
        self.dispatchers.append(made)
        return made

    def get(self, tid):
        return kanvas.find_task(kanvas.load_board(self.board_path), tid)

    def notes(self, tid):
        return [n["text"] for n in self.get(tid).get("notes", [])]

    def human(self, tid, state=None, note=None, **fields):
        def op(board):
            t = kanvas.find_task(board, tid)
            if state == "doing" and t["state"] != "doing":
                t["started"] = {"at": kanvas.now_iso(), "by": "human"}
            elif state in ("todo", "proposed"):
                t.pop("started", None)
            if state:
                t["state"] = state
            t.update(fields)
            if note:
                kanvas.add_note(t, note, "human")

        kanvas.mutate(self.board_path, op)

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

    def report(self, spec, status="ok", summary="Done.", checks=None):
        if checks is None:
            checks = {key: "pass" for key, _ in flow.checklist(self.get(spec.task_id).get("desc", ""))}
        with open(spec.result_path, "w", encoding="utf-8") as f:
            json.dump({"status": status, "summary": summary, "checks": checks}, f)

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
        self.assertEqual(flow.branch_name("DV-02", "Añadir  búsqueda: ¿rápida?"), "tarea/DV-02-anadir-busqueda-rapida")
        self.assertEqual(flow.branch_name("DV-02", "🚀 ??? //"), "tarea/DV-02-task")
        self.assertEqual(flow.branch_name("G-01", "../..~^:*[x].lock"), "tarea/G-01-x-lock")
        long = flow.branch_name("DV-02", "word " * 40)
        self.assertLessEqual(len(long), len("tarea/DV-02-") + 40)
        self.assertFalse(long.endswith("-"))

    def test_02_config(self):
        folder = tempfile.mkdtemp(prefix="kanvas-flow-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, "kanvas-flow.json")

        def load(data):
            with open(path, "w", encoding="utf-8") as f:
                f.write(data if isinstance(data, str) else json.dumps(data))
            return flow.load_config(path)

        default = flow.load_config()
        self.assertEqual((default["parallel"], default["max_loops"]), (2, 3))
        for settings in default["roles"].values():
            self.assertEqual((settings["agent"], settings["model"], settings["effort"]),
                             ("claude", "claude-sonnet-5-6", "high"))
        roles = load({"parallel": 1, "roles": {"coder": {"model": "other"}, "reviewer": {"agent": "codex"}}})["roles"]
        self.assertEqual((roles["coder"]["agent"], roles["coder"]["model"], roles["coder"]["effort"]),
                         ("claude", "other", "high"))
        self.assertEqual((roles["reviewer"]["agent"], roles["reviewer"]["model"], roles["reviewer"]["effort"]),
                         ("codex", "", ""))
        shipped = flow.load_config(os.path.join(ROOT, "kanvas-flow.json"))
        self.assertEqual(set(shipped["roles"]), set(flow.AGENT_ROLES))
        for bad in ({"parallel": 0}, {"max_loops": "3"}, {"paralel": 2}, {"roles": {"tester": {}}},
                    {"roles": {"coder": {"modle": "x"}}}, {"roles": {"coder": {"model": "", "effort": "high"}}},
                    "{not json", "[]"):
            with self.subTest(bad=bad), self.assertRaises(flow.FlowError):
                load(bad)

    def test_03_relative_board_refused(self):
        with mock.patch.dict(os.environ, {"KANVAS_BOARD": "kanvas.json"}), self.assertRaisesRegex(flow.FlowError, "absolute"):
            flow.resolve_board(None)
        with self.assertRaisesRegex(flow.FlowError, "absolute"):
            flow.resolve_board(os.path.join("..", "kanvas.json"))
        folder = tempfile.mkdtemp(prefix="kanvas flow ")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        board = os.path.join(folder, "kanvas.json")
        write_board(board, kanvas.new_board())
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(flow.main(["--board", board, "env"]), 0)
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

        runner = flow.OrcaRunner(call)
        spec = flow.RunSpec("k", "DV-01", "coder", "claude", "m", "high", "/w", "Do it", "/r.json", None)
        answers["agent launch"] = {"launch": {"outcome": {"handle": "term_1"}}}
        self.assertEqual(runner.start(spec), "term_1")
        self.assertEqual(calls[-1], ["agent", "launch", "--agent", "claude", "--worktree", "path:/w", "--surface",
                                     "terminal", "--prompt", "Do it", "--model", "m", "--effort", "high"])
        answers["agent launch"] = {"agentTerminalHandle": "term_2"}
        self.assertEqual(runner.start(spec._replace(model="", effort="")), "term_2")
        self.assertNotIn("--model", calls[-1])
        answers["agent launch"] = {}
        with self.assertRaises(flow.FlowError):
            runner.start(spec)
        term = {"handle": "term_1", "tabId": "t", "leafId": "l", "agentIdentity": "claude"}
        answers["terminal list"] = {"terminals": [term]}
        for state, expected in (("working", "running"), ("blocked", "waiting"), ("waiting", "waiting"),
                                ("done", "idle")):
            answers["agent list"] = {"agents": [{"paneKey": "t:l", "state": state}]}
            self.assertEqual(runner.poll("term_1", spec), expected)
        answers["agent list"] = {"agents": []}
        self.assertEqual(runner.poll("term_1", spec), "running")
        self.assertEqual(runner.poll("gone", spec), "unknown")
        self.assertIs(runner.alive(spec), True)
        answers["terminal list"] = {"terminals": []}
        self.assertEqual(runner.poll("term_1", spec), "exited")
        self.assertIs(runner.alive(spec), False)
        answers["terminal list"] = flow.FlowError("down")
        self.assertEqual(runner.poll("term_1", spec), "unknown")
        self.assertIsNone(runner.alive(spec))
        answers["terminal close"] = flow.Refused("gone")
        self.assertFalse(runner.close("term_1"))
        answers["worktree create"] = {}
        flow.OrcaWorkspaces("/repo", "origin/main", call).create("tarea/DV-01-x")
        self.assertEqual(calls[-1], ["worktree", "create", "--repo", "path:/repo", "--name", "tarea-DV-01-x",
                                     "--branch", "tarea/DV-01-x", "--base-branch", "origin/main", "--no-parent"])
        with self.assertRaises(flow.Refused):
            flow.orca_call("no-such-program-here", ["agent", "list"])
        replies = (('{"ok": false, "error": {"code": "repo_not_found"}}', flow.Refused),
                   ('{"ok": false, "error": {"code": "runtime_timeout"}}', flow.FlowError),
                   ("garbage", flow.FlowError))
        for stdout, kind in replies:
            with self.subTest(stdout=stdout), mock.patch("shutil.which", return_value="orca"), \
                    mock.patch("subprocess.run", return_value=mock.Mock(stdout=stdout)):
                with self.assertRaises(flow.FlowError) as caught:
                    flow.orca_call("orca", ["agent", "launch"])
                self.assertIs(type(caught.exception), kind)

    def test_05_test_list_reader(self):
        self.assertEqual(flow.checklist(DESC), [("T1", "adds two numbers (unit): proves the sum"),
                                                ("F1", "Run it: it prints the sum")])
        other = ("**Tests to implement:**\n\n1. one\n   more about one\n2) two\n\n"
                 "**Flows to test**:\n- [ ] walk\n- [x] run\n\nAfterwards:\n- not a flow")
        self.assertEqual([key for key, _ in flow.checklist(other)], ["T1", "T2", "F1", "F2"])
        for missing in ("", "## Tests to implement\n- one\n", "## Flows to test\n- one\n",
                        "## Tests to implement\n\n## Flows to test\n- one\n",
                        "## Tests to implement\n- one\n## Flows to test\nnone yet\n"):
            with self.subTest(desc=missing):
                self.assertEqual(flow.checklist(missing), [])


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
        with mock.patch.object(flow.Dispatcher, "launch", side_effect=KeyboardInterrupt):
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
        with mock.patch.object(flow.Dispatcher, "move", side_effect=KeyboardInterrupt):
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
        self.runner.error = flow.FlowError("no answer")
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
        with mock.patch.object(flow.Dispatcher, "move", autospec=True, side_effect=self.die_after_worktree):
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
        held = flow.try_lock(os.path.join(self.state, "dispatcher.lock"))
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(flow.main(args), 1)
        self.assertIn("Another dispatcher", err.getvalue())
        held.close()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(flow.main(args), 0)
        first = flow.default_state_dir(self.board_path, self.repo)
        self.assertEqual(first, flow.default_state_dir(os.path.join(self.repo, ".", "kanvas.json"), self.repo))
        inside = ["--board", self.board_path, "--state", os.path.join(self.repo, "state"), "status"]
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(flow.main(inside), 1)
        self.assertIn("outside the repository", err.getvalue())

    def test_10_parallel_limit(self):
        self.put(*[self.ready(f"DV-0{n}") for n in range(1, 5)])
        d = self.dispatcher()
        d.tick()
        d.tick()
        self.assertEqual([s.task_id for s in self.runner.started], ["DV-01", "DV-02"])
        self.assertEqual([self.get(f"DV-0{n}")["state"] for n in range(1, 5)], ["doing", "doing", "todo", "todo"])
        for _ in range(4):
            self.play(d, "DV-01")
        self.assertEqual(self.stage(d, "DV-01"), "ready")
        d.tick()
        self.assertEqual(self.roles("DV-03"), ["coder"])
        self.assertEqual(self.roles("DV-04"), [])
        self.human("DV-01", "todo", "Sent back: more")
        d.tick()
        self.assertEqual(self.stage(d, "DV-01"), "queued")
        self.assertEqual(d.slots_left(), 0)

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
        self.assertIsNotNone(kanvas.open_question(self.get("DV-01")))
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
                roles = {role: {"runner": "fake"} for role in flow.AGENT_ROLES}
                roles["coder"] = coder
                json.dump({"base_branch": "main", "roles": roles}, f)

        save({"runner": "fake"})
        self.put(self.ready("DV-01"))
        d = flow.Dispatcher(flow.load_config(path), self.board_path, self.repo, self.state, self.workspaces,
                            {"fake": self.runner, "other": other}, out=lambda line: None, config_path=path)
        self.dispatchers.append(d)
        d.tick()
        save({"runner": "other", "agent": "codex"})
        self.put(*kanvas.load_board(self.board_path)["tasks"], self.ready("DV-02"))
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
            with self.subTest(state=state), self.assertRaises(kanvas.KanvasError):
                flow.send_back({"tasks": [task("DV-09", state)]}, "DV-09", "no")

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
            with self.assertRaises(flow.FlowError):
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
        self.assertEqual(spec.cwd, self.repo)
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
        self.assertEqual((self.notes("DV-01"), self.get("DV-01")["state"]), ([flow.NO_LISTS], "todo"))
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
        self.wait(restarted, "DV-01", "code")
        self.assertIn("retest: Tests failed (exit 1)", self.spec("DV-01").prompt)
        os.remove(fail)
        for _ in range(3):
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
        self.assertEqual(len(self.runner.started), 3)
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
        self.runner.error = flow.Refused("no such agent")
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
                       "test_command": ["{python}", "-c", "pass"]}, f)

    def script(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\n{body}\n")
        os.chmod(path, 0o755)
        return path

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
