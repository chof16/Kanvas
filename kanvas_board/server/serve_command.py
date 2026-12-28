import os
import sys
import threading
import webbrowser
from urllib.parse import quote, unquote

from kanvas_board import installation, release, user_state
from kanvas_board.server import board_server, running_server, tailnet
from kanvas_board.commands import command_helpers, project_setup
from kanvas_board.board import board_files
from kanvas_board.errors import KanvasError


def offer_board():
    """Ask the person at the terminal to set up Kanvas; return the new board's path, or None."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    target, reason = project_setup.project_folder()
    try:
        answer = input(f"No {board_files.BOARD_FILE} here. Create one in {target}? [Y/n] ")
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if answer.strip().lower() not in ("", "y", "yes"):
        return None
    print()
    path = project_setup.init_project(target, reason, next_steps=False)
    print()
    return path


def cmd_serve(args):
    if args.saved:
        path = None
    else:
        try:
            path = command_helpers.board_path(args)
        except KanvasError:
            if getattr(args, "board", None) or os.environ.get("KANVAS_BOARD"):
                raise
            path = offer_board()
            if not path:
                raise
    if not os.path.isfile(installation.HTML_FILE):
        raise KanvasError("kanvas.html is missing next to kanvas.py")
    local = args.host in ("127.0.0.1", "localhost")
    if args.tailscale and not local:
        raise KanvasError("Use --tailscale or --host, not both: --tailscale serves on this computer and on its Tailscale address.")
    # One Kanvas serves the boards of every project; a second `serve` hands its board to it and returns.
    running = running_server.find_running(args.port, args.host) if args.port and local else None
    if running and not path:
        print(f"Kanvas already runs at {running[0]}")
        return
    if running:
        url, version = running
        board_url, phone_urls = running_server.join_running(url, path)
        print(f"Kanvas board: {path}")
        if hint := installation.agent_copy_hint(path):
            print(hint)
        print(f"Opened in the Kanvas already running: {board_url}")
        if phone_urls:
            tailnet.print_phone(phone_urls)
        elif args.tailscale:
            print("That Kanvas is not open to your phone. Stop it (Ctrl+C in its terminal) and run `kanvas serve --tailscale` there.")
        if version != release.VERSION:
            print(f"That Kanvas is {version} and this command is {release.VERSION}; to switch, stop it (Ctrl+C in its terminal) and run `kanvas serve` again.")
        if not args.no_open:
            webbrowser.open(board_url)
        return
    server = board_server.start_server(path, args.host, args.port, remember=user_state.state_file() if local else None)
    if args.tailscale:
        try:
            server.open_to_phone()
        except KanvasError:
            server.server_close()
            raise
    elif server.phone_wanted:
        server.open_to_phone_soon()
    host, port = server.server_address[:2]
    base_url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
    if path:
        name = quote(server.add_board(path))
        board_url = f"{base_url}{name}/"
        print(f"Kanvas board: {path}")
        if hint := installation.agent_copy_hint(path):
            print(hint)
    else:
        name, board_url = "", base_url
    others = [b["name"] for b in server.board_list() if b["name"] != unquote(name)]
    print(f"Open {board_url}  (Ctrl+C to stop)")
    if others:
        print(f"Also open from last time: {', '.join(others)}")
    if server.phone:
        tailnet.print_phone([f"{base}{name}/" if name else base for base in server.phone])
    print("Boards of other projects open here too: run `kanvas serve` in them.")
    if not server.check_host:
        print("Warning: listening beyond localhost; anyone who can reach this port can edit the board.")
    if not args.no_open:
        threading.Timer(0.4, webbrowser.open, (board_url,)).start()
    server.record_events()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
