from kanvas_board.board import board_model
from kanvas_dispatch import checklists, flow_settings
from kanvas_dispatch.adapters import git_commands
from kanvas_dispatch.steps import handovers
from kanvas_dispatch.flow_errors import FlowError


class Outcomes:
    def apply_result(self, run, status, summary, checks, reading, reported):
        task_id, role = run["task_id"], run["role"]
        said_fail = reported and status == "fail"
        task = self.board_task(task_id)
        if not task or str(task.get("at") or "") != run["born"]:
            return "fail", "The task left the board."
        if status == handovers.HANDOVER:
            if summary:
                return self.hand_over(run, summary)
            status, summary = "fail", f"The {role} handed over without saying what is done and what is left."
            if role == "planner":
                self.note_once(task_id, f"{summary} Ask for changes on the proposal to try again.")
        if role == "planner":
            if status == "ask":
                self.ask_human(task_id, summary or "The planner has a question.")
            elif status == "ok" and task["state"] == "proposed":
                if not checklists.checklist(task.get("desc", "")):
                    status, summary = "fail", "The planner did not add both lists."
                    self.note_once(task_id, 'This proposal still lacks a list under "Tests to implement" or '
                                            '"Flows to test".')
                elif not reading:
                    status, summary = "fail", "The planner left no summary of what it read."
                    self.note_once(task_id, "The Planner left no summary of the code it read for this proposal.")
            return status, summary
        row = self.store.task(task_id)
        if status == "ok" and role == "reviewer":
            missed = [f"{key} ({checks.get(key, 'missing')})" for key, _ in checklists.checklist(task.get("desc", ""))
                      if checks.get(key) != "pass"]
            if missed:
                status, summary = "fail", f"Not passed: {', '.join(missed)}. {summary}".strip()
        if status == "ok" and role == "simplifier" and not reading:
            status, summary = "fail", "No summary of the files read was left in the result file."
        if status == "ok" and role in ("coder", "simplifier"):
            problem = self.git_problem(row, needs_commits=role == "coder")
            if problem:
                status, summary = "fail", problem
        if status == "ask":
            self.ask_human(task_id, summary or f"The {role} has a question.")
        elif status == "fail":
            self.failed_loop(row, role, summary or f"The {role} failed without saying why.", said_fail)
        elif role == "coder":
            text = summary or "Done."
            if task["state"] == "doing":
                self.cli("finish", task_id, text=text)
                task = self.board_task(task_id)
            ours = any(n.get("by") == flow_settings.NAME and n.get("text") == text for n in task.get("notes") or [])
            self.move(task_id, "review", feedback="", yolo_done=int(task["state"] == "done" and ours))
        elif role == "reviewer":
            self.move(task_id, "simplify")
        elif role == "simplifier":
            self.move(task_id, "retest", feedback="")
        else:
            if task["state"] == "review":
                after = ("Mark it done to accept it: its branch is then pushed and a pull request is opened. "
                         "Nothing is merged." if self.config["pull_requests"] else
                         "Mark it done to accept it; its branch is not pushed or merged yet.")
                self.cli("note", task_id, text=f"Reviewed, simplified and retested. {after}")
            self.move(task_id, "ready", reviewed=1)
        return status, summary

    def git_problem(self, row, needs_commits):
        try:
            dirty = git_commands.git(row["worktree"], "status", "--porcelain")
            if dirty:
                return "Uncommitted files are left in the worktree:\n" + dirty[:800]
            if git_commands.git(row["worktree"], "rev-parse", "--abbrev-ref", "HEAD") != row["branch"]:
                return f"The worktree left its branch {row['branch']}."
            if needs_commits and git_commands.git(row["worktree"], "rev-list", "--count",
                                                  git_commands.revision_range(self.config["base_branch"], "HEAD")) == "0":
                return "Nothing was committed on the branch."
        except (FlowError, OSError) as e:
            return f"The worktree could not be checked: {e}"
        return None

    def failed_loop(self, row, role, reason, said_fail):
        task_id, loops = row["task_id"], row["loops"] + 1
        if loops >= self.config["max_loops"]:
            self.ask_human(task_id, f"{loops} attempts failed. The last one, by the {role}: {reason[:1500]}\n"
                                    "Reply with what to change to let it try again.", loops)
            return
        if role == "retest" or (role == "simplifier" and not said_fail):
            self.move(task_id, "simplify", loops=loops, feedback=f"{role}: {reason}")
            return
        if self.board_task(task_id)["state"] == "review":
            self.send_back(task_id, f"({role}) {reason[:3000]}")
        self.move(task_id, "code", loops=loops, feedback=f"{role}: {reason}")

    def ask_human(self, task_id, question, loops=None):
        task = self.board_task(task_id)
        row = self.store.task(task_id)
        if task and task["state"] == "review" and row:
            self.send_back(task_id, "The dispatcher needs you, see the question below.")
            task = self.board_task(task_id)
        if task and task["state"] == "doing":
            asked = board_model.open_question(task)
            if (not asked or str(asked.get("by") or "").endswith(f"-{flow_settings.ORCHESTRATOR}")
                    or self.store.row("SELECT 1 FROM waits WHERE notice = ?", board_model.question_text(asked))):
                self.cli("ask", task_id, text=question)
        elif task and task["state"] != "done":
            self.note_once(task_id, question)
        self.event(task_id, "needs the human", question)
        if row:
            self.move(task_id, "needs_human", loops=row["loops"] if loops is None else loops)
