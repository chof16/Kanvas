import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager

from kanvas_board.board import board_files, board_model
from kanvas_board.activity import orca_activity
from kanvas_board.errors import KanvasError
from kanvas_board.activity.orca_activity import ActivityError


GIT_TIMEOUT = 10.0
GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                     "GIT_NAMESPACE")
DIFF_OPTIONS = ("-M", "--no-ext-diff", "--no-textconv", "--no-color", "--submodule=short")
DIFF_LIMIT = 200 * 1024
CHANGE_LIMIT = 500
CHANGE_STATUSES = {"A": "added", "D": "deleted", "R": "renamed", "T": "type changed"}
PR_FIELDS = ("number", "title", "state", "url", "checksStatus", "checksSummary")
OBJECT_ID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
OUTSIDE_REPOSITORY = b"not a git repository (or any"


class GitError(Exception):
    pass


class OutsideRepository(GitError):
    pass


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def git_bytes(folder, *args, index=None, objects=None, stdin=b"", limit=-1):
    exe = shutil.which("git")
    if not exe:
        raise GitError("git is not installed or not on the PATH")
    env = {key: value for key, value in os.environ.items() if key not in GIT_LOCATION_VARS}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["LC_ALL"] = "C"
    if index:
        env["GIT_INDEX_FILE"] = index
    if objects:
        env["GIT_OBJECT_DIRECTORY"] = objects
    command = [exe, "--literal-pathspecs", "-c", "core.quotePath=false", "-c", "core.safecrlf=false", "-C", folder]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as errors:
        try:
            proc = subprocess.run([*command, *args], input=stdin, stdout=out, stderr=errors, env=env,
                                  timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise GitError(f"git took more than {GIT_TIMEOUT:g} s")
        except OSError as e:
            raise GitError(f"git could not be run: {e.strerror}")
        if proc.returncode:
            errors.seek(0)
            kind = OutsideRepository if OUTSIDE_REPOSITORY in errors.read() else GitError
            raise kind(f"git {args[0]} failed with exit code {proc.returncode}")
        out.seek(0)
        return out.read(limit)


def git_line(folder, *args):
    try:
        return os.fsdecode(git_bytes(folder, *args)).strip()
    except GitError:
        return ""


def short_ref(ref):
    for prefix in ("refs/heads/", "refs/remotes/", "refs/tags/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def commit_of(folder, name):
    if not name:
        return None
    exact = name.startswith("refs/") or OBJECT_ID_RE.fullmatch(name)
    for ref in (name,) if exact else (f"refs/heads/{name}", f"refs/remotes/{name}", f"refs/tags/{name}"):
        commit = git_line(folder, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if commit:
            return ref, commit
    return None


def base_candidates(folder, branch):
    if branch:
        yield "task", git_line(folder, "config", "--get", f"branch.{short_ref(branch)}.base")
    yield "default", git_line(folder, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    yield "default", "refs/heads/main"
    yield "default", "refs/heads/master"


def comparison_base(folder, branch):
    for source, name in base_candidates(folder, branch):
        found = commit_of(folder, name)
        merge_base = found and git_line(folder, "merge-base", found[1], "HEAD")
        if merge_base:
            return {"base": short_ref(found[0]), "base_from": source}, merge_base
    head = git_line(folder, "rev-parse", "--verify", "--quiet", "HEAD")
    if not head:
        raise GitError("the worktree has no commits yet")
    return {"base": None, "base_from": None}, head


@contextmanager
def scratch_index(folder):
    with tempfile.TemporaryDirectory() as scratch:
        index = os.path.join(scratch, "index")
        own = git_bytes(folder, "rev-parse", "--git-path", "index").rstrip(b"\r\n")
        own = os.path.join(folder, os.fsdecode(own))
        if os.path.isfile(own):
            shutil.copy2(own, index)
        listed = git_bytes(folder, "ls-files", "--others", "--exclude-standard", "-z", index=index)
        untracked = [name for name in listed.split(b"\0") if name and not name.endswith(b"/")]
        if untracked:
            discarded = os.path.join(scratch, "objects")
            os.mkdir(discarded)
            git_bytes(folder, "add", "-N", "--pathspec-from-file=-", "--pathspec-file-nul", index=index,
                      objects=discarded, stdin=b"\0".join(untracked))
        yield index


def path_text(path):
    return path.decode("utf-8", "replace")


def leads_outside(folder, path):
    return not board_files.path_key(os.path.join(folder, os.fsdecode(path))).startswith(os.path.join(board_files.path_key(folder), ""))


def change_list(folder, index, merge_base):
    data = git_bytes(folder, "diff", *DIFF_OPTIONS, "--raw", "--numstat", "-z", merge_base, "--", index=index)
    tokens = iter(data.split(b"\0"))
    changes = {}
    for token in tokens:
        if token.startswith(b":"):
            status = token.split(b" ")[4][:1].decode("ascii")
            path, old = next(tokens), None
            if status == "R":
                old, path = path, next(tokens)
            changes[path] = {"path": path, "old": old, "status": CHANGE_STATUSES.get(status, "modified"),
                             "added": 0, "removed": 0, "binary": False}
        elif token:
            added, removed, path = token.split(b"\t", 2)
            if not path:
                next(tokens)
                path = next(tokens)
            if added == b"-":
                changes[path]["binary"] = True
            else:
                changes[path].update(added=int(added), removed=int(removed))
    return list(changes.values())


def listed_worktrees(folder):
    try:
        output = os.fsdecode(git_bytes(folder, "worktree", "list", "--porcelain"))
    except OutsideRepository:
        return
    for block in output.replace("\r\n", "\n").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        path = fields.get("worktree")
        if path and "bare" not in fields and os.path.exists(os.path.join(path, ".git")):
            yield {"path": path, "branch": fields.get("branch")}


def task_worktrees(board, task_id, reader):
    try:
        rows = {board_files.path_key(row["path"]): row for row in reader.read()[0]
                if row.get("hostId", "local") == "local" and isinstance(row.get("path"), str)}
    except ActivityError:
        rows = {}
    for worktree in listed_worktrees(os.path.dirname(os.path.abspath(board))):
        key = board_files.path_key(worktree["path"])
        row = rows.get(key, {})
        name = os.path.basename(worktree["path"])
        if orca_activity.linked_tasks([task_id], (worktree["branch"], name, row.get("displayName"))):
            pr = row.get("linkedPR")
            yield dict(worktree, name=name, id=hashlib.sha256(os.fsencode(key)).hexdigest()[:16],
                       pr={field: pr.get(field) for field in PR_FIELDS} if isinstance(pr, dict) else None)


def worktree_changes(worktree):
    folder, branch = worktree["path"], worktree["branch"]
    out = {"id": worktree["id"], "name": worktree["name"], "branch": short_ref(branch) if branch else None,
           "pr": worktree["pr"]}
    try:
        base, merge_base = comparison_base(folder, branch)
        with scratch_index(folder) as index:
            changes = change_list(folder, index, merge_base)
    except (GitError, OSError) as e:
        return dict(out, error=getattr(e, "strerror", None) or str(e))
    files = [{"path": path_text(c["path"]), "old_path": path_text(c["old"]) if c["old"] else None,
              "status": c["status"], "added": c["added"], "removed": c["removed"], "binary": c["binary"],
              "outside": leads_outside(folder, c["path"])} for c in changes[:CHANGE_LIMIT]]
    return dict(out, files=files, total=len(changes), added=sum(c["added"] for c in changes),
                removed=sum(c["removed"] for c in changes), **base)


def board_task_id(board, ref):
    try:
        return board_model.find_task(board_files.load_board(board), ref)["id"]
    except (KanvasError, OSError):
        raise Refused(404, "No such task on this board")


def task_changes(board, ref, reader):
    task_id = board_task_id(board, ref)
    try:
        worktrees = [worktree_changes(w) for w in task_worktrees(board, task_id, reader)]
    except GitError as e:
        return {"available": False, "reason": str(e)}
    return {"available": True, "worktrees": worktrees}


def file_diff(board, ref, worktree_id, path, reader):
    task_id = board_task_id(board, ref)
    worktree = next((w for w in task_worktrees(board, task_id, reader) if w["id"] == worktree_id), None)
    if worktree is None:
        raise Refused(404, "That worktree does not belong to this task")
    folder = worktree["path"]
    merge_base = comparison_base(folder, worktree["branch"])[1]
    with scratch_index(folder) as index:
        change = next((c for c in change_list(folder, index, merge_base) if path_text(c["path"]) == path), None)
        if change is None:
            raise Refused(404, "That file is not in the change list")
        if leads_outside(folder, change["path"]):
            raise Refused(403, "That file is a link that leads out of the worktree")
        if change["binary"]:
            return {"binary": True, "diff": None, "cut": False}
        paths = [os.fsdecode(p) for p in (change["old"], change["path"]) if p]
        data = git_bytes(folder, "diff", *DIFF_OPTIONS, "--src-prefix=a/", "--dst-prefix=b/", merge_base, "--", *paths,
                         index=index, limit=DIFF_LIMIT + 1)
    cut = len(data) > DIFF_LIMIT
    if cut:
        end = data.rfind(b"\n", 0, DIFF_LIMIT) + 1
        data = data[:end if end > DIFF_LIMIT // 2 else DIFF_LIMIT]
    return {"binary": False, "diff": data.decode("utf-8", "replace"), "cut": cut}
