import os

from kanvas_dispatch import flow_settings, naming
from kanvas_dispatch.adapters import git_commands
from kanvas_dispatch.flow_errors import FlowError, Refused


ROLE_NAMES = (*flow_settings.AGENT_ROLES, "retest", "ready")


class RoleDisplay:
    def working_places(self):
        runs = self.store.rows("SELECT * FROM runs WHERE state IN ('starting', 'running')")
        ready = self.store.rows("SELECT * FROM tasks WHERE stage = 'ready' AND worktree IS NOT NULL")
        return ([(run["task_id"], run["cwd"], run["role"], run["key"]) for run in runs]
                + [(row["task_id"], row["worktree"], "ready", "ready") for row in ready])

    def show_role(self, place):
        task_id, path, role, moment = place
        if self.named.get(path) == moment or not os.path.isdir(path):
            return
        try:
            current = self.workspaces.display_name(path)
            wanted = naming.role_name(task_id, role)
            if current not in (None, wanted) and current in self.replaceable_names(task_id, path):
                self.workspaces.rename(path, wanted)
        except FlowError as e:
            self.event(task_id, "role not shown", str(e), once=True)
            if not isinstance(e, Refused):
                return
        self.named[path] = moment

    def replaceable_names(self, task_id, path):
        branch = git_commands.git(path, "rev-parse", "--abbrev-ref", "HEAD")
        automatic = ["", os.path.basename(path), branch, branch.replace("/", "-")]
        return automatic + [naming.role_name(task_id, role) for role in ROLE_NAMES]
