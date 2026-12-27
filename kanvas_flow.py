#!/usr/bin/env python3
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from kanvas_dispatch import flow_cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(flow_cli.main())
