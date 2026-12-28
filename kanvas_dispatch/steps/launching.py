import os
import re
import sys

from kanvas_board.board import board_model
from kanvas_dispatch import checklists, flow_settings
from kanvas_dispatch.steps import skills
from kanvas_dispatch.adapters import agent_runners, git_commands
from kanvas_dispatch.flow_errors import FlowError, Refused


ROLE_RULES = {
    "planner": 'End the description with a list under "## Tests to implement" and one under "## Flows to test". '
               "Change and commit nothing in your folder.",
    "coder": "Read a file yourself before you edit it, whatever a summary says.",
    "reviewer": "Read the actual diff of the branch against where it started yourself. Never judge it from a summary.",
    "simplifier": "Your reading summary says what each changed file does and what needs refactoring. "
                  "Read a file yourself before you edit it.",
}
SUMMARY_REQUIRED = ("planner", "simplifier")


def retry_hint(role):
    return "Ask for changes on the proposal to try again." if role == "planner" else "Reply to try again."


def without_opinions(notes):
    replied = [any(later.get("by") == "human" for later in notes[index + 1:]) for index in range(len(notes))]
    return [note for note, answered in zip(notes, replied)
            if not str(note.get("by") or "").endswith(f"-{flow_settings.ORCHESTRATOR}")
            or answered and str(note.get("text", "")).startswith(board_model.QUESTION)]


class Launching:
    def launch(self, task, role, cwd, row, key=None, model=None, instructions=""):
        born = str(task.get("at") or "")
        if not key:
            number = self.store.row("SELECT COUNT(*) AS n FROM runs WHERE task_id = ? AND born = ? AND role = ?",
                                    task["id"], born, role)["n"] + 1
            key = f"{task['id']}:{role}:{born}:{number}"
        result = os.path.join(self.state_dir, "results", re.sub(r"[^A-Za-z0-9._-]+", "-", key) + ".json")
        command = None
        if role == "retest" and self.config["test_command"]:
            runner, settings = "command", {"agent": "", "model": "", "effort": ""}
            command = [sys.executable if a == "{python}" else a for a in self.config["test_command"]]
        else:
            settings = self.config["roles"]["reviewer" if role == "retest" else role]
            settings = dict(settings, model=model) if model else settings
            runner = settings["runner"]
        spec = agent_runners.RunSpec(key, task["id"], role, settings["agent"], settings["model"], settings["effort"], cwd,
                                     "" if command else self.prompt(task, role, settings, cwd, result, row, instructions),
                                     result, command)
        head = git_commands.git(cwd, "rev-parse", "HEAD")
        if os.path.exists(result):
            os.remove(result)
        self.store.write("INSERT INTO runs (key, task_id, born, role, state, runner, agent, model, effort, cwd, "
                         "result_path, started, head) VALUES (?, ?, ?, ?, 'starting', ?, ?, ?, ?, ?, ?, ?, ?)",
                         key, task["id"], born, role, runner, spec.agent, spec.model, spec.effort, cwd, result,
                         self.clock(), head)
        self.event(task["id"], f"{role} starting", run=key)
        try:
            handle = self.runners[runner].start(spec)
        except Refused as e:
            with self.store.atomic():
                self.end_run(self.store.active_run(task["id"]), "failed", str(e))
                self.ask_human(task["id"], f"The {role} could not be started: {str(e)[:800]}\n{retry_hint(role)}")
            return
        except (FlowError, OSError) as e:
            self.event(task["id"], "start unconfirmed", str(e), key)
            return
        self.store.update("runs", key, state="running", handle=handle)

    def prompt(self, task, role, settings, cwd, result, row, instructions):
        name = "reviewer" if role == "retest" else role
        text = self.skill(name)
        if not text:
            raise FlowError(f"The skill {skills.skill_name(name)} is missing or empty")
        command = f'"{sys.executable}" "{flow_settings.KANVAS_PY}" --board "{self.board_path}" --as {settings["agent"]}-{name}'
        task_id = task["id"]
        lines = [text, "", "## Your assignment", "", f"- Task: {task_id}, {task['title']}", f"- Folder: {cwd}"]
        if row:
            lines.append(f"- Branch: {row['branch']}, started from {self.config['base_branch']}")
        if role == "retest":
            lines.append("- This is the retest after Simplifier: run the tests and report. Change nothing.")
        description = task.get("desc") or "(none)"
        lines += ["- Everything you need is here and on the board. Do not depend on a memory or chat service.",
                  "", "Description:", "", description if name == "reviewer" else description[:6000]]
        checks = checklists.checklist(task.get("desc", "")) if role in ("coder", "reviewer", "simplifier") else []
        if checks:
            lines += ["", "Approved tests and flows, by ID:", ""] + [f"- {key}: {item}" for key, item in checks]
        notes = task.get("notes") or []
        if name == "reviewer":
            notes = without_opinions(notes)
        notes = [f"- {n.get('by')}: {n.get('text')}"[:1000] for n in notes[-8:]]
        if notes:
            lines += ["", "Latest notes on the board:", ""] + notes
        if role in ("coder", "simplifier") and row and row["feedback"]:
            lines += ["", "Fix this first:", "", row["feedback"][:4000]]
        lines += self.handover_lines(task_id, role)
        if instructions and name != "reviewer":
            lines += ["", "## From the Orchestrator", "", instructions[:4000]]
        lines += self.reading_lines(settings["reader"], settings["agent"])
        lines += ["", "## Rules that always apply", "", f"- {ROLE_RULES[name]}"]
        lines += ["", "## Board", "", "Use exactly this command and this board, never another copy of the board.", ""]
        if name == "reviewer":
            lines += ["Do not run `show`: it prints notes that are not for the Reviewer. The task, its lists and its "
                      "notes are above.", ""]
        else:
            lines.append(f"    {command} show {task_id}")
        lines.append(f'    {command} note {task_id} "..."')
        if role == "planner":
            lines += [f'    {command} edit {task_id} --file DESCRIPTION.md -m "What changed"',
                      f'    {command} propose GROUP "Title" --file DESCRIPTION.md', "",
                      "Write DESCRIPTION.md outside the repository."]
        lines += ["", "Do not run start, finish or pause: the dispatcher moves the task.", "",
                  "## Result file", "", "When you are done, write this JSON to a temporary file and rename it to:", "",
                  f"    {result}", ""]
        if role == "reviewer":
            example = ", ".join(f'"{key}": "pass"' for key, _ in checks)
            lines += [f'    {{"status": "ok", "summary": "...", "reading": "...", "checks": {{{example}}}}}', "",
                      'Give every ID above "pass", "fail" or "not run". Only "pass" for all of them lets the task go on.']
        else:
            lines.append('    {"status": "ok", "summary": "...", "reading": "..."}')
        needed = "Required" if role in SUMMARY_REQUIRED else "Optional"
        lines += ['status is "ok", "fail", "ask" (the summary is then your question for the human), or "handover".',
                  'Use "handover" when your context is almost full and work is left. The summary is then for the agent '
                  "that replaces you in this folder: what is done, what is left, the decisions and why, the files that "
                  "matter, and what failed. It does not count as a failed attempt.",
                  f'reading is the Markdown summary of the files you read, naming each file. {needed}.',
                  "", "## Reporting", "",
                  "- Write the result file first. It decides what happens to the task.",
                  "- Then send your one worker_done exactly as your Orca preamble says: outcome succeeded when you "
                  "finished or handed over, failed when you could not. Do not end your turn without it.",
                  "- When you cannot go on without an answer, ask your coordinator with `orca orchestration ask`. It "
                  "is the Orchestrator, which answers or takes the question to the human.", ""]
        return "\n".join(lines)

    def spec_of(self, run):
        return agent_runners.RunSpec(run["key"], run["task_id"], run["role"], run["agent"], run["model"], run["effort"], run["cwd"],
                                     "", run["result_path"], None)
