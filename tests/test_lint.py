#!/usr/bin/env python3
import io
import os
import re
import subprocess
import tokenize
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BANNED = tuple("--" + name for name in ("no-sandbox", "disable-setuid-sandbox", "disable-web-security"))
COMMENT_FREE = ("kanvas_flow.py", "tests/test_flow.py", "tests/stub_orca.py", "tests/stub_gh.py",
                "tests/test_lint.py")
DOCUMENTATION = (".md", ".rst", ".txt")
BOARD_FILE = "kanvas.json"
PAGE = "kanvas.html"
CARD_LOOKUP = "#kanban .kcard[data-id="
CARD_LOOKUP_OWNER = "const shownCard = "
DIRECTIVE = re.compile(r"#\s*(noqa\b|type:|pylint:|pyright:|mypy:|ruff:|isort:|fmt:|pragma:)")
LICENSE = re.compile(r"SPDX-License-Identifier|Copyright|Licensed under")
INLINE_RANGE = re.compile(r"\}\.{2,3}(\{|HEAD\b)|HEAD\.{2,3}\{")
PUBLISHED_NAME = r"kanvas[-_.]board"
FETCHING_COMMAND = re.compile(
    r"\b(?:uvx|uv tool (?:install|upgrade|run)|pipx (?:install|upgrade|run)|pip3? install)\b(?=([^`;|&]*))")
PUBLISHED_REQUIREMENT = re.compile(rf"[\"'(]*{PUBLISHED_NAME}(?![\w/-]|\.\w)", re.IGNORECASE)
PUBLISHED_PAGE = re.compile(rf"pypi(?:\.python)?\.org/(?:project|p|pypi|simple)/{PUBLISHED_NAME}", re.IGNORECASE)
ORIGINAL_PROJECT = "XMihura" + "/Kanvas"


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


def asks_for_the_published_package(arguments):
    words = arguments.replace("--from=", "--from ").split()
    if "--from" in words:
        words = words[:words.index("--from") + 2]
    return any(PUBLISHED_REQUIREMENT.match(word) and words[at + 1:at + 2] != ["@"]
               for at, word in enumerate(words))


def published_package_uses(text):
    return [number for number, line in enumerate(text.splitlines(), 1)
            if PUBLISHED_PAGE.search(line)
            or any(asks_for_the_published_package(command.group(1)) for command in FETCHING_COMMAND.finditer(line))]


def original_project_mentions(text):
    return [number for number, line in enumerate(text.splitlines(), 1) if ORIGINAL_PROJECT.lower() in line.lower()]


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


    def test_each_way_to_get_the_published_package_is_caught(self):
        name = "kanvas-" + "board"
        for source in (f"uv tool install {name}", f"uv tool install --force {name}", f"uv tool upgrade {name}",
                       f"uv tool install --python 3.8 {name}==0.5.0", f"uv tool run {name} init",
                       f"uvx {name}", f"uvx {name} init", f"uvx {name}@latest serve", f"uvx --from {name} kanvas",
                       f"uvx --from={name} kanvas", f"pipx install {name}", f"pipx upgrade {name}",
                       f"pipx run {name}", f"pip install {name}", f"pip3 install -U '{name}>=0.5'",
                       f"python -m pip install {name}.", f"uv pip install {name.replace('-', '_')}",
                       f"run `uvx {name} init` to update it", f'head = "uvx {name}"',
                       f"<code>uvx {name}</code>", f"https://pypi.org/project/{name}/", f"https://pypi.org/p/{name}"):
            self.assertEqual(published_package_uses(f"first line\n{source}\n"), [2], source)
        address = "git+https://github.com/chof16/Kanvas"
        for source in (f"uv tool install --force {address}", f"uvx --from {address} kanvas init",
                       f"uvx --from {address} {name} --version", f"pipx install --force {address}",
                       f'pip install "{name} @ {address}"', "uv tool install --force dist/*.whl",
                       f"pip install dist/{name.replace('-', '_')}-0.5.0-py3-none-any.whl",
                       f"the `{name}` package, which `uvx` runs", f"{name} --version", f'{name} = "kanvas_board:main"',
                       f"uv tool uninstall {name}"):
            self.assertEqual(published_package_uses(source), [], source)

    def test_a_mention_of_the_original_project_is_caught(self):
        for source in (f"https://github.com/{ORIGINAL_PROJECT}", f"git@github.com:{ORIGINAL_PROJECT}.git",
                       f"https://raw.githubusercontent.com/{ORIGINAL_PROJECT.lower()}/main/img/"):
            self.assertEqual(original_project_mentions(f"first line\n{source}\n"), [2], source)
        self.assertEqual(original_project_mentions("https://github.com/chof16/Kanvas\n"), [])


class RepositoryLintTests(unittest.TestCase):
    def test_no_code_or_workflow_weakens_the_browser(self):
        names = code_files()
        self.assertIn(".github/workflows/test.yml", names)
        self.assertIn("tests/test_lint.py", names)
        self.assertNotIn("README.md", names)
        found = [f"{name}:{number}: {flag}" for name in names for number, flag in banned_flags(read(name))]
        self.assertEqual(found, [], "never turn the browser's sandbox or web security off")

    def test_nobody_is_told_to_get_the_published_package(self):
        found = [f"{name}:{number}" for name in repository_files() for number in published_package_uses(read(name))]
        self.assertEqual(found, [], "people get Kanvas from this repository, not from the published package")

    def test_the_original_project_is_credited_once_and_never_a_destination(self):
        found = [(name, number) for name in repository_files() for number in original_project_mentions(read(name))]
        self.assertEqual([name for name, _ in found], ["README.md"], f"one credit line, nothing else: {found}")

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


if __name__ == "__main__":
    unittest.main()
