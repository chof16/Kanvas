#!/usr/bin/env python3
import ast
import glob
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

import build_page  # noqa: E402
from kanvas_dispatch.steps import stages  # noqa: E402

BANNED = tuple("--" + name for name in ("no-sandbox", "disable-setuid-sandbox", "disable-web-security"))
COMMENT_FREE_FILES = ("tests/test_flow.py", "tests/stub_orca.py", "tests/stub_gh.py", "tests/test_lint.py",
                      "tests/test_modules.py", "tests/test_page.py", "tests/test_orchestrator.py",
                      "build_page.py", "run_tests.py")
PACKAGES = ("kanvas_board", "kanvas_dispatch")
MODULE_LINES = 800
DOCUMENTATION = (".md", ".rst", ".txt")
BOARD_FILE = "kanvas.json"
PAGE = "kanvas.html"
LONGEST_PAGE_SOURCE = 800
CARD_LOOKUP = "#kanban .kcard[data-id="
CARD_LOOKUP_OWNER = "const shownCard = "
DIRECTIVE = re.compile(r"#\s*(noqa\b|type:|pylint:|pyright:|mypy:|ruff:|isort:|fmt:|pragma:)")
LICENSE = re.compile(r"SPDX-License-Identifier|Copyright|Licensed under")
AGENT_PROGRAMS = ("claude", "codex")
ORCHESTRATOR_START = ("kanvas_dispatch/adapters/orchestrator_host.py", "start_orchestrator")
SENDER_COMMANDS = ("run-create", "send", "worker-start")
INLINE_RANGE = re.compile(r"\}\.{2,3}(\{|HEAD\b)|HEAD\.{2,3}\{")
PUBLISHED_NAME = r"kanvas[-_.]board"
FETCHING_COMMAND = re.compile(
    r"\b(?:uvx|uv tool (?:install|upgrade|run)|pipx (?:install|upgrade|run)|pip3? install)\b(?=([^`;|&]*))")
PUBLISHED_REQUIREMENT = re.compile(rf"[\"'(]*{PUBLISHED_NAME}(?![\w/-]|\.\w)", re.IGNORECASE)
PUBLISHED_PAGE = re.compile(rf"pypi(?:\.python)?\.org/(?:project|p|pypi|simple)/{PUBLISHED_NAME}", re.IGNORECASE)
ORIGINAL_PROJECT = "XMihura" + "/Kanvas"


def unclassified_stages(source, known):
    moves = [node for node in ast.walk(ast.parse(source))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "move"
             and len(node.args) > 1]
    return sorted({item.value for node in moves for item in ast.walk(node.args[1])
                   if isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value != "worktree"
                   and item.value not in known})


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


def is_abspath_call(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "abspath"


def files_compared_by_path(source):
    return [node.lineno for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.Eq, ast.NotEq))
            and is_abspath_call(node.left) and is_abspath_call(node.comparators[0])]


def starts_an_agent(words):
    command = words[:2]
    if command == ["orchestration", "worker-start"]:
        return False
    return (command in (["agent", "launch"], ["orchestration", "dispatch"], ["automations", "create"])
            or "--agent" in words or command == ["terminal", "create"] and "--command" in words
            or command == ["terminal", "send"] or words[:1] != [] and words[0] in AGENT_PROGRAMS)


def unnamed_senders(source):
    lists = [[item.value for item in node.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)]
             for node in ast.walk(ast.parse(source)) if isinstance(node, (ast.List, ast.Tuple))]
    return [words[1] for words in lists
            if words[:1] == ["orchestration"] and words[1:2] != [] and words[1] in SENDER_COMMANDS
            and "--from" not in words]


def agent_starts(source, allowed=""):
    tree = ast.parse(source)
    permitted = {id(inner) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == allowed
                 for inner in ast.walk(node)}
    return [node.lineno for node in ast.walk(tree)
            if isinstance(node, (ast.List, ast.Tuple)) and id(node) not in permitted
            and starts_an_agent([item.value for item in node.elts
                                 if isinstance(item, ast.Constant) and isinstance(item.value, str)])]


def found_agent_starts(names, source_of):
    owner, function = ORCHESTRATOR_START
    return [f"{name}:{number}" for name in names
            for number in agent_starts(source_of(name), function if name == owner else "")]


def package_modules(packages=PACKAGES):
    return sorted(os.path.relpath(path, ROOT).replace(os.sep, "/") for package in packages
                  for path in glob.glob(os.path.join(ROOT, package, "**", "*.py"), recursive=True))


def dispatcher_files():
    return ["kanvas_flow.py"] + package_modules(("kanvas_dispatch",))


def found_comments(names, source_of):
    return [f"{name}:{number}: {comment}" for name in names for number, comment in comments(source_of(name))]


def found_ranges(names, source_of):
    return [f"{name}:{number}" for name in names for number in inline_ranges(source_of(name))]


def long_modules(names, source_of):
    return [name for name in names if len(source_of(name).splitlines()) > MODULE_LINES]


def exception_classes(sources):
    classes = {(name, node.name): [base.id for base in node.bases if isinstance(base, ast.Name)]
               for name, source in sources.items() for node in ast.parse(source).body
               if isinstance(node, ast.ClassDef)}
    known = {"Exception"}
    while True:
        found = {cls for (_, cls), bases in classes.items() if known.intersection(bases)} - known
        if not found:
            return {f"{name[:-3].replace('/', '.')}.{cls}" for name, cls in classes if cls in known}
        known |= found


def names_imported_from_siblings(source, modules, exceptions):
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:
            found.append((node.lineno, "." * node.level + (node.module or "")))
        elif node.module.split(".")[0] in PACKAGES:
            for alias in node.names:
                target = f"{node.module}.{alias.name}"
                if target not in modules and target not in exceptions:
                    found.append((node.lineno, target))
    return found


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


    def test_files_compared_by_path_are_caught(self):
        for operator in ("==", "!="):
            source = f"x = 1\nif os.path.abspath(a) {operator} os.path.abspath(b):\n    pass\n"
            self.assertEqual(files_compared_by_path(source), [2], source)
        for source in ("os.path.samefile(a, b)", "found == os.path.abspath(a)"):
            self.assertEqual(files_compared_by_path(source), [], source)

    def test_t10_an_agent_started_any_other_way_is_caught(self):
        for planted in ('["agent", "launch", "--agent", name]', '["terminal", "create", "--command", "claude"]',
                        '["worktree", "create", "--name", x, "--agent", "claude"]', '["claude", "-p", prompt]',
                        '["terminal", "send", "--text", x]', '("orchestration", "dispatch", "--task", x)'):
            source = f"def start_orchestrator(call):\n    call({planted})\n"
            self.assertEqual(agent_starts(source), [2], planted)
            self.assertEqual(agent_starts(source, "start_orchestrator"), [], planted)
            self.assertEqual(found_agent_starts(["kanvas_dispatch/steps/launching.py"], lambda name: source),
                             ["kanvas_dispatch/steps/launching.py:2"], planted)
        for fine in ('["orchestration", "worker-start", "--agent", a]', '["terminal", "create", "--title", t]',
                     '["worktree", "create", "--repo", r]', '["agent", "list", "--worktree", w]'):
            self.assertEqual(agent_starts(f"call({fine})\n"), [], fine)

    def test_a_stage_nothing_reports_is_caught(self):
        planted = 'self.move(tid, "parked")\nself.move(tid, "code" if row["worktree"] else "lost")\n'
        self.assertEqual(unclassified_stages(planted, ("code",)), ["lost", "parked"])

    def test_a_module_that_is_too_long_is_caught(self):
        sources = {"short.py": "x = 1\n" * MODULE_LINES, "long.py": "x = 1\n" * (MODULE_LINES + 1)}
        self.assertEqual(long_modules(sources, sources.get), ["long.py"])

    def test_a_name_imported_from_a_sibling_is_caught(self):
        sources = {"kanvas_board/errors.py": "class KanvasError(Exception):\n    pass\n",
                   "kanvas_board/text_files.py": "class Refused(KanvasError):\n    pass\ndef read():\n    pass\n"}
        exceptions = exception_classes(sources)
        modules = {"kanvas_board.errors", "kanvas_board.text_files"}
        allowed = ("from kanvas_board import errors, text_files\nfrom kanvas_board.errors import KanvasError\n"
                   "from kanvas_board.text_files import Refused\nfrom os import path\n")
        self.assertEqual(names_imported_from_siblings(allowed, modules, exceptions), [])
        for bad in ("from kanvas_board.text_files import read", "from kanvas_board import read",
                    "from . import text_files", "from kanvas_board.text_files import *"):
            self.assertEqual([line for line, _ in names_imported_from_siblings(bad, modules, exceptions)], [1], bad)

    def test_the_dispatcher_rules_cover_every_dispatcher_module(self):
        names = dispatcher_files()
        for name in ("kanvas_flow.py", "kanvas_dispatch/dispatcher.py", "kanvas_dispatch/adapters/pull_requests.py"):
            self.assertIn(name, names)
            bad = {name: f'x = f"{{a}}..{{b}}"  {"#"} why\n'}
            self.assertEqual(len(found_comments(names, lambda n: bad.get(n, ""))), 1)
            self.assertEqual(found_ranges(names, lambda n: bad.get(n, "")), [f"{name}:1"])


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
        roles = ("planner", "coder", "reviewer", "simplifier", "orchestrator")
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
        found = found_comments(dispatcher_files() + list(COMMENT_FREE_FILES), read)
        self.assertEqual(found, [], "name things so the code explains itself")

    def test_the_dispatcher_builds_no_git_range_inline(self):
        found = found_ranges(dispatcher_files(), read)
        self.assertEqual(found, [], "use revision_range, which refuses an empty end: git reads it as HEAD")

    def test_t10_only_worker_start_and_the_one_orchestrator_start_start_agents(self):
        found = found_agent_starts(dispatcher_files(), read)
        self.assertEqual(found, [], "start agents with orchestration worker-start, through OrcaRunner")
        owner, function = ORCHESTRATOR_START
        self.assertEqual(len(agent_starts(read(owner))), 1)
        self.assertIn(f"def {function}(", read(owner))

    def test_an_orchestration_call_names_its_sender(self):
        planted = 'call(["orchestration", "worker-start", "--run", run])\ncall(["orchestration", "send", "--from", x])'
        self.assertEqual(unnamed_senders(planted), ["worker-start"])
        found = [f"{name}: {command}" for name in dispatcher_files() for command in unnamed_senders(read(name))]
        self.assertEqual(found, [], "pass --from: not every Orca CLI reads the caller's terminal from the environment")

    def test_every_stage_is_active_queued_or_reported_to_the_orchestrator(self):
        known = ("queued", *stages.ACTIVE, *stages.STOPPED)
        found = [f"{name}: {stage}" for name in dispatcher_files()
                 for stage in unclassified_stages(read(name), known)]
        self.assertEqual(found, [], "add it to stages.STOPPED, so that what waits for the task hears of it")

    def test_no_module_compares_files_by_path(self):
        found = [f"{name}:{number}" for name in package_modules() for number in files_compared_by_path(read(name))]
        self.assertEqual(found, [], "use os.path.samefile: through a link, one file has two absolute paths")

    def test_no_module_is_too_long(self):
        self.assertEqual(long_modules(package_modules(), read), [], f"split modules over {MODULE_LINES} lines")

    def test_modules_import_their_siblings_as_modules(self):
        sources = {name: read(name) for name in package_modules()}
        modules = {name[:-3].replace("/", ".") for name in sources}
        exceptions = exception_classes(sources)
        found = [f"{name}:{number}: {target}" for name, source in sources.items()
                 for number, target in names_imported_from_siblings(source, modules, exceptions)]
        self.assertEqual(found, [], "import the module: a test's patch does not reach a name imported from it")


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
