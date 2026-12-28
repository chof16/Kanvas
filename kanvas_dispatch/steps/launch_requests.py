from kanvas_dispatch import flow_settings
from kanvas_dispatch.steps import stages
from kanvas_dispatch.flow_errors import FlowError


LAUNCH_ROLES = (*flow_settings.AGENT_ROLES, "retest")
NO_INSTRUCTIONS = ("reviewer", "retest")


class LaunchRequests:
    def waiting(self):
        found = []
        for task in list(self.board["tasks"]):
            self.guard(task["id"], lambda task_id: found.extend(self.waiting_for(task_id)), task["id"])
        return found

    def waiting_for(self, task_id):
        task = self.board_task(task_id)
        if not task or self.store.active_run(task["id"]):
            return []
        task_id = task["id"]
        if task["state"] == "proposed":
            key = self.planner_wanted(task_id)
            return [(task_id, "planner", key)] if key and self.has_skill(task_id, "planner") else []
        role, _ = self.next_role(task_id)
        if not role or (role == "retest" and self.config["test_command"]) or not self.has_skill(task_id, role):
            return []
        born = str(task.get("at") or "")
        attempt = self.store.row("SELECT COUNT(*) AS n FROM runs WHERE task_id = ? AND born = ? AND role = ?",
                                 task_id, born, role)["n"]
        replies = sum(1 for note in task.get("notes") or [] if note.get("by") == "human")
        return [(task_id, role, f"{task_id}:{born}:{role}:{attempt}:{replies}")]

    def next_role(self, task_id):
        row = self.store.task(task_id)
        if not row or row["stage"] == "queued":
            problem = self.unready(task_id)
            return (None, problem) if problem else ("coder", None)
        if row["born"] != str(self.board_task(task_id).get("at") or ""):
            return None, "an earlier task with this ID is still tracked"
        if row["stage"] not in stages.ACTIVE:
            return None, f"it is at stage '{row['stage']}'"
        return stages.ROLE_OF.get(row["stage"], "coder"), None

    def collect(self, task_id):
        self.forget_replaced(task_id)
        if self.store.task(task_id):
            self.follow_board(task_id)
        run = self.store.active_run(task_id)
        if run:
            self.check_run(run["key"])

    def launch_step(self, task_id, role, model=None, instructions=""):
        if role not in LAUNCH_ROLES:
            raise FlowError(f"There is no role '{role}'. The roles are {', '.join(LAUNCH_ROLES)}")
        if model and model not in self.config["models"]:
            raise FlowError(f"The model '{model}' is not allowed. 'models' allows {', '.join(self.config['models'])}")
        if instructions and role in NO_INSTRUCTIONS:
            raise FlowError("The Reviewer gets no extra instructions: it judges the task, its lists and the diff")
        self.reload()
        task = self.board_task(task_id)
        if not task:
            raise FlowError(f"There is no task {task_id} on the board")
        task_id = task["id"]
        self.collect(task_id)
        running = self.store.active_run(task_id)
        if running:
            raise FlowError(f"{task_id} already has a running agent: the {running['role']}")
        if role == "planner":
            key = self.planner_wanted(task_id)
            if not key:
                raise FlowError(f"{task_id} does not wait for a planner")
            self.require_skill(role)
            self.plan(task_id, key, model, instructions)
        else:
            expected, problem = self.next_role(task_id)
            if not expected:
                raise FlowError(f"{task_id} cannot start: {problem}")
            if role != expected:
                raise FlowError(f"{task_id} waits for the {expected}, not the {role}")
            if role == "retest" and self.config["test_command"]:
                raise FlowError("The dispatcher runs the retest itself, with 'test_command'")
            self.require_skill("reviewer" if role == "retest" else role)
            row = self.store.task(task_id)
            if not row or row["stage"] == "queued":
                self.claim(task_id)
            self.step(task_id, model, instructions)
        run = self.store.active_run(task_id)
        if run and run["handle"]:
            self.show_role((task_id, run["cwd"], run["role"], run["key"]))
        return run

    def require_skill(self, role):
        if not self.skill(role):
            raise FlowError(f"The skill kanvas-{role} is missing or empty, so no {role} is started")
