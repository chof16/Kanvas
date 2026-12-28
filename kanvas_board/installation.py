import os
import re
import shutil
import sys

from kanvas_board import release, text_files


SOURCE = "git+https://github.com/chof16/Kanvas"
UPDATE_COMMAND = f"uv tool install --force {SOURCE}"
PACKAGE_NAME = "kanvas_board"
PACKAGE = os.path.dirname(os.path.abspath(__file__))
HERE = os.path.dirname(PACKAGE)
INSTALLED = os.path.isfile(os.path.join(PACKAGE, "kanvas.html"))
SCRIPT = os.path.join(HERE, "kanvas.py")
HTML_FILE = os.path.join(PACKAGE if INSTALLED else HERE, "kanvas.html")
SKILL_FILES = ((os.path.join(PACKAGE, "SKILL.md"),) if INSTALLED
               else (os.path.join(HERE, "skill", "SKILL.md"), os.path.join(HERE, "SKILL.md")))
VERSION_FILES = ("kanvas.py", os.path.join(PACKAGE_NAME, "release.py"))


def kanvas_on_path():
    """True if the `kanvas` command is there to type after this run.

    uvx and `uv run` (which set UV) put the running environment on PATH only while it runs.
    """
    found = shutil.which("kanvas")
    if not found or not os.environ.get("UV"):
        return bool(found)
    inside = os.path.normcase(os.path.join(os.path.abspath(sys.prefix), ""))
    return not os.path.normcase(os.path.abspath(found)).startswith(inside)


def command_line(rest=""):
    """The command to type to run Kanvas the way it was started, followed by `rest`."""
    if INSTALLED:
        head = "kanvas" if kanvas_on_path() else f"uvx --from {SOURCE} kanvas"
    else:
        script = sys.argv[0] or "kanvas.py"
        head = f'python "{script}"' if " " in script else f"python {script}"
    return f"{head} {rest}" if rest else head


def project_command(rest=""):
    """What to type inside a project after `init`: the installed command, or the project's own copy."""
    head = "kanvas" if INSTALLED and kanvas_on_path() else "python .agents/skills/kanvas/kanvas.py"
    return f"{head} {rest}" if rest else head


def _version_key(version):
    """Sortable form of a release number: 0.4.0a1 < 0.4.0b1 < 0.4.0rc1 < 0.4.0 < 0.4.1."""
    m = re.fullmatch(r"(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?", version.strip())
    if not m:
        return None
    numbers = tuple(int(part) for part in m.group(1).split("."))
    numbers += (0,) * (3 - len(numbers))
    stage = ("a", "b", "rc").index(m.group(2)) if m.group(2) else 3
    return numbers, stage, int(m.group(3) or 0)


def copy_version(folder):
    for name in VERSION_FILES:
        try:
            text = text_files.read_text_file(os.path.join(folder, name))
        except (OSError, ValueError):
            continue
        if m := re.search(r'^VERSION = "([^"]+)"', text, re.M):
            return m.group(1)
    return None


def agent_copy_hint(board_path):
    """A line saying the project's agent copy differs from the installed command, or None."""
    if not INSTALLED:
        return None
    found = copy_version(os.path.join(os.path.dirname(board_path), ".agents", "skills", "kanvas"))
    theirs, ours = _version_key(found) if found else None, _version_key(release.VERSION)
    if theirs is None or ours is None or theirs == ours:
        return None
    if theirs < ours:
        return f"This project's agent copy is {found}; run `{command_line('init')}` to update it to {release.VERSION}."
    return (f"This project's agent copy is {found}, newer than your kanvas {release.VERSION}; "
            f"update it with `{UPDATE_COMMAND}`.")
