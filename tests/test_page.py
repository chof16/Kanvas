#!/usr/bin/env python3
import codecs
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDITED_SOURCE = "page/js/model.js"


class BuildPageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name) / "repo"
        self.elsewhere = Path(folder.name) / "elsewhere"
        self.elsewhere.mkdir()
        shutil.copytree(str(ROOT / "page"), str(self.repo / "page"))
        for name in ("build_page.py", "kanvas.html"):
            shutil.copy(str(ROOT / name), str(self.repo / name))
        self.page = self.repo / "kanvas.html"
        self.original = self.page.read_bytes()

    def run_build(self, *options):
        command = [sys.executable, str(self.repo / "build_page.py"), *options]
        run = subprocess.run(command, cwd=str(self.elsewhere), capture_output=True)
        return run.returncode, run.stderr.decode("utf-8", "replace")

    def snapshot(self):
        return {path.relative_to(self.repo).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in self.repo.rglob("*") if path.is_file()}

    def assert_build_stops(self, message):
        self.page.write_bytes(b"the page as it was\n")
        before = self.snapshot()
        for options in ((), ("--check",)):
            code, errors = self.run_build(*options)
            self.assertNotEqual(code, 0)
            self.assertIn(message, errors)
            self.assertEqual(self.snapshot(), before)

    def assert_check_fails_at(self, line, source_line):
        before = self.snapshot()
        code, errors = self.run_build("--check")
        self.assertNotEqual(code, 0)
        self.assertIn(f"first at line {line} ({source_line})", errors)
        self.assertEqual(self.snapshot(), before)

    def test_a_missing_source_stops_the_build(self):
        (self.repo / EDITED_SOURCE).unlink()
        self.assert_build_stops(f"{EDITED_SOURCE} is listed in build_page.py but missing")

    def test_an_unlisted_file_stops_the_build(self):
        (self.repo / "page" / "js" / "extra.js").write_bytes(b"const extra = 1;\n")
        self.assert_build_stops("page/js/extra.js is not listed in build_page.py")

    def test_hidden_files_are_not_sources(self):
        (self.repo / "page" / "js" / ".model.js.swp").write_bytes(b"swap")
        self.assertEqual(self.run_build(), (0, ""))
        self.assertEqual(self.page.read_bytes(), self.original)

    def test_check_passes_on_a_built_page_and_writes_nothing(self):
        before = self.snapshot()
        self.assertEqual(self.run_build("--check"), (0, ""))
        self.assertEqual(self.snapshot(), before)

    def test_check_says_where_a_hand_edit_is_and_a_build_overwrites_it(self):
        self.page.write_bytes(self.original.replace(b"<title>Kanvas</title>", b"<title>Edited</title>"))
        self.assert_check_fails_at(7, "page/head.html:7")
        self.assertEqual(self.run_build(), (0, ""))
        self.assertEqual(self.page.read_bytes(), self.original)
        self.assertEqual(self.run_build("--check"), (0, ""))

    def test_check_finds_lines_added_after_the_end_of_the_page(self):
        self.page.write_bytes(self.original + b"<!-- added -->\n")
        lines = self.original.count(b"\n")
        self.assert_check_fails_at(lines + 1, "no source, past the end of the sources")

    def test_check_finds_a_source_change_that_was_not_built(self):
        source = self.repo / EDITED_SOURCE
        first_line = self.original[:self.original.index(source.read_bytes())].count(b"\n") + 1
        source.write_bytes(b"const added = 1;\n" + source.read_bytes())
        self.assert_check_fails_at(first_line, f"{EDITED_SOURCE}:1")
        self.assertEqual(self.run_build(), (0, ""))
        self.assertIn(b"const added = 1;\n", self.page.read_bytes())

    def test_a_build_from_another_folder_gives_the_same_page(self):
        for _ in range(2):
            self.page.unlink()
            self.assertEqual(self.run_build(), (0, ""))
            built = self.page.read_bytes()
            self.assertEqual(built, self.original)
        self.assertNotIn(b"\r", built)
        self.assertFalse(built.startswith(codecs.BOM_UTF8))
        self.assertTrue(built.endswith(b"\n"))
        self.assertFalse(built.endswith(b"\n\n"))
        self.assertEqual(list(self.elsewhere.iterdir()), [])

    def test_sources_saved_with_other_editor_settings_build_the_same_page(self):
        sources = [path for path in (self.repo / "page").rglob("*") if path.is_file()]
        for source in sources:
            source.write_bytes(codecs.BOM_UTF8 + source.read_bytes().replace(b"\n", b"\r\n"))
        without_final_newline = self.repo / "page" / "head.html"
        without_final_newline.write_bytes(without_final_newline.read_bytes()[:-len(b"\r\n")])
        last = self.repo / "page" / "script-close.html"
        last.write_bytes(last.read_bytes() + b"\r\n\r\n")
        self.assertEqual(self.run_build(), (0, ""))
        self.assertEqual(self.page.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
