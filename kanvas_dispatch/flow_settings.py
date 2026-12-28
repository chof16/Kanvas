import hashlib
import json
import os

from kanvas_board import text_files
from kanvas_dispatch import naming
from kanvas_dispatch.flow_errors import FlowError


HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KANVAS_PY = os.path.join(HERE, "kanvas.py")
FLOW_PY = os.path.join(HERE, "kanvas_flow.py")
NAME = "kanvas-flow"
CONFIG_FILE = "kanvas-flow.json"
AGENT_ROLES = ("planner", "coder", "reviewer", "simplifier")
ORCHESTRATOR = "orchestrator"
ROLES = (ORCHESTRATOR, *AGENT_ROLES)
MODELS = ["claude-opus-5-6", "claude-sonnet-5-6"]
RETIRED = ("parallel",)
DEFAULT_ROLE = {"runner": "orca", "agent": "claude", "model": "claude-sonnet-5-6", "effort": "high",
                "reader": "claude-haiku-5-5"}
DEFAULTS = {
    "models": MODELS,
    "max_loops": 3,
    "base_branch": "origin/main",
    "poll_seconds": 5,
    "start_grace_seconds": 30,
    "idle_grace_seconds": 900,
    "run_timeout_seconds": 7200,
    "test_command": [],
    "share_summaries": False,
    "pull_requests": False,
    "skills_folder": "~/.agents/skills",
    "orca_command": "orca",
    "parent_worktree": None,
    "roles": {ORCHESTRATOR: dict(DEFAULT_ROLE, model="claude-opus-5-6"),
              **{role: DEFAULT_ROLE for role in AGENT_ROLES}},
}


def load_config(path=None):
    config = json.loads(json.dumps(DEFAULTS))
    ignored = []
    if path:
        try:
            data = json.loads(text_files.read_text_file(path))
            roles = data.pop("roles", {})
            ignored = [key for key in RETIRED if key in data]
            for key in ignored:
                del data[key]
            unknown = sorted(set(data) - set(config)) + sorted(set(roles) - set(ROLES))
            unknown += sorted({key for settings in roles.values() for key in set(settings) - set(DEFAULT_ROLE)})
        except (OSError, ValueError, AttributeError, TypeError) as e:
            raise FlowError(f"Cannot read the config {path}: {e}")
        if unknown:
            raise FlowError(f"Unknown setting in {path}: {', '.join(unknown)}")
        config.update(data)
        for role, settings in roles.items():
            if settings.get("agent", DEFAULT_ROLE["agent"]) != DEFAULT_ROLE["agent"]:
                config["roles"][role].update(model="", effort="", reader="")
            config["roles"][role].update(settings)
    config["ignored"] = ignored
    if not isinstance(config["max_loops"], int) or config["max_loops"] < 1:
        raise FlowError("'max_loops' must be a whole number of 1 or more")
    models = config["models"]
    if not isinstance(models, list) or not models or not all(isinstance(model, str) and model for model in models):
        raise FlowError("'models' must be a list of model names")
    for key in ("share_summaries", "pull_requests"):
        if not isinstance(config[key], bool):
            raise FlowError(f"'{key}' must be true or false")
    folder = config["skills_folder"]
    if not isinstance(folder, str) or not os.path.isabs(os.path.expanduser(folder)):
        raise FlowError("'skills_folder' must be an absolute path, or one that starts with ~")
    parent = config["parent_worktree"]
    if parent is not None and not names_a_worktree(parent):
        raise FlowError(f"'parent_worktree' in {path} must be 'none', an Orca worktree selector such as "
                        "'branch:main' or 'path:/folder', or an absolute path")
    for role, settings in config["roles"].items():
        if not all(isinstance(value, str) for value in settings.values()):
            raise FlowError(f"Role {role}: every setting must be text")
        if settings["effort"] and not settings["model"]:
            raise FlowError(f"Role {role}: 'effort' needs a 'model'")
        if settings["model"] and settings["model"] not in models:
            raise FlowError(f"Role {role}: the model '{settings['model']}' is not allowed. 'models' allows "
                            f"{', '.join(models)}; add it there to use it.")
    return config


def names_a_worktree(value):
    if not isinstance(value, str):
        return False
    if value.startswith(naming.PARENT_SELECTORS):
        return value.partition(":")[2] != ""
    return value == "none" or os.path.isabs(os.path.expanduser(value))


def user_folder(windows_variable, variable, default):
    if os.name == "nt":
        root = os.environ.get(windows_variable) or os.path.expanduser("~")
    else:
        root = os.environ.get(variable) or os.path.expanduser(default)
    return os.path.join(root, NAME)


def state_root():
    if os.environ.get("KANVAS_FLOW_HOME"):
        return os.environ["KANVAS_FLOW_HOME"]
    return user_folder("LOCALAPPDATA", "XDG_STATE_HOME", "~/.local/state")


def board_key(board, repo):
    digest = hashlib.sha1(os.path.realpath(board).encode("utf-8")).hexdigest()[:10]
    return f"{os.path.basename(repo)}-{digest}"


def default_state_dir(board, repo):
    return os.path.join(state_root(), board_key(board, repo))


def user_config_path(board, repo):
    return os.path.join(user_folder("APPDATA", "XDG_CONFIG_HOME", "~/.config"), f"{board_key(board, repo)}.json")


def settings_path(explicit, board, repo):
    if explicit:
        return os.path.abspath(explicit)
    found = (os.path.join(repo, CONFIG_FILE), user_config_path(board, repo))
    return next((path for path in found if os.path.isfile(path)), None)
