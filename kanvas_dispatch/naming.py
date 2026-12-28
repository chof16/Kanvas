import os
import re
import unicodedata


BRANCH_PREFIX = "tarea/"
PARENT_SELECTORS = ("id:", "path:", "branch:", "name:", "issue:", "identity:", "folder:", "worktree:")


def parent_selector(setting, started_from):
    if setting == "none":
        return None
    if setting is None:
        return f"id:{started_from}" if started_from else None
    return setting if setting.startswith(PARENT_SELECTORS) else f"path:{os.path.expanduser(setting)}"


def role_name(task_id, role):
    return f"{task_id} · {role.title()}"


def slugify(title, limit=40):
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:limit].strip("-") or "task"


def branch_name(task_id, title):
    return f"{BRANCH_PREFIX}{task_id}-{slugify(title)}"
