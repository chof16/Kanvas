#!/usr/bin/env python3
import json
import os
import subprocess
import sys


def stored(name, missing):
    path = os.path.join(os.environ["STUB_GH_DIR"], name)
    if not os.path.isfile(path):
        return missing
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def store(name, data):
    with open(os.path.join(os.environ["STUB_GH_DIR"], name), "w", encoding="utf-8") as f:
        json.dump(data, f)


def option(args, name):
    return args[args.index(name) + 1]


def main(args):
    command = " ".join(args[:2])
    body = sys.stdin.read()
    store("calls.json", stored("calls.json", []) + [{"command": command, "args": args, "body": body}])
    refusal = stored("refuse.json", {}).get(command)
    if refusal:
        print(refusal, file=sys.stderr)
        return 1
    pulls = stored("pulls.json", [])
    head, base = option(args, "--head"), option(args, "--base")
    if command == "pr list":
        print(json.dumps([pull for pull in pulls if (pull["head"], pull["base"]) == (head, base)]))
        return 0
    tip = subprocess.run(["git", "rev-parse", f"refs/heads/{head}"], capture_output=True, check=True, text=True)
    url = f"https://github.test/owner/repo/pull/{len(pulls) + 1}"
    store("pulls.json", pulls + [{"url": url, "head": head, "base": base, "state": "OPEN",
                                  "headRefOid": tip.stdout.strip(), "isCrossRepository": False}])
    print(url)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
