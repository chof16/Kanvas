#!/usr/bin/env python3
"""Joins the sources in page/ into kanvas.html. Edit the sources, never kanvas.html itself."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FOLDER = "page"
TARGET = "kanvas.html"
SOURCES = (
    "head.html",
    "css/base.css",
    "css/header.css",
    "css/graph.css",
    "css/board.css",
    "css/panel.css",
    "css/dialogs.css",
    "css/screens.css",
    "body.html",
    "script-open.html",
    "js/helpers.js",
    "js/model.js",
    "js/replay.js",
    "js/layout.js",
    "js/state.js",
    "js/storage.js",
    "js/undo-redo.js",
    "js/changes.js",
    "js/render.js",
    "js/graph-view.js",
    "js/board-view.js",
    "js/panel.js",
    "js/dialogs.js",
    "js/menus.js",
    "js/boards.js",
    "js/markdown.js",
    "js/welcome.js",
    "js/agents.js",
    "js/events.js",
    "js/memory.js",
    "js/wiring.js",
    "script-close.html",
)


def source_problems():
    folder = ROOT / FOLDER
    present = set()
    for path in folder.rglob("*"):
        name = path.relative_to(folder)
        if path.is_file() and not any(part.startswith(".") for part in name.parts):
            present.add(name.as_posix())
    missing = [f"{FOLDER}/{name} is listed in build_page.py but missing" for name in SOURCES if name not in present]
    unlisted = [f"{FOLDER}/{name} is not listed in build_page.py" for name in sorted(present.difference(SOURCES))]
    return missing + unlisted


def source_text(name):
    text = (ROOT / FOLDER / name).read_text(encoding="utf-8-sig")
    return text if text.endswith("\n") else text + "\n"


def joined(texts):
    return ("".join(texts).rstrip("\n") + "\n").encode("utf-8")


def build():
    problems = source_problems()
    if problems:
        sys.exit("\n".join(problems))
    return joined(source_text(name) for name in SOURCES)


def origin(number):
    before = 0
    for name in SOURCES:
        length = source_text(name).count("\n")
        if number <= before + length:
            return f"{FOLDER}/{name}:{number - before}"
        before += length
    return "no source, past the end of the sources"


def difference(current, built):
    current_lines, built_lines = current.split(b"\n"), built.split(b"\n")
    pairs = zip(current_lines, built_lines)
    shorter = min(len(current_lines), len(built_lines))
    number = next((at for at, (old, new) in enumerate(pairs, 1) if old != new), shorter + 1)

    def shown(lines):
        return ascii(lines[number - 1].decode("utf-8", "replace"))[:120] if number <= len(lines) else "nothing"

    return "\n".join((
        f"{TARGET} differs from its sources, first at line {number} ({origin(number)})",
        f"  {TARGET}: {shown(current_lines)}",
        f"  sources: {shown(built_lines)}",
        "Move any edit of kanvas.html into page/, then run: python build_page.py",
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help=f"write nothing; fail if {TARGET} is out of date")
    options = parser.parse_args()
    built = build()
    target = ROOT / TARGET
    if not options.check:
        target.write_bytes(built)
        return
    current = target.read_bytes() if target.is_file() else b""
    if current != built:
        sys.exit(difference(current, built))


if __name__ == "__main__":
    main()
