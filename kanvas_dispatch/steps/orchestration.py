import json
import os
import sys

from kanvas_board.board import board_model
from kanvas_dispatch import flow_settings
from kanvas_dispatch.steps import stages
from kanvas_dispatch.adapters import git_commands
from kanvas_dispatch.flow_errors import FlowError, Refused


BRIEF_FILE = "brief.md"
LOG_NAME = "orchestrator"
DOWN_NOTE = f"{board_model.WAITING} Kanvas Flow cannot reach its Orchestrator, so nothing new starts."
BACK_NOTE = f"{board_model.WAITING} over. Kanvas Flow reaches its Orchestrator again."
SILENT = "Orca does not answer"
FAILURES_BEFORE_DOWN = 2
NOTE_LIMIT = 1000
REMIND_AFTER_SECONDS = 900
MOST_REMINDER_DOUBLINGS = 3


class Orchestration:
    def orchestrator(self):
        return self.store.row("SELECT * FROM orchestrator WHERE id = 1")

    def set_orchestrator(self, **values):
        sets = ", ".join(f"{name} = ?" for name in values)
        self.store.write(f"UPDATE orchestrator SET {sets} WHERE id = 1", *values.values())

    def orchestration_run(self):
        return self.orchestrator()["run_id"]

    def orchestration_caller(self):
        return self.orchestrator()["handle"]

    def orchestrator_ready(self):
        self.set_orchestrator(ready=1, failures=0, down=0, problem=None, told=None)

    def retire_orchestrator(self):
        self.set_orchestrator(retire=1)

    def brief_path(self):
        return os.path.join(self.state_dir, BRIEF_FILE)

    def write_brief(self, text):
        tmp = self.brief_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, self.brief_path())

    def read_brief(self):
        try:
            with open(self.brief_path(), encoding="utf-8", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return ""

    def keep_orchestrator(self):
        if not self.host:
            return
        state = self.orchestrator()
        if state["handle"] and not state["retire"]:
            alive = self.host.alive(state["cwd"], state["handle"])
            if alive is None:
                return self.orchestrator_silent(state)
            if state["silent"] is not None:
                self.set_orchestrator(silent=None)
            if alive:
                if state["ready"] and state["failures"]:
                    self.set_orchestrator(failures=0, problem=None)
                if state["down"]:
                    self.set_orchestrator(down=0)
                return
            if self.clock() - state["started"] < self.config["start_grace_seconds"]:
                return
            self.event(LOG_NAME, "chat ended")
            if not state["ready"]:
                self.forget_told(json.loads(state["told"] or "[]"))
                return self.orchestrator_failed("its chat ended before it took over")
            self.set_orchestrator(handle=None)
            state = self.orchestrator()
        if state["failures"] and self.clock() - state["tried"] < self.config["start_grace_seconds"]:
            return
        self.start_orchestrator()

    def orchestrator_silent(self, state):
        since = self.clock() if state["silent"] is None else state["silent"]
        values = {"silent": since}
        if self.clock() - since >= self.config["start_grace_seconds"]:
            values.update(down=1, problem=SILENT)
        self.set_orchestrator(**values)
        self.event(LOG_NAME, "failed", SILENT, once=True)

    def orchestrator_failed(self, problem):
        failures = self.orchestrator()["failures"] + 1
        values = {"failures": failures, "problem": problem[:500], "tried": self.clock(), "handle": None}
        if failures >= FAILURES_BEFORE_DOWN:
            values["down"] = 1
        self.set_orchestrator(**values)
        self.event(LOG_NAME, "failed", problem, once=True)

    def orchestrator_folder(self):
        digest = flow_settings.board_key(self.board_path, self.repo).rsplit("-", 1)[1]
        branch = f"{flow_settings.NAME}/{LOG_NAME}-{digest}"
        path = self.workspaces.at(branch)
        if not path or not os.path.isdir(path):
            ref = f"refs/heads/{branch}"
            if git_commands.git(self.repo, "for-each-ref", ref):
                git_commands.git(self.repo, "branch", "-d", branch)
            self.create_worktree(LOG_NAME, branch)
            path = self.workspaces.at(branch)
        if not path or not os.path.isdir(path) or os.path.samefile(path, self.repo):
            raise FlowError("its worktree could not be created")
        return path

    def start_orchestrator(self):
        settings = self.config["roles"][flow_settings.ORCHESTRATOR]
        text = self.skill(flow_settings.ORCHESTRATOR)
        if not text:
            return self.orchestrator_failed(f"the skill kanvas-{flow_settings.ORCHESTRATOR} is missing or empty")
        state = self.orchestrator()
        try:
            cwd = self.orchestrator_folder()
            turn_off_suggestions(cwd)
            for handle in self.host.chats(cwd):
                if not self.host.close(handle):
                    raise FlowError(f"an older Orchestrator chat ({handle}) could not be closed")
            sender = self.host.sender(cwd, state["sender"])
            run = state["run_id"]
            if not run or not self.host.has_run(run):
                run = self.host.create_run(sender, f"Kanvas Flow for {self.board_path}")
            self.set_orchestrator(cwd=cwd, sender=sender, run_id=run, handle=None, ready=0)
            prompt, told = self.orchestrator_prompt(text, run, cwd)
            handle = self.host.start_orchestrator(cwd, settings["agent"], settings["model"], settings["effort"], prompt)
        except (FlowError, OSError) as e:
            return self.orchestrator_failed(str(e))
        self.set_orchestrator(handle=handle, started=self.clock(), tried=self.clock(), retire=0, down=0, silent=None,
                              told=json.dumps([key for key, _, _ in told]))
        self.remember(told)
        self.event(LOG_NAME, "started")

    def command_line(self):
        command = f'"{sys.executable}" "{flow_settings.FLOW_PY}" --board "{self.board_path}" --repo "{self.repo}"'
        config = f' --config "{self.config_path}"' if self.config_path else ""
        return f'{command} --state "{self.state_dir}"{config}'

    def orchestrator_prompt(self, text, run, cwd):
        flow = self.command_line()
        agent = self.config["roles"][flow_settings.ORCHESTRATOR]["agent"]
        kanvas = (f'"{sys.executable}" "{flow_settings.KANVAS_PY}" --board "{self.board_path}" '
                  f"--as {agent}-{flow_settings.ORCHESTRATOR}")
        waiting = self.waiting()
        news = self.news(waiting)
        lines = [text, "", "## Your assignment", "", f"- Board: {self.board_path}",
                 f"- Folder: {cwd}. Change no file in it.",
                 f"- Your orchestration Run: {run}. Take it over first: `orca orchestration run-use --id {run}`. "
                 f"Then read what already reached it: `orca orchestration inbox --terminal run:{run} --limit 50 --full`.",
                 f"- Then say you are ready: `{flow} {LOG_NAME} ready`",
                 "", "## Commands", "",
                 f"    {kanvas} status", f"    {kanvas} show ID", f"    {flow} status",
                 f"    {flow} launch ID ROLE [--model MODEL] [--instructions-file FILE]",
                 f'    {flow} wait ID "why it waits"', f'    {flow} ask ID "question for the human"',
                 f"    {flow} brief --file FILE", f"    {flow} {LOG_NAME} retire",
                 "", "## Models", "",
                 f"- Allowed: {', '.join(self.config['models'])}.",
                 "- Defaults: " + ", ".join(f"{role} {self.config['roles'][role]['model'] or 'its agent default'}"
                                            for role in flow_settings.AGENT_ROLES) + ".",
                 "", "## This machine", "",
                 f"- {os.cpu_count()} CPU cores{memory_size()}. Check `free -h` and `nproc` before starting more. "
                 "Start few, and add more while there is room.",
                 "", "## Rules that always apply", "",
                 "- Start every agent with the launch command, never another way. Answer and steer workers with "
                 "`orca orchestration reply` and `send`.",
                 "- Handoff messages to your Run come from Kanvas Flow: they are the work to act on.",
                 "- You never approve a task, mark one done, push, merge, resume, or skip a review or a retest.",
                 "- Rewrite your brief after each decision.",
                 "", "## Your brief", "", self.read_brief() or "(none yet)",
                 "", "## Waiting for you now", ""]
        lines += [f"- {line}" for _, _, line in news] + [f"- {self.waiting_line(task_id, role)}"
                                                          for task_id, role, key in waiting if self.told(key)]
        if not waiting and not news:
            lines.append("- Nothing. Messages reach you as work arrives.")
        return "\n".join(lines + [""]), news

    def told(self, key):
        return bool(self.store.row("SELECT 1 FROM notices WHERE key = ?", key))

    def remember(self, news):
        with self.store.atomic():
            for key, task_id, _ in news:
                self.store.write("INSERT OR IGNORE INTO notices (key, task_id, at) VALUES (?, ?, ?)",
                                 key, task_id, self.clock())

    def forget_told(self, keys):
        with self.store.atomic():
            for key in keys:
                self.store.write("DELETE FROM notices WHERE key = ?", key)

    def waiting_line(self, task_id, role):
        row = self.store.task(task_id)
        line = f"{task_id} waits for the {role}: {self.board_task(task_id)['title']}"
        if self.last_handover(task_id, role):
            line += f". The last {role} filled its context and left a handover, which the next one gets"
        if row and row["feedback"]:
            line += f". To fix first: {' '.join(row['feedback'].split())[:NOTE_LIMIT]}"
        return line

    def wrote_on(self, task_id):
        return any(n.get("by") == self.orchestrator_name() for n in self.notes(task_id))

    def news(self, waiting):
        found = []
        for task_id, role, key in waiting:
            if not self.told(key):
                found.append((key, task_id, self.waiting_line(task_id, role)))
        for row in self.store.rows("SELECT * FROM tasks ORDER BY task_id") if waiting else []:
            if row["stage"] not in stages.STOPPED:
                continue
            task_id = row["task_id"]
            runs = self.store.row("SELECT COUNT(*) AS n FROM runs WHERE task_id = ?", task_id)["n"]
            key = f"ended:{task_id}:{row['born']}:{row['stage']}:{runs}"
            if not self.told(key):
                found.append((key, task_id, f"{task_id} {stages.STOPPED[row['stage']]}"))
        launchable = {task_id for task_id, _, _ in waiting}
        for task in self.board["tasks"]:
            if task["state"] == "done" or not (task["state"] == "proposed" or task["id"] in launchable
                                               or self.store.task(task["id"]) or self.wrote_on(task["id"])):
                continue
            for index, note in enumerate(task.get("notes") or []):
                key = f"note:{task['id']}:{task.get('at') or ''}:{index}:{note.get('at')}"
                if note.get("by") == "human" and not self.told(key):
                    text = str(note.get("text", ""))[:NOTE_LIMIT]
                    found.append((key, task["id"], f"{task['id']}: the human wrote: {text}"))
        return found

    def asks_the_human(self, task_id):
        notes = [note for note in self.notes(task_id) if not board_model.is_status(note)]
        return bool(notes) and notes[-1].get("by") != "human" and str(notes[-1].get("text", "")).startswith(board_model.QUESTION)

    def reminders(self, waiting):
        if self.store.row("SELECT 1 FROM runs WHERE state IN ('starting', 'running')"):
            return []
        last_end = self.store.row("SELECT MAX(ended) AS at FROM runs")["at"] or 0
        quiet_since = max(last_end, self.orchestrator()["started"] or 0)
        found = []
        for task_id, role, key in waiting:
            sent = self.store.row("SELECT COUNT(*) AS n, MAX(at) AS at FROM notices WHERE key = ? OR instr(key, ?) = 1",
                                  key, f"again:{key}:")
            if not sent["n"] or self.asks_the_human(task_id):
                continue
            pause = REMIND_AFTER_SECONDS * 2 ** min(sent["n"] - 1, MOST_REMINDER_DOUBLINGS)
            if self.clock() - max(sent["at"], quiet_since) >= pause:
                found.append((f"again:{key}:{sent['n']}", task_id,
                              f"{self.waiting_line(task_id, role)} (reminder: no agent runs, check again whether it can start)"))
        return found

    def notify(self, waiting):
        if not self.host:
            return
        state = self.orchestrator()
        if state["down"]:
            for task_id, _, _ in waiting:
                self.say_down(task_id, state["problem"])
            return
        if not state["handle"] or state["retire"]:
            return
        if state["ready"]:
            self.say_back()
        news = self.news(waiting) + self.reminders(waiting)
        if not news:
            return
        subject = f"Kanvas: {', '.join(sorted({task_id for _, task_id, _ in news}))}"
        try:
            sender = self.host.sender(state["cwd"], state["sender"])
        except FlowError as e:
            self.event(LOG_NAME, "message not sent", str(e), once=True)
            return
        if sender != state["sender"]:
            self.set_orchestrator(sender=sender)
        try:
            warnings = self.host.send(sender, state["run_id"], subject, "\n".join(line for _, _, line in news))
        except Refused as e:
            self.event(LOG_NAME, "message refused", str(e), once=True)
            return
        except FlowError as e:
            warnings = [f"The message was not confirmed: {e}"]
        for warning in warnings:
            self.event(LOG_NAME, "message held", str(warning), once=True)
        self.remember(news)

    def orchestrator_name(self):
        return f"{self.config['roles'][flow_settings.ORCHESTRATOR]['agent']}-{flow_settings.ORCHESTRATOR}"

    def orchestrator_note(self, task_id, text):
        if not any(n.get("text") == text for n in self.notes(task_id)):
            self.cli("note", task_id, text=text, by=self.orchestrator_name())

    def record_wait(self, task_id, reason):
        runs = self.store.row("SELECT COUNT(*) AS n FROM runs WHERE task_id = ?", task_id)["n"]
        replies = sum(1 for n in self.notes(task_id) if n.get("by") == "human")
        key = f"wait:{task_id}:{self.board_task(task_id).get('at') or ''}:{runs}:{replies}"
        if self.told(key):
            return False
        self.orchestrator_note(task_id, f"{board_model.WAITING} {reason}")
        self.remember([(key, task_id, reason)])
        return True

    def since_reply(self, task_id):
        notes = self.notes(task_id)
        replied = max((index for index, note in enumerate(notes) if note.get("by") == "human"), default=-1)
        return notes[replied + 1:]

    def orchestrator_question(self, task_id, text):
        text = text.strip()
        if text.startswith(board_model.QUESTION):
            text = text[len(board_model.QUESTION):].strip()
        question = f"{board_model.QUESTION} {text}"
        if not any(n.get("text") == question for n in self.since_reply(task_id)):
            command = "ask" if self.board_task(task_id)["state"] == "doing" else "note"
            self.cli(command, task_id, text=question, by=self.orchestrator_name())
        run = self.store.active_run(task_id)
        if run:
            self.store.update("runs", run["key"], question=len(self.notes(task_id)))

    def last_reach_note(self, task_id):
        texts = (str(n.get("text", "")) for n in reversed(self.notes(task_id)))
        return next((text for text in texts if text.startswith((DOWN_NOTE, BACK_NOTE))), "")

    def say_down(self, task_id, problem):
        task = self.board_task(task_id)
        if task and task["state"] != "done" and not self.last_reach_note(task_id).startswith(DOWN_NOTE):
            self.cli("note", task_id, text=f"{DOWN_NOTE} Agents already running go on. ({problem})")

    def say_back(self):
        for task in list(self.board["tasks"]):
            if task["state"] != "done" and self.last_reach_note(task["id"]).startswith(DOWN_NOTE):
                self.cli("note", task["id"], text=BACK_NOTE)


def turn_off_suggestions(folder):
    path = os.path.join(folder, ".claude", "settings.local.json")
    try:
        with open(path, encoding="utf-8") as f:
            settings = json.load(f)
    except FileNotFoundError:
        settings = {}
    except ValueError:
        return
    if isinstance(settings, dict):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(settings, promptSuggestionEnabled=False), f)


def memory_size():
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return ""
    return f" and {total / 1024 ** 3:.0f} GB of memory"
