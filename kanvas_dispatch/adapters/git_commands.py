import subprocess

from kanvas_dispatch.flow_errors import FlowError


def git(cwd, *args):
    proc = subprocess.run(["git", "-C", cwd, *args], capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise FlowError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def revision_range(since, until):
    if not since or not until:
        raise FlowError("A git range needs both ends: git reads an empty one as HEAD")
    return "..".join((since, until))
