import json
import os
import shutil
import subprocess
import threading
import unittest
from unittest import mock
from urllib.parse import urlencode

import test_kanvas
from test_kanvas import TempBoard, write_board
from kanvas_board.server import board_server
from kanvas_board.board import board_files
from kanvas_board.activity import git_changes, orca_activity

request = test_kanvas.ServerTests.request


def lines(first, last):
    return "".join(f"line {n}\n" for n in range(first, last + 1))


class RepositoryBoard(TempBoard):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.dir, "repo")
        self.work = os.path.join(self.dir, "work")
        environment = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        environment.start()
        self.addCleanup(environment.stop)
        self.git("init", "-q", self.repo)
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.repo)
        self.write("kept.txt", lines(1, 3), self.repo)
        self.write("staged.txt", lines(1, 3), self.repo)
        self.write("unstaged.txt", lines(1, 3), self.repo)
        self.write("removed.txt", lines(1, 4), self.repo)
        self.write("old-name.txt", lines(1, 20), self.repo)
        self.write(".gitignore", "*.log\nbuild/\n", self.repo)
        self.commit("first", self.repo)
        self.add_worktree(self.work, "tarea/DV-02-work")
        self.path = os.path.join(self.repo, "kanvas.json")
        write_board(self.path, self.initial_board())
        self.write(os.path.join(".git", "info", "exclude"), "kanvas.json\n", self.repo)
        orca = mock.patch.object(orca_activity.OrcaReader, "read", self.orca_read)
        orca.start()
        self.addCleanup(orca.stop)
        self.orca_rows = []
        self.server = board_server.start_server(self.path, "127.0.0.1", 0, quiet=True)
        self.port = self.server.server_address[1]
        self.name = board_files.board_name(self.path)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def orca_read(self):
        return self.orca_rows, False

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.dir, check=True, capture_output=True).stdout

    def add_worktree(self, path, branch, *start):
        self.git("worktree", "add", "-q", "-b", branch, path, *start, cwd=self.repo)

    def write(self, name, text, folder=None):
        path = os.path.join(folder or self.work, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def commit(self, message, folder=None):
        self.git("add", "-A", cwd=folder or self.work)
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-m", message, cwd=folder or self.work)

    def get(self, kind, **query):
        status, _, body = request(self, "GET", f"/{self.name}/api/{kind}?{urlencode(query)}")
        return status, json.loads(body)

    def worktrees(self, task="DV-02"):
        status, out = self.get("changes", task=task)
        self.assertEqual(status, 200)
        self.assertTrue(out["available"], out)
        return out["worktrees"]

    def only_worktree(self):
        worktrees = self.worktrees()
        self.assertEqual(len(worktrees), 1, worktrees)
        self.assertNotIn("error", worktrees[0])
        return worktrees[0]

    def files(self):
        return {f["path"]: f for f in self.only_worktree()["files"]}

    def diff(self, path, worktree=None, task="DV-02"):
        return self.get("diff", task=task, worktree=worktree or self.only_worktree()["id"], path=path)


class ChangeListTests(RepositoryBoard):
    def test_every_kind_of_change_is_listed_with_its_counts(self):
        self.write("committed.txt", "kept\nsafe\n")
        self.commit("committed")
        self.write("staged.txt", lines(1, 5))
        self.git("add", "staged.txt", cwd=self.work)
        self.write("unstaged.txt", "line 1\nchanged\nline 3\n")
        self.write("new/untracked.txt", "fresh\n" * 6)
        os.remove(os.path.join(self.work, "removed.txt"))
        self.git("mv", "old-name.txt", "new-name.txt", cwd=self.work)
        self.write("new-name.txt", lines(1, 21))

        tree = self.only_worktree()
        summary = {f["path"]: (f["status"], f["added"], f["removed"], f["old_path"]) for f in tree["files"]}
        self.assertEqual(summary, {
            "committed.txt": ("added", 2, 0, None),
            "staged.txt": ("modified", 2, 0, None),
            "unstaged.txt": ("modified", 1, 1, None),
            "new/untracked.txt": ("added", 6, 0, None),
            "removed.txt": ("deleted", 0, 4, None),
            "new-name.txt": ("renamed", 1, 0, "old-name.txt"),
        })
        self.assertEqual((tree["total"], tree["added"], tree["removed"]), (6, 12, 5))

    def test_a_committed_file_stays_listed(self):
        self.write("unstaged.txt", lines(1, 4))
        self.assertEqual(self.files()["unstaged.txt"]["added"], 1)
        self.commit("more")
        self.assertEqual(self.files()["unstaged.txt"]["added"], 1)

    def test_an_edit_that_only_the_index_time_gives_away_is_listed(self):
        self.git("config", "core.trustctime", "false", cwd=self.repo)
        target = os.path.join(self.work, "kept.txt")
        then = (1000000000, 1000000000)
        os.utime(target, then)
        self.git("add", "kept.txt", cwd=self.work)
        self.write("kept.txt", lines(1, 2) + "line X\n")
        os.utime(target, then)
        os.utime(os.path.join(self.repo, ".git", "worktrees", "work", "index"), then)
        self.assertIn("kept.txt", self.files())

    def test_ignored_files_are_never_listed(self):
        self.write("debug.log", "secret\n")
        self.write("build/out.txt", "output\n")
        self.write("sub/.gitignore", "*.env\n")
        self.write("sub/local.env", "token\n")
        self.assertEqual(sorted(self.files()), ["sub/.gitignore"])
        for path in ("debug.log", "build/out.txt", "sub/local.env"):
            self.assertEqual(self.diff(path)[0], 404, path)

    def test_the_base_is_the_tasks_own_when_known_else_the_default(self):
        self.git("checkout", "-q", "-b", "feature/start", cwd=self.repo)
        self.write("from-feature.txt", "x\n", self.repo)
        self.commit("feature", self.repo)
        self.git("checkout", "-q", "main", cwd=self.repo)
        second = os.path.join(self.dir, "second")
        self.add_worktree(second, "tarea/DV-03-second", "feature/start")
        self.write("mine.txt", "y\n", second)
        self.commit("mine", second)

        def base():
            tree = self.worktrees("DV-03")[0]
            return tree["base"], tree["base_from"], sorted(f["path"] for f in tree["files"])

        self.assertEqual(base(), ("main", "default", ["from-feature.txt", "mine.txt"]))
        config = "branch.tarea/DV-03-second.base"
        for value in ("refs/heads/feature/start", "feature/start"):
            self.git("config", config, value, cwd=self.repo)
            self.assertEqual(base(), ("feature/start", "task", ["mine.txt"]), value)
        self.git("config", config, "refs/heads/gone", cwd=self.repo)
        self.assertEqual(base()[:2], ("main", "default"))

    def test_the_default_branch_is_the_remotes_when_it_has_one(self):
        self.git("update-ref", "refs/remotes/origin/trunk", "main", cwd=self.repo)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk", cwd=self.repo)
        tree = self.only_worktree()
        self.assertEqual((tree["base"], tree["base_from"]), ("origin/trunk", "default"))

    def test_without_any_base_only_uncommitted_changes_are_listed(self):
        self.git("branch", "-m", "main", "other", cwd=self.repo)
        self.write("committed.txt", "x\n")
        self.commit("committed")
        self.write("loose.txt", "y\n")
        tree = self.only_worktree()
        self.assertEqual((tree["base"], tree["base_from"]), (None, None))
        self.assertEqual([f["path"] for f in tree["files"]], ["loose.txt"])

    def test_a_task_without_a_worktree_gets_an_empty_answer(self):
        self.assertEqual(self.worktrees("DV-01"), [])
        self.assertEqual(len(self.worktrees()), 1)
        shutil.rmtree(self.work)
        self.assertEqual(self.worktrees(), [])

    def plain_board(self):
        folder = os.path.join(self.dir, "plain")
        os.mkdir(folder)
        path = os.path.join(folder, "kanvas.json")
        write_board(path, self.initial_board())
        self.server.add_board(path)
        ceiling = mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": os.path.realpath(self.dir),
                                               "LANGUAGE": "es", "LANG": "es_ES.UTF-8", "LC_ALL": "es_ES.UTF-8"})
        ceiling.start()
        self.addCleanup(ceiling.stop)
        return folder

    def test_a_board_outside_a_repository_has_no_worktrees_and_no_error(self):
        self.plain_board()
        for task in ("DV-01", "DV-02"):
            status, _, body = request(self, "GET", f"/plain/api/changes?task={task}")
            self.assertEqual((status, json.loads(body)), (200, {"available": True, "worktrees": []}), task)
        status, _, body = request(self, "GET", "/plain/api/diff?task=DV-02&worktree=0&path=kept.txt")
        self.assertEqual(status, 404, body)

    def test_other_git_failures_on_the_board_folder_are_still_reported(self):
        folder = self.plain_board()
        self.write(".git", f"gitdir: {os.path.join(self.dir, 'gone')}\n", folder)
        status, _, body = request(self, "GET", "/plain/api/changes?task=DV-02")
        self.assertEqual((status, json.loads(body)),
                         (200, {"available": False, "reason": "git worktree failed with exit code 128"}))

    def test_a_removed_worktree_folder_inside_the_repository_shows_nothing(self):
        inside = os.path.join(self.repo, "trees", "inside")
        self.add_worktree(inside, "tarea/DV-03-inside")
        self.assertEqual(len(self.worktrees("DV-03")), 1)
        os.remove(os.path.join(inside, ".git"))
        self.assertEqual(self.worktrees("DV-03"), [])

    def test_the_folder_or_the_orca_name_links_a_worktree_too(self):
        folder = os.path.join(self.dir, "DV-03-folder")
        self.add_worktree(folder, "plain")
        other = os.path.join(self.dir, "other")
        self.add_worktree(other, "also-plain")
        self.assertEqual([w["name"] for w in self.worktrees("DV-03")], ["DV-03-folder"])
        self.orca_rows = [{"path": other, "displayName": "DV-03 by name"}]
        self.assertEqual(sorted(w["name"] for w in self.worktrees("DV-03")), ["DV-03-folder", "other"])

    def test_the_pull_request_and_checks_that_orca_reports_are_shown(self):
        self.assertIsNone(self.only_worktree()["pr"])
        pr = {"number": 7, "title": "Add it", "state": "open", "url": "https://example.com/pull/7",
              "checksStatus": "failure", "checksSummary": {"total": 2, "passed": 1, "failed": 1}}
        self.orca_rows = [{"path": self.work, "linkedPR": dict(pr, extra="left out")}]
        self.assertEqual(self.only_worktree()["pr"], pr)

    def test_changes_are_listed_without_orca(self):
        def missing(reader):
            raise orca_activity.ActivityError("orca is not installed or not on the PATH")

        self.write("loose.txt", "y\n")
        with mock.patch.object(orca_activity.OrcaReader, "read", missing):
            self.assertIn("loose.txt", self.files())

    def test_reading_writes_no_object_into_the_repository(self):
        def objects():
            return {name for _, _, names in os.walk(os.path.join(self.repo, ".git", "objects")) for name in names}

        self.write("loose.txt", "y\n")
        self.write("empty.txt", "")
        before = objects()
        for name in ("loose.txt", "empty.txt"):
            self.assertEqual(self.diff(name)[0], 200, name)
        self.assertEqual(objects(), before)

    def test_reading_leaves_the_worktrees_index_and_status_as_they_were(self):
        self.write("loose.txt", "y\n")
        index = os.path.join(self.repo, ".git", "worktrees", "work", "index")
        with open(index, "rb") as f:
            before = f.read()
        self.assertEqual(self.diff("loose.txt")[0], 200)
        with open(index, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.git("status", "--porcelain", cwd=self.work), b"?? loose.txt\n")

    def test_a_merge_conflict_and_a_repository_inside_the_worktree_do_not_break_the_list(self):
        self.write("kept.txt", "ours\n")
        self.commit("ours")
        self.git("init", "-q", os.path.join(self.work, "nested"))
        self.write("kept.txt", "theirs\n", self.repo)
        self.commit("theirs", self.repo)
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("merge", "-q", "main", cwd=self.work)
        self.assertIn("kept.txt", self.files())
        self.assertEqual(self.diff("kept.txt")[0], 200)

    def test_long_change_lists_are_cut_and_counted_whole(self):
        for n in range(5):
            self.write(f"f{n}.txt", "x\n")
        with mock.patch.object(git_changes, "CHANGE_LIMIT", 3):
            tree = self.only_worktree()
        self.assertEqual((len(tree["files"]), tree["total"], tree["added"]), (3, 5, 5))


class DiffTests(RepositoryBoard):
    def test_a_diff_shows_the_change_against_the_base(self):
        self.write("unstaged.txt", "line 1\n<b>new</b>\nline 3\n")
        status, out = self.diff("unstaged.txt")
        self.assertEqual((status, out["binary"], out["cut"]), (200, False, False))
        self.assertIn("-line 2\n+<b>new</b>\n", out["diff"])

    def test_a_diff_over_200_kb_is_cut_and_says_so(self):
        self.assertEqual(git_changes.DIFF_LIMIT, 200 * 1024)
        self.write("big.txt", "0123456789 abcdefghij\n" * 30000)
        status, out = self.diff("big.txt")
        self.assertEqual((status, out["cut"]), (200, True))
        self.assertLessEqual(len(out["diff"].encode("utf-8")), git_changes.DIFF_LIMIT)
        self.assertTrue(out["diff"].endswith("abcdefghij\n"))
        self.write("one-line.txt", "x" * 500000)
        out = self.diff("one-line.txt")[1]
        self.assertEqual((len(out["diff"]), out["cut"]), (git_changes.DIFF_LIMIT, True))

    def test_a_binary_file_is_marked_and_has_no_diff(self):
        self.write("image.bin", b"\x00\x01\x02" * 100)
        self.assertTrue(self.files()["image.bin"]["binary"])
        self.assertEqual(self.diff("image.bin"), (200, {"binary": True, "diff": None, "cut": False}))

    def test_a_renamed_file_shows_both_names(self):
        self.git("mv", "old-name.txt", "new-name.txt", cwd=self.work)
        out = self.diff("new-name.txt")[1]
        self.assertIn("rename from old-name.txt\nrename to new-name.txt\n", out["diff"])


class SecurityTests(RepositoryBoard):
    def test_paths_outside_the_change_list_are_refused(self):
        self.write("unstaged.txt", "changed\n")
        self.write("secret.txt", "secret\n", self.dir)
        tree = self.only_worktree()["id"]
        for path in ("../secret.txt", "../repo/kanvas.json", os.path.join(self.dir, "secret.txt"), "/etc/passwd",
                     "./unstaged.txt", "kept.txt", ".git", "*.txt", ":(top)unstaged.txt", ""):
            status, out = self.diff(path, tree)
            self.assertEqual((status, sorted(out)), (404, ["error"]), path)

    def test_a_link_leading_out_of_the_worktree_is_refused(self):
        self.write("secret.txt", "secret\n", self.dir)
        try:
            os.symlink(os.path.join(self.dir, "secret.txt"), os.path.join(self.work, "out"))
            os.symlink("kept.txt", os.path.join(self.work, "in"))
            os.symlink(self.dir, os.path.join(self.work, "up"))
        except OSError:
            self.skipTest("symbolic links are not allowed here")
        files = self.files()
        self.assertEqual({name: f["outside"] for name, f in files.items()}, {"out": True, "in": False, "up": True})
        for path in ("out", "up"):
            self.assertEqual(self.diff(path)[0], 403, path)
        self.assertEqual(self.diff("up/secret.txt")[0], 404)
        self.assertEqual(self.diff("in")[0], 200)

    def test_a_tracked_folder_swapped_for_a_link_does_not_read_through_it(self):
        self.write("folder/a.txt", "inside\n")
        self.commit("folder")
        self.write("outside/a.txt", "secret\n", self.dir)
        shutil.rmtree(os.path.join(self.work, "folder"))
        try:
            os.symlink(os.path.join(self.dir, "outside"), os.path.join(self.work, "folder"))
        except OSError:
            self.skipTest("symbolic links are not allowed here")
        for name in self.files():
            self.assertNotIn("secret", self.diff(name)[1].get("diff") or "", name)

    def test_unknown_worktrees_and_tasks_are_refused(self):
        self.write("unstaged.txt", "changed\n")
        other = os.path.join(self.dir, "other")
        self.add_worktree(other, "tarea/DV-03-other")
        theirs = self.worktrees("DV-03")[0]["id"]
        for worktree in ("0" * 16, "../work", self.work, theirs):
            self.assertEqual(self.diff("unstaged.txt", worktree)[0], 404, worktree)
        self.assertEqual(self.get("changes", task="DV-99")[0], 404)
        self.assertEqual(self.get("changes")[0], 404)
        status, _, _ = request(self, "GET", f"/{self.name}/api/changes?task=DV-02", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_names_that_start_with_a_dash_are_never_read_as_options(self):
        loot = os.path.join(self.dir, "loot")
        option = f"--output={loot}"
        names = ["-rf", "--help", "--no-index"]
        for name in names:
            self.write(name, "x\n")
        self.git("update-ref", "refs/heads/--DV-03", "main", cwd=self.repo)
        dashed = os.path.join(self.dir, "-DV-03")
        self.git("worktree", "add", "-q", "--force", "--detach", dashed, "main", cwd=self.repo)
        self.git("symbolic-ref", "HEAD", "refs/heads/--DV-03", cwd=dashed)
        self.write("--stat", "y\n", dashed)
        self.git("config", "branch.tarea/DV-02-work.base", option, cwd=self.repo)
        self.git("config", "branch.--DV-03.base", option, cwd=self.repo)

        self.assertEqual(sorted(self.files()), sorted(names))
        for name in names:
            status, out = self.diff(name)
            self.assertEqual(status, 200)
            self.assertIn("+x\n", out["diff"], name)
        self.assertEqual(self.only_worktree()["base"], "main")
        tree = self.worktrees("DV-03")[0]
        self.assertEqual((tree["branch"], tree["base"], [f["path"] for f in tree["files"]]),
                         ("--DV-03", "main", ["--stat"]))
        self.assertIn("+y\n", self.diff("--stat", tree["id"], "DV-03")[1]["diff"])
        self.assertFalse(os.path.exists(loot))


if __name__ == "__main__":
    unittest.main()
