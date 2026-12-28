import json
import os
import sys
import time
import webbrowser
from urllib.parse import quote, unquote

from kanvas_board import installation, text_files, user_state
from kanvas_board.server import login_service, running_server
from kanvas_board.commands import command_helpers
from kanvas_board.board import board_files
from kanvas_board.errors import KanvasError


def tailscale_remembered():
    try:
        return json.loads(text_files.read_text_file(user_state.state_file())).get("phone") is True
    except (OSError, ValueError, AttributeError):
        return False


def kanvas_for_open(port, board, wait=10):
    running = running_server.find_running(port)
    if running:
        return running[0], 0
    if not login_service.service_installed():
        serve = installation.command_line("serve" if board else "serve --saved")
        raise KanvasError(f"Kanvas is not running. Start it with `{serve}`, "
                          f"or have it start by itself with `{installation.command_line('service install')}`.")
    tailscale = tailscale_remembered()
    login_service.start_service()
    deadline = time.monotonic() + wait
    while not (running := running_server.find_running(port)):
        if time.monotonic() >= deadline:
            raise KanvasError(f"The Kanvas service was started but has not answered; "
                              f"`{installation.command_line('service status')}` says when it runs.")
        time.sleep(0.25)
    return running[0], deadline if tailscale else 0


def await_tailscale(url, name, deadline):
    while time.monotonic() < deadline and not running_server.tailscale_links(url, name):
        time.sleep(0.25)


def match_names(names, wanted):
    folded = wanted.casefold()
    return ([n for n in names if n == wanted]
            or [n for n in names if n.casefold() == folded]
            or [n for n in names if n.casefold().startswith(folded)])


def link_lines(local, tailscale):
    lines = [f"  This computer: {local}"]
    if tailscale:
        lines.append("  Tailscale:     " + "  or  ".join(tailscale))
    return lines


def board_lines(url, names):
    return [line for name in names
            for line in [name] + link_lines(f"{url}{quote(name)}/", running_server.tailscale_links(url, name))]


def all_boards_lines(url, names):
    if not names:
        return [f"No boards are open. Run `{installation.command_line('serve')}` in a project to open its board."]
    suffix = len(quote(names[0]) + "/")
    bases = [link[:-suffix] for link in running_server.tailscale_links(url, names[0])]
    return ["All boards"] + link_lines(url, bases) + board_lines(url, names)


def has_screen():
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    if os.name == "nt" or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def cmd_open(args):
    explicit = getattr(args, "board", None) or os.environ.get("KANVAS_BOARD")
    path = command_helpers.board_path(args) if not args.name and (explicit or board_files.find_board()) else None
    url, tailscale_deadline = kanvas_for_open(args.port, path)
    if path:
        board_url = running_server.join_running(url, path)[0]
        name = unquote(board_url[len(url):].rstrip("/"))
        await_tailscale(url, name, tailscale_deadline)
    else:
        names = [b["name"] for b in running_server.running_boards(url)]
        if names:
            await_tailscale(url, names[0], tailscale_deadline)
        if not args.name:
            print("\n".join(all_boards_lines(url, names)))
            return
        matches = match_names(names, args.name)
        if len(matches) != 1:
            problem = (f'"{args.name}" matches more than one board:' if matches
                       else f'No open board is called "{args.name}".')
            raise KanvasError("\n".join([problem] + (board_lines(url, matches) if matches else all_boards_lines(url, names))))
        name = matches[0]
        board_url = f"{url}{quote(name)}/"
    print("\n".join([name] + link_lines(board_url, running_server.tailscale_links(url, name))))
    if has_screen():
        webbrowser.open(board_url)
