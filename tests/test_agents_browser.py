import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

import test_activity
import test_browser
from test_activity import AGENT, SUBAGENT, row
from test_kanvas import kanvas, task, write_board

LABELS = {"Blocked", "Waiting for you", "Working", "Done", "Idle", "Unknown"}
VIEW = "document.querySelector('#agents').innerText"
CARD = "document.querySelector('.card[data-id=\"{}\"]')"
ITEM = "document.querySelector('#agents li[data-key=\"{}\"]')"


class AgentsViewTests(unittest.TestCase):
    wait_for = test_browser.BrowserSmokeTests.wait_for
    until = test_browser.BrowserSmokeTests.until
    start_server = test_browser.BrowserSmokeTests.start_server
    start_chrome = test_browser.BrowserSmokeTests.start_chrome
    close_chrome = test_browser.BrowserSmokeTests.close_chrome
    cli = test_browser.BrowserSmokeTests.cli
    put_file = test_activity.ActivityServerTests.put_file
    install_fake_orca = test_activity.ActivityServerTests.install_fake_orca
    answer = test_activity.ActivityServerTests.answer
    mode = test_activity.ActivityServerTests.mode

    def setUp(self):
        self.chrome = test_browser.find_chrome(self)
        self.dir = tempfile.mkdtemp(prefix="kanvas-agents-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.repo = os.path.join(self.dir, "demo")
        self.git("init", "-q", self.repo)
        self.git("-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                 "commit", "-q", "--allow-empty", "-m", "first")
        self.one, self.two = self.worktree("one"), self.worktree("two")
        self.path = os.path.join(self.repo, "kanvas.json")
        flow = dict(task("DV-01", "doing"), started={"at": "2026-01-01T00:00:00Z", "by": "kanvas-flow"})
        human = dict(task("DV-02", "doing"), started={"at": "2026-01-01T00:00:00Z", "by": "human"})
        write_board(self.path, {"kanvas": 1, "title": "Test", "groups": [{"id": "DV", "name": "Development"}],
                                "tasks": [flow, human, task("DV-03", "todo")]})
        self.fake = os.path.join(self.dir, "fake")
        os.mkdir(self.fake)
        self.install_fake_orca()
        self.mode("ok")
        self.answer([])
        self.env = dict(os.environ, KANVAS_STATE_DIR=os.path.join(self.dir, "state"), PYTHONUNBUFFERED="1",
                        PATH=self.fake + os.pathsep + os.environ["PATH"])
        self.env.pop("KANVAS_BOARD", None)
        self.url = self.start_server()
        self.page = self.start_chrome()

    def git(self, *args):
        subprocess.run(["git", *args], check=True, capture_output=True)

    def worktree(self, name):
        path = os.path.join(self.dir, name)
        self.git("-C", self.repo, "worktree", "add", "-q", "-b", f"work/{name}", path)
        return path

    def rows(self, one=(), two=(), main=(), display_one="one"):
        return [row(self.repo, worktreeId="r::main", agents=list(main)),
                row(self.one, "refs/heads/work/DV-01-one", worktreeId="r::one", displayName=display_one, agents=list(one)),
                row(self.two, "refs/heads/work/DV-02-two", worktreeId="r::two", agents=list(two))]

    def agent(self, pane, state="working", **extra):
        return dict(AGENT, paneKey=pane, state=state, stateStartedAt=int(time.time() * 1000) - 65000, **extra)

    def load(self):
        self.page.send("Page.navigate", url=self.url)
        self.until("the board", "document.readyState === 'complete' && !!document.querySelector('.board-title')")

    def show(self, view):
        self.page.js(f"document.querySelector('#view-{view}').click()")

    def agents_view(self):
        self.load()
        self.show("agents")

    def rows_under(self, key):
        return (f"[...{ITEM.format(key)}?.querySelectorAll(':scope > ul > li') ?? []]"
                ".map((li) => li.dataset.key).join()")

    def test_a_new_subagent_shows_under_its_parent_within_3_s_and_leaves_when_it_ends(self):
        self.answer(self.rows(one=[self.agent("p1")]))
        self.agents_view()
        self.until("the agent", f"!!{ITEM.format('a:p1')}")
        self.page.js("window.notReloaded = true")
        time.sleep(1)

        self.answer(self.rows(one=[self.agent("p1", subagents=[SUBAGENT])]))
        self.until("the subagent under its parent", f"{self.rows_under('a:p1')} === 's:p1:sub-1'", timeout=3)
        row_text = self.page.js(f"{ITEM.format('s:p1:sub-1')}.innerText")
        self.assertIn("Working", row_text)
        self.assertIn("claude subagent", row_text)

        self.answer(self.rows(one=[self.agent("p1")]))
        self.until("the subagent to leave", f"!{ITEM.format('s:p1:sub-1')}", timeout=3)
        self.assertTrue(self.page.js("window.notReloaded"))
        self.assertEqual(self.page.logged(), [])

    def test_agents_without_a_task_show_under_not_linked(self):
        self.answer(self.rows(one=[self.agent("p1")],
                              main=[self.agent("loose", toolName="Edit"), self.agent("rested", "done", toolName="Edit")]))
        self.agents_view()
        section = "document.querySelector('#agents section[data-task=\"{}\"]')"
        self.until("both sections", f"!!{section.format('')} && !!{section.format('DV-01')}")
        self.assertIn("Not linked to a task", self.page.js(f"{section.format('')}.innerText"))
        self.assertTrue(self.page.js(f"!!{section.format('')}.querySelector('li[data-key=\"a:loose\"]')"))
        self.assertFalse(self.page.js(f"!!{section.format('')}.querySelector('li[data-key=\"a:p1\"]')"))
        text = self.page.js(f"{ITEM.format('a:loose')}.innerText")
        for part in ("Working", "1m", "claude", "Edit", "Running the tests"):
            self.assertIn(part, text)
        self.assertNotIn("Edit", self.page.js(f"{ITEM.format('a:rested')}.innerText"))
        self.page.js("document.querySelector('#agents section[data-task=\"DV-01\"] button.atask-head').click()")
        self.until("the task panel", "document.querySelector('#panel .cid')?.textContent === 'DV-01'")
        self.assertEqual(self.page.logged(), [])

    def test_a_card_shows_its_working_agents_and_the_blocked_mark(self):
        self.answer(self.rows(one=[self.agent("p1", subagents=[SUBAGENT]), self.agent("p2")], two=[self.agent("p3")]))
        self.load()
        counts = CARD + ".querySelector('.cagents')?.innerText"
        mark = CARD + ".querySelector('.cagents .cblocked')"
        self.until("the count on the card", f"{counts.format('DV-01')}?.trim() === '3'")
        self.assertEqual(self.page.js(counts.format("DV-02")).strip(), "1")
        self.assertEqual(self.page.js(CARD.format("DV-01") + ".querySelector('.cagents').title"), "3 agents working")
        self.assertFalse(self.page.js(f"!!{mark.format('DV-01')}"))
        self.assertFalse(self.page.js(f"!!{CARD.format('DV-03')}.querySelector('.cagents')"))

        self.answer(self.rows(one=[self.agent("p1", "waiting")], two=[self.agent("p3")]))
        self.until("the blocked mark", f"!!{mark.format('DV-01')}")
        self.assertFalse(self.page.js(f"!!{mark.format('DV-02')}"))
        label = self.page.js(f"{CARD.format('DV-01')}.getAttribute('aria-label')")
        self.assertIn("0 agents working, 1 blocked or waiting for you", label)

        self.show("board")
        kcard = "document.querySelector('.kcard[data-id=\"DV-01\"] .cagents .cblocked')"
        self.until("the mark in the board view", f"!!{kcard}")
        self.answer(self.rows())
        self.until("the mark to leave", "!document.querySelector('.cagents')")
        self.assertEqual(self.page.logged(), [])

    def press(self, name, code):
        for kind in ("keyDown", "keyUp"):
            self.page.send("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code)

    def test_a_card_marks_a_blocked_worker_in_a_child_worktree_without_a_task(self):
        child = row(self.worktree("fix-tests"), "refs/heads/work/fix-tests", worktreeId="r::fix",
                    parentWorktreeId="r::one", agents=[self.agent("w", "waiting")])
        self.answer(self.rows(one=[self.agent("p1")]) + [child])
        self.load()
        self.until("the blocked mark", f"!!{CARD.format('DV-01')}.querySelector('.cagents .cblocked')")
        self.assertEqual(self.page.js(CARD.format("DV-01") + ".querySelector('.cagents').title"),
                         "1 agent working, 1 blocked or waiting for you")
        self.assertEqual(self.page.logged(), [])

    def test_escape_leaves_and_closes_the_task_panel_after_the_board_view_was_shown(self):
        self.answer(self.rows(one=[self.agent("p1")]))
        self.load()
        self.show("board")
        self.until("the board", "document.querySelectorAll('#kanban .kcard').length === 3")
        self.show("agents")
        head = "document.querySelector('#agents section[data-task=\"DV-01\"] button.atask-head')"
        self.until("the task heading", f"!!{head}")
        self.page.js(f"{head}.click()")
        self.until("the task panel", "document.querySelector('#panel .cid')?.textContent === 'DV-01'")
        self.press("Enter", 13)
        self.until("the focus in the panel", "document.activeElement === document.querySelector('#panel')")
        self.press("Escape", 27)
        self.until("the focus out of the panel", "!document.querySelector('#panel').contains(document.activeElement)", timeout=3)
        self.press("Escape", 27)
        self.until("the panel to close", "document.querySelector('#panel').hidden", timeout=3)
        self.assertEqual(self.page.logged(), [])

    def test_a_message_with_html_is_shown_as_text(self):
        message = "<img src=x onerror=\"window.injected=1\"><b>bold</b>"
        self.answer(self.rows(one=[self.agent("p1", lastAssistantMessage=message, toolName="<i>tool</i>")]))
        self.agents_view()
        self.until("the message", f"{ITEM.format('a:p1')}?.querySelector('.amsg')?.textContent === {json.dumps(message)}")
        self.assertEqual(self.page.js("document.querySelectorAll('#agents img, #agents .amsg b, #agents i:not([aria-hidden])').length"), 0)
        self.assertEqual(self.page.js(f"{ITEM.format('a:p1')}.querySelector('.atool').textContent"), "<i>tool</i>")
        self.assertIsNone(self.page.js("window.injected ?? null"))
        self.assertEqual(self.page.logged(), [])

    def test_without_orca_the_view_gives_the_reason_and_graph_and_board_work(self):
        self.mode("fail")
        self.agents_view()
        self.until("the reason", f"{VIEW}.includes('orca failed with exit code 3')")
        self.assertIn("Agents are not available", self.page.js(VIEW))
        self.show("graph")
        self.until("the graph", "!document.querySelector('#graph-view').hidden && !!document.querySelector('.card[data-id=\"DV-02\"]')")
        self.assertFalse(self.page.js("!!document.querySelector('.cagents')"))
        self.cli("note", "DV-02", "Seen without Orca")
        self.page.js("location.hash = 'DV-02'")
        self.until("the note", "document.querySelector('#panel').innerText.includes('Seen without Orca')")
        self.show("board")
        self.until("the board", "document.querySelectorAll('#kanban .kcard').length === 3")
        self.assertEqual(self.page.logged(), [])

    def test_without_agents_the_view_says_so(self):
        self.answer(self.rows())
        self.agents_view()
        self.until("the empty view", f"{VIEW}.includes('No agents are running')")
        self.assertEqual(self.page.logged(), [])

    def test_at_390_px_nothing_scrolls_sideways_and_every_state_has_a_label(self):
        long = "a very long message that goes on " * 12
        states = ["blocked", "waiting", "working", "done", "something-new"]
        agents = [self.agent(f"p{i}", state, lastAssistantMessage=long, toolName="mcp__a_very_long_server__a_very_long_tool")
                  for i, state in enumerate(states)]
        agents.append(self.agent("deep", parentPaneKey="p2", subagents=[dict(SUBAGENT, state="idle")]))
        rows = self.rows(one=agents, display_one="DV-01 · Reviewer")
        rows[2].update(parentWorktreeId="r::one", displayName="two-" + "with-a-long-name-" * 6,
                       agents=[self.agent("q", parentPaneKey="deep", subagents=[SUBAGENT])])
        self.answer(rows)
        self.page.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=2, mobile=True)
        for scheme in ("light", "dark"):
            with self.subTest(scheme=scheme):
                self.page.send("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": scheme}])
                self.load()
                self.page.js("document.querySelector('#display').click()")
                self.page.js("[...document.querySelectorAll('.ctx-menu button')].find((b) => b.innerText.includes('Agents')).click()")
                self.until("the agents", f"!!{ITEM.format('a:q')}")
                self.page.js("document.querySelector('#display').click()")
                self.assertEqual(self.page.js("document.documentElement.dataset.theme"), scheme)
                self.assertEqual(self.page.js("innerWidth"), 390)
                self.assertLessEqual(self.page.js("document.scrollingElement.scrollWidth"), 390)
                self.assertTrue(self.page.js("document.querySelector('#agents').scrollWidth <= document.querySelector('#agents').clientWidth"))
                self.assertEqual(self.page.js("[...document.querySelectorAll('#agents .arow, #agents .arow > *, header.top *')]"
                                              ".filter((e) => e.getClientRects().length && e.getBoundingClientRect().right > 390.5"
                                              " && !e.closest('.arow > .amsg, .arow > .atool')).map((e) => e.className)"), [])
                labels = self.page.js("[...document.querySelectorAll('#agents .arow:not(.worktree)')]"
                                      ".map((r) => r.querySelector('.amark').innerText.trim())")
                self.assertEqual(len(labels), 11)
                self.assertEqual(set(labels), LABELS)
        self.assertEqual(self.page.logged(), [])

    def test_an_agent_of_kanvas_flow_shows_its_role_and_who_started_it(self):
        self.answer(self.rows(one=[self.agent("p1")], two=[self.agent("p2")], display_one="DV-01 · Coder"))
        self.agents_view()
        who = ITEM + "?.querySelector('.awho')?.textContent"
        by = ITEM + ".querySelector('.aby')?.textContent"
        self.until("the coder", f"{who.format('a:p1')} === 'Coder · claude'")
        self.assertEqual(self.page.js(by.format("a:p1")), "started by Kanvas Flow")
        self.assertEqual(self.page.js(who.format("a:p2")), "claude")
        self.assertFalse(self.page.js(f"!!{ITEM.format('a:p2')}.querySelector('.aby')"))

        self.answer(self.rows(one=[self.agent("p1")], two=[self.agent("p2")], display_one="DV-01 · Reviewer"))
        self.until("the reviewer", f"{who.format('a:p1')} === 'Reviewer · claude'", timeout=3)
        self.answer(self.rows(one=[self.agent("p1")], two=[self.agent("p2")]))
        self.until("no role", f"{who.format('a:p1')} === 'claude'", timeout=3)
        self.assertEqual(self.page.logged(), [])

    def test_an_exported_board_and_the_page_alone_have_no_agents_view(self):
        exported = os.path.join(self.dir, "board.html")
        subprocess.run([sys.executable, test_browser.SCRIPT, "--board", self.path, "export", exported],
                       env=self.env, check=True, capture_output=True)
        for name, ready in ((exported, "!!document.querySelector('[data-id=\"DV-01\"]')"),
                            (os.path.join(test_browser.ROOT, "kanvas.html"), "!document.querySelector('#welcome').hidden")):
            with self.subTest(page=os.path.basename(name)):
                url = "file:" + urllib.request.pathname2url(name)
                self.page.send("Page.navigate", url=url)
                self.until("the page", f"location.pathname.endsWith({json.dumps(os.path.basename(name))}) && document.readyState === 'complete' && {ready}")
                self.page.js("localStorage.setItem('kanvas:prefs', JSON.stringify({ view: 'agents' }))")
                self.page.send("Page.reload")
                time.sleep(0.5)
                self.until("the page again", f"document.readyState === 'complete' && {ready}")
                self.assertTrue(self.page.js("document.querySelector('#view-agents').hidden"))
                self.assertTrue(self.page.js("document.querySelector('#agents-view').hidden"))
        self.assertEqual(self.page.logged(), [])


if __name__ == "__main__":
    unittest.main()
