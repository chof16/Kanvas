from kanvas_board.board import board_model
from kanvas_dispatch import checklists, flow_settings, naming
from kanvas_dispatch.flow_errors import FlowError


ACTIVE = ("worktree", "code", "review", "simplify", "retest")
STOPPED = {"ready": "is ready: what you held for it may start now",
           "needs_human": "stopped for the human: what you held for it may start now",
           "held": "is held, so it does not run for now: look again at what you made wait for it"}
ROLE_OF = {"code": "coder", "review": "reviewer", "simplify": "simplifier", "retest": "retest"}


class Stages:
    def advance(self, task_id):
        row = self.store.task(task_id)
        if (row and row["stage"] == "retest" and self.config["test_command"] and self.board_task(task_id)
                and not self.store.active_run(task_id)):
            self.step(task_id)

    def step(self, task_id, model=None, instructions=""):
        row = self.store.task(task_id)
        if row["stage"] == "worktree":
            self.make_worktree(row)
            row = self.store.task(task_id)
            if row["stage"] != "code":
                return
        task = self.board_task(task_id)
        role = ROLE_OF[row["stage"]]
        if role == "coder":
            if not checklists.checklist(task.get("desc", "")):
                self.ask_human(task_id, checklists.NO_LISTS)
                return
            if task["state"] == "todo":
                if board_model.unmet_deps(task, board_model.task_map(self.board)):
                    self.move(task_id, "queued")
                    return
                self.cli("start", task["id"], text=f"Plan: {flow_settings.NAME} works on it in the branch {row['branch']}.")
                task = self.board_task(task_id)
            self.store.update("tasks", task_id, started=1, mark=len(self.notes(task_id)))
            row = self.store.task(task_id)
        self.launch(task, role, row["worktree"], row, model=model, instructions=instructions)

    def make_worktree(self, row):
        task_id = row["task_id"]
        found = self.workspaces.find(task_id)
        if found and self.store.row("SELECT 1 FROM runs WHERE task_id = ? AND born != ? AND cwd = ?",
                                    task_id, row["born"], found[0]):
            return self.ask_human(task_id, f"An earlier task with this ID left the worktree of {found[1]}. "
                                           "Remove it and its branch, then reply.")
        if not found:
            existing = self.workspaces.branches(task_id)
            if existing:
                return self.ask_human(task_id, f"The branch {existing[0]} already exists without a worktree. "
                                               "Remove it or check it out, then reply.")
            if row["creating"]:
                return self.ask_human(task_id, "Creating its worktree did not complete. "
                                               "Check Orca, then reply to try again.")
            self.store.update("tasks", task_id, creating=1)
            problem = ""
            try:
                self.create_worktree(task_id, naming.branch_name(task_id, self.board_task(task_id)["title"]))
            except FlowError as e:
                problem = str(e)
                self.event(task_id, "error", problem)
            found = self.workspaces.find(task_id)
            if not found:
                return self.ask_human(task_id, "Its worktree could not be created. " + problem[:500] +
                                      "\nCheck Orca, then reply to try again.")
        self.move(task_id, "code", worktree=found[0], branch=found[1], creating=0)

    def create_worktree(self, task_id, branch):
        refusal = self.workspaces.create(branch)
        if refusal:
            self.event(task_id, "parent not set", refusal)
