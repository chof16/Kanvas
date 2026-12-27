import json
import os
import shutil
import subprocess
import tempfile
import unittest

import test_activity
import test_browser
from test_browser import ROOT, find_chrome

HTML = '<img src="x" onerror="window.injected = 1"><script>window.injected = 2</script>'
CHANGES = "document.querySelector('#panel .changes')"
TEXT = f"({CHANGES}?.innerText || '')"


def button(path):
    return f"[...document.querySelectorAll('#panel button.chg-file')].find((b) => b.innerText.includes({json.dumps(path)}))"


class ChangesBrowserTests(unittest.TestCase):
    wait_for = test_browser.BrowserSmokeTests.wait_for
    until = test_browser.BrowserSmokeTests.until
    start_server = test_browser.BrowserSmokeTests.start_server
    start_chrome = test_browser.BrowserSmokeTests.start_chrome
    close_chrome = test_browser.BrowserSmokeTests.close_chrome
    load = test_browser.BrowserSmokeTests.load
    open_task = test_browser.BrowserSmokeTests.open_task
    put_file = test_activity.ActivityServerTests.put_file
    install_fake_orca = test_activity.ActivityServerTests.install_fake_orca
    answer = test_activity.ActivityServerTests.answer
    mode = test_activity.ActivityServerTests.mode

    def setUp(self):
        self.chrome = find_chrome(self)
        self.dir = tempfile.mkdtemp(prefix="kanvas-changes-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.repo = os.path.join(self.dir, "demo")
        self.work = os.path.join(self.dir, "work")
        self.fake = os.path.join(self.dir, "fake")
        os.mkdir(self.fake)
        self.env = dict(os.environ, KANVAS_STATE_DIR=os.path.join(self.dir, "state"), PYTHONUNBUFFERED="1",
                        PATH=self.fake + os.pathsep + os.environ["PATH"], GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t")
        self.env.pop("KANVAS_BOARD", None)
        self.git("init", "-q", self.repo)
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.repo)
        self.write("page.html", "<p>old</p>\n", self.repo)
        self.commit(self.repo)
        self.git("worktree", "add", "-q", "-b", "tarea/BE-03-search", self.work, cwd=self.repo)
        self.path = os.path.join(self.repo, "kanvas.json")
        shutil.copyfile(os.path.join(ROOT, "examples", "sample.json"), self.path)
        self.install_fake_orca()
        self.mode("ok")
        self.answer([{"path": self.work, "linkedPR": {
            "number": 7, "title": HTML, "state": "open", "url": "javascript:window.injected=3",
            "checksStatus": "failure", "checksSummary": {"total": 3, "passed": 2, "failed": 1}}}])
        self.url = self.start_server()
        self.page = self.start_chrome()

    def git(self, *args, cwd=None):
        subprocess.run(["git", *args], cwd=cwd or self.dir, env=self.env, check=True, capture_output=True)

    def write(self, name, text, folder=None):
        with open(os.path.join(folder or self.work, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def commit(self, folder):
        self.git("add", "page.html", cwd=folder)
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-m", "change", cwd=folder)

    def click(self, path):
        self.until(f"the button of {path}", f"!!{button(path)}")
        self.page.js(f"{button(path)}.click()")

    def shows(self, what, text, timeout=5):
        self.until(what, f"{TEXT}.includes({json.dumps(text)})", timeout)

    def test_the_panel_shows_totals_opens_diffs_as_text_and_follows_edits(self):
        self.write("page.html", HTML + "\n")
        self.load()
        self.open_task("BE-03")
        self.shows("the totals", "1 file changed, +1 −1", timeout=10)
        self.shows("the base", "tarea/BE-03-search compared with main, the default branch")
        self.shows("the pull request", "Open. Checks: 2 passed, 1 failed.")
        self.assertFalse(self.page.js(f"!!{CHANGES}.querySelector('a, img, script')"))

        self.click("page.html")
        self.shows("the diff", "+" + HTML)
        self.assertFalse(self.page.js(f"!!{CHANGES}.querySelector('a, img, script')"))
        self.assertIsNone(self.page.js("window.injected ?? null"))

        self.write("page.html", "<p>edited again</p>\n")
        self.shows("the edited diff within 5 s", "+<p>edited again</p>")
        self.write("new-file.txt", "one\ntwo\n")
        self.shows("the new file within 5 s", "new-file.txt")
        self.shows("the new totals", "2 files changed, +3 −1")
        self.assertTrue(self.page.js(f"{button('page.html')}.getAttribute('aria-expanded') === 'true'"))

        self.commit(self.work)
        self.page.js(f"{button('new-file.txt')}.focus()")
        self.write("new-file.txt", "one\ntwo\nthree\n")
        self.shows("the committed file beside the next edit", "2 files changed, +4 −1")
        self.shows("the committed file", "page.html")
        self.assertIn("new-file.txt", self.page.js("document.activeElement.innerText"))

        self.click("page.html")
        self.until("the closed diff", f"!{CHANGES}.querySelector('.chg-diff')")
        self.assertEqual(self.page.logged(), [])

    def test_a_task_without_a_worktree_or_with_a_removed_one_has_nothing_to_show(self):
        empty = "Nothing to show: no worktree belongs to this task."
        self.load()
        self.open_task("FE-04")
        self.shows("an empty section", empty, timeout=10)
        self.open_task("BE-03")
        self.shows("a clean worktree", "No changes yet.", timeout=10)
        shutil.rmtree(self.work)
        self.shows("the removed worktree", empty)
        self.assertEqual(self.page.logged(), [])

    def test_a_long_diff_fits_a_phone(self):
        self.write("page.html", "".join(f"<p>{n} " + "word " * 40 + "x" * 200 + "</p>\n" for n in range(900)))
        self.page.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=3, mobile=True)
        self.load()
        self.open_task("BE-03")
        self.click("page.html")
        self.shows("the cut notice", "Cut at 200 KB", timeout=10)
        self.assertTrue(self.page.js("(() => { const p = document.querySelector('#panel');"
                                     " return p.clientWidth === 390 && p.scrollWidth <= 390; })()"))
        self.assertGreaterEqual(self.page.js(f"{button('page.html')}.getBoundingClientRect().height"), 40)
        place = self.page.js("(() => { const p = document.querySelector('#panel'); p.scrollTop = 3000; return p.scrollTop; })()")
        self.write("new-file.txt", "one\n")
        self.shows("the new file", "new-file.txt")
        self.assertEqual(self.page.js("document.querySelector('#panel').scrollTop"), place)
        self.assertEqual(self.page.logged(), [])


if __name__ == "__main__":
    unittest.main()
