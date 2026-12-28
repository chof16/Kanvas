import hashlib
import os

from kanvas_board.board import board_model
from kanvas_dispatch import flow_settings
from kanvas_dispatch.adapters import git_commands
from kanvas_dispatch.steps import handovers
from kanvas_dispatch.flow_errors import FlowError


SCRATCH_PREFIX = f"{flow_settings.NAME}/planner/"
NOT_CREATED, KEPT = "not created", "kept"


class Planning:
    def planner_key(self, task):
        if task["state"] != "proposed" or str(task.get("by") or "").endswith("-planner"):
            return None
        asked = sum(1 for n in task.get("notes") or []
                    if n.get("by") == "human" and str(n.get("text", "")).startswith(board_model.CHANGES))
        first = f"{task['id']}:planner:{task.get('at') or ''}:{asked}"
        handed = self.planner_handovers(first)
        return f"{first}:after{handed}" if handed else first

    def planner_handovers(self, first):
        return self.store.row("SELECT COUNT(*) AS n FROM runs WHERE state = ? AND (key = ? OR instr(key, ?) = 1)",
                              handovers.HANDED_OVER, first, f"{first}:after")["n"]

    def planner_wanted(self, task_id):
        task = self.board_task(task_id)
        key = task and self.planner_key(task)
        if not key or key.endswith(f":after{handovers.MOST_HANDOVERS}"):
            return None
        if self.store.row("SELECT 1 FROM runs WHERE key = ?", key):
            return None
        scratch = self.scratch(key)
        return None if scratch and scratch["problem"] else key

    def plan(self, task_id, key, model=None, instructions=""):
        folder = self.planner_folder(task_id, key)
        if folder:
            self.launch(self.board_task(task_id), "planner", folder, None, key, model, instructions)

    def scratch(self, key):
        return self.store.row("SELECT * FROM scratch WHERE run_key = ?", key)

    def planner_folder(self, task_id, key):
        known = self.scratch(key)
        if not known:
            digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
            self.store.write("INSERT INTO scratch (run_key, task_id, branch) VALUES (?, ?, ?)",
                             key, task_id, f"{SCRATCH_PREFIX}{task_id}-{digest}")
        branch = self.scratch(key)["branch"]
        path = (known and known["path"]) or self.workspaces.at(branch)
        problem = "Creating it did not complete."
        if not path and not known:
            try:
                self.create_worktree(task_id, branch)
            except FlowError as e:
                problem = str(e)
            path = self.workspaces.at(branch)
        if not path or not os.path.isdir(path):
            self.store.write("UPDATE scratch SET problem = ? WHERE run_key = ?", NOT_CREATED, key)
            self.report(task_id, f"The Planner's worktree could not be created. {problem[:500]}\n"
                                 "Check Orca, then ask for changes on the proposal to try again.")
            return None
        self.store.write("UPDATE scratch SET path = ?, head = COALESCE(head, ?) WHERE run_key = ?",
                         path, git_commands.git(path, "rev-parse", "HEAD"), key)
        return path

    def sweep_planner(self, key):
        row = self.scratch(key)
        run = self.store.row("SELECT * FROM runs WHERE key = ?", key)
        if run:
            if run["state"] in ("starting", "running"):
                return
            if run["state"] == "lost" and self.runners[run["runner"]].alive(self.spec_of(run)) is not False:
                return
        else:
            task = self.board_task(row["task_id"])
            if not row["problem"] and task and self.planner_key(task) == key:
                return
        path = row["path"] or self.workspaces.at(row["branch"])
        if not path or not os.path.isdir(path):
            if row["problem"] == KEPT:
                self.store.write("DELETE FROM scratch WHERE run_key = ?", key)
            elif row["problem"] != NOT_CREATED:
                self.drop_scratch(row, row["head"])
            return
        if row["problem"] == KEPT:
            return
        head, changes = git_commands.git(path, "rev-parse", "HEAD"), self.unexpected(row, path)
        if not changes:
            try:
                self.workspaces.remove(path)
            except FlowError as e:
                changes = f"It could not be removed: {str(e)[:500]}"
        if changes:
            self.keep_scratch(row, changes)
        else:
            self.drop_scratch(row, head)

    def unexpected(self, row, path):
        found = []
        if git_commands.git(path, "status", "--porcelain", "--untracked-files=all"):
            found.append("uncommitted or untracked files")
        if git_commands.git(path, "rev-parse", "--abbrev-ref", "HEAD") != row["branch"]:
            found.append("another branch checked out")
        start = row["head"] or git_commands.git(path, "merge-base", "HEAD", self.config["base_branch"])
        if git_commands.git(path, "rev-parse", "HEAD") != start:
            found.append("new commits")
        return f"It has {', '.join(found)}." if found else ""

    def drop_scratch(self, row, head):
        ref = f"refs/heads/{row['branch']}"
        tip = git_commands.git(self.repo, "for-each-ref", "--format=%(objectname)", ref)
        if tip and tip != head:
            return self.keep_scratch(row, "Its branch has new commits.")
        if tip:
            git_commands.git(self.repo, "update-ref", "-d", ref, tip)
        if row["problem"] != NOT_CREATED:
            self.store.write("DELETE FROM scratch WHERE run_key = ?", row["run_key"])

    def keep_scratch(self, row, why):
        self.report(row["task_id"], f"The Planner's worktree on the branch {row['branch']} was kept. {why} "
                                    "Check it, then remove the worktree and the branch yourself.")
        self.store.write("UPDATE scratch SET problem = ? WHERE run_key = ?", KEPT, row["run_key"])

    def report(self, task_id, text):
        task = self.board_task(task_id)
        if task and task["state"] != "done":
            self.note_once(task_id, text)
        self.event(task_id, "needs the human", text, once=True)
