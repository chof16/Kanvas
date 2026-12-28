from kanvas_board.board import board_model
from kanvas_dispatch import checklists, flow_settings


class BoardFollowing:
    def is_merged(self, task_id):
        row = self.store.task(task_id)
        return bool(row and row["merged_at"])

    def forget_replaced(self, task_id):
        task, row = self.board_task(task_id), self.store.task(task_id)
        if task and row and row["born"] != str(task.get("at") or "") and task["state"] == "todo":
            self.store.write("DELETE FROM tasks WHERE task_id = ?", task_id)

    def unready(self, task_id):
        task, row = self.board_task(task_id), self.store.task(task_id)
        if row and row["born"] != str(task.get("at") or ""):
            return "an earlier task with this ID is still tracked"
        if row and row["stage"] != "queued":
            return f"it is at stage '{row['stage']}'"
        if task["state"] not in (("todo", "doing") if row else ("todo",)):
            return "it is not an approved task that is waiting"
        if task["state"] == "todo":
            if board_model.unmet_deps(task, board_model.task_map(self.board)):
                return "its dependencies are not done"
            waiting = [d for d in task.get("deps", []) if not self.is_merged(d)]
            if waiting:
                self.event(task_id, "waiting for merge", ", ".join(waiting), once=True)
                return f"it waits for the merge of {', '.join(waiting)}"
        if not row and not checklists.checklist(task.get("desc", "")):
            self.note_once(task_id, checklists.NO_LISTS)
            return "its description lacks the two lists"
        return None

    def claim(self, task_id):
        row = self.store.task(task_id)
        if not row:
            born = str(self.board_task(task_id).get("at") or "")
            self.store.write("INSERT INTO tasks (task_id, born, stage) VALUES (?, ?, 'queued')", task_id, born)
            row = self.store.task(task_id)
        if row["stage"] == "queued":
            self.move(task_id, "code" if row["worktree"] else "worktree")

    def follow_board(self, task_id):
        with self.store.atomic():
            row = self.store.task(task_id)
            task = self.board_task(task_id)
            stage = row["stage"]
            if not task or str(task.get("at") or "") != row["born"]:
                if stage != "held":
                    self.hold(task_id, "the task left the board")
                return
            state, starter = task["state"], board_model.started_by(task)
            sent_back = self.human_note(row, "Sent back:")
            reply = self.human_note(row) if stage == "needs_human" else None
            running = self.store.active_run(task_id)
            if state == "proposed":
                if stage != "held":
                    self.hold(task_id, "it is a proposal again")
            elif state == "todo":
                if sent_back or reply:
                    self.again(task_id, sent_back or reply)
                elif row["started"] and stage != "held":
                    self.hold(task_id, "it was moved back to To do")
            elif state == "doing":
                if reply:
                    self.again(task_id, reply)
                elif starter == "human" and stage != "held":
                    self.hold(task_id, "the human took it")
                elif stage in ("review", "simplify", "retest", "ready") and not running:
                    self.move(task_id, "code")
            elif state == "review":
                if stage == "code" and not running and row["started"]:
                    self.move(task_id, "review")
            elif state == "done" and not row["yolo_done"] and stage not in ("ready", "held"):
                if running and self.finished_by_us(task, running):
                    return
                if row["worktree"]:
                    self.cancel(task_id, "the human marked it done")
                    self.move(task_id, "ready")
                else:
                    self.hold(task_id, "it was done without the dispatcher")

    def follow_acceptance(self, task_id):
        row, task = self.store.task(task_id), self.board_task(task_id)
        if not task or str(task.get("at") or "") != row["born"]:
            return
        if task["state"] != "done":
            if row["pr"] or row["yolo_done"]:
                self.store.update("tasks", task_id, pr=None, yolo_done=0)
            return
        if row["pr"] or row["yolo_done"] or not row["branch"] or self.store.active_run(task_id):
            return
        if not self.config["pull_requests"]:
            decision = "off"
        elif row["reviewed"]:
            decision = "pending"
        else:
            self.note_accepted(task_id, f"No pull request: the task was marked done before "
                                        f"{self.missing_step(row)} had finished. The branch {row['branch']} "
                                        "was not pushed.")
            decision = "skipped"
        self.store.update("tasks", task_id, pr=decision)

    def finished_by_us(self, task, run):
        result = self.read_result(run)
        return bool(result and run["role"] == "coder" and any(
            n.get("by") == flow_settings.NAME and n.get("text") == (result[1] or "Done.") for n in task.get("notes") or []))

    def hold(self, task_id, why):
        self.cancel(task_id, why)
        self.move(task_id, "held")
        self.event(task_id, "held", why)

    def again(self, task_id, feedback):
        self.cancel(task_id, "the human sent the task back")
        self.move(task_id, "queued", loops=0, feedback=feedback, started=0, creating=0, reviewed=0, yolo_done=0)
