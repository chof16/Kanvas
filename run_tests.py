#!/usr/bin/env python3
"""Runs the tests in tests/ several at a time, each test class in a process of its own."""

import argparse
import collections
import concurrent.futures
import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve()
PATTERN = "test*.py"
SEARCHES_NEIGHBOUR_PORTS = ("test_open.OpenTests", "test_open.StoppedServiceTests")
PROBLEMS = {"failures": "failures", "errors": "errors", "skipped": "skipped",
            "expected failures": "expectedFailures", "unexpected successes": "unexpectedSuccesses"}


def flattened(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flattened(item)
        else:
            yield item


def tests_of(folder, filename):
    return list(flattened(unittest.TestLoader().discover(str(folder), pattern=filename)))


def class_name(test):
    return f"{type(test).__module__}.{type(test).__qualname__}"


def classes_in(folder):
    found = []
    for path in sorted(folder.glob(PATTERN)):
        counts = collections.Counter(map(class_name, tests_of(folder, path.name)))
        found += [{"file": path.name, "name": name, "tests": count} for name, count in counts.items()]
    return found


def run_class(folder, filename, name):
    unittest.installHandler()
    suite = unittest.TestSuite(test for test in tests_of(folder, filename) if class_name(test) == name)
    result = unittest.TextTestRunner().run(suite)
    counts = {problem: len(getattr(result, attribute)) for problem, attribute in PROBLEMS.items()}
    return {"passed": result.wasSuccessful(), "run": result.testsRun, **counts}


def in_child(folder, *request):
    scratch = Path(tempfile.mkdtemp(prefix="kanvas-tests-"))
    try:
        report = scratch / "report.json"
        command = [sys.executable, str(SCRIPT), "--tests", str(folder), "--report", str(report), *request]
        environment = dict(os.environ, KANVAS_STATE_DIR=str(scratch / "state"), KANVAS_FLOW_HOME=str(scratch / "flow"))
        with open(str(scratch / "output"), "w+b") as output:
            subprocess.call(command, cwd=str(folder.parent), env=environment, stdin=subprocess.DEVNULL,
                            stdout=output, stderr=subprocess.STDOUT)
            output.seek(0)
            text = output.read().decode("utf-8", "replace")
        found = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else None
        return found, text
    finally:
        shutil.rmtree(str(scratch), ignore_errors=True)


def say(*lines):
    print(*lines, sep="\n", file=sys.stderr, flush=True)


def run_all(folder, jobs):
    began = time.monotonic()
    interrupted = threading.Event()

    def interrupt(*_):
        interrupted.set()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        say("Stopping once the running tests end. Press Ctrl+C again to stop at once.")

    signal.signal(signal.SIGINT, interrupt)
    classes, errors = in_child(folder, "--list")
    if not classes:
        say(errors, f"No tests found in {folder}")
        return 1

    def run_one(item):
        if interrupted.is_set():
            return None
        started = time.monotonic()
        report, output = in_child(folder, "--run", item["file"], item["name"])
        return item, report, output, time.monotonic() - started

    totals = collections.Counter()
    failed = []

    def finished(group, workers):
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            futures = [pool.submit(run_one, item) for item in group]
            yield from filter(None, (future.result() for future in concurrent.futures.as_completed(futures)))

    largest_first = sorted(classes, key=lambda item: -item["tests"])
    shared = [item for item in largest_first if item["name"] not in SEARCHES_NEIGHBOUR_PORTS]
    alone = [item for item in largest_first if item["name"] in SEARCHES_NEIGHBOUR_PORTS]
    for item, report, output, seconds in itertools.chain(finished(shared, jobs), finished(alone, 1)):
        passed = bool(report and report["passed"])
        totals.update({key: report[key] for key in ("run", *PROBLEMS)} if report else {"errors": 1})
        say(f"{'ok' if passed else 'FAILED':6} {seconds:6.1f} s  {item['name']} ({item['tests']} tests)")
        if not passed:
            failed.append((item["name"], output))

    for name, output in failed:
        say("", "=" * 70, name, "=" * 70, output.rstrip())
    details = ", ".join(f"{key}={totals[key]}" for key in PROBLEMS if totals[key])
    verdict = "INTERRUPTED" if interrupted.is_set() else "FAILED" if failed else "OK"
    say("", f"Ran {totals['run']} tests in {time.monotonic() - began:.0f} s, {jobs} at a time: "
            f"{verdict}{f' ({details})' if details else ''}")
    return 130 if interrupted.is_set() else 1 if failed else 0


def positive(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j", "--jobs", type=positive, default=os.cpu_count() or 1,
                        help="how many test classes run at once (default: one for each processor)")
    parser.add_argument("--tests", type=Path, default=SCRIPT.parent / "tests", help="folder of the tests")
    parser.add_argument("--list", action="store_true", help="print each test class and its number of tests")
    parser.add_argument("--run", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--report", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    folder = options.tests.resolve()
    sys.argv = sys.argv[:1]
    if not (options.list or options.run):
        return run_all(folder, options.jobs)
    found = run_class(folder, *options.run) if options.run else classes_in(folder)
    if options.report:
        options.report.write_text(json.dumps(found), encoding="utf-8")
    else:
        for item in found:
            print(f"{item['tests']:4}  {item['name']}")
        print(f"{sum(item['tests'] for item in found):4}  in total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
