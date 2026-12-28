import os
import shutil
import subprocess
import tempfile
import unittest

from test_kanvas import TempBoard, write_board
from kanvas_board.board import board_files, board_model

GIT = shutil.which("git")


def git(cwd, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run([GIT, "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "init.defaultBranch=main",
                    "-c", "protocol.file.allow=always", *args], cwd=cwd, env=env, check=True, capture_output=True)


@unittest.skipUnless(GIT, "git is not installed")
class WorktreeTests(TempBoard):
    def setUp(self):
        super().setUp()
        self.dir = os.path.realpath(self.dir)
        self.path = os.path.join(self.dir, "kanvas.json")
        self.outside = os.path.realpath(tempfile.mkdtemp(prefix="kanvas-worktrees-"))
        self.addCleanup(shutil.rmtree, self.outside, ignore_errors=True)
        self.other = os.path.join(self.outside, "side")

    def make_worktree(self, commit_board):
        git(self.dir, "init", "-q")
        with open(os.path.join(self.dir, ".gitignore"), "w", encoding="utf-8") as f:
            f.write("*.lock\n" if commit_board else "*.lock\nkanvas.json\n")
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-q", "--allow-empty", "-m", "start")
        git(self.dir, "worktree", "add", "-q", "-b", "side", self.other)
        return os.path.join(self.other, "kanvas.json")

    def folder(self, *parts):
        path = os.path.join(*parts)
        os.makedirs(path, exist_ok=True)
        return path

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def state_on(self, board):
        return board_model.find_task(board_files.load_board(board), "DV-02")["state"]

    def test_start_in_a_worktree_changes_the_main_board_and_leaves_the_copy(self):
        copy = self.make_worktree(commit_board=True)
        before = self.read(copy)
        self.run_cli("start", "DV-02", cwd=self.other)
        self.assertEqual(self.get("DV-02")["state"], "doing")
        self.assertEqual(self.read(copy), before)

    def test_a_worktree_without_a_copy_finds_the_main_board_from_any_folder(self):
        copy = self.make_worktree(commit_board=False)
        self.assertFalse(os.path.exists(copy))
        self.run_cli("note", "DV-02", "from the top", cwd=self.other)
        self.run_cli("note", "DV-02", "from below", cwd=self.folder(self.other, "src", "deep"))
        self.assertEqual([n["text"] for n in self.get("DV-02")["notes"]], ["from the top", "from below"])
        self.assertFalse(os.path.exists(copy))

    def test_a_subproject_board_matches_the_same_subproject_of_the_main_checkout(self):
        self.folder(self.dir, "app")
        app = os.path.join(self.dir, "app", "kanvas.json")
        write_board(app, self.initial_board())
        self.make_worktree(commit_board=False)
        self.run_cli("start", "DV-02", cwd=self.folder(self.other, "app", "src"))
        self.assertEqual(self.state_on(app), "doing")
        self.assertEqual(self.get("DV-02")["state"], "todo")

    def test_without_a_board_in_the_main_checkout_the_worktree_uses_its_own(self):
        os.remove(self.path)
        copy = self.make_worktree(commit_board=False)
        write_board(copy, self.initial_board())
        self.run_cli("start", "DV-02", cwd=self.other)
        self.assertEqual(self.state_on(copy), "doing")
        self.assertFalse(os.path.exists(self.path))

    def test_a_subproject_only_the_worktree_has_keeps_its_own_board(self):
        self.make_worktree(commit_board=False)
        new = os.path.join(self.folder(self.other, "new"), "kanvas.json")
        write_board(new, self.initial_board())
        self.run_cli("start", "DV-02", cwd=os.path.dirname(new))
        self.assertEqual(self.state_on(new), "doing")
        self.assertEqual(self.get("DV-02")["state"], "todo")

    def test_board_option_and_variable_win_over_the_main_board(self):
        self.make_worktree(commit_board=True)
        chosen = os.path.join(self.outside, "chosen.json")
        for args, env in ((("--board", chosen), None), ((), {"KANVAS_BOARD": chosen})):
            with self.subTest(args=args, env=env):
                write_board(chosen, self.initial_board())
                self.run_cli(*args, "start", "DV-02", cwd=self.other, env=env)
                self.assertEqual(self.state_on(chosen), "doing")
                self.assertEqual(self.get("DV-02")["state"], "todo")

    def test_init_in_a_worktree_creates_no_second_board(self):
        copy = self.make_worktree(commit_board=False)
        _, out, _ = self.run_cli("init", cwd=self.folder(self.other, "src"))
        self.assertIn(f"in {self.dir}, the folder of the existing kanvas.json", out.splitlines()[0])
        self.assertIn("kept      kanvas.json", out)
        self.assertFalse(os.path.exists(copy))
        self.assertFalse(os.path.exists(os.path.join(self.other, "src", "kanvas.json")))

    def test_a_submodule_is_not_treated_as_a_worktree(self):
        library = self.folder(self.outside, "library")
        git(library, "init", "-q")
        git(library, "commit", "-q", "--allow-empty", "-m", "library")
        git(self.dir, "init", "-q")
        git(self.dir, "submodule", "add", "-q", library, "library")
        inside = os.path.join(self.dir, "library")
        self.assertTrue(os.path.isfile(os.path.join(inside, ".git")))
        self.assertIsNone(board_files.main_checkout(inside))
        self.assertEqual(board_files.find_board(inside), self.path)
        own = os.path.join(inside, "kanvas.json")
        write_board(own, self.initial_board())
        self.assertEqual(board_files.find_board(inside), own)

    def test_a_worktree_of_a_bare_repository_uses_its_own_board(self):
        self.make_worktree(commit_board=True)
        for label, parts in (("plain", ("plain.git",)), ("hidden", ("hidden", ".git"))):
            with self.subTest(label):
                bare = os.path.join(self.outside, *parts)
                git(self.outside, "clone", "-q", "--bare", self.dir, bare)
                checkout = os.path.join(self.outside, "from-" + label)
                git(bare, "worktree", "add", "-q", "--detach", checkout)
                write_board(os.path.join(os.path.dirname(bare), "kanvas.json"), board_files.new_board("beside the repository"))
                self.assertIsNone(board_files.main_checkout(checkout))
                self.assertEqual(board_files.find_board(checkout), os.path.join(checkout, "kanvas.json"))

    def test_a_damaged_git_file_does_not_break_the_search(self):
        inside = self.folder(self.dir, "broken")
        link = os.path.join(inside, ".git")
        for content in (b"", b"not a link", b"gitdir:", b"gitdir: /nowhere/at/all", b"gitdir: a\x00b", b"\xff\xfe\x00"):
            with self.subTest(content=content):
                with open(link, "wb") as f:
                    f.write(content)
                self.assertIsNone(board_files.main_checkout(inside))
                self.assertEqual(board_files.find_board(inside), self.path)


if __name__ == "__main__":
    unittest.main()
