import argparse
import os
import sys

from kanvas_board import installation, release
from kanvas_board.server import login_service, open_command, running_server, serve_command
from kanvas_board.commands import canvas_import, project_setup, read_commands, snapshot_export, write_commands
from kanvas_board.board import board_files
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


EPILOG = """\
workflow:  proposed -> todo -> doing -> review -> done
  Agents propose, start, pause, finish, note and add dependencies, and may
  edit, withdraw or rewire proposals until a human approves them.
  Humans approve proposals and mark work done in the board (`serve`).
  A todo task with unfinished dependencies shows as blocked.
  An agent that needs the human's reply in the conversation runs `ask`
  first, so the board shows the task waiting for them until the next note
  that does not start with "Waiting:".
  YOLO on a task: turning it on approves it and everything it depends on;
  finishing them marks them done, and the YOLO task itself goes to review.
  A proposal linked into the chain later still needs a human's approval.
  When YOLO tasks follow one another in a chain, only the last one goes to
  review. YOLO ends once its task is in review.

examples:
  %(prog)s status
  %(prog)s start DV-02
  %(prog)s finish DV-02 -m "Implemented the parser; 14 tests pass"
  %(prog)s propose Development "Add retries" "Retry failed uploads" --deps DV-02
"""


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-b", "--board", default=argparse.SUPPRESS, metavar="PATH",
                        help=f"board file (default: nearest {board_files.BOARD_FILE})")
    common.add_argument("--as", dest="as_name", default=argparse.SUPPRESS, metavar="NAME",
                        help="name recorded on notes and proposals (default: $KANVAS_AGENT or 'agent')")

    prog = "kanvas" if installation.INSTALLED else os.path.basename(sys.argv[0]) or "kanvas.py"
    parser = argparse.ArgumentParser(
        prog=prog, parents=[common], epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Kanvas: a task board shared by humans and AI agents.",
    )
    parser.add_argument("--version", action="version", version=f"Kanvas {release.VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    def add(name, func, help_text, **kw):
        p = sub.add_parser(name, parents=[common], help=help_text, description=help_text, **kw)
        p.set_defaults(func=func)
        return p

    def text_sources(p, what):
        p.add_argument("--stdin", action="store_true", help=f"read the {what} from stdin (UTF-8)")
        p.add_argument("--file", metavar="PATH", help=f"read the {what} from a file")

    add("status", read_commands.cmd_status, "board overview (default command)")
    p = add("list", read_commands.cmd_list, "list tasks, optionally filtered by state or group")
    p.add_argument("filter", nargs="?", help="proposed, todo/ready, blocked, doing, review, done, or a group")
    p = add("show", read_commands.cmd_show, "task details, dependencies and notes")
    p.add_argument("id")
    add("ready", read_commands.cmd_ready, "tasks that can be started now")
    add("blocked", read_commands.cmd_blocked, "blocked tasks and what they wait on")
    add("check", read_commands.cmd_check, "validate the board (exit code 1 on errors)")

    p = add("start", write_commands.cmd_start, "start a ready task (todo -> doing), or take over one the human started in the board")
    p.add_argument("id")
    p.add_argument("-m", "--message", help="optional note, e.g. your plan")
    text_sources(p, "note")
    p = add("finish", write_commands.cmd_finish, "hand a task over for review (doing -> review; done when a YOLO task depends on it); "
                                  "needs a summary")
    p.add_argument("id")
    p.add_argument("-m", "--message", help="summary of what you did")
    text_sources(p, "summary")
    p = add("pause", write_commands.cmd_pause, "stop working on a task (doing -> todo)")
    p.add_argument("id")
    p.add_argument("-m", "--message", help="optional note on why")
    text_sources(p, "note")
    p = add("note", write_commands.cmd_note, "append a note to a task (keeps the description intact)")
    p.add_argument("id")
    p.add_argument("text", nargs="?")
    text_sources(p, "note")
    p = add("attach", write_commands.cmd_attach, "attach images (PNG, JPEG, GIF, WebP) to a task in a note, e.g. screenshots")
    p.add_argument("id")
    p.add_argument("images", nargs="+", metavar="IMAGE")
    p.add_argument("-m", "--message", help="optional text for the note, above the images")
    text_sources(p, "note text")
    p = add("ask", write_commands.cmd_ask, "show the human that you wait for their reply to a question in the conversation; "
                            "the next note ends the wait, unless it starts with \"Waiting:\"")
    p.add_argument("id")
    p.add_argument("text", nargs="?", help="the question, as you ask it in the conversation")
    text_sources(p, "question")
    p = add("propose", write_commands.cmd_propose, "propose a new task (a human approves it)")
    p.add_argument("group", help="group name or prefix, or - for none")
    p.add_argument("title")
    p.add_argument("desc", nargs="?")
    p.add_argument("--deps", "--depends-on", nargs="+", metavar="ID", help="tasks this one depends on")
    text_sources(p, "description")
    p = add("add-group", write_commands.cmd_add_group, "create a group of tasks")
    p.add_argument("name")
    p.add_argument("--prefix", help="task ID prefix (default: derived from the name)")
    p = add("batch", write_commands.cmd_batch, "propose many groups and tasks from JSON (stdin or --file)")
    p.add_argument("--file", metavar="PATH", help="read the JSON from a file")
    p = add("depend", write_commands.cmd_depend, "make a task depend on others: depend DV-03 DV-01 DV-02")
    p.add_argument("id")
    p.add_argument("on", nargs="+", metavar="ON")
    p = add("edit", write_commands.cmd_edit, "revise a proposal before it is approved")
    p.add_argument("id")
    p.add_argument("--title")
    p.add_argument("--group", help="group name or prefix, or - for none")
    p.add_argument("--desc", dest="new_desc", metavar="DESC", help="new description")
    p.add_argument("-m", "--message", help="optional note on why")
    text_sources(p, "description")
    p = add("withdraw", write_commands.cmd_withdraw, "delete proposals that are not approved yet")
    p.add_argument("ids", nargs="+", metavar="ID")
    p = add("undepend", write_commands.cmd_undepend, "remove dependencies from a proposal: undepend DV-03 DV-01")
    p.add_argument("id")
    p.add_argument("on", nargs="+", metavar="ON")

    p = add("serve", serve_command.cmd_serve, "open the interactive board in your browser")
    p.add_argument("--port", type=int, default=running_server.DEFAULT_PORT,
                   help=f"port to serve on (default: %(default)s), or the next free one up to 19 higher ({running_server.DEFAULT_PORT + 19} by default); "
                        "when a Kanvas already runs on any of these ports, serve opens the board there and returns")
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 for containers or remote machines")
    p.add_argument("--tailscale", action="store_true", help="also open the boards to your phone and other devices on your Tailscale network")
    p.add_argument("--saved", action="store_true", help="serve only the boards open last time, without a project of its own (for `kanvas service`)")
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p = add("open", open_command.cmd_open, "open a board in your browser and print its links, from any folder")
    p.add_argument("name", nargs="?", help="a board's name or the start of it (default: this folder's board; outside a project, list them)")
    p.add_argument("--port", type=int, default=running_server.DEFAULT_PORT,
                   help="look for Kanvas on this port and the next 19 (default: %(default)s)")
    p = add("close", running_server.cmd_close, "close this board without deleting its file; the last board stops Kanvas")
    p.add_argument("--port", type=int, default=running_server.DEFAULT_PORT,
                   help="look for Kanvas on this port and the next 19 (default: %(default)s)")
    p = add("service", login_service.cmd_service, "start Kanvas when you log in, so your boards are always open")
    p.add_argument("action", choices=["install", "uninstall", "status"])
    p.add_argument("--tailscale", action="store_true", help="also open the boards to your phone over Tailscale")
    p = add("init", project_setup.cmd_init, "set up Kanvas in a project (never overwrites files)")
    p.add_argument("dir", nargs="?", help=f"project folder (default: the folder of the nearest {board_files.BOARD_FILE}, "
                                          "else the top folder of the git repository, else this one)")
    p = add("import", canvas_import.cmd_import, "convert an Obsidian .canvas board from Kanvas 0.x")
    p.add_argument("canvas")
    p.add_argument("-o", "--output", help=f"output file (default: {board_files.BOARD_FILE} next to the canvas)")
    p.add_argument("--force", action="store_true", help="replace an existing board that has tasks")
    p = add("export", snapshot_export.cmd_export, "write a read-only HTML snapshot to share")
    p.add_argument("output", nargs="?", default="kanvas-snapshot.html")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    # argparse cannot fill an optional positional that follows an option,
    # as in `note DV-01 --as claude "text"`.
    for name in ("text", "desc"):
        if extra and getattr(args, name, False) is None and not extra[0].startswith("-"):
            setattr(args, name, extra.pop(0))
    if extra:
        parser.error("unrecognized arguments: " + " ".join(extra))
    func = getattr(args, "func", read_commands.cmd_status)
    try:
        return func(args) or 0
    except KanvasError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
