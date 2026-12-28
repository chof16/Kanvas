import ast
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kanvas_board import installation, release  # noqa: E402
from kanvas_dispatch import agent_runners  # noqa: E402

PACKAGES = ("kanvas_board", "kanvas_dispatch")
SCRIPT = os.path.join(ROOT, "kanvas.py")
OLD_COPY = 'VERSION = "0.4.0"\nprint("old copy")\n'
PLATFORMS = (("posix", "linux"), ("posix", "darwin"), ("nt", "win32"))
SERVICE_PROBE = """
import json, os, shutil, sys
sys.path.insert(0, sys.argv[1])
from kanvas_board import login_service
shutil.which = lambda name: sys.argv[4] or None
os.name, sys.platform = sys.argv[2], sys.argv[3]
print(json.dumps(login_service.service_command()))
"""


def module_files():
    return {f"{package}.{os.path.basename(path)[:-3]}".replace(".__init__", ""): path
            for package in PACKAGES for path in glob.glob(os.path.join(ROOT, package, "*.py"))}


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def imported_modules(path, known):
    found = set()
    for node in ast.walk(ast.parse(read_bytes(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found & set(known)


def import_loop(graph):
    finished, path = set(), []

    def visit(name):
        if name in path:
            return path[path.index(name):] + [name]
        if name in finished:
            return None
        path.append(name)
        for other in sorted(graph[name]):
            loop = visit(other)
            if loop:
                return loop
        path.pop()
        finished.add(name)
        return None

    return next(filter(None, map(visit, sorted(graph))), None)


class ModuleTests(unittest.TestCase):
    def test_every_module_imports_on_its_own(self):
        for name in sorted(module_files()):
            with self.subTest(name):
                proc = subprocess.run([sys.executable, "-c", f"import {name}"], cwd=ROOT, capture_output=True,
                                      encoding="utf-8")
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_no_imports_form_a_loop(self):
        files = module_files()
        graph = {name: imported_modules(path, files) - {name} - set(PACKAGES) for name, path in files.items()}
        graph = {name: found for name, found in graph.items() if name not in PACKAGES}
        self.assertIn("kanvas_board.text_files", graph["kanvas_board.installation"])
        self.assertIsNone(import_loop(graph))
        self.assertEqual(import_loop({"a": {"b"}, "b": {"a"}}), ["a", "b", "a"])

    def test_scripts_and_modules_parse_as_python_3_8(self):
        scripts = [SCRIPT, os.path.join(ROOT, "kanvas_flow.py")]
        for path in scripts + sorted(module_files().values()):
            with self.subTest(os.path.relpath(path, ROOT)):
                ast.parse(read_bytes(path), path, feature_version=(3, 8))


class TempFolder(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="kanvas-modules-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.env = dict(os.environ, KANVAS_STATE_DIR=os.path.join(self.dir, "state"))
        for name in ("KANVAS_BOARD", "PYTHONDONTWRITEBYTECODE", "PYTHONPATH"):
            self.env.pop(name, None)

    def project(self, name):
        path = os.path.join(self.dir, name)
        os.makedirs(path)
        return path

    def copy_of(self, project, *parts):
        return os.path.join(project, ".agents", "skills", "kanvas", *(parts or ("kanvas.py",)))

    def run_script(self, script, *args, cwd):
        return subprocess.run([sys.executable, script, *args], cwd=cwd, env=self.env, capture_output=True,
                              encoding="utf-8")

    def succeed(self, script, *args, cwd):
        proc = self.run_script(script, *args, cwd=cwd)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def files(self, folder):
        return sorted(os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/")
                      for root, folders, names in os.walk(folder) for name in names + folders)


class ServiceCommandTests(TempFolder):
    def installed_layout(self):
        site = self.project("site")
        package = os.path.join(site, "kanvas_board")
        shutil.copytree(os.path.join(ROOT, "kanvas_board"), package, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(SCRIPT, os.path.join(site, "kanvas.py"))
        shutil.copyfile(os.path.join(ROOT, "kanvas.html"), os.path.join(package, "kanvas.html"))
        shutil.copyfile(os.path.join(ROOT, "skill", "SKILL.md"), os.path.join(package, "SKILL.md"))
        return site

    def service_command(self, folder, system, platform, on_path=""):
        proc = subprocess.run([sys.executable, "-B", "-c", SERVICE_PROBE, folder, system, platform, on_path],
                              cwd=self.dir, env=self.env, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_it_runs_a_script_that_starts_from_a_checkout_and_installed(self):
        for layout, folder in (("checkout", ROOT), ("installed", self.installed_layout())):
            for system, platform in PLATFORMS:
                with self.subTest(layout=layout, platform=platform):
                    command = self.service_command(folder, system, platform)
                    self.assertEqual(command[-3:], ["serve", "--saved", "--no-open"])
                    script = command[-4]
                    self.assertEqual(script, os.path.join(folder, "kanvas.py"))
                    out = subprocess.run(command[:-3] + ["--version"], cwd=self.dir, env=self.env,
                                         capture_output=True, encoding="utf-8")
                    self.assertEqual(out.stdout.strip(), f"Kanvas {release.VERSION}", out.stderr)

    def test_an_installed_command_on_path_is_what_runs_except_on_windows(self):
        site = self.installed_layout()
        launcher = os.path.join(self.dir, "kanvas")
        write(launcher, "")
        for system, platform in PLATFORMS:
            with self.subTest(platform=platform):
                command = self.service_command(site, system, platform, launcher)
                program = os.path.join(site, "kanvas.py") if system == "nt" else launcher
                self.assertEqual(command[-4], program)


class CopyHintTests(TempFolder):
    def hint(self, project):
        with mock.patch.object(installation, "INSTALLED", True), mock.patch("shutil.which", return_value="kanvas"):
            return installation.agent_copy_hint(os.path.join(project, "kanvas.json"))

    def test_it_appears_for_an_old_single_file_copy(self):
        project = self.project("old")
        write(self.copy_of(project), OLD_COPY)
        self.assertIn("This project's agent copy is 0.4.0; run `kanvas init`", self.hint(project))

    def test_it_appears_for_a_new_copy(self):
        project = self.project("new")
        self.succeed(SCRIPT, "init", project, cwd=self.dir)
        self.assertIsNone(self.hint(project))
        write(self.copy_of(project, "kanvas_board", "release.py"), 'VERSION = "0.0.1"\n')
        self.assertIn("This project's agent copy is 0.0.1; run `kanvas init`", self.hint(project))

    def test_an_old_copy_written_over_a_new_one_wins(self):
        project = self.project("mixed")
        self.succeed(SCRIPT, "init", project, cwd=self.dir)
        write(self.copy_of(project), OLD_COPY)
        self.assertIn("agent copy is 0.4.0", self.hint(project))


class InitTests(TempFolder):
    def program_files(self):
        modules = [f"kanvas_board/{os.path.basename(p)}" for p in glob.glob(os.path.join(ROOT, "kanvas_board", "*.py"))]
        return sorted(modules + ["kanvas_board", "kanvas.py", "kanvas.html", "SKILL.md"])

    def serve_once(self, script, cwd):
        log = os.path.join(self.dir, "serve.log")
        with open(log, "w", encoding="utf-8") as out:
            server = subprocess.Popen([sys.executable, script, "serve", "--no-open", "--port", "0"], cwd=cwd,
                                      env=dict(self.env, PYTHONUNBUFFERED="1"), stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 20
            while True:
                text = read_bytes(log).decode("utf-8", "replace")
                links = [word for word in text.split() if word.startswith("http://127.0.0.1:")]
                if links:
                    break
                self.assertLess(time.monotonic(), deadline, text)
                self.assertIsNone(server.poll(), text)
                time.sleep(0.05)
            with urllib.request.urlopen(links[0], timeout=5) as response:
                self.assertIn(b"kanvas-snapshot", response.read())
        finally:
            server.terminate()
            server.wait(10)

    def test_the_copy_holds_every_module_and_running_it_adds_no_file(self):
        project = self.project("empty")
        self.succeed(SCRIPT, "init", project, cwd=self.dir)
        self.assertEqual(self.files(self.copy_of(project, "")), self.program_files())
        before = self.files(project)
        self.assertIn("No tasks yet", self.succeed(self.copy_of(project), "status", cwd=project))
        self.serve_once(self.copy_of(project), project)
        self.assertEqual(self.files(project), before)

    def test_it_updates_an_old_single_file_copy_and_leaves_the_board(self):
        project = self.project("old")
        write(self.copy_of(project), OLD_COPY)
        board = os.path.join(project, "kanvas.json")
        shutil.copyfile(os.path.join(ROOT, "examples", "sample.json"), board)
        with open(board, "ab") as f:
            f.write(b"\n\n")
        before = read_bytes(board)
        self.succeed(SCRIPT, "init", project, cwd=self.dir)
        self.assertEqual(read_bytes(board), before)
        self.assertEqual(self.succeed(self.copy_of(project), "--version", cwd=project).strip(),
                         f"Kanvas {release.VERSION}")

    def test_the_projects_copy_can_set_up_its_own_project_and_another(self):
        first, second = self.project("first"), self.project("second")
        self.succeed(SCRIPT, "init", first, cwd=self.dir)
        copy = self.copy_of(first)
        self.assertIn("kept      kanvas.json", self.succeed(copy, "init", cwd=first))
        self.succeed(copy, "init", second, cwd=first)
        self.assertEqual(self.files(self.copy_of(second, "")), self.program_files())
        self.succeed(self.copy_of(second), "status", cwd=second)

    def link(self, target, name):
        try:
            os.symlink(target, name, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this system does not allow symbolic links")

    def test_the_projects_copy_can_set_up_its_project_through_a_link(self):
        real, through = self.project("real"), os.path.join(self.dir, "link")
        self.link(real, through)
        self.succeed(SCRIPT, "init", real, cwd=self.dir)
        for copy, target in ((through, through), (through, real), (real, through)):
            with self.subTest(copy=os.path.basename(copy), target=os.path.basename(target)):
                self.assertIn("kept      kanvas.json", self.succeed(self.copy_of(copy), "init", target, cwd=self.dir))

    def test_the_projects_copy_can_set_up_a_project_whose_agents_folder_is_a_link(self):
        project, shared = self.project("project"), self.project("shared")
        self.link(shared, os.path.join(project, ".agents"))
        self.succeed(SCRIPT, "init", project, cwd=self.dir)
        self.assertIn("kept      kanvas.json", self.succeed(self.copy_of(project), "init", cwd=project))

    def test_a_refused_write_is_reported_and_the_old_copy_still_runs(self):
        for blocked, make in (("kanvas_board", lambda path: write(path, "")), ("kanvas.html", os.makedirs)):
            with self.subTest(blocked=blocked):
                project = self.project(f"blocked-{blocked}")
                write(self.copy_of(project), OLD_COPY)
                make(self.copy_of(project, blocked))
                proc = self.run_script(SCRIPT, "init", project, cwd=self.dir)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertIn(f"Error: Could not write {os.path.join('.agents', 'skills', 'kanvas', blocked)}",
                              proc.stderr)
                self.assertIn("Agent sandboxes often keep .agents/ read-only", proc.stderr)
                self.assertEqual(self.succeed(self.copy_of(project), cwd=project).strip(), "old copy")
                self.assertFalse(os.path.exists(os.path.join(project, "kanvas.json")))


@unittest.skipUnless(shutil.which("uv"), "uv is needed to build the package")
class PackageTests(TempFolder):
    def uv(self, *args):
        proc = subprocess.run(["uv", *args], cwd=ROOT, env=self.env, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_the_wheel_passes_the_installed_check_and_holds_no_dispatcher(self):
        dist = os.path.join(self.dir, "dist")
        self.uv("build", "--out-dir", dist)
        wheel = glob.glob(os.path.join(dist, "*.whl"))[0]
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
        for name in ("kanvas.py", "kanvas_board/cli.py", "kanvas_board/kanvas.html", "kanvas_board/SKILL.md"):
            self.assertIn(name, names)
        self.assertEqual([n for n in names if "dispatch" in n or "kanvas_flow" in n or "__pycache__" in n], [])

        venv = os.path.join(self.dir, "venv")
        programs = os.path.join(venv, "Scripts" if os.name == "nt" else "bin")
        self.uv("venv", "--python", sys.executable, venv)
        self.uv("pip", "install", "--python", venv, wheel)
        env = dict(self.env, PATH=programs + os.pathsep + self.env["PATH"],
                   XDG_STATE_HOME=os.path.join(self.dir, "xdg-state"),
                   XDG_CONFIG_HOME=os.path.join(self.dir, "xdg-config"))
        env.pop("UV", None)
        proc = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "check_installed.py"),
                               shutil.which("kanvas", path=programs)],
                              cwd=self.dir, env=env, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class TestCommandTests(TempFolder):
    def test_the_dispatcher_runs_it_through_its_script_and_records_the_result(self):
        for code, status in ((0, "ok"), (3, "fail")):
            with self.subTest(code=code):
                result = os.path.join(self.dir, f"result-{code}.json")
                command = [sys.executable, "-c", f"import sys; print('ran'); sys.exit({code})"]
                spec = agent_runners.RunSpec("key", "DV-01", "retest", "", "", "", self.dir, "", result, command)
                runner = agent_runners.CommandRunner()
                handle = runner.start(spec)
                self.assertEqual(runner.procs[0].args[1], os.path.join(ROOT, "kanvas_flow.py"))
                self.assertEqual(runner.procs[0].wait(30), 0)
                self.assertEqual(runner.poll(handle, spec), "exited")
                with open(result, encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["status"], status)
                with open(os.path.splitext(result)[0] + ".log", encoding="utf-8") as f:
                    self.assertEqual(f.read().strip(), "ran")


if __name__ == "__main__":
    unittest.main()
