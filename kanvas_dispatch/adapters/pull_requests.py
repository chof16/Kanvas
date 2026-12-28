import json
import os
import re
import shutil
import subprocess

from kanvas_dispatch.adapters import git_commands
from kanvas_dispatch.flow_errors import FlowError, Refused


NETWORK_TIMEOUT = 120
CREDENTIALS = re.compile(r"(?<=://)[^/\s]+@")
MISSING_PERMISSION = re.compile(r"not accessible by|required scopes|must be a collaborator|"
                                r"does not have the correct permissions|HTTP 403", re.I)
PERMISSION_HINT = ('The token that gh uses cannot open pull requests. It needs the permission '
                   '"Pull requests: Read and write" (a classic token needs the "repo" scope).')
TEMPLATE_PATHS = (".github/pull_request_template.md", "pull_request_template.md", "docs/pull_request_template.md")
TEMPLATE_HEADINGS = (("Not tested", re.compile(r"not tested|untested", re.I)),
                     ("Tests and flows", re.compile(r"\btest|\bverif", re.I)),
                     ("Summary", re.compile(r"summary|description|^what\b|^changes\b", re.I)))
HEADING_RE = re.compile(r"^#{1,6}\s+(.+)")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)


def external(cwd, args, text=""):
    program = shutil.which(args[0])
    if not program:
        raise FlowError(f"'{args[0]}' is not on PATH")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    try:
        proc = subprocess.run([program, *args[1:]], cwd=cwd, input=text, capture_output=True, encoding="utf-8",
                              errors="replace", env=env, timeout=NETWORK_TIMEOUT, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FlowError(f"{args[0]} gave no answer: {type(e).__name__}")
    if proc.returncode:
        raise Refused(CREDENTIALS.sub("", (proc.stderr.strip() or proc.stdout.strip())[-1500:]))
    return proc.stdout.strip()


def remote_and_branch(repo, base_branch):
    remotes = git_commands.git(repo, "remote").split()
    for remote in remotes:
        if base_branch.startswith(f"{remote}/"):
            return remote, base_branch[len(remote) + 1:]
    if not remotes:
        raise FlowError("The repository has no git remote to push to")
    tracked = git_commands.git(repo, "config", "--default", "", "--get", f"branch.{base_branch}.remote")
    preferred = next((remote for remote in (tracked, "origin") if remote in remotes), remotes[0])
    return preferred, base_branch


def push_branch(repo, remote, branch):
    try:
        external(repo, ["git", "push", "--no-follow-tags", "--recurse-submodules=no", remote,
                        f"refs/heads/{branch}:refs/heads/{branch}"])
    except FlowError as e:
        raise FlowError(f"The push of {branch} to {remote} failed:\n{e}")


def pull_request(repo, remote, base, branch, title, body):
    url = CREDENTIALS.sub("", git_commands.git(repo, "remote", "get-url", "--push", remote))
    tip = git_commands.git(repo, "rev-parse", f"refs/heads/{branch}")
    where = ["--repo", url, "--head", branch, "--base", base]
    try:
        listed = external(repo, ["gh", "pr", "list", *where, "--state", "all", "--json",
                                 "url,state,headRefOid,isCrossRepository"])
        for found in json.loads(listed):
            if not found["isCrossRepository"] and (found["state"] == "OPEN" or found["headRefOid"] == tip):
                return found["url"]
        return external(repo, ["gh", "pr", "create", *where, "--title", title, "--body-file", "-"], body).split()[-1]
    except (FlowError, ValueError, KeyError, TypeError, IndexError) as e:
        hint = f"\n{PERMISSION_HINT}" if MISSING_PERMISSION.search(str(e)) else ""
        raise FlowError(f"The pull request against {base} could not be opened:\n{e}{hint}")


def pull_request_template(repo, branch):
    files = {name.lower(): name for name in git_commands.git(repo, "ls-tree", "-r", "--name-only", branch).splitlines()}
    name = next((files[path] for path in TEMPLATE_PATHS if path in files), None)
    return git_commands.git(repo, "show", f"{branch}:{name}") if name else ""


def fill_template(template, contents):
    lines, pending = [], dict(contents)
    for line in HTML_COMMENT.sub("", template).splitlines():
        lines.append(line)
        heading = HEADING_RE.match(line)
        if heading:
            title = next((title for title, words in TEMPLATE_HEADINGS
                          if title in pending and words.search(heading.group(1))), None)
            if title:
                lines += ["", pending.pop(title), ""]
    for title, text in pending.items():
        lines += ["", f"## {title}", "", text]
    return "\n".join(lines).strip() + "\n"
