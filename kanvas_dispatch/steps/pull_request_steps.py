from kanvas_dispatch import checklists
from kanvas_dispatch.adapters import git_commands, pull_requests
from kanvas_dispatch.flow_errors import FlowError


STEPS_AFTER_CODER = (("reviewer", "the review"), ("simplifier", "the Simplifier"), ("retest", "the retest"))


class PullRequestSteps:
    def last_success(self, row, role):
        return self.store.row("SELECT rowid, * FROM runs WHERE task_id = ? AND born = ? AND role = ? "
                              "AND state = 'succeeded' ORDER BY rowid DESC LIMIT 1", row["task_id"], row["born"], role)

    def missing_step(self, row):
        coder = self.last_success(row, "coder")
        if coder:
            for role, step in STEPS_AFTER_CODER:
                run = self.last_success(row, role)
                if not run or run["rowid"] < coder["rowid"]:
                    return step
        return "the Coder"

    def open_pull_request(self, task_id):
        row, task = self.store.task(task_id), self.board_task(task_id)
        if not self.config["pull_requests"] or not task or str(task.get("at") or "") != row["born"]:
            return
        branch = row["branch"]
        try:
            remote, base = pull_requests.remote_and_branch(self.repo, self.config["base_branch"])
            pull_requests.push_branch(self.repo, remote, branch)
            url = pull_requests.pull_request(self.repo, remote, base, branch, f"{task['title']} ({task['id']})",
                                             self.pull_request_body(task, row))
        except (FlowError, OSError) as e:
            self.note_accepted(task_id, f"No pull request yet. {e}\nThe branch {branch} stays as it is. To try "
                                        f"again, restart the dispatcher or run `kanvas_flow.py resume {task['id']}`.")
            self.store.update("tasks", task_id, pr="failed")
            self.event(task_id, "pull request failed", str(e))
            return
        self.note_accepted(task_id, f"Pull request: {url}")
        self.store.update("tasks", task_id, pr="opened")
        self.event(task_id, "pull request", url)

    def pull_request_body(self, task, row):
        coder, reviewer, retest = (self.last_success(row, role) for role in ("coder", "reviewer", "retest"))
        summary = f"{task['title']} ({task['id']})\n\n{coder['summary'] if coder else ''}".strip()
        checked = "\n".join(f"- {key}: {item}" for key, item in checklists.checklist(task.get("desc", "")))
        command = " ".join("python" if part == "{python}" else part for part in self.config["test_command"])
        rerun = f"`{command}`" if command else "the Reviewer's retest"
        untested = []
        if reviewer and retest:
            for since, until, what, when in (
                    (reviewer["head"], retest["head"],
                     f"The review did not see these commits, and only {rerun} ran after them",
                     "between the review and the retest"),
                    (retest["head"], row["branch"], "Nothing tested these commits, made after the retest",
                     "after the retest")):
                if not since or not until:
                    untested.append(f"It is not recorded whether commits were made {when}.")
                    continue
                span = git_commands.revision_range(since, until)
                subjects = git_commands.git(self.repo, "log", "--reverse", "--format=%s", span).splitlines()
                if subjects:
                    untested.append(f"{what}: {'; '.join(subjects)}")
        untested.append("Kanvas Flow does not wait for or read CI.")
        return pull_requests.fill_template(pull_requests.pull_request_template(self.repo, row["branch"]), (
            ("Summary", summary),
            ("Tests and flows", f"Passed in review:\n{checked}"),
            ("Not tested", "\n".join(f"- {line}" for line in untested))))
