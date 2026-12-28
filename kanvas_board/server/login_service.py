import json
import os
import shutil
import subprocess
import sys
import time

from kanvas_board import installation, text_files, user_state
from kanvas_board.server import running_server
from kanvas_board.errors import KanvasError


# ---------------------------------------------------------------------------
# Background service: Kanvas starts when you log in
# ---------------------------------------------------------------------------


SERVICE_NAME = "kanvas"  # systemd unit, launchd label and Windows task


def service_command():
    """The command a login service runs: this Kanvas, serving the boards open last time."""
    if installation.INSTALLED and f"{os.sep}archive-v" in sys.prefix:
        raise KanvasError("This kanvas runs from uvx's temporary cache, which a service cannot rely on. "
                          f"Install it with `{installation.UPDATE_COMMAND}`, then run `kanvas service install`.")
    args = ["serve", "--saved", "--no-open"]
    if os.name == "nt":
        windowless = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        return [windowless if os.path.isfile(windowless) else sys.executable, installation.SCRIPT] + args
    installed = shutil.which("kanvas") if installation.INSTALLED else None
    return ([installed] if installed else [sys.executable, installation.SCRIPT]) + args


def run_quiet(cmd):
    """Run a system command; return (exit code, its output)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace").strip()


def systemd_unit(cmd):
    quoted = " ".join('"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"' for a in cmd)
    return ("[Unit]\nDescription=Kanvas task boards\n\n"
            f"[Service]\nExecStart={quoted}\nEnvironment=PYTHONUNBUFFERED=1\nRestart=on-failure\nRestartSec=10\n\n"
            "[Install]\nWantedBy=default.target\n")


def launchd_plist(cmd):
    import plistlib
    log = os.path.expanduser("~/Library/Logs/Kanvas.log")
    return plistlib.dumps({"Label": SERVICE_NAME, "ProgramArguments": cmd, "RunAtLoad": True,
                           "KeepAlive": {"SuccessfulExit": False}, "StandardOutPath": log, "StandardErrorPath": log})


def windows_task(cmd):
    from xml.sax.saxutils import escape as xml
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    args = subprocess.list2cmdline(cmd[1:])
    return ('<?xml version="1.0" encoding="UTF-16"?>\n'
            '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
            "<RegistrationInfo><Description>Kanvas task boards</Description></RegistrationInfo>"
            f"<Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{xml(user)}</UserId></LogonTrigger></Triggers>"
            '<Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>'
            "<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>"
            "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><ExecutionTimeLimit>PT0S</ExecutionTimeLimit>"
            "<RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure></Settings>"
            f'<Actions Context="Author"><Exec><Command>{xml(cmd[0])}</Command><Arguments>{xml(args)}</Arguments></Exec></Actions></Task>')


def service_paths():
    if os.name == "nt":
        return None
    if sys.platform == "darwin":
        return os.path.expanduser(f"~/Library/LaunchAgents/{SERVICE_NAME}.plist")
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(config, "systemd", "user", f"{SERVICE_NAME}.service")


def service_install(tailscale, wait=10):
    cmd = service_command()
    if tailscale:
        # The service opens to phones once Tailscale is up, as it would after opening from the board.
        state = user_state.state_file()
        try:
            current = json.loads(text_files.read_text_file(state))
        except (OSError, ValueError):
            current = {}
        current = current if isinstance(current, dict) else {}
        os.makedirs(os.path.dirname(state), exist_ok=True)
        text_files.write_text_atomic(state, json.dumps(dict(current, phone=True), indent=2, ensure_ascii=False) + "\n")
    path = service_paths()
    if os.name == "nt":
        xml_path = os.path.join(os.path.dirname(user_state.state_file()), "kanvas-task.xml")
        os.makedirs(os.path.dirname(xml_path), exist_ok=True)
        with open(xml_path, "w", encoding="utf-16") as f:
            f.write(windows_task(cmd))
        stop = ["schtasks", "/End", "/TN", SERVICE_NAME]
        steps = [["schtasks", "/Create", "/TN", SERVICE_NAME, "/XML", xml_path, "/F"], ["schtasks", "/Run", "/TN", SERVICE_NAME]]
        where = "a Task Scheduler task that runs when you log in"
    elif sys.platform == "darwin":
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(launchd_plist(cmd))
        domain = f"gui/{os.getuid()}"
        stop = ["launchctl", "bootout", f"{domain}/{SERVICE_NAME}"]
        steps = [["launchctl", "bootstrap", domain, path]]
        where = path
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text_files.write_text_atomic(path, systemd_unit(cmd))
        stop = ["systemctl", "--user", "stop", f"{SERVICE_NAME}.service"]
        steps = [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", f"{SERVICE_NAME}.service"]]
        where = path
    # Once the service is stopped, a Kanvas that still answers was started with `kanvas serve`.
    # The service's own `serve --saved` then finds it and exits, and nothing restarts a clean exit.
    run_quiet(stop)
    by_hand = running_server.find_running(running_server.DEFAULT_PORT)
    for step in steps:
        code, out = run_quiet(step)
        if code:
            raise KanvasError(f"`{' '.join(step)}` failed: {out or f'exit code {code}'}")
    print(f"Kanvas now starts when you log in ({where}).")
    print("It serves the boards you open with `kanvas serve`, and remembers them across restarts.")
    if tailscale:
        print("It also opens them to your phone over Tailscale, as soon as Tailscale is connected.")
    if by_hand:
        again = "kanvas service install" + (" --tailscale" if tailscale else "")
        print(f"Kanvas already runs at {by_hand[0]}, started with `kanvas serve`; the service leaves your boards to it and stops.")
        print("Once that Kanvas stops, nothing serves them until you log in again. To hand them to the service now, "
              f"stop it (Ctrl+C in its terminal) and run `{again}` again.")
    else:
        deadline = time.monotonic() + wait
        running = running_server.find_running(running_server.DEFAULT_PORT)
        while not running and time.monotonic() < deadline:
            time.sleep(0.25)
            running = running_server.find_running(running_server.DEFAULT_PORT)
        print(f"Open {running[0]}" if running else "It has not answered yet; `kanvas service status` says when it runs.")
    if os.name != "nt" and sys.platform != "darwin":
        print(f"To start it at boot, before you log in: loginctl enable-linger {os.environ.get('USER') or '$USER'}")


def service_uninstall():
    path = service_paths()
    if os.name == "nt":
        run_quiet(["schtasks", "/End", "/TN", SERVICE_NAME])
        code, out = run_quiet(["schtasks", "/Delete", "/TN", SERVICE_NAME, "/F"])
        removed = code == 0
    elif sys.platform == "darwin":
        run_quiet(["launchctl", "bootout", f"gui/{os.getuid()}/{SERVICE_NAME}"])
        removed = os.path.exists(path)
        if removed:
            os.remove(path)
    else:
        run_quiet(["systemctl", "--user", "disable", "--now", f"{SERVICE_NAME}.service"])
        removed = os.path.exists(path)
        if removed:
            os.remove(path)
        run_quiet(["systemctl", "--user", "daemon-reload"])
    print("Kanvas no longer starts when you log in." if removed else "Kanvas was not set to start when you log in.")


def service_installed():
    if os.name == "nt":
        return run_quiet(["schtasks", "/Query", "/TN", SERVICE_NAME])[0] == 0
    return os.path.exists(service_paths())


def service_status():
    installed = service_installed()
    print("Starts when you log in: " + ("yes" if installed else "no (`kanvas service install` sets that up)"))
    running = running_server.find_running(running_server.DEFAULT_PORT)
    print(f"Running: yes, at {running[0]}" if running else "Running: no")
    try:
        state = json.loads(text_files.read_text_file(user_state.state_file()))
    except (OSError, ValueError):
        state = {}
    boards = state.get("boards") or [] if isinstance(state, dict) else []
    print(f"Remembered boards ({user_state.state_file()}):" if boards else "Remembered boards: none yet")
    for b in boards:
        print(f"  {b}")
    if boards:
        print("Close a board with `kanvas close` in its project, or `kanvas -b PATH close`.")


def cmd_service(args):
    {"install": lambda: service_install(args.tailscale), "uninstall": service_uninstall, "status": service_status}[args.action]()


def start_service():
    if os.name == "nt":
        command = ["schtasks", "/Run", "/TN", SERVICE_NAME]
    elif sys.platform == "darwin":
        domain = f"gui/{os.getuid()}"
        run_quiet(["launchctl", "bootstrap", domain, service_paths()])
        command = ["launchctl", "kickstart", f"{domain}/{SERVICE_NAME}"]
    else:
        command = ["systemctl", "--user", "start", f"{SERVICE_NAME}.service"]
    code, out = run_quiet(command)
    if code:
        raise KanvasError(f"`{' '.join(command)}` failed: {out or f'exit code {code}'}")
