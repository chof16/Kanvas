from kanvas_dispatch.flow_errors import FlowError, Refused


SENDER_TITLE = "kanvas-flow"


class OrcaHost:
    def __init__(self, call):
        self.call = call

    def terminals(self, cwd):
        return self.call(["terminal", "list", "--worktree", f"path:{cwd}"]).get("terminals", [])

    def chats(self, cwd):
        return [t["handle"] for t in self.terminals(cwd) if t.get("agentIdentity")]

    def alive(self, cwd, handle):
        try:
            return handle in self.chats(cwd)
        except FlowError:
            return None

    def sender(self, cwd, known):
        if known and any(t.get("handle") == known for t in self.terminals(cwd)):
            return known
        made = self.call(["terminal", "create", "--worktree", f"path:{cwd}", "--title", SENDER_TITLE, "--keep-open"])
        handle = (made.get("terminal") or {}).get("handle")
        if not handle:
            raise FlowError("orca terminal create returned no terminal handle")
        return handle

    def has_run(self, run_id):
        try:
            self.call(["orchestration", "run-show", "--id", run_id])
        except Refused:
            return False
        return True

    def create_run(self, sender, objective):
        made = self.call(["orchestration", "run-create", "--environment", "local", "--objective", objective,
                          "--from", sender])
        if not made.get("runId"):
            raise FlowError("orca orchestration run-create returned no Run")
        return made["runId"]

    def start_orchestrator(self, cwd, agent, model, effort, prompt):
        args = ["agent", "launch", "--agent", agent, "--worktree", f"path:{cwd}", "--surface", "terminal",
                "--prompt", prompt]
        if model:
            args += ["--model", model] + (["--effort", effort] if effort else [])
        result = self.call(args)
        launch = result.get("launch") or result
        handle = (launch.get("outcome") or {}).get("handle") or result.get("agentTerminalHandle")
        if not handle:
            raise FlowError("orca agent launch returned no terminal handle")
        return handle

    def send(self, sender, run_id, subject, body):
        sent = self.call(["orchestration", "send", "--from", sender, "--to", f"run:{run_id}", "--type", "handoff",
                          "--subject", subject, "--body", body])
        return sent.get("warnings") or []

    def close(self, handle):
        try:
            self.call(["terminal", "close", "--terminal", handle, "--tab"])
        except FlowError:
            return False
        return True
