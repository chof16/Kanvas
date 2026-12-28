import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import test_kanvas
from test_kanvas import TempBoard, write_board
from kanvas_board.server import board_server
from kanvas_board.board import board_files
from kanvas_board.activity import orca_activity

request = test_kanvas.ServerTests.request

AGENT = {
    "paneKey": "tab:1",
    "parentPaneKey": None,
    "state": "working",
    "stateStartedAt": 1798387200000,
    "agentType": "claude",
    "taskTitle": "Read agents",
    "toolName": "Bash",
    "lastAssistantMessage": "Running the tests",
}
SUBAGENT = {"id": "sub-1", "state": "working", "startedAt": 1798387201000, "agentType": "claude"}

FAKE_ORCA = """
import os, sys, time
folder = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(folder, "calls"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
with open(os.path.join(folder, "mode")) as f:
    mode = f.read()
if mode == "fail":
    sys.exit(3)
if mode == "slow":
    time.sleep(8)
with open(os.path.join(folder, "answer"), "rb") as f:
    sys.stdout.buffer.write(f.read())
"""


def row(path, branch="refs/heads/main", **extra):
    out = {"hostId": "local", "path": path, "branch": branch, "displayName": os.path.basename(path),
           "linkedPR": None, "parentWorktreeId": None, "childWorktreeIds": [], "agents": [],
           "preview": "not listed"}
    out.update(extra)
    return out


class RowTests(unittest.TestCase):
    def test_rows_keep_only_the_listed_fields(self):
        pr = {"number": 7, "state": "open"}
        out = orca_activity.worktree_activity(row(
            "/repo/child", "refs/heads/child", linkedPR=pr, parentWorktreeId="r::/repo", childWorktreeIds=["r::/x"],
            worktreeId="r::/repo/child",
            agents=[dict(AGENT, prompt="secret", toolInput="ls", subagents=[dict(SUBAGENT, extra=1)],
                         children=[dict(AGENT, paneKey="tab:2", parentPaneKey="tab:1", prompt="secret")])],
        ), [])
        child = dict(AGENT, paneKey="tab:2", parentPaneKey="tab:1", subagents=[], children=[])
        self.assertEqual(out, {
            "worktreeId": "r::/repo/child", "branch": "refs/heads/child", "displayName": "child", "linkedPR": pr, "parentWorktreeId": "r::/repo",
            "childWorktreeIds": ["r::/x"], "tasks": [],
            "agents": [dict(AGENT, subagents=[SUBAGENT], children=[child])],
        })

    def test_missing_subagents_and_children_become_empty_lists(self):
        agent = orca_activity.worktree_activity(row("/repo", agents=[dict(AGENT)]), [])["agents"][0]
        self.assertEqual((agent["subagents"], agent["children"]), ([], []))

    def test_task_ids_match_whole_in_a_branch_or_a_display_name(self):
        ids = ["VS-1", "VS-10", "DVS-1"]

        def linked(branch, name):
            return orca_activity.worktree_activity(row("/repo", branch, displayName=name), ids)["tasks"]

        self.assertEqual(linked("refs/heads/tarea/VS-10-agents", "x"), ["VS-10"])
        self.assertEqual(linked("refs/heads/tarea/VS-1-agents", "x"), ["VS-1"])
        self.assertEqual(linked("refs/heads/x", "VS-1 agents view"), ["VS-1"])
        self.assertEqual(linked("refs/heads/x", "DVS-1"), ["DVS-1"])
        self.assertEqual(linked("refs/heads/VS-100", "XVS-1x"), [])
        self.assertEqual(linked(None, None), [])


class ActivityServerTests(TempBoard):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.dir, "repo")
        self.child = os.path.join(self.dir, "child")
        self.git("init", "-q", self.repo)
        self.git("-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                 "commit", "-q", "--allow-empty", "-m", "first")
        self.git("-C", self.repo, "worktree", "add", "-q", "-b", "tarea/DV-02-child", self.child)
        self.path = os.path.join(self.repo, "kanvas.json")
        write_board(self.path, self.initial_board())
        self.fake = os.path.join(self.dir, "fake")
        os.mkdir(self.fake)
        self.install_fake_orca()
        self.answer([row(self.repo, agents=[AGENT]), row(self.child, "refs/heads/tarea/DV-02-child")])
        self.mode("ok")
        path = mock.patch.dict(os.environ, {"PATH": self.fake + os.pathsep + os.environ["PATH"]})
        path.start()
        self.addCleanup(path.stop)
        self.server = board_server.start_server(self.path, "127.0.0.1", 0, quiet=True)
        self.port = self.server.server_address[1]
        self.name = board_files.board_name(self.path)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def git(self, *args):
        subprocess.run(["git", *args], check=True, capture_output=True)

    def put_file(self, name, text):
        with open(os.path.join(self.fake, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def install_fake_orca(self):
        self.put_file("fake_orca.py", FAKE_ORCA)
        script = os.path.join(self.fake, "fake_orca.py")
        if os.name == "nt":
            self.put_file("orca.cmd", f'@"{sys.executable}" "{script}" %*\n')
        else:
            self.put_file("orca", f"#!/bin/sh\nexec '{sys.executable}' '{script}' \"$@\"\n")
            os.chmod(os.path.join(self.fake, "orca"), 0o755)

    def answer(self, rows, truncated=False):
        result = {"worktrees": rows, "truncated": truncated}
        self.put_file("answer", json.dumps({"ok": True, "result": result}))

    def mode(self, mode):
        self.put_file("mode", mode)

    def calls(self):
        try:
            with open(os.path.join(self.fake, "calls"), encoding="utf-8") as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def activity(self, name=None):
        status, _, body = request(self, "GET", f"/{name or self.name}/api/activity")
        self.assertEqual(status, 200)
        return json.loads(body)

    def assert_board_loads_and_saves(self):
        status, headers, body = request(self, "GET", f"/{self.name}/api/board")
        self.assertEqual(status, 200)
        board = json.loads(body)
        board["title"] += "!"
        status, _, _ = request(self, "PUT", f"/{self.name}/api/board", json.dumps(board).encode("utf-8"),
                               {"Content-Type": "application/json", "If-Match": headers["ETag"]})
        self.assertEqual(status, 200)

    def test_reports_agents_and_links_worktrees_to_tasks(self):
        out = self.activity()
        self.assertEqual((out["available"], out["truncated"]), (True, False))
        self.assertEqual([w["tasks"] for w in out["worktrees"]], [[], ["DV-02"]])
        self.assertEqual(out["worktrees"][0]["agents"], [dict(AGENT, subagents=[], children=[])])
        self.assertEqual(self.calls(), ["worktree ps --limit 10000 --json"])

    def test_reports_the_id_of_each_worktree_and_of_its_parent(self):
        parent, child = f"repo::{self.repo}", f"repo::{self.child}"
        self.answer([row(self.repo, worktreeId=parent, childWorktreeIds=[child], comment="not listed"),
                     row(self.child, "refs/heads/child", worktreeId=child, parentWorktreeId=parent)])
        out = self.activity()["worktrees"]
        self.assertEqual([(w["worktreeId"], w["parentWorktreeId"]) for w in out], [(parent, None), (child, parent)])
        self.assertNotIn("comment", out[0])

    def test_worktrees_of_another_repository_are_left_out(self):
        other = os.path.join(self.dir, "other")
        self.git("init", "-q", other)
        path = os.path.join(other, "kanvas.json")
        write_board(path, self.initial_board())
        self.server.add_board(path)
        remote = row(self.repo, "refs/heads/elsewhere", hostId="ssh:box")
        self.answer([row(self.repo), row(other, "refs/heads/other"), row(self.child, "refs/heads/child"), remote])

        def branches(name):
            return [w["branch"] for w in self.activity(name)["worktrees"]]

        self.assertEqual(branches(self.name), ["refs/heads/main", "refs/heads/child"])
        self.assertEqual(branches("other"), ["refs/heads/other"])
        self.assertEqual(len(self.calls()), 1)

    def test_ten_requests_run_orca_once(self):
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(self.activity())) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        answers += [self.activity() for _ in range(5)]
        self.assertEqual(len(answers), 10)
        self.assertTrue(all(a == answers[0] for a in answers))
        self.assertEqual(len(self.calls()), 1)

    def test_orca_runs_again_after_two_seconds_and_drops_what_stopped(self):
        self.answer([row(self.repo, agents=[dict(AGENT, subagents=[SUBAGENT])])])
        self.assertEqual(self.activity()["worktrees"][0]["agents"][0]["subagents"], [SUBAGENT])
        self.answer([row(self.repo, agents=[AGENT])])
        time.sleep(orca_activity.ORCA_MAX_AGE + 0.1)
        self.assertEqual(self.activity()["worktrees"][0]["agents"][0]["subagents"], [])
        self.assertEqual(len(self.calls()), 2)

    @contextlib.contextmanager
    def unavailable(self, reason):
        with mock.patch.object(orca_activity, "ORCA_MAX_AGE", 0):
            yield
            out = self.activity()
            self.assertEqual(sorted(out), ["available", "reason"])
            self.assertFalse(out["available"])
            self.assertIn(reason, out["reason"])
            self.assert_board_loads_and_saves()

    def test_missing_orca_is_unavailable(self):
        bare = os.path.join(self.dir, "bare")
        os.mkdir(bare)
        with self.unavailable("orca is not installed"):
            os.environ["PATH"] = bare

    def test_failing_orca_is_unavailable(self):
        with self.unavailable("exit code 3"):
            self.mode("fail")

    def test_invalid_answers_are_unavailable(self):
        for text in ("not json", "[]", "{}", '{"result": {"worktrees": 5}}', '{"result": null}'):
            with self.subTest(text=text), self.unavailable("list of worktrees"):
                self.put_file("answer", text)

    def test_slow_orca_is_unavailable_after_five_seconds(self):
        self.assertEqual(orca_activity.ORCA_TIMEOUT, 5)
        self.mode("slow")
        started = time.monotonic()
        out = self.activity()
        self.assertGreaterEqual(time.monotonic() - started, 5)
        self.assertLess(time.monotonic() - started, 7.5)
        self.assertEqual(out, {"available": False, "reason": "orca took more than 5 s"})
        self.assert_board_loads_and_saves()

    def test_board_outside_a_repository_is_unavailable(self):
        folder = os.path.join(self.dir, "plain")
        os.mkdir(folder)
        path = os.path.join(folder, "kanvas.json")
        write_board(path, self.initial_board())
        self.server.add_board(path)
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": os.path.realpath(self.dir)}):
            out = self.activity("plain")
        self.assertFalse(out["available"])
        self.assertIn("worktrees of the board's repository", out["reason"])

    def test_truncated_list_is_reported(self):
        self.answer([row(self.repo)], truncated=True)
        self.assertTrue(self.activity()["truncated"])

    def test_text_cut_inside_a_character_is_still_answered(self):
        self.answer([row(self.repo, agents=[dict(AGENT, lastAssistantMessage="cut \ud83d")])])
        self.assertEqual(self.activity()["worktrees"][0]["agents"][0]["lastAssistantMessage"], "cut \ud83d")

    def test_refuses_a_foreign_host(self):
        status, _, _ = request(self, "GET", f"/{self.name}/api/activity", headers={"Host": "evil.example:8765"})
        self.assertEqual(status, 403)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
