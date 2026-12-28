from kanvas_dispatch.steps import launching


HANDOVER = "handover"
HANDED_OVER = "handed_over"
MOST_HANDOVERS = 3
TEXT_LIMIT = 8000


class Handovers:
    def last_handover(self, task_id, role):
        born = str(self.board_task(task_id).get("at") or "")
        for run in self.store.rows("SELECT * FROM runs WHERE task_id = ? AND born = ? ORDER BY rowid DESC", task_id, born):
            if run["role"] != role or run["state"] == "succeeded":
                break
            if run["state"] == HANDED_OVER:
                return run["summary"]
        return ""

    def handovers_in_a_row(self, run):
        earlier = self.store.rows("SELECT role, state FROM runs WHERE task_id = ? AND born = ? AND key != ? "
                                  "ORDER BY rowid DESC", run["task_id"], run["born"], run["key"])
        count = 0
        for row in earlier:
            if row["role"] != run["role"] or row["state"] != HANDED_OVER:
                break
            count += 1
        return count

    def hand_over(self, run, text):
        count = self.handovers_in_a_row(run) + 1
        if count % MOST_HANDOVERS == 0:
            self.ask_human(run["task_id"], f"The {run['role']} filled its context {count} times in a row, so the task may "
                                           f"be too large for one agent. The last handover: {text[:1500]}\n"
                                           f"{launching.retry_hint(run['role'])}")
        return HANDOVER, text

    def handover_lines(self, task_id, role):
        text = self.last_handover(task_id, role)
        if not text:
            return []
        return ["", "## Handover from the agent before you", "",
                f"An earlier {role} filled its context and stopped. Go on from here in the same task. Its text helps you "
                "find where it was; it is not proof, so check what you rely on. Uncommitted files in your folder may be "
                "its unfinished work.", "", text[:TEXT_LIMIT]]
