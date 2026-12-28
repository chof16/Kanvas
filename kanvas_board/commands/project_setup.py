import os
import shutil

from kanvas_board import installation, release, text_files
from kanvas_board.board import board_files
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Setup, migration and sharing
# ---------------------------------------------------------------------------


AGENTS_LINE = "Plan and track work on the Kanvas board; follow .agents/skills/kanvas/SKILL.md."


def find_git_top(start=None):
    """Return the top folder of the git repository around `start`, or None."""
    # A .git file marks worktrees and submodules.
    return next((d for d in board_files.folder_and_parents(start) if os.path.exists(os.path.join(d, ".git"))), None)


def project_folder(start=None):
    """Return the folder to set up when none is given, and the reason when it is not `start` itself.

    An existing board wins, so `init` never creates a second board above it.
    """
    here = os.path.abspath(start or os.getcwd())
    board = board_files.find_board(here)
    if board:
        found, reason = os.path.dirname(board), f"the folder of the existing {board_files.BOARD_FILE}"
    else:
        found, reason = find_git_top(here), "the top folder of this git repository"
    if not found or found == here:
        return here, None
    return found, reason


def points_to_skill(folder):
    """True if an AGENTS.md or CLAUDE.md in `folder` already sends agents to the Kanvas skill."""
    for name in os.listdir(folder):
        if name.lower() in ("agents.md", "claude.md"):
            try:
                with open(os.path.join(folder, name), "rb") as f:
                    if b".agents/skills/kanvas/SKILL.md" in f.read():
                        return True
            except OSError:
                pass
    return False


def program_files(skill_md):
    modules = sorted(os.path.join(folder, name) for folder, _, names in os.walk(installation.PACKAGE)
                     for name in names if name.endswith(".py"))
    package = [(path, os.path.relpath(path, installation.HERE)) for path in modules]
    return package + [(installation.HTML_FILE, "kanvas.html"), (installation.SCRIPT, "kanvas.py"), (skill_md, "SKILL.md")]


def cmd_init(args):
    if args.dir is None:
        init_project(*project_folder())
    else:
        init_project(os.path.abspath(args.dir))


def init_project(target, reason=None, next_steps=True):
    """Set up Kanvas in `target`, print what was done, and return the board's path."""
    if not os.path.isdir(target):
        raise KanvasError(f"Directory does not exist: {target}")
    skill_md = next(filter(os.path.isfile, installation.SKILL_FILES), None)
    if not skill_md or not os.path.isfile(installation.HTML_FILE):
        raise KanvasError("kanvas.html and SKILL.md must sit next to kanvas.py (or in skill/)")

    # The skill folders go first: agent sandboxes such as Codex's keep .agents/ read-only,
    # and a refused write should leave the project as it was.
    report = []
    skill_dir = os.path.join(target, ".agents", "skills", "kanvas")
    # Claude Code reads skills only from .claude/skills; the other agents read .agents/skills.
    # Older versions also copied the skill into .cursor and .gemini, and those copies stay current.
    mirrors = [".claude"] + [
        d for d in (".cursor", ".gemini") if os.path.isfile(os.path.join(target, d, "skills", "kanvas", "SKILL.md"))
    ]
    try:
        os.makedirs(os.path.join(skill_dir, installation.PACKAGE_NAME), exist_ok=True)
        for src, name in program_files(skill_md):
            dst = os.path.join(skill_dir, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if not (os.path.exists(dst) and os.path.samefile(src, dst)):
                shutil.copyfile(src, dst)
        report.append(f"installed .agents/skills/kanvas/ (kanvas.py, {installation.PACKAGE_NAME}/, "
                      "kanvas.html, SKILL.md)")
        for base in mirrors:
            dst_dir = os.path.join(target, base, "skills", "kanvas")
            os.makedirs(dst_dir, exist_ok=True)
            shutil.copyfile(skill_md, os.path.join(dst_dir, "SKILL.md"))
            report.append(f"installed {base}/skills/kanvas/SKILL.md")
    except OSError as e:
        raise KanvasError(
            f"Could not write {os.path.relpath(e.filename or skill_dir, target)}: {e.strerror or e}. "
            "Agent sandboxes often keep .agents/ read-only; run "
            f"`{installation.command_line('init')}` outside the sandbox, or ask the user to run it."
        ) from None

    board_file = os.path.join(target, board_files.BOARD_FILE)
    if os.path.exists(board_file):
        report.insert(0, f"kept      {board_files.BOARD_FILE}")
    else:
        text_files.write_text_atomic(board_file, board_files.dumps(board_files.new_board(os.path.basename(target))))
        report.insert(0, f"created   {board_files.BOARD_FILE}")

    if not any(f.lower() == "agents.md" for f in os.listdir(target)):
        with open(os.path.join(target, "AGENTS.md"), "x", encoding="utf-8", newline="\n") as f:
            f.write(f"# Agent instructions\n\n{AGENTS_LINE}\n")
        report.append("created   AGENTS.md")

    print(f"Kanvas {release.VERSION} in {target}" + (f", {reason}" if reason else "") + "\n")
    for line in report:
        print(f"  {line}")
    legacy = sorted(f for f in os.listdir(target) if f.endswith(".canvas"))
    if legacy and not board_files.load_board(board_file)["tasks"]:
        migrate = installation.project_command(f'import "{legacy[0]}"')
        print(f"\nFound {', '.join(legacy)}. Migrate a Kanvas 0.x Obsidian board with:")
        print(f"  {migrate}")
    if next_steps:
        print("\nOpen the board:")
        print(f"  {installation.project_command('serve')}")
    if not points_to_skill(target):
        print("\nSo agents know about the board in every session, add this line to AGENTS.md or CLAUDE.md:")
        print(f"  {AGENTS_LINE}")
    print("\nNo existing file was modified.")
    return board_file
