#!/usr/bin/env python3
import json
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager

DESCRIPTION = """Planned by the stub.

## Tests to implement
- the file is written (unit): proves the task did its work

## Flows to test
- Open the file: it names the task
"""


def folder():
    return os.environ["STUB_ORCA_DIR"]


@contextmanager
def state():
    path = os.path.join(folder(), "state.json")
    lock = sqlite3.connect(os.path.join(folder(), "state.lock"), timeout=30, isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        data = {"terminals": {}, "count": 0}
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        yield data
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    finally:
        lock.close()


def option(args, name):
    return args[args.index(name) + 1] if name in args else ""


def alive(terminal):
    return not os.path.exists(terminal["log"] + ".exit")


def scenario():
    path = os.path.join(folder(), "scenario.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def record(line):
    with open(os.path.join(folder(), "launches.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def failing(command):
    return command in scenario().get("fail_commands", [])


def answer(args):
    command = " ".join(args[:2])
    if scenario().get("closed"):
        return None, "runtime_unavailable"
    if failing(command):
        return None, f"{command} is set to fail"
    cwd = option(args, "--worktree")[len("path:"):]
    if command == "worktree create":
        repo, branch = option(args, "--repo")[len("path:"):], option(args, "--branch")
        path = os.path.join(folder(), "worktrees", option(args, "--name"))
        subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "-b", branch, path, option(args, "--base-branch")],
                       check=True, capture_output=True)
        record(f"worktree {branch}")
        with state() as data:
            data.setdefault("worktrees", {})[path] = {"displayName": option(args, "--name"),
                                                      "parent": option(args, "--parent-worktree") or None,
                                                      "args": args}
        return {"worktree": {"path": path, "branch": branch}}, None
    if command == "worktree show":
        with state() as data:
            return {"worktree": data.get("worktrees", {}).get(cwd, {})}, None
    if command == "worktree set":
        with state() as data:
            data.setdefault("worktrees", {}).setdefault(cwd, {})["displayName"] = option(args, "--display-name")
            data.setdefault("sets", []).append(args)
        return {}, None
    if command == "worktree rm":
        subprocess.run(["git", "-C", cwd, "worktree", "remove", cwd], check=True, capture_output=True)
        record(f"removed {os.path.basename(cwd)}")
        return {}, None
    if command == "agent launch":
        with state() as data:
            data["count"] += 1
            handle = f"term_{data['count']}"
            prompt = os.path.join(folder(), f"{handle}.prompt")
            log = os.path.join(folder(), f"{handle}.log")
            with open(prompt, "w", encoding="utf-8") as f:
                f.write(option(args, "--prompt"))
            with open(log, "w", encoding="utf-8") as out:
                proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "_agent", prompt, log,
                                         option(args, "--agent")], cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, start_new_session=True)
            data["terminals"][handle] = {"cwd": cwd, "pid": proc.pid, "log": log,
                                         "role": option(args, "--prompt").splitlines()[0].lstrip("# ").lower()}
        return {"launch": {"outcome": {"kind": "terminal", "handle": handle}}}, None
    if command == "terminal list":
        with state() as data:
            return {"terminals": [{"handle": handle, "tabId": handle, "leafId": "leaf",
                                   "agentIdentity": "claude" if alive(t) else None}
                                  for handle, t in data["terminals"].items() if t["cwd"] == cwd]}, None
    if command == "agent list":
        with state() as data:
            waiting = scenario().get("waiting", [])
            return {"agents": [{"paneKey": f"{handle}:leaf",
                                "state": "waiting" if t["role"] in waiting else "working" if alive(t) else "done"}
                               for handle, t in data["terminals"].items() if t["cwd"] == cwd]}, None
    if command == "terminal close":
        with state() as data:
            terminal = data["terminals"].pop(option(args, "--terminal"), None)
        if not terminal:
            return None, "terminal_not_found"
        if alive(terminal):
            try:
                os.killpg(terminal["pid"], signal.SIGTERM)
                record(f"killed {terminal['pid']}")
            except ProcessLookupError:
                pass
        return {}, None
    return None, f"unknown command {command}"


def agent(prompt_path, log, name):
    with open(prompt_path, encoding="utf-8") as f:
        prompt = f.read()
    role = prompt.splitlines()[0].lstrip("# ").lower()
    task = re.search(r"^- Task: (\S+?),", prompt, re.M).group(1)
    cwd = re.search(r"^- Folder: (.*)$", prompt, re.M).group(1)
    result = re.search(r"rename it to:\n\n    (.*)$", prompt, re.M).group(1)
    kanvas = shlex.split(re.search(rf"^    (.*) show {task}$", prompt, re.M).group(1))
    model = re.search(r"--as (\S+)", " ".join(kanvas)).group(1)
    record(f"start {task} {role} {name} {model} {os.getpid()}")
    time.sleep(scenario().get("seconds", {}).get(role, 0))
    while role in scenario().get("waiting", []):
        time.sleep(0.1)
    status, summary, checks = "ok", f"The stub {role} is done.", {}
    if role == "planner":
        path = os.path.join(folder(), f"{task}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(DESCRIPTION)
        subprocess.run([*kanvas, "edit", task, "--file", path, "-m", "Added both lists."], check=True)
    elif role == "coder":
        number = len([n for n in os.listdir(cwd) if n.startswith(task)]) + 1
        with open(os.path.join(cwd, f"{task}-{number}.txt"), "w", encoding="utf-8") as f:
            f.write(f"{task}\n")
        subprocess.run(["git", "-C", cwd, "add", "-A"], check=True)
        subprocess.run(["git", "-C", cwd, "commit", "-qm", f"{task} {number}"], check=True)
        subprocess.run([*kanvas, "note", task, f"Wrote {task}-{number}.txt"], check=True)
    elif role == "reviewer":
        outcomes = scenario().get("reviews", [])
        with state() as data:
            done = data.setdefault("reviews", {}).get(task, 0)
            data["reviews"][task] = done + 1
        status = outcomes[done] if done < len(outcomes) else "ok"
        verdict = "pass" if status == "ok" else "fail"
        checks = {key: verdict for key in re.findall(r"^- ([TF]\d+): ", prompt, re.M)}
        summary = "Looks right." if status == "ok" else "The file needs a fix."
    print(f"{role} for {task}: {status}")
    with open(result + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"status": status, "summary": summary, "checks": checks,
                   "reading": f"{role} read {task}: nothing to reuse yet."}, f)
    os.replace(result + ".tmp", result)


def main(args):
    if args[:1] == ["_agent"]:
        try:
            agent(*args[1:])
        finally:
            with open(args[2] + ".exit", "w", encoding="utf-8"):
                pass
        return 0
    if args[:2] == ["terminal", "read"]:
        with state() as data:
            terminal = data["terminals"].get(option(args, "--terminal"))
        if terminal:
            with open(terminal["log"], encoding="utf-8") as f:
                sys.stdout.write(f.read())
        return 0
    result, error = answer(args)
    print(json.dumps({"ok": not error, "result": result, "error": {"message": error} if error else None}))
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
