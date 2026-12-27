#!/usr/bin/env python3
import io
import os
import re
import shutil
import subprocess
import sys
import tokenize
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import build_page

BANNED = tuple("--" + name for name in ("no-sandbox", "disable-setuid-sandbox", "disable-web-security"))
COMMENT_FREE = ("kanvas_flow.py", "tests/test_flow.py", "tests/stub_orca.py", "tests/stub_gh.py",
                "tests/test_lint.py", "build_page.py", "tests/test_page.py",
                "run_tests.py")
DOCUMENTATION = (".md", ".rst", ".txt")
BOARD_FILE = "kanvas.json"
PAGE = "kanvas.html"
LONGEST_PAGE_SOURCE = 800
CARD_LOOKUP = "#kanban .kcard[data-id="
CARD_LOOKUP_OWNER = "const shownCard = "
DIRECTIVE = re.compile(r"#\s*(noqa\b|type:|pylint:|pyright:|mypy:|ruff:|isort:|fmt:|pragma:)")
LICENSE = re.compile(r"SPDX-License-Identifier|Copyright|Licensed under")
INLINE_RANGE = re.compile(r"\}\.{2,3}(\{|HEAD\b)|HEAD\.{2,3}\{")


def banned_flags(text):
    return [(number, flag) for number, line in enumerate(text.splitlines(), 1) for flag in BANNED if flag in line]


def stray_card_lookups(source):
    return [number for number, line in enumerate(source.splitlines(), 1)
            if CARD_LOOKUP in line and not line.startswith(CARD_LOOKUP_OWNER)]


def comments(source):
    header, others, in_header = [], [], True
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            (header if in_header else others).append(token)
        elif token.type not in (tokenize.NL, tokenize.ENCODING):
            in_header = False
    if any(LICENSE.search(token.string) for token in header):
        header = []
    return [(token.start[0], token.string) for token in header + others
            if not (token.start == (1, 0) and token.string.startswith("#!")) and not DIRECTIVE.match(token.string)]


def inline_ranges(source):
    return [number for number, line in enumerate(source.splitlines(), 1) if INLINE_RANGE.search(line)]


def repository_files():
    command = ["git", "-C", ROOT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    try:
        listed = subprocess.run(command, capture_output=True, check=True).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError):
        raise unittest.SkipTest("not a git checkout")
    return [name for name in listed.split("\0") if name and os.path.isfile(os.path.join(ROOT, name))]


def code_files():
    return [name for name in repository_files()
            if not name.lower().endswith(DOCUMENTATION) and os.path.basename(name) != BOARD_FILE]


def read(name):
    with open(os.path.join(ROOT, name), "rb") as f:
        return f.read().decode("utf-8", "replace")


class LintCheckTests(unittest.TestCase):
    def test_36_each_banned_flag_is_caught(self):
        for flag in BANNED:
            self.assertEqual(banned_flags(f"first line\nchrome {flag}=1\n"), [(2, flag)])
        self.assertEqual(banned_flags("chrome --headless=new\nchromiumSandbox: true\n"), [])

    def test_a_card_lookup_outside_shown_card_is_caught(self):
        lookup = f'document.querySelector(`{CARD_LOOKUP}"x"]`);'
        self.assertEqual(stray_card_lookups(f"{CARD_LOOKUP_OWNER}(id) => {lookup}\n  const el = {lookup}\n"), [2])

    def test_36_new_comments_are_caught_and_allowed_ones_accepted(self):
        hash_sign = "#"
        for source, line in ((f"x = 1  {hash_sign} why\n", 1), (f"{hash_sign} about x\nx = 1\n", 1),
                             (f"x = 1\n{hash_sign}!/usr/bin/env python3\n", 2),
                             (f"def f():\n    {hash_sign} why\n    return 1\n", 2),
                             (f"x = 1\n{hash_sign} Copyright is not a header down here\n", 2)):
            self.assertEqual([number for number, _ in comments(source)], [line], source)
        for source in (f"{hash_sign}!/usr/bin/env python3\nx = 1\n",
                       f"{hash_sign} SPDX-License-Identifier: MIT\n{hash_sign} All rights reserved\nx = 1\n",
                       f"{hash_sign}!/bin/python\n\n{hash_sign} Copyright someone\nx = 1\n",
                       f"import os  {hash_sign} noqa: E402\n",
                       f"x = []  {hash_sign} type: list\n",
                       f"x = '{hash_sign} not a comment'\n"):
            self.assertEqual(comments(source), [], source)

    def test_36_inline_git_ranges_are_caught(self):
        for source in ('f"{since}..{until}"', 'f"{base}..HEAD"', 'f"{a}...{b}"', 'f"HEAD..{tip}"'):
            self.assertEqual(inline_ranges(f"x = 1\n{source}\n"), [2], source)
        for source in ('revision_range(since, until)', 'f"{text[:50]}..."', '"..".join((since, until))'):
            self.assertEqual(inline_ranges(source), [], source)


class RepositoryLintTests(unittest.TestCase):
    def test_no_code_or_workflow_weakens_the_browser(self):
        names = code_files()
        self.assertIn(".github/workflows/test.yml", names)
        self.assertIn("tests/test_lint.py", names)
        self.assertNotIn("README.md", names)
        found = [f"{name}:{number}: {flag}" for name in names for number, flag in banned_flags(read(name))]
        self.assertEqual(found, [], "never turn the browser's sandbox or web security off")

    def test_no_role_prompt_is_copied_into_the_repository(self):
        roles = ("planner", "coder", "reviewer", "simplifier")
        headings = {f"# {role.title()}" for role in roles}
        folders = {f"kanvas-{role}" for role in roles}
        copies = [name for name in repository_files()
                  if folders.intersection(name.split("/")) or name.startswith("skills/")
                  or name.endswith(".md") and headings.intersection(read(name).splitlines())]
        self.assertEqual(copies, [], "role prompts live in the global skills folder")

    def test_only_shown_card_looks_up_the_card_of_the_shown_view(self):
        found = [f"{PAGE}:{number}" for number in stray_card_lookups(read(PAGE))]
        self.assertEqual(found, [], "call shownCard(id): it knows which views have cards")

    def test_the_dispatcher_files_have_no_comments(self):
        found = [f"{name}:{number}: {comment}" for name in COMMENT_FREE for number, comment in comments(read(name))]
        self.assertEqual(found, [], "name things so the code explains itself")

    def test_the_dispatcher_builds_no_git_range_inline(self):
        found = [f"kanvas_flow.py:{number}" for number in inline_ranges(read("kanvas_flow.py"))]
        self.assertEqual(found, [], "use revision_range, which refuses an empty end: git reads it as HEAD")


class PageSourceLintTests(unittest.TestCase):
    def test_the_page_is_what_the_build_script_makes_of_its_sources(self):
        check = subprocess.run([sys.executable, os.path.join(ROOT, "build_page.py"), "--check"], capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr.decode("utf-8", "replace"))
        self.assertEqual(build_page.build(), build_page.build())

    def test_no_page_source_is_too_long(self):
        lengths = {name: len(read(f"page/{name}").splitlines()) for name in build_page.SOURCES}
        long = [f"page/{name}: {length} lines" for name, length in lengths.items() if length > LONGEST_PAGE_SOURCE]
        self.assertEqual(long, [], f"split sources longer than {LONGEST_PAGE_SOURCE} lines by subject")

    def test_each_script_source_parses_on_its_own(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        scripts = [name for name in build_page.SOURCES if name.endswith(".js")]
        self.assertTrue(scripts)
        for name in scripts:
            with self.subTest(name):
                check = subprocess.run([node, "--check", os.path.join(ROOT, "page", name)], capture_output=True)
                self.assertEqual(check.returncode, 0, check.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
