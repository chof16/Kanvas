import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from kanvas_board.board import board_files, board_model  # noqa: E402
from kanvas_dispatch import flow_cli, flow_errors, flow_settings  # noqa: E402
from kanvas_dispatch.steps import skills  # noqa: E402
from kanvas_dispatch.adapters import agent_runners, orchestrator_host  # noqa: E402
import test_flow  # noqa: E402
from test_kanvas import task  # noqa: E402

OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"
TAKEN_BY_HUMAN = {"at": "2026-12-28T12:00:00Z", "by": "human"}


class FakeHost:
    def __init__(self):
        self.runs, self.started, self.sent, self.closed, self.warnings = [], [], [], [], []
        self.open, self.error, self.down, self.closes = {}, None, False, True
        self.no_sender = False

    def answering(self):
        if self.down:
            raise flow_errors.Refused("Orca is not running")

    def chats(self, cwd):
        self.answering()
        return [handle for handle, folder in self.open.items() if folder == cwd]

    def alive(self, cwd, handle):
        return None if self.down else self.open.get(handle) == cwd

    def sender(self, cwd, known):
        self.answering()
        if self.no_sender:
            raise flow_errors.FlowError("orca terminal create gave no answer")
        return known or "sender-1"

    def has_run(self, run_id):
        return run_id in self.runs

    def create_run(self, sender, objective):
        self.runs.append(f"run_{len(self.runs) + 1}")
        return self.runs[-1]

    def start_orchestrator(self, cwd, agent, model, effort, prompt):
        self.answering()
        if self.error:
            raise self.error
        handle = f"chat-{len(self.started) + 1}"
        self.started.append({"cwd": cwd, "agent": agent, "model": model, "prompt": prompt, "handle": handle})
        self.open[handle] = cwd
        return handle

    def send(self, sender, run_id, subject, body):
        self.answering()
        self.sent.append(body)
        return self.warnings

    def close(self, handle):
        if not self.closes:
            return False
        self.open.pop(handle, None)
        self.closed.append(handle)
        return True

    def heard(self, text):
        said = [start["prompt"].split("## Waiting for you now")[1] for start in self.started] + self.sent
        return sum(line.count(text) for message in said for line in message.splitlines())


class ReportingRunner(test_flow.FakeRunner):
    def __init__(self):
        super().__init__()
        self.done = set()

    def reported(self, handle, spec):
        return handle in self.done


class OrchestratorCase(test_flow.FlowCase):
    orchestrated = False

    def setUp(self):
        super().setUp()
        self.host = FakeHost()

    def flow(self):
        return self.dispatcher(host=self.host)

    def launch(self, d, tid, role, **extra):
        d.reload()
        return d.launch_step(tid, role, **extra)

    def finish(self, d, tid, status="ok", **extra):
        return self.play(d, tid, status, **extra)

    def dump(self, d):
        with open(self.board_path, "rb") as f:
            board = f.read()
        tables = [[tuple(row) for row in d.store.rows(f"SELECT * FROM {table}")] for table in ("tasks", "runs")]
        return board, tables, len(self.runner.started), list(self.workspaces.created)

    def loops(self, d, tid):
        return d.store.task(tid)["loops"]


class SettingsTests(OrchestratorCase):
    def test_t1_orchestrator_settings_and_allowed_models(self):
        path = os.path.join(self.dir, "config.json")

        def load(data):
            return flow_settings.load_config(test_flow.write_json(path, data))

        default = flow_settings.load_config()
        orchestrator = default["roles"]["orchestrator"]
        self.assertEqual((orchestrator["model"], default["models"]), (OPUS, [OPUS, SONNET]))
        for role in flow_settings.AGENT_ROLES:
            self.assertEqual(default["roles"][role]["model"], SONNET)
        self.assertEqual(load({"roles": {"coder": {"model": OPUS}}})["roles"]["coder"]["model"], OPUS)
        for role in flow_settings.ROLES:
            with self.subTest(role=role), self.assertRaisesRegex(flow_errors.FlowError, "not allowed"):
                load({"roles": {role: {"model": "claude-fable-5-2"}}})
        added = load({"models": [OPUS, SONNET, "claude-fable-5-2"],
                      "roles": {"coder": {"model": "claude-fable-5-2"}}})
        self.assertEqual(added["roles"]["coder"]["model"], "claude-fable-5-2")
        old = load({"parallel": 0})
        self.assertEqual((old["ignored"], "parallel" in old), (["parallel"], False))
        for wrong in ({"paralel": 2}, {"models": []}, {"models": "claude-opus-5-6"}, {"ignored": []}):
            with self.subTest(wrong=wrong), self.assertRaises(flow_errors.FlowError):
                load(wrong)
        self.put()
        self.config["ignored"] = ["parallel"]
        d = self.flow()
        [event] = d.store.rows("SELECT * FROM events WHERE kind = 'ignored'")
        self.assertIn("parallel", event["detail"])


class LaunchTests(OrchestratorCase):
    def refuses(self, d, expected, tid, role, **extra):
        before = self.dump(d)
        with self.assertRaisesRegex(flow_errors.FlowError, expected):
            self.launch(d, tid, role, **extra)
        self.assertEqual(self.dump(d), before)

    def test_t2_launch_refuses_and_changes_nothing(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc=test_flow.DESC, by="claude-planner"))
        d = self.flow()
        d.tick()
        self.refuses(d, "not an approved task", "DV-02", "coder")
        self.refuses(d, "does not wait for a planner", "DV-02", "planner")
        self.refuses(d, "waits for the coder, not the reviewer", "DV-01", "reviewer")
        self.refuses(d, "not allowed", "DV-01", "coder", model="claude-fable-5-2")
        self.refuses(d, "no task DV-09", "DV-09", "coder")
        self.refuses(d, "no role 'tester'", "DV-01", "tester")
        for role in ("reviewer", "retest"):
            self.refuses(d, "no extra instructions", "DV-01", role, instructions="Be kind")
        self.launch(d, "DV-01", "coder")
        self.refuses(d, "already has a running agent", "DV-01", "coder")
        self.refuses(d, "already has a running agent", "DV-01", "reviewer")
        self.finish(d, "DV-01", "fail", summary="No")
        self.refuses(d, "waits for the coder, not the simplifier", "DV-01", "simplifier")

    def test_t4_nothing_caps_how_many_run_and_a_held_task_says_why(self):
        ids = [f"DV-0{n}" for n in range(1, 7)]
        self.put(*[self.ready(tid) for tid in ids])
        d = self.flow()
        d.tick()
        d.tick()
        self.assertEqual(self.runner.started, [])
        self.assertEqual([tid for tid, _, _ in d.waiting()], ids)
        for tid in ids[:5]:
            self.launch(d, tid, "coder")
        d.reload()
        self.assertTrue(d.record_wait("DV-06", "it changes the same files as DV-01"))
        self.assertFalse(d.record_wait("DV-06", "DV-01 still holds those files"))
        d.tick()
        self.assertEqual([s.task_id for s in self.runner.started], ids[:5])
        self.assertEqual(self.notes("DV-06"), ["Waiting: it changes the same files as DV-01"])
        self.assertEqual(self.get("DV-06")["state"], "todo")
        self.finish(d, "DV-01")
        for role in ("reviewer", "simplifier", "retest"):
            self.launch(d, "DV-01", role)
            self.assertEqual(self.host.heard("DV-01 is ready"), 0)
            self.finish(d, "DV-01")
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("DV-01 is ready: what you held for it may start now"), 1)

    def test_t5_instructions_and_model_reach_the_coder_and_not_the_reviewer(self):
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        self.launch(d, "DV-01", "coder", model=OPUS, instructions="Reuse the parser.")
        coder = self.spec("DV-01")
        self.assertEqual(coder.model, OPUS)
        self.assertIn("## From the Orchestrator\n\nReuse the parser.", coder.prompt)
        d.reload()
        d.orchestrator_note("DV-01", "The coder seems to have cut corners")
        self.commit(coder.cwd)
        self.report(coder)
        self.launch(d, "DV-01", "reviewer")
        reviewer = self.spec("DV-01")
        self.assertEqual((reviewer.role, reviewer.model), ("reviewer", SONNET))
        for leak in ("Reuse the parser", "cut corners", "From the Orchestrator", "show DV-01"):
            self.assertNotIn(leak, reviewer.prompt)
        self.assertIn("show DV-01", coder.prompt)
        self.assertIn("T1: adds two numbers", reviewer.prompt)
        self.finish(d, "DV-01", "ask", summary="Which way?")
        d.reload()
        d.orchestrator_note("DV-01", "Question: Should it round down?")
        self.human("DV-01", note="Yes, do that")
        d.orchestrator_note("DV-01", "Waiting: the coder looks careless")
        d.tick()
        self.launch(d, "DV-01", "coder")
        self.commit(self.spec("DV-01").cwd, "again.txt")
        self.report(self.spec("DV-01"))
        self.launch(d, "DV-01", "reviewer")
        answered = self.spec("DV-01").prompt
        self.assertLess(answered.index("Should it round down?"), answered.index("Yes, do that"))
        self.assertNotIn("looks careless", answered)

    def test_t7_it_cannot_get_round_max_loops_review_or_retest(self):
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        for _ in range(2):
            self.launch(d, "DV-01", "coder", instructions="Try again, with integers")
            self.finish(d, "DV-01")
            for skipped in ("simplifier", "retest"):
                with self.assertRaisesRegex(flow_errors.FlowError, "waits for the reviewer"):
                    self.launch(d, "DV-01", skipped)
            self.launch(d, "DV-01", "reviewer")
            self.finish(d, "DV-01", "fail", summary="Wrong sum")
        self.launch(d, "DV-01", "coder")
        self.finish(d, "DV-01")
        self.launch(d, "DV-01", "reviewer")
        self.finish(d, "DV-01")
        self.launch(d, "DV-01", "simplifier")
        self.finish(d, "DV-01")
        self.assertEqual(self.stage(d, "DV-01"), "retest")
        self.launch(d, "DV-01", "retest")
        self.finish(d, "DV-01", "fail", summary="Broken")
        self.assertEqual(self.stage(d, "DV-01"), "needs_human")
        for role in ("coder", "simplifier", "retest"):
            with self.assertRaisesRegex(flow_errors.FlowError, "needs_human"):
                self.launch(d, "DV-01", role)
        chat = d.orchestrator()["handle"]
        config = test_flow.write_json(os.path.join(self.dir, "config.json"), {"base_branch": "main"})
        args = ["--board", self.board_path, "--state", self.state, "--config", config, "resume", "DV-01"]
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": chat}), \
                mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(flow_cli.main(args), 1)
        self.assertIn("Only the human", err.getvalue())
        self.assertEqual(self.stage(d, "DV-01"), "needs_human")


class OrchestratorTests(OrchestratorCase):
    def test_t3_each_board_event_reaches_it_once(self):
        self.put(task("DV-01", "proposed", "DV", desc="An idea"))
        d = self.flow()
        d.tick()
        d.tick()
        self.assertEqual((len(self.host.started), self.host.heard("DV-01 waits for the planner")), (1, 1))
        self.put(*board_files.load_board(self.board_path)["tasks"], self.ready("DV-02"))
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("DV-02 waits for the coder"), 1)
        self.launch(d, "DV-01", "planner")
        self.human("DV-01", desc=test_flow.DESC)
        self.finish(d, "DV-01")
        self.human("DV-01", note="Changes requested: smaller")
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("Changes requested: smaller"), 1)
        self.assertEqual(self.host.heard("DV-01 waits for the planner"), 2)
        self.launch(d, "DV-02", "coder")
        self.finish(d, "DV-02", "ask", summary="Integers or decimals?")
        self.human("DV-02", note="Integers")
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("DV-02: the human wrote: Integers"), 1)
        self.assertEqual(self.host.heard("DV-02 waits for the coder"), 2)
        said = list(self.host.sent)
        d.close()
        d = self.flow()
        d.tick()
        d.tick()
        self.assertEqual((self.host.sent, len(self.host.started)), (said, 1))

    def test_t3_a_blocker_that_is_held_reaches_it(self):
        ids = ["DV-01", "DV-02", "DV-03", "DV-04", "DV-05"]
        self.put(*[self.ready(tid) for tid in ids])
        d = self.flow()
        d.tick()
        d.orchestrator_ready()
        for tid in ids[:4]:
            self.launch(d, tid, "coder")
        d.reload()
        d.record_wait("DV-05", "it changes the same files as the others")
        self.human("DV-01", state="todo")
        self.human("DV-02", started=TAKEN_BY_HUMAN)
        self.human("DV-03", state="proposed")
        self.put(*[t for t in board_files.load_board(self.board_path)["tasks"] if t["id"] != "DV-04"])
        d.tick()
        d.tick()
        for tid in ids[:4]:
            with self.subTest(tid=tid):
                self.assertEqual(self.host.heard(f"{tid} is held"), 1)

    def test_t3_a_blocker_held_again_after_it_was_sent_back_is_told_again(self):
        self.put(self.ready("DV-01"), self.ready("DV-02"))
        d = self.flow()
        d.tick()
        d.orchestrator_ready()
        self.launch(d, "DV-01", "coder")
        self.human("DV-01", state="todo")
        d.tick()
        d.resume("DV-01")
        d.tick()
        self.human("DV-01", state="doing", started=TAKEN_BY_HUMAN)
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("DV-01 is held"), 2)

    def test_t8_a_waiting_note_keeps_the_change_request_on_a_proposal(self):
        self.put(task("DV-01", "proposed", "DV", desc="An idea"))
        self.human("DV-01", note="Changes requested: smaller")
        d = self.flow()
        d.tick()
        d.orchestrator_ready()

        def requested():
            return board_model.change_request(self.get("DV-01"))

        d.reload()
        d.record_wait("DV-01", "the machine is full")
        self.assertIsNotNone(requested())
        self.host.down = True
        d.tick()
        d.tick()
        self.assertIn("cannot reach its Orchestrator", self.notes("DV-01")[-1])
        self.assertIsNotNone(requested())
        self.host.down = False
        d.tick()
        self.assertIn("reaches its Orchestrator again", self.notes("DV-01")[-1])
        self.assertIsNotNone(requested())

    def test_t3_a_reply_reaches_it_for_a_task_that_never_started(self):
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        d.orchestrator_ready()
        d.reload()
        d.orchestrator_question("DV-01", "Integers or decimals?")
        self.human("DV-01", note="Integers")
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("DV-01: the human wrote: Integers"), 1)

    def test_t3_a_message_orca_never_got_is_sent_later(self):
        self.put()
        d = self.flow()
        d.tick()
        d.orchestrator_ready()
        self.host.no_sender = True
        self.put(self.ready("DV-01"))
        d.tick()
        self.assertEqual(self.host.heard("DV-01 waits for the coder"), 0)
        self.host.no_sender = False
        d.tick()
        d.tick()
        self.assertEqual(self.host.heard("DV-01 waits for the coder"), 1)

    def test_t3_a_reply_in_a_chat_that_never_took_over_is_told_again(self):
        self.put(task("DV-01", "proposed", "DV", desc="An idea", notes=[{"by": "human", "text": "Keep it small"}]))
        d = self.flow()
        d.tick()
        self.assertIn("Keep it small", self.host.started[0]["prompt"])
        self.host.open.clear()
        for _ in range(3):
            d.tick()
        self.assertIn("Keep it small", self.host.started[1]["prompt"].split("## Waiting for you now")[1])
        d.orchestrator_ready()
        self.host.open.clear()
        d.tick()
        self.assertNotIn("Keep it small", self.host.started[2]["prompt"].split("## Waiting for you now")[1])

    def test_t3_a_task_sent_back_is_told_with_the_reason(self):
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        d.orchestrator_ready()
        self.launch(d, "DV-01", "coder")
        self.finish(d, "DV-01", "fail", summary="The compiler\nis missing")
        self.assertEqual(self.host.heard("To fix first: coder: The compiler is missing"), 1)

    def test_f4_a_product_question_pauses_whichever_role_asked(self):
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc="An idea"))
        d = self.flow()
        d.tick()
        self.launch(d, "DV-01", "coder")
        self.finish(d, "DV-01")
        self.launch(d, "DV-01", "reviewer")
        self.launch(d, "DV-02", "planner")
        for tid, state in (("DV-01", "review"), ("DV-02", "proposed")):
            d.reload()
            d.orchestrator_question(tid, "Integers or decimals?")
            d.orchestrator_question(tid, "Integers or decimals?")
            self.assertEqual((self.get(tid)["state"], self.notes(tid).count("Question: Integers or decimals?")),
                             (state, 1))
        self.runner.states = {f"fake-{n}": "idle" for n in range(1, 4)}
        d.tick()
        self.now += 500
        d.tick()
        for tid, role in (("DV-01", "reviewer"), ("DV-02", "planner")):
            self.assertEqual(d.store.active_run(tid)["role"], role)
        self.assertEqual(self.loops(d, "DV-01"), 0)
        self.human("DV-01", note="Integers")
        d.tick()
        self.now += 101
        d.tick()
        self.assertIsNone(d.store.active_run("DV-01"))
        self.assertIsNotNone(d.store.active_run("DV-02"))

    def test_t6_a_new_chat_takes_over_the_same_run_with_the_brief(self):
        self.put()
        d = self.flow()
        d.tick()
        self.assertIn("(none yet)", self.host.started[0]["prompt"])
        with open(os.path.join(self.host.started[0]["cwd"], ".claude", "settings.local.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"promptSuggestionEnabled": False})
        d.orchestrator_ready()
        self.host.open.clear()
        d.tick()
        self.assertEqual(len(self.host.started), 2)
        d.write_brief("DV-01 first, then DV-02.")
        with open(d.brief_path() + ".tmp", "w", encoding="utf-8") as f:
            f.write("half writ")
        d.orchestrator_ready()
        self.host.open.clear()
        d.tick()
        d.tick()
        third = self.host.started[2]
        self.assertIn("DV-01 first, then DV-02.", third["prompt"])
        self.assertNotIn("half writ", third["prompt"])
        self.assertIn("run-use --id run_1", third["prompt"])
        self.assertIn("inbox --terminal run:run_1 --limit 50 --full", third["prompt"])
        self.assertEqual((self.host.runs, list(self.host.open)), (["run_1"], ["chat-3"]))
        self.assertNotEqual(os.path.realpath(third["cwd"]), self.repo)
        self.assertEqual((third["model"], len(self.host.started)), (OPUS, 3))
        self.host.open["left-behind"] = third["cwd"]
        d.orchestrator_ready()
        d.retire_orchestrator()
        d.tick()
        self.assertEqual(list(self.host.open), ["chat-4"])
        self.assertEqual(self.host.closed, ["chat-3", "left-behind"])
        os.remove(d.brief_path())
        d.retire_orchestrator()
        self.host.closes = False
        d.tick()
        self.assertEqual((len(self.host.started), list(self.host.open)), (4, ["chat-4"]))
        self.host.closes = True
        d.tick()
        self.assertIn("(none yet)", self.host.started[4]["prompt"])

    def test_t8_after_two_failed_restarts_new_work_waits_and_says_so(self):
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        d.orchestrator_ready()
        self.launch(d, "DV-01", "coder")
        self.host.open.clear()
        self.host.error = flow_errors.FlowError("no such model")
        self.put(*board_files.load_board(self.board_path)["tasks"], self.ready("DV-02"))
        d.tick()
        self.assertEqual(self.notes("DV-02"), [])
        for _ in range(3):
            d.tick()
        [note] = self.notes("DV-02")
        for expected in ("cannot reach its Orchestrator", "no such model"):
            self.assertIn(expected, note)
        self.assertEqual(self.get("DV-02")["state"], "todo")
        self.assertIsNotNone(d.store.active_run("DV-01"))
        self.finish(d, "DV-01")
        self.assertEqual(self.stage(d, "DV-01"), "review")
        self.host.error = None
        d.tick()
        self.assertEqual((len(self.host.started), self.host.heard("DV-02 waits for the coder") > 0), (2, True))
        d.orchestrator_ready()
        self.launch(d, "DV-02", "coder")
        self.assertEqual(self.spec("DV-02").role, "coder")

    def test_f9_orca_stopped_nothing_starts_and_the_board_says_why(self):
        self.put(self.ready("DV-01"))
        self.host.down = True
        d = self.flow()
        for _ in range(3):
            d.tick()
        [note] = self.notes("DV-01")
        self.assertIn("Orca is not running", note)
        self.assertEqual((self.runner.started, self.host.started), ([], []))
        self.host.down = False
        d.tick()
        d.tick()
        self.assertEqual(len(self.host.started), 1)
        self.launch(d, "DV-01", "coder")
        self.host.down = True
        d.tick()
        d.tick()
        self.host.down = False
        d.tick()
        self.assertEqual((len(self.host.started), self.roles()), (1, ["coder"]))

    def test_t8_the_board_hears_of_each_outage_once_and_of_the_recovery(self):
        self.config["start_grace_seconds"] = 30
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        d.orchestrator_ready()

        def outage(seconds):
            self.host.down = True
            for _ in range(3):
                d.tick()
                self.now += seconds / 2
            self.host.down = False
            d.tick()
            d.tick()
            return [note.split(",")[0].split(".")[0] for note in self.notes("DV-01")]

        down, back = "Waiting: Kanvas Flow cannot reach its Orchestrator", "Waiting: over"
        self.assertEqual(outage(10), [])
        self.assertEqual(outage(40), [down, back])
        self.assertEqual(outage(40), [down, back, down, back])
        self.assertEqual(len(self.host.started), 1)

    def test_t12_a_missing_orchestrator_skill_stops_run(self):
        self.put(self.ready("DV-01"))
        config = test_flow.write_json(os.path.join(self.dir, "config.json"),
                                      {"base_branch": "main", "orca_command": os.path.join(self.dir, "no-orca")})
        args = ["--board", self.board_path, "--state", self.state, "--config", config, "run", "--once"]
        path = skills.skill_path(self.skills, "orchestrator")
        with open(self.board_path, "rb") as f:
            before = f.read()
        for empty in (True, False):
            if empty:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("---\nname: kanvas-orchestrator\n---\n")
            else:
                shutil.rmtree(os.path.dirname(path))
            with self.subTest(empty=empty), mock.patch.object(sys, "stderr", io.StringIO()) as err, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(flow_cli.main(args), 1)
                self.assertIn(f"kanvas-orchestrator (looked for {path})", err.getvalue())
        with open(self.board_path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(len(test_flow.git(self.repo, "worktree", "list").splitlines()), 1)


class EveryStartTests(OrchestratorCase):
    def orca(self, args):
        self.calls.append(args)
        command = " ".join(args[:2])
        if command == "terminal list":
            chat = [{"handle": "term_chat", "agentIdentity": "claude"}] if self.called("agent launch") else []
            return {"terminals": [{"handle": "term_sender"}, *chat]}
        if command == "terminal create":
            return {"terminal": {"handle": "term_sender"}}
        if command == "orchestration run-create":
            return {"runId": "run_1"}
        if command == "agent launch":
            return {"launch": {"outcome": {"handle": "term_chat"}}}
        if command == "orchestration worker-start":
            return {"dispatchId": f"ctx_{len(self.called(command))}", "state": "ready"}
        if command == "orchestration worker-show":
            return {"worker": {"state": "succeeded"}}
        return {}

    def called(self, command):
        return [args for args in self.calls if " ".join(args[:2]) == command]

    def test_t9_every_agent_but_the_orchestrator_starts_with_worker_start(self):
        self.calls = []
        for settings in self.config["roles"].values():
            settings["runner"] = "orca"
        self.put(self.ready("DV-01"), task("DV-02", "proposed", "DV", desc="An idea"))
        d = self.dispatcher({"orca": agent_runners.OrcaRunner(self.orca), "command": agent_runners.CommandRunner()},
                            host=orchestrator_host.OrcaHost(self.orca))
        d.tick()

        def work(tid, role):
            run = self.launch(d, tid, role)
            if role == "coder":
                self.commit(run["cwd"])
            with open(run["result_path"], "w", encoding="utf-8") as f:
                json.dump({"status": "ok", "summary": "Done.", "checks": {"T1": "pass", "F1": "pass"},
                           "reading": "Read."}, f)
            d.tick()

        work("DV-02", "planner")
        for role in ("coder", "reviewer", "simplifier", "retest"):
            work("DV-01", role)
        self.assertEqual(self.stage(d, "DV-01"), "ready")
        starts = self.called("orchestration worker-start")
        self.assertEqual(len(starts), 5)
        for args in starts:
            self.assertEqual(args[args.index("--run") + 1], "run_1")
            self.assertEqual(args[args.index("--from") + 1], "term_chat")
            prompt = args[args.index("--spec") + 1]
            self.assertIn("Orca worker on the model claude-haiku-5-5", prompt)
            self.assertIn("worker_done", prompt)
            self.assertNotIn("subagent running", prompt)
        [chat] = self.called("agent launch")
        self.assertEqual(chat[chat.index("--model") + 1], OPUS)
        self.assertTrue(chat[chat.index("--prompt") + 1].startswith("# Orchestrator"))


class OutcomeTests(OrchestratorCase):
    def to_simplify(self, d):
        self.launch(d, "DV-01", "coder")
        self.finish(d, "DV-01")
        self.launch(d, "DV-01", "reviewer")
        self.finish(d, "DV-01")
        self.launch(d, "DV-01", "simplifier")

    def test_t11_who_gets_a_failure_after_the_review(self):
        self.config["max_loops"] = 9
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()
        self.to_simplify(d)

        def again(loops):
            self.assertEqual((self.stage(d, "DV-01"), self.loops(d, "DV-01"), self.get("DV-01")["state"]),
                             ("simplify", loops, "review"))
            self.launch(d, "DV-01", "simplifier")
            self.assertIn("Fix this first", self.spec("DV-01").prompt)

        self.runner.states[f"fake-{len(self.runner.started)}"] = "exited"
        d.tick()
        again(1)
        self.now += 101
        d.tick()
        again(2)
        self.finish(d, "DV-01", reading="")
        again(3)
        with open(os.path.join(self.spec("DV-01").cwd, "left.txt"), "w", encoding="utf-8") as f:
            f.write("left over")
        self.finish(d, "DV-01")
        again(4)
        os.remove(os.path.join(self.spec("DV-01").cwd, "left.txt"))
        self.finish(d, "DV-01")
        self.launch(d, "DV-01", "retest")
        self.finish(d, "DV-01", "fail", summary="A test broke")
        again(5)
        self.assertIn("A test broke", self.spec("DV-01").prompt)
        self.finish(d, "DV-01", "fail", summary="The sum itself is wrong")
        self.assertEqual((self.stage(d, "DV-01"), self.get("DV-01")["state"]), ("code", "doing"))
        self.to_simplify(d)
        self.assertEqual(self.roles()[-3:], ["coder", "reviewer", "simplifier"])
        self.config["max_loops"] = 7
        self.finish(d, "DV-01", reading="")
        self.assertEqual(self.stage(d, "DV-01"), "needs_human")

    def test_t13_a_worker_is_counted_once(self):
        self.runner = ReportingRunner()
        self.config["start_grace_seconds"] = 5
        self.config["max_loops"] = 9
        self.put(self.ready("DV-01"))
        d = self.flow()
        d.tick()

        def run():
            self.launch(d, "DV-01", "coder")
            return f"fake-{len(self.runner.started)}"

        def settle(expected_loops):
            for _ in range(3):
                d.tick()
            self.assertEqual((self.stage(d, "DV-01"), self.loops(d, "DV-01")), ("code", expected_loops))

        self.runner.states[run()] = "exited"
        self.now += 6
        settle(1)
        run()
        self.now += 101
        settle(2)
        handle = run()
        self.runner.done.add(handle)
        self.runner.states[handle] = "idle"
        d.tick()
        self.assertIsNotNone(d.store.active_run("DV-01"))
        self.assertEqual(self.stage(d, "DV-01"), "code")
        self.runner.states[handle] = "running"
        d.tick()
        coder = self.spec("DV-01")
        self.runner.done.clear()
        self.commit(coder.cwd)
        self.report(coder)
        d.tick()
        self.assertEqual((self.stage(d, "DV-01"), self.runner.closed[-1] != handle), ("code", True))
        self.runner.done.add(handle)
        for _ in range(3):
            d.tick()
        self.assertEqual((self.stage(d, "DV-01"), self.runner.closed.count(handle)), ("review", 1))
        self.assertEqual(self.notes("DV-01").count("Done."), 1)
        self.launch(d, "DV-01", "reviewer")
        silent = f"fake-{len(self.runner.started)}"
        self.report(self.spec("DV-01"))
        d.tick()
        self.assertEqual(self.stage(d, "DV-01"), "review")
        self.runner.states[silent] = "idle"
        self.now += 6
        d.tick()
        self.assertEqual(self.stage(d, "DV-01"), "simplify")
        [event] = d.store.rows("SELECT * FROM events WHERE kind = 'no worker_done'")
        self.assertIn("reviewer", event["detail"])


if __name__ == "__main__":
    unittest.main()
