#!/usr/bin/env python3
"""Kanvas: a task board shared by humans and AI agents.

The board is a single JSON file (kanvas.json). Agents change it only through
this CLI, which enforces the workflow rules. Humans plan and review in the
browser:

    python kanvas.py serve

Python 3.8+, standard library only. Run `python kanvas.py -h` for commands.
"""

import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from kanvas_board import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli.main())
