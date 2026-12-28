import os
import sys


def state_file():
    """Where Kanvas remembers the open boards between runs: the user's own application state folder."""
    base = os.environ.get("KANVAS_STATE_DIR")
    if not base:
        if os.name == "nt":
            base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local"), "Kanvas")
        elif sys.platform == "darwin":
            base = os.path.expanduser("~/Library/Application Support/Kanvas")
        else:
            base = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kanvas")
    return os.path.join(base, "boards.json")
