import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import test_browser  # noqa: E402
from fake_engram import FakeEngram, memory  # noqa: E402

HOSTILE = '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script>'
TITLES = "[...document.querySelectorAll('%s .mem-title')].map((e) => e.textContent)"
IN_DIALOG = TITLES % "dialog .mem-list"
IN_PANEL = TITLES % "#panel .task-memory"


def stamp(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


class MemoryBrowserTests(unittest.TestCase):
    base = test_browser.BrowserSmokeTests
    wait_for, until, start_server, start_chrome = base.wait_for, base.until, base.start_server, base.start_chrome
    close_chrome, load, open_task = base.close_chrome, base.load, base.open_task

    def setUp(self):
        self.chrome = test_browser.find_chrome(self)
        self.dir = tempfile.mkdtemp(prefix="kanvas-memory-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        os.mkdir(os.path.join(self.dir, "demo"))
        self.path = os.path.join(self.dir, "demo", "kanvas.json")
        shutil.copyfile(os.path.join(ROOT, "examples", "sample.json"), self.path)
        self.engram = FakeEngram([
            memory(1, "City search (BE-03)", "Zurich resolves. " + HOSTILE, kind="decision", created=stamp(0)),
            memory(2, "Skills are global", "One copy of each skill.", kind="config", created=stamp(1)),
            memory(3, "Longer IDs", "Only BE-030, XBE-03 and BE-3 here.", kind="bugfix", created=stamp(40)),
            memory(4, "Branch name", "Pushed tarea/be-03-city-search.", kind="discovery", created=stamp(40)),
        ])
        self.addCleanup(self.engram.stop)
        self.env = dict(os.environ, KANVAS_STATE_DIR=os.path.join(self.dir, "state"), PYTHONUNBUFFERED="1",
                        KANVAS_ENGRAM_URL=self.engram.url)
        self.env.pop("KANVAS_BOARD", None)
        self.url = self.start_server()
        self.page = self.start_chrome()

    def open_memory(self):
        self.page.js("document.querySelector('.board-title').click()")
        self.page.js("[...document.querySelectorAll('[role=menuitem]')].find((b) => b.textContent === 'Memory…').click()")

    def screen(self, width, height, touch=False):
        self.page.send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=touch)
        self.page.send("Emulation.setTouchEmulationEnabled", enabled=touch)

    def expand(self, scope, title):
        self.page.js(f"[...document.querySelectorAll('{scope} .mem-head')]"
                     f".find((b) => b.querySelector('.mem-title').textContent === {json.dumps(title)}).click()")

    def search(self, text):
        self.page.js("document.querySelector('dialog input[type=search]').focus();"
                     "document.querySelector('dialog input[type=search]').select()")
        self.page.send("Input.insertText", text=text)

    def choose_type(self, name):
        self.page.js(f"(() => {{ const s = document.querySelector('dialog select'); s.value = {json.dumps(name)};"
                     " s.dispatchEvent(new Event('change')); })()")

    def test_t6_the_view_lists_by_day_searches_filters_and_shows_full_text_as_text(self):
        self.load()
        self.open_memory()
        self.until("the recent memories", f"{IN_DIALOG}.length === 4")
        days = self.page.js("[...document.querySelectorAll('dialog .mem-list .section-head')].map((e) => e.textContent)")
        self.assertEqual((days[:2], len(days)), (["Today", "Yesterday"], 3))

        self.expand("dialog", "City search (BE-03)")
        self.until("the full text", "document.querySelector('dialog .mem-body:not([hidden])')?.innerText.includes('Zurich resolves.')")
        self.wait_for("the memory to be read by ID", lambda: ("/observations/1", {"project": "demo"}) in self.engram.requests)
        self.assertIn("<script>window.pwned=2</script>",
                      self.page.js("document.querySelector('dialog .mem-body:not([hidden])').innerText"))
        self.assertEqual(self.page.js("[window.pwned ?? null, document.querySelectorAll('dialog .mem-body :is(img, script)').length]"),
                         [None, 0])

        self.search("skill")
        self.until("the search result", f"JSON.stringify({IN_DIALOG}) === JSON.stringify(['Skills are global'])")
        self.choose_type("decision")
        self.until("no match", "document.querySelector('dialog .mem-list').innerText === 'No memory matches.'")
        self.choose_type("config")
        self.until("the result of that type", f"{IN_DIALOG}.length === 1")
        self.assertIn(("/search", {"q": "skill", "type": "config", "limit": "100", "project": "demo"}), self.engram.requests)

        self.page.js("document.querySelector('dialog input[type=search]').value = ''")
        self.choose_type("bugfix")
        self.until("the recent memories of that type", f"JSON.stringify({IN_DIALOG}) === JSON.stringify(['Longer IDs'])")
        self.assertEqual(self.page.logged(), [])

    def test_t7_a_panel_lists_the_memories_that_mention_its_whole_id(self):
        self.load()
        self.open_task("BE-03")
        self.until("the task's memories", f"{IN_PANEL}.length === 2")
        self.assertEqual(self.page.js(IN_PANEL), ["City search (BE-03)", "Branch name"])
        self.expand("#panel", "Branch name")
        self.until("the full text", "document.querySelector('#panel .mem-body:not([hidden])')?.innerText.includes('tarea/be-03-city-search')")
        self.open_task("FE-04")
        self.wait_for("the search for FE-04", lambda: any(q.get("q") == "FE-04" for _, q in self.engram.requests))
        self.assertTrue(self.page.js("document.querySelector('#panel .task-memory').hidden"))
        self.assertEqual(self.page.logged(), [])

    def test_t6_on_a_phone_the_view_opens_from_the_board_menu(self):
        self.screen(390, 844, touch=True)
        self.load()
        self.open_memory()
        self.until("the recent memories", f"{IN_DIALOG}.length === 4")
        self.assertTrue(self.page.js("document.querySelector('dialog.dlg').getBoundingClientRect().right <= innerWidth"))
        self.assertEqual(self.page.logged(), [])

    def test_the_memory_view_takes_no_width_from_the_boards_name(self):
        with open(self.path, encoding="utf-8") as f:
            board = json.load(f)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(dict(board, title="Kanvas fork"), f)
        for width, height, touch in ((1440, 900, False), (1201, 900, False), (1180, 820, True)):
            self.screen(width, height, touch)
            self.load()
            self.until(f"the layout at {width}px", f"innerWidth === {width}")
            self.assertEqual(self.page.js("matchMedia('(pointer: coarse)').matches"), touch, width)
            name, whole = self.page.js("(() => { const t = document.querySelector('.board-title .t');"
                                       " return [t.textContent, t.scrollWidth <= t.clientWidth]; })()")
            self.assertEqual((name, whole), ("Kanvas fork", True), f"the board's name is cut at {width}px")
        self.assertEqual(self.page.logged(), [])

    def test_every_item_of_a_two_row_header_has_a_css_order(self):
        self.load()
        for width in (1150, 900, 641):
            self.screen(width, 900)
            self.until(f"the layout at {width}px", f"innerWidth === {width}")
            unordered = self.page.js(
                "(() => { const items = (box) => [...box.children].flatMap("
                "(e) => getComputedStyle(e).display === 'contents' ? items(e) : [e]);"
                " return items(document.querySelector('header.top'))"
                ".filter((e) => e.getClientRects().length && getComputedStyle(e).order === '0')"
                ".map((e) => e.id || e.className); })()")
            self.assertEqual(unordered, [], f"header items without a CSS order go first at {width}px")
        self.assertEqual(self.page.logged(), [])

    def test_t8_with_engram_down_the_view_says_so_and_the_board_works(self):
        self.engram.stop()
        self.load()
        self.open_memory()
        self.until("the reason", f"document.querySelector('dialog .mem-list').innerText.includes('Engram is not running at {self.engram.url}')")
        self.page.js("document.querySelector('dialog button[value=ok]').click()")
        self.open_task("BE-03")
        self.page.js("document.querySelector('#panel .note-form textarea').focus()")
        self.page.send("Input.insertText", text="Still working")
        self.page.js(test_browser.ADD_NOTE)
        self.wait_for("the note in kanvas.json", lambda: "Still working" in test_browser.read(self.path))
        self.assertTrue(self.page.js("document.querySelector('#panel .task-memory').hidden"))
        self.assertEqual(self.page.logged(), [])


if __name__ == "__main__":
    unittest.main()
