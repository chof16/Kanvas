import contextlib
import io
import json
import os
import webbrowser
import socket
import shutil
import signal
import sys
import tempfile
import threading
import unittest
from unittest import mock

from test_kanvas import SCRIPT, TempBoard, write_board
from kanvas_board import cli, errors
from kanvas_board.server import board_server, login_service, open_command, running_server
from kanvas_board.board import board_files

WITHOUT_SCREEN = {"SSH_CONNECTION": "100.64.0.9 50000 100.64.0.7 22"}

SYSTEMCTL = """#!{python}
import subprocess, sys
with open({log!r}, "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:] == ["--user", "start", "kanvas.service"]:
    server = subprocess.Popen([{python!r}, {script!r}, "serve", "--saved", "--no-open", "--port", "{port}"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True)
    with open({pid!r}, "w") as f:
        f.write(str(server.pid))
"""

TAILSCALE = """#!{python}
import json, time
time.sleep(1)
print(json.dumps({{"BackendState": "Running", "CurrentTailnet": {{"MagicDNSEnabled": False}},
                  "Self": {{"DNSName": "hub.tail1.ts.net.", "TailscaleIPs": ["127.0.0.2"]}}}}))
"""


def free_port():
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class NameTests(unittest.TestCase):
    def test_a_name_matches_exactly_first_then_by_its_start_ignoring_case(self):
        names = ["mapa", "mapa-viejo", "Kanvas", "kanvas-fork"]
        for wanted, matches in (("mapa", ["mapa"]), ("MAPA", ["mapa"]), ("mapa-", ["mapa-viejo"]),
                                ("kanvas", ["Kanvas"]), ("KANVAS-F", ["kanvas-fork"]),
                                ("ma", ["mapa", "mapa-viejo"]), ("apa", []), ("nothing", [])):
            with self.subTest(wanted=wanted):
                self.assertEqual(open_command.match_names(names, wanted), matches)

    def test_an_exact_name_wins_over_the_same_name_in_another_case(self):
        self.assertEqual(open_command.match_names(["Mapa", "mapa"], "mapa"), ["mapa"])
        self.assertEqual(open_command.match_names(["Mapa", "mapa"], "MAPA"), ["Mapa", "mapa"])


class OpenBoards(TempBoard):
    def setUp(self):
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="kanvas-open-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())
        self.mapa = self.project("mapa")
        self.old_map = self.project("mapa-viejo")
        self.home = self.folder("home")
        if board_files.find_board(self.home):
            self.skipTest("a kanvas.json above the temporary folder would be found")
        self.env = dict(WITHOUT_SCREEN, HOME=self.home, XDG_CONFIG_HOME=self.folder("config"),
                        KANVAS_STATE_DIR=self.folder("state"))

    def folder(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def project(self, name):
        path = os.path.join(self.folder(name), "kanvas.json")
        write_board(path, self.initial_board())
        return path

    def serve(self, *paths):
        server = board_server.start_server(None, "127.0.0.1", 0, quiet=True)
        for path in paths:
            server.add_board(path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, server.server_address[1]

    def open_cli(self, port, *args, cwd=None, check=True):
        return self.run_cli("open", *args, "--port", str(port), cwd=cwd or self.home, env=self.env, check=check)


class OpenTests(OpenBoards):
    def test_open_in_a_project_and_in_its_subfolder_gives_that_boards_link(self):
        server, port = self.serve(self.old_map)
        link = f"  This computer: http://127.0.0.1:{port}/mapa/\n"
        for cwd in (os.path.dirname(self.mapa), self.folder("mapa", "src", "deep")):
            with self.subTest(cwd=cwd):
                _, out, _ = self.open_cli(port, cwd=cwd)
                self.assertEqual(out.replace("\r\n", "\n"), "mapa\n" + link)
        with running_server.LOCAL.open(f"http://127.0.0.1:{port}/mapa/api/board", timeout=5) as r:
            self.assertEqual(json.load(r)["title"], "Test")
        self.assertEqual(sorted(server.boards), ["mapa", "mapa-viejo"])

    def test_open_outside_a_project_lists_the_open_boards(self):
        _, port = self.serve(self.mapa, self.old_map)
        _, out, _ = self.open_cli(port)
        for name in ("mapa", "mapa-viejo"):
            self.assertIn(f"{name}\n  This computer: http://127.0.0.1:{port}/{name}/\n", out.replace("\r\n", "\n"))
        self.assertIn(f"All boards\n  This computer: http://127.0.0.1:{port}/\n", out.replace("\r\n", "\n"))

    def test_open_outside_a_project_with_no_boards_says_so(self):
        _, port = self.serve()
        _, out, _ = self.open_cli(port)
        self.assertIn("No boards are open.", out)

    def test_open_by_name_works_from_an_unrelated_folder_and_never_creates_a_board(self):
        server, port = self.serve(self.mapa, self.old_map)
        for name, board in (("mapa", "mapa"), ("MAPA-V", "mapa-viejo")):
            with self.subTest(name=name):
                _, out, _ = self.open_cli(port, name)
                self.assertIn(f"  This computer: http://127.0.0.1:{port}/{board}/", out)
        code, out, err = self.open_cli(port, "ma", check=False)
        self.assertEqual((code, out), (1, ""))
        self.assertIn('"ma" matches more than one board:', err)
        self.assertIn(f"/mapa-viejo/", err)
        code, out, err = self.open_cli(port, "nothing", check=False)
        self.assertEqual((code, out), (1, ""))
        self.assertIn('No open board is called "nothing".', err)
        self.assertIn(f"http://127.0.0.1:{port}/mapa/", err)
        self.assertEqual(os.listdir(self.home), [])
        self.assertEqual(sorted(server.boards), ["mapa", "mapa-viejo"])

    def test_without_a_service_it_names_the_command_to_run(self):
        port = free_port()
        for args, cwd, serve in (((), os.path.dirname(self.mapa), " serve`"), ((), self.home, " serve --saved`"),
                                 (("mapa",), self.home, " serve --saved`")):
            with self.subTest(args=args, cwd=cwd):
                code, _, err = self.open_cli(port, *args, cwd=cwd, check=False)
                self.assertEqual(code, 1)
                self.assertIn("Kanvas is not running.", err)
                self.assertIn(serve, err)
                self.assertIn(" service install`", err)


@unittest.skipIf(os.name == "nt" or sys.platform == "darwin", "the systemd service")
class StoppedServiceTests(OpenBoards):
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.log = os.path.join(self.root, "systemctl.log")
        self.pid = os.path.join(self.root, "server.pid")
        self.bin = self.folder("bin")
        self.program("systemctl", SYSTEMCTL.format(python=sys.executable, script=SCRIPT, port=self.port,
                                                   log=self.log, pid=self.pid))
        self.env["PATH"] = self.bin + os.pathsep + os.environ["PATH"]
        unit = os.path.join(self.folder("config", "systemd", "user"), "kanvas.service")
        with open(unit, "w") as f:
            f.write("[Service]\n")
        self.addCleanup(self.stop)

    def program(self, name, text):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, 0o755)

    def remember(self, phone, boards=None):
        with open(os.path.join(self.env["KANVAS_STATE_DIR"], "boards.json"), "w") as f:
            json.dump({"boards": [self.mapa] if boards is None else boards, "phone": phone, "names": {}}, f)

    def stop(self):
        if os.path.isfile(self.pid):
            with open(self.pid) as f, contextlib.suppress(ProcessLookupError):
                os.kill(int(f.read()), signal.SIGTERM)

    def test_it_starts_the_installed_service_and_gives_the_link(self):
        self.remember(phone=False)
        _, out, _ = self.open_cli(self.port, "map")
        self.assertIn(f"  This computer: http://127.0.0.1:{self.port}/mapa/", out)
        self.assertNotIn("Tailscale", out)
        with open(self.log) as f:
            self.assertEqual(f.read(), "--user start kanvas.service\n")
        with running_server.LOCAL.open(f"http://127.0.0.1:{self.port}/mapa/api/board", timeout=5) as r:
            self.assertEqual(r.status, 200)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs a second loopback address")
    def test_it_waits_for_the_started_service_to_open_to_tailscale(self):
        self.program("tailscale", TAILSCALE.format(python=sys.executable))
        self.remember(phone=True)
        _, out, _ = self.open_cli(self.port, cwd=os.path.dirname(self.mapa))
        self.assertIn(f"  Tailscale:     http://127.0.0.2:{self.port}/mapa/", out)

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs a second loopback address")
    def test_it_waits_for_tailscale_when_no_board_was_remembered(self):
        self.program("tailscale", TAILSCALE.format(python=sys.executable))
        self.remember(phone=True, boards=[])
        _, out, _ = self.open_cli(self.port, cwd=os.path.dirname(self.mapa))
        self.assertIn(f"  Tailscale:     http://127.0.0.2:{self.port}/mapa/", out)

    def test_a_service_that_cannot_start_says_why(self):
        self.program("systemctl", "#!/bin/sh\necho Failed to connect to bus >&2\nexit 1\n")
        code, _, err = self.open_cli(self.port, check=False)
        self.assertEqual(code, 1)
        self.assertIn("`systemctl --user start kanvas.service` failed: Failed to connect to bus", err)


class ServiceStartTests(unittest.TestCase):
    def test_each_system_starts_its_own_service(self):
        for name, platform, last in (("nt", "win32", ["schtasks", "/Run", "/TN", "kanvas"]),
                                     ("posix", "darwin", ["launchctl", "kickstart", "gui/7/kanvas"]),
                                     ("posix", "linux", ["systemctl", "--user", "start", "kanvas.service"])):
            with self.subTest(platform=platform), \
                    mock.patch.object(login_service, "run_quiet", return_value=(0, "")) as run, \
                    mock.patch.object(login_service, "service_paths", return_value="kanvas.plist"), \
                    mock.patch.object(os, "getuid", create=True, return_value=7), \
                    mock.patch.object(sys, "platform", platform), mock.patch.object(os, "name", name):
                login_service.start_service()
                self.assertEqual(run.call_args, mock.call(last))

    def test_a_service_that_never_answers_names_the_status_command(self):
        with mock.patch.object(running_server, "find_running", return_value=None), \
                mock.patch.object(login_service, "service_installed", return_value=True), \
                mock.patch.object(login_service, "start_service"):
            with self.assertRaisesRegex(errors.KanvasError, "has not answered; .* service status`"):
                open_command.kanvas_for_open(1, None, wait=0)


class ScreenTests(OpenBoards):
    def open_here(self, port, env, platform):
        out = io.StringIO()
        os.chdir(os.path.dirname(self.mapa))
        with mock.patch.dict(os.environ, env), mock.patch.object(webbrowser, "open") as browser, \
                mock.patch.object(sys, "stdout", out):
            for variable in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_CONNECTION", "SSH_TTY", "KANVAS_BOARD"):
                if variable not in env:
                    os.environ.pop(variable, None)
            with mock.patch.object(sys, "platform", platform):
                self.assertEqual(cli.main(["open", "--port", str(port)]), 0)
        return out.getvalue(), browser.mock_calls

    @unittest.skipIf(os.name == "nt", "Windows has a screen unless the session is over SSH")
    def test_without_a_screen_it_prints_the_links_and_starts_no_browser(self):
        _, port = self.serve(self.mapa)
        url = f"http://127.0.0.1:{port}/mapa/"
        for env, platform, browsed in (({}, "linux", False),
                                       ({"DISPLAY": ":0", "SSH_CONNECTION": "a b c d"}, "linux", False),
                                       ({"SSH_TTY": "/dev/pts/1"}, "darwin", False),
                                       ({"DISPLAY": ":0"}, "linux", True),
                                       ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", True),
                                       ({}, "darwin", True)):
            with self.subTest(env=env, platform=platform):
                out, calls = self.open_here(port, env, platform)
                self.assertIn(f"This computer: {url}", out)
                self.assertEqual(calls, [mock.call(url)] if browsed else [])

    def test_tailscale_links_show_only_when_kanvas_is_open_to_tailscale(self):
        server, port = self.serve(self.mapa, self.old_map)
        _, out, _ = self.open_cli(port, "mapa")
        self.assertNotIn("Tailscale", out)
        server.phone = [f"http://hub.tail1.ts.net:{port}/", f"http://100.64.0.7:{port}/"]
        _, out, _ = self.open_cli(port, "mapa")
        self.assertIn(f"  Tailscale:     http://hub.tail1.ts.net:{port}/mapa/  or  http://100.64.0.7:{port}/mapa/", out)
        _, out, _ = self.open_cli(port)
        self.assertIn(f"  Tailscale:     http://hub.tail1.ts.net:{port}/  or  http://100.64.0.7:{port}/\n",
                      out.replace("\r\n", "\n"))
        self.assertLess(out.index("All boards"), out.index(f"http://hub.tail1.ts.net:{port}/"))


if __name__ == "__main__":
    unittest.main()
