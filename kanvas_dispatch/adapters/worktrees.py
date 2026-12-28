import json
import os
import shutil
import subprocess

from kanvas_dispatch import naming
from kanvas_dispatch.adapters import git_commands
from kanvas_dispatch.flow_errors import FlowError, Refused


class Workspaces:
    def __init__(self, repo, base_branch):
        self.repo, self.base = repo, base_branch

    def checkouts(self):
        path = None
        for line in git_commands.git(self.repo, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                path = line[len("worktree "):]
            elif line.startswith("branch refs/heads/"):
                yield os.path.normpath(path), line[len("branch refs/heads/"):]

    def find(self, task_id):
        return next((c for c in self.checkouts() if c[1].startswith(f"{naming.BRANCH_PREFIX}{task_id}-")), None)

    def at(self, branch):
        return next((path for path, name in self.checkouts() if name == branch), None)

    def remove(self, path, delete_branch=False):
        raise NotImplementedError

    def busy(self, path):
        return False

    def branches(self, task_id):
        out = git_commands.git(self.repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{naming.BRANCH_PREFIX}")
        return [b for b in out.splitlines() if b.startswith(f"{naming.BRANCH_PREFIX}{task_id}-")]

    def create(self, branch):
        raise NotImplementedError

    def display_name(self, path):
        return None

    def rename(self, path, name):
        raise NotImplementedError


def orca_call(command, args, timeout=180):
    program = shutil.which(command)
    what = f"orca {' '.join(args[:2])}"
    if not program:
        raise Refused(f"'{command}' is not on PATH")
    try:
        proc = subprocess.run([program, *args, "--json"], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
        data = json.loads(proc.stdout)
        ok = data.get("ok")
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError) as e:
        raise FlowError(f"{what} gave no answer: {type(e).__name__}")
    if not ok:
        error = json.dumps(data.get("error"))[:500]
        unsure = "timeout" in error.lower() or "operationId" in error
        raise (FlowError if unsure else Refused)(f"{what} failed: {error}")
    return data.get("result") or {}


class OrcaWorkspaces(Workspaces):
    def __init__(self, repo, base_branch, call, parent_setting=None):
        super().__init__(repo, base_branch)
        self.call, self.parent_setting = call, parent_setting

    def create(self, branch):
        args = ["worktree", "create", "--repo", f"path:{self.repo}", "--name", branch.replace("/", "-"),
                "--branch", branch, "--base-branch", self.base]
        parent = naming.parent_selector(self.parent_setting, os.environ.get("ORCA_WORKTREE_ID"))
        refusal = None
        if parent:
            try:
                self.call(args + ["--parent-worktree", parent])
                return None
            except Refused as e:
                if git_commands.git(self.repo, "for-each-ref", f"refs/heads/{branch}"):
                    raise
                refusal = f"Created without the parent {parent}: {e}"
        self.call(args + ["--no-parent"])
        return refusal

    def display_name(self, path):
        worktree = self.call(["worktree", "show", "--worktree", f"path:{path}"]).get("worktree") or {}
        return worktree.get("displayName") or ""

    def rename(self, path, name):
        self.call(["worktree", "set", "--worktree", f"path:{path}", "--display-name", name])

    def remove(self, path, delete_branch=False):
        self.call(["worktree", "rm", "--worktree", f"path:{path}"] + (["--delete-branch"] if delete_branch else []))

    def busy(self, path):
        try:
            agents = self.call(["agent", "list", "--worktree", f"path:{path}"]).get("agents", [])
        except FlowError:
            return True
        return any(agent.get("state") != "done" for agent in agents)
