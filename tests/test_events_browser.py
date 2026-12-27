import time
import unittest

import test_agents_browser
import test_browser
from test_activity import SUBAGENT

TOASTS = "window.toasts.filter((t) => t.includes({!r}))"
ROWS = "[...document.querySelectorAll('{} .aev')].map((li) => li.innerText.replace(/\\s+/g, ' '))"
TIMELINE = ROWS.format("#agents")
PANEL = ROWS.format("#panel")


class AgentEventsBrowserTests(unittest.TestCase):
    wait_for = test_browser.BrowserSmokeTests.wait_for
    until = test_browser.BrowserSmokeTests.until
    start_server = test_browser.BrowserSmokeTests.start_server
    start_chrome = test_browser.BrowserSmokeTests.start_chrome
    close_chrome = test_browser.BrowserSmokeTests.close_chrome
    view = test_agents_browser.AgentsViewTests
    setUp = view.setUp
    git = view.git
    worktree = view.worktree
    rows = view.rows
    agent = view.agent
    load = view.load
    show = view.show
    put_file = view.put_file
    install_fake_orca = view.install_fake_orca
    answer = view.answer
    mode = view.mode
    del view

    def watch_timeline(self):
        self.load()
        self.show("agents")
        self.until("the timeline", "!!document.querySelector('#agents .alog h2')")
        self.page.js("window.toasts = []; new MutationObserver((changes) => changes.forEach((c) => c.addedNodes.forEach("
                     "(n) => window.toasts.push(n.innerText.replace(/\\s+/g, ' '))))).observe(document.querySelector('#toasts'), "
                     "{ childList: true })")

    def test_a_top_level_start_shows_a_toast_and_ten_subagents_show_none_and_reach_the_timeline(self):
        self.answer(self.rows())
        self.watch_timeline()
        self.answer(self.rows(one=[self.agent("p1")]))
        self.until("the toast", "window.toasts.length === 1")
        self.assertIn("claude started on DV-01", self.page.js("window.toasts[0]"))
        subagents = [dict(SUBAGENT, id=f"sub-{i}") for i in range(10)]
        self.answer(self.rows(one=[self.agent("p1", subagents=subagents)]))
        self.until("the ten in the timeline", f"{TIMELINE}.filter((t) => t.includes('claude created claude subagent')).length === 10")
        time.sleep(1)
        self.assertEqual(self.page.js("window.toasts.length"), 1)
        self.assertEqual(self.page.js(f"{TIMELINE}.length"), 11)
        self.assertEqual(self.page.logged(), [])

    def test_a_tasks_panel_shows_only_its_own_events(self):
        self.answer(self.rows(one=[self.agent("p1")], two=[self.agent("p2", agentType="codex")]))
        self.load()
        self.page.js("location.hash = 'DV-01'")
        self.until("the events of DV-01", f"{PANEL}.length === 1")
        self.assertIn("claude started", self.page.js(PANEL)[0])
        self.assertNotIn("codex", self.page.js("document.querySelector('#panel .alog').innerText"))
        self.page.js("location.hash = 'DV-02'")
        self.until("the events of DV-02", f"{PANEL}.some((t) => t.includes('codex started'))")
        self.assertEqual(len(self.page.js(PANEL)), 1)
        self.answer(self.rows(one=[self.agent("p1")], two=[self.agent("p2", "done", agentType="codex")]))
        self.until("the end in the open panel", f"{PANEL}.length === 2 && {PANEL}[0].includes('codex finished')")
        self.page.js("location.hash = 'DV-03'")
        self.until("no timeline for a task without events", "document.querySelector('#panel .alog')?.hidden === true")
        self.assertEqual(self.page.logged(), [])

    def test_blocked_and_disappeared_agents_show_toasts_also_when_they_are_subagents(self):
        self.answer(self.rows())
        self.watch_timeline()
        self.answer(self.rows(one=[self.agent("p1", subagents=[SUBAGENT])]))
        self.until("the start", "window.toasts.length === 1")
        self.answer(self.rows(one=[self.agent("p1", subagents=[dict(SUBAGENT, state="waiting")])]))
        self.until("the blocked subagent", f"{TOASTS.format('claude subagent is waiting for you')}.length === 1")
        self.answer(self.rows())
        self.until("the disappearances", f"{TOASTS.format('disappeared without finishing')}.length === 2")
        self.assertEqual(self.page.logged(), [])

    def test_a_reopened_page_shows_what_happened_meanwhile_without_toasts(self):
        self.answer(self.rows(one=[self.agent("p1")]))
        self.watch_timeline()
        self.until("the start", f"{TIMELINE}.length === 1")
        self.page.send("Page.navigate", url="about:blank")
        time.sleep(1)
        self.answer(self.rows(one=[self.agent("p1", "done")]))
        time.sleep(7)
        self.watch_timeline()
        self.until("both events", f"{TIMELINE}.length === 2")
        newest, oldest = self.page.js(TIMELINE)
        self.assertIn("claude finished", newest)
        self.assertIn("claude started", oldest)
        time.sleep(1)
        self.assertEqual(self.page.js("window.toasts"), [])
        self.assertEqual(self.page.logged(), [])

    def test_the_timeline_fits_a_390_px_screen_and_stays_when_orca_fails(self):
        self.answer(self.rows(one=[self.agent("p1", agentType="a-very-long-agent-type-" * 6)],
                              display_one="DV-01-with-a-very-long-worktree-name-" * 4))
        self.page.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=2, mobile=True)
        self.load()
        self.page.js("document.querySelector('#display').click()")
        self.page.js("[...document.querySelectorAll('.ctx-menu button')].find((b) => b.innerText.includes('Agents')).click()")
        self.until("the event", f"{TIMELINE}.length === 1")
        self.mode("fail")
        self.until("the reason", "document.querySelector('#agents').innerText.includes('Agents are not available')")
        self.assertEqual(self.page.js(f"{TIMELINE}.length"), 1)
        self.assertLessEqual(self.page.js("document.scrollingElement.scrollWidth"), 390)
        self.assertTrue(self.page.js("document.querySelector('#agents').scrollWidth <= document.querySelector('#agents').clientWidth"))
        self.assertEqual(self.page.logged(), [])


if __name__ == "__main__":
    unittest.main()
