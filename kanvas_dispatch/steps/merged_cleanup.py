import os

from kanvas_dispatch.adapters import git_commands, pull_requests
from kanvas_dispatch.flow_errors import FlowError


FETCH_SECONDS = 300
FINISHED_PULL_REQUEST = ("off", "opened", "skipped", "before")
DISPOSABLE = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "node_modules"}
NAMED_IN_NOTE = 5


class MergedCleanup:
    def remove_merged(self, task_id):
        row, task = self.store.task(task_id), self.board_task(task_id)
        if (not task or task["state"] != "done" or str(task.get("at") or "") != row["born"]
                or row["stage"] != "ready" or not row["reviewed"] or row["pr"] not in FINISHED_PULL_REQUEST
                or not row["worktree"] or not os.path.isdir(row["worktree"]) or self.store.active_run(task_id)):
            return
        path, branch, base = row["worktree"], row["branch"], self.config["base_branch"]
        if not self.merged(branch):
            return
        changes = git_commands.git(path, "status", "--porcelain", "--untracked-files=all", "--ignored").splitlines()
        if (any(not line.startswith("!! ") for line in changes)
                or git_commands.git(path, "rev-parse", "--abbrev-ref", "HEAD") != branch):
            return self.keep_worktree(task_id, "it has uncommitted files or another branch checked out")
        ignored = [line[3:] for line in changes if not DISPOSABLE.intersection(line[3:].strip('"').split("/"))]
        if ignored:
            more = f" and {len(ignored) - NAMED_IN_NOTE} more" if len(ignored) > NAMED_IN_NOTE else ""
            return self.keep_worktree(task_id, "removing it would delete ignored files: "
                                               f"{', '.join(ignored[:NAMED_IN_NOTE])}{more}")
        if self.workspaces.busy(path):
            return self.keep_worktree(task_id, "an agent in it is still working, or Orca could not say")
        try:
            self.workspaces.remove(path, delete_branch=True)
        except FlowError as e:
            return self.keep_worktree(task_id, f"Orca did not remove it: {str(e)[:500]}")
        self.store.update("tasks", task_id, worktree=None, branch=None, creating=0)
        kept = git_commands.git(self.repo, "for-each-ref", f"refs/heads/{branch}")
        self.note_accepted(task_id, f"{branch} is merged into {base}: removed its worktree"
                                    + (". Orca kept the branch." if kept else " and the branch."))
        self.event(task_id, "worktree removed", branch)

    def keep_worktree(self, task_id, why):
        self.note_accepted(task_id, f"Its branch is merged, but the worktree was kept: {why}.")

    def merged(self, branch):
        base = self.config["base_branch"]
        if not git_commands.git(self.repo, "for-each-ref", f"refs/heads/{branch}"):
            return False
        self.refresh(base)
        span = git_commands.revision_range(base, f"refs/heads/{branch}")
        return git_commands.git(self.repo, "rev-list", "--count", span) == "0"

    def refresh(self, base):
        full = git_commands.git(self.repo, "rev-parse", "--symbolic-full-name", base)
        if not full.startswith("refs/remotes/") or self.clock() - self.fetched < FETCH_SECONDS:
            return
        self.fetched = self.clock()
        try:
            remote, name = pull_requests.remote_and_branch(self.repo, base)
            pull_requests.external(self.repo, ["git", "fetch", "--no-tags", remote, name])
        except (FlowError, OSError) as e:
            self.event("config", "fetch failed", str(e), once=True)
