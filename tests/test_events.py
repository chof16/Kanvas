import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import test_activity
import test_browser
from test_activity import row
from test_agents import agent, sub, worktree
from test_kanvas import TempBoard, write_board
from kanvas_board.server import board_server
from kanvas_board.board import board_files
from kanvas_board.activity import agent_events, orca_activity

request = test_activity.request


def activity(*worktrees, truncated=False):
    return {"available": True, "truncated": truncated, "worktrees": list(worktrees)}


UNAVAILABLE = {"available": False, "reason": "orca failed with exit code 1"}


class AgentEventTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="kanvas-events-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.log = agent_events.AgentLog(os.path.join(self.dir, "events.json"), "kanvas.json")

    def see(self, *agents, truncated=False):
        return self.news(activity(worktree("one", agents, ["DV-01"]), truncated=truncated))

    def news(self, reading):
        before = self.log.seq
        self.log.observe(reading)
        return [(e["kind"], e["name"]) for e in self.log.after(before)["events"]]

    def test_two_readings_give_each_of_the_six_events_and_equal_readings_give_none(self):
        self.assertEqual(self.see(), [])
        working = agent("p1")
        self.assertEqual(self.see(working), [("started", "claude")])
        self.assertEqual(self.see(working), [])
        parent = agent("p1", subagents=[sub("s1")])
        self.assertEqual(self.see(parent), [("child", "claude subagent")])
        self.assertEqual(self.see(parent), [])
        for state in ("waiting", "blocked"):
            with self.subTest(state=state):
                self.assertEqual(self.see(agent("p1", state, subagents=[sub("s1")])),
                                 [("blocked", "claude")] if state == "waiting" else [])
        self.assertEqual(self.see(parent), [("resumed", "claude")])
        done = agent("p1", "done")
        self.assertEqual(self.see(done), [("finished", "claude"), ("finished", "claude subagent")])
        self.assertEqual(self.see(done), [])
        self.assertEqual(self.see(working), [("started", "claude")])
        self.assertEqual(self.see(), [("disappeared", "claude")])
        self.assertEqual(self.see(), [])

    def test_a_child_agent_is_a_created_child_with_the_name_of_its_parent(self):
        self.see()
        self.assertEqual(self.see(agent("p1", children=[agent("c1")])), [("started", "claude"), ("child", "claude")])
        first, child = self.log.events
        self.assertEqual((first["top"], first["parent_name"]), (True, None))
        self.assertEqual((child["top"], child["parent_name"]), (False, "claude"))

    def test_an_agent_that_vanishes_while_working_disappeared_and_one_that_was_done_did_not(self):
        self.see(agent("p1"), agent("p2", "done"))
        self.assertEqual(self.see(), [("disappeared", "claude")])
        self.see(agent("p1"))
        self.assertEqual(self.see(agent("p1", "done")), [("finished", "claude")])
        self.assertEqual(self.see(), [])

    def test_a_subagent_leaves_as_finished_and_disappears_only_with_its_working_parent(self):
        self.see(agent("p1", subagents=[sub("s1")]))
        self.assertEqual(self.see(agent("p1")), [("finished", "claude subagent")])
        self.see(agent("p1", subagents=[sub("s2")]))
        self.assertEqual(self.see(), [("disappeared", "claude"), ("disappeared", "claude subagent")])

    def test_an_orca_failure_between_readings_records_no_disappearance(self):
        self.see(agent("p1", subagents=[sub("s1")]), agent("p2"))
        self.assertEqual(self.news(UNAVAILABLE), [])
        self.assertEqual(self.see(), [])
        self.assertEqual(self.see(), [])
        self.assertEqual(self.see(agent("p1"), agent("p2")), [])
        self.assertEqual(self.see(), [("disappeared", "claude"), ("disappeared", "claude")])

    def test_a_cut_list_records_no_disappearance_then_or_after_it(self):
        self.see(agent("p1"), agent("p2"))
        self.assertEqual(self.see(agent("p2"), truncated=True), [])
        self.assertEqual(self.see(agent("p2")), [])
        self.assertEqual(self.see(agent("p1"), agent("p2")), [])

    def test_a_first_reading_records_what_runs_and_not_what_had_finished(self):
        self.assertEqual(self.see(agent("p1"), agent("p2", "done"), agent("p3", "blocked")),
                         [("started", "claude"), ("started", "claude"), ("blocked", "claude")])

    def test_a_session_shown_as_done_before_its_first_turn_records_nothing_until_it_runs(self):
        self.see()
        parent, child = agent("p1"), agent("c1", "done", parent="p1")
        self.assertEqual(self.see(parent, child), [("started", "claude")])
        self.assertEqual(self.see(parent, child), [])
        self.assertEqual(self.see(parent, agent("c1", parent="p1")), [("child", "claude")])
        self.assertEqual(self.see(parent, child), [("finished", "claude")])
        self.assertEqual(self.see(parent, agent("c1", parent="p1")), [("started", "claude")])
        self.see(agent("p1"), agent("idle", "done"))
        self.assertEqual(self.see(agent("p1")), [])

    def test_events_carry_the_tasks_of_the_worktree_they_hang_under(self):
        self.news(activity())
        self.news(activity(worktree("one", [agent("p1")], ["DV-01"]),
                           worktree("fix", [agent("w", parent="p1")], parent="one"),
                           worktree("loose", [agent("l")])))
        self.assertEqual([(e["where"], e["tasks"]) for e in self.log.events],
                         [("one", ["DV-01"]), ("fix", ["DV-01"]), ("loose", [])])


class EventServerTests(TempBoard):
    git = test_activity.ActivityServerTests.git
    put_file = test_activity.ActivityServerTests.put_file
    install_fake_orca = test_activity.ActivityServerTests.install_fake_orca
    answer = test_activity.ActivityServerTests.answer
    mode = test_activity.ActivityServerTests.mode
    calls = test_activity.ActivityServerTests.calls

    def setUp(self):
        super().setUp()
        self.repo, self.path = self.repository("repo")
        self.fake = os.path.join(self.dir, "fake")
        os.mkdir(self.fake)
        self.install_fake_orca()
        self.mode("ok")
        self.answer([])
        self.state = os.path.join(self.dir, "state")
        environment = mock.patch.dict(os.environ, {"PATH": self.fake + os.pathsep + os.environ["PATH"],
                                                   "KANVAS_STATE_DIR": self.state})
        environment.start()
        self.addCleanup(environment.stop)

    def repository(self, name):
        repo = os.path.join(self.dir, name)
        self.git("init", "-q", repo)
        self.git("-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                 "commit", "-q", "--allow-empty", "-m", "first")
        path = os.path.join(repo, "kanvas.json")
        write_board(path, self.initial_board())
        return repo, path

    def agents(self, repo, *panes, state="working"):
        return row(repo, agents=[dict(test_activity.AGENT, paneKey=pane, state=state) for pane in panes])

    def quicken(self):
        for module, name, value in ((orca_activity, "ORCA_MAX_AGE", 0), (agent_events, "RECORD_EVERY", 0.2),
                                    (agent_events, "RECORD_TICK", 0.05)):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def start(self):
        server = board_server.start_server(self.path, "127.0.0.1", 0, quiet=True)
        self.port = server.server_address[1]
        server.record_events()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def serve(self):
        log = os.path.join(self.dir, "serve.log")
        with open(log, "w", encoding="utf-8") as out:
            process = subprocess.Popen(
                [sys.executable, test_browser.SCRIPT, "--board", self.path, "serve", "--no-open", "--port", "0"],
                cwd=self.dir, env=dict(os.environ, PYTHONUNBUFFERED="1"), stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT)
        self.addCleanup(test_browser.stop, process)
        address = self.wait_for("serve to print its address",
                                lambda: test_browser.re.search(r"^Open http://[^:]+:(\d+)/", test_browser.read(log), test_browser.re.M))
        self.port = int(address.group(1))
        return process

    def wait_for(self, what, check, timeout=30):
        deadline = time.monotonic() + timeout
        while True:
            value = check()
            if value:
                return value
            self.assertLess(time.monotonic(), deadline, f"Waited {timeout} s for {what}")
            time.sleep(0.05)

    def stored(self):
        out = []
        for name in glob.glob(os.path.join(self.state, "events", "*.json")):
            with open(name, encoding="utf-8") as f:
                out.append(json.load(f))
        return out

    def stored_events(self):
        return [(e["kind"], e["name"]) for log in self.stored() for e in log["events"]]

    def events(self, name=None, after=0):
        status, _, body = request(self, "GET", f"/{name or board_files.board_name(self.path)}/api/events?after={after}")
        self.assertEqual(status, 200)
        return json.loads(body)

    def reads(self, more=1):
        wanted = len(self.calls()) + more
        self.wait_for(f"{more} more readings", lambda: len(self.calls()) >= wanted)

    def test_only_the_last_500_events_of_each_board_are_kept_and_the_boards_do_not_change(self):
        other_repo, other = self.repository("other")
        panes = [f"p{i}" for i in range(300)]
        self.answer([self.agents(self.repo, *panes), self.agents(other_repo, "q")])
        boards = [test_browser.read(p) for p in (self.path, other)]
        self.quicken()
        server = self.start()
        server.add_board(other)
        self.wait_for("the starts", lambda: self.events()["last"] == 300 and self.events("other")["last"] == 1)
        self.answer([self.agents(self.repo), self.agents(other_repo, "q")])
        self.wait_for("the disappearances", lambda: self.events()["last"] == 600)
        kept = self.events()["events"]
        self.assertEqual([e["seq"] for e in kept], list(range(101, 601)))
        self.assertEqual(len(self.events("other")["events"]), 1)
        self.assertEqual(self.events(after=598)["events"], kept[-2:])
        self.assertEqual(sorted(len(log["events"]) for log in self.stored()), [1, 500])
        self.assertEqual([test_browser.read(p) for p in (self.path, other)], boards)

    def test_events_are_recorded_with_no_browser_and_survive_a_restart_without_repeated_starts(self):
        self.answer([self.agents(self.repo, "p1", "p2")])
        first = self.serve()
        self.wait_for("the starts", lambda: len(self.stored_events()) == 2)
        started = time.monotonic()
        self.answer([self.agents(self.repo, "p1", "p2", state="done")])
        self.wait_for("the ends", lambda: len(self.stored_events()) == 4)
        self.assertGreater(time.monotonic() - started, 3.5)
        self.answer([self.agents(self.repo, "p3")])
        self.wait_for("the third start", lambda: len(self.stored_events()) == 5)
        test_browser.stop(first)

        self.answer([self.agents(self.repo, "p3", "p4")])
        self.serve()
        self.wait_for("the start during the restart", lambda: len(self.stored_events()) == 6)
        self.reads()
        self.assertEqual([kind for kind, _ in self.stored_events()],
                         ["started", "started", "finished", "finished", "started", "started"])
        self.assertEqual([e["seq"] for e in self.events()["events"]], [1, 2, 3, 4, 5, 6])

    def test_a_restart_records_no_disappearance(self):
        self.quicken()
        self.answer([self.agents(self.repo, "p1")])
        server = self.start()
        self.wait_for("the start", lambda: len(self.stored_events()) == 1)
        server.shutdown()
        server.server_close()
        self.answer([])
        self.start()
        self.reads(3)
        self.assertEqual(self.stored_events(), [("started", "claude")])

    def test_orca_stopping_and_starting_again_records_no_disappearance_or_repeated_start(self):
        self.quicken()
        self.answer([self.agents(self.repo, "p1")])
        self.start()
        self.wait_for("the start", lambda: len(self.stored_events()) == 1)
        self.mode("fail")
        self.reads(3)
        self.answer([])
        self.mode("ok")
        self.reads(3)
        self.answer([self.agents(self.repo, "p1")])
        self.reads(3)
        self.assertEqual(self.stored_events(), [("started", "claude")])

    def test_a_damaged_events_file_does_not_stop_the_server(self):
        self.quicken()
        self.answer([self.agents(self.repo, "p1")])
        server = self.start()
        self.wait_for("the start", lambda: len(self.stored_events()) == 1)
        server.shutdown()
        server.server_close()
        name = glob.glob(os.path.join(self.state, "events", "*.json"))[0]
        damaged = (b"", b"{not json", b"\xff\xfe", b"[]", b"[" * 100000, b'{"seq": 1}',
                   b'{"seq": 1, "known": [], "events": []}',
                   b'{"seq": 1, "known": {"p": {}}, "events": []}',
                   b'{"seq": 1, "known": {}, "events": [1]}')
        for content in damaged:
            with self.subTest(content=content[:60]):
                with open(name, "wb") as f:
                    f.write(content)
                with mock.patch("sys.stderr"):
                    server = self.start()
                    self.wait_for("a new list", lambda: self.events()["last"] == 1 and self.events()["events"])
                self.assertEqual(request(self, "GET", f"/{board_files.board_name(self.path)}/api/board")[0], 200)
                server.shutdown()
                server.server_close()
                self.assertEqual(self.stored_events(), [("started", "claude")])

    def test_a_page_that_reads_the_agents_adds_no_orca_runs(self):
        self.answer([self.agents(self.repo, "p1")])
        self.start()
        began, runs = time.monotonic(), len(self.calls())
        while time.monotonic() - began < 6:
            request(self, "GET", f"/{board_files.board_name(self.path)}/api/activity")
            self.events()
            time.sleep(0.4)
        self.assertLessEqual(len(self.calls()) - runs, 4)
        self.assertEqual(self.stored_events(), [("started", "claude")])

    def test_a_server_that_does_not_record_has_no_events(self):
        server = board_server.start_server(self.path, "127.0.0.1", 0, quiet=True)
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(self.events(), {"last": 0, "events": []})
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
