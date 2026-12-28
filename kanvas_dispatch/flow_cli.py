import argparse
import os
import shlex
import sys
import time

from kanvas_board.board import board_files
from kanvas_dispatch import dispatcher, flow_settings
from kanvas_dispatch.steps import launch_requests
from kanvas_dispatch.adapters import agent_runners, git_commands, orchestrator_host, worktrees
from kanvas_board.errors import KanvasError
from kanvas_dispatch.flow_errors import FlowError


def resolve_board(path):
    value = path or os.environ.get("KANVAS_BOARD")
    if value and not os.path.isabs(value):
        raise FlowError(f"Give the board as an absolute path, not '{value}'")
    value = value or board_files.find_board()
    if not value or not os.path.isfile(value):
        raise FlowError("No board found: set KANVAS_BOARD or pass --board with its absolute path")
    return value


def main_worktree(folder):
    return os.path.normpath(git_commands.git(folder, "worktree", "list", "--porcelain").splitlines()[0][len("worktree "):])


def build(args):
    board = resolve_board(args.board)
    repo = main_worktree(args.repo or os.path.dirname(board))
    path = flow_settings.settings_path(args.config, board, repo)
    config = flow_settings.load_config(path)
    state = os.path.abspath(args.state or flow_settings.default_state_dir(board, repo))
    if (os.path.realpath(state) + os.sep).startswith(os.path.realpath(repo) + os.sep):
        raise FlowError("The state folder must be outside the repository")
    command = config["orca_command"]

    def call(arguments):
        return worktrees.orca_call(command, arguments)

    runners = {"orca": agent_runners.OrcaRunner(call), "command": agent_runners.CommandRunner()}
    workspaces = worktrees.OrcaWorkspaces(repo, config["base_branch"], call, config["parent_worktree"])
    return dispatcher.Dispatcher(config, board, repo, state, workspaces, runners, config_path=path,
                                 host=orchestrator_host.OrcaHost(call))


def print_status(flow):
    print(f"State: {flow.state_dir}")
    for row in flow.store.rows("SELECT * FROM tasks ORDER BY task_id"):
        print(f"{row['task_id']}  {row['stage']}  loops {row['loops']}  {row['branch'] or ''}".rstrip())
        if row["feedback"]:
            print(f"    to fix first: {' '.join(row['feedback'].split())[:500]}")
    for run in flow.store.rows("SELECT * FROM runs WHERE state IN ('starting', 'running')"):
        worker = f", {run['handle']}" if run["handle"] else ""
        print(f"running: {run['task_id']} {run['role']} ({run['agent'] or 'tests'}{worker})")
    state = flow.orchestrator()
    health = f"not reachable: {state['problem']}" if state["down"] else "running" if state["handle"] else "not started"
    print(f"orchestrator: {health}" + (f", Run {state['run_id']}" if state["run_id"] else ""))
    for event in reversed(flow.store.rows("SELECT * FROM events ORDER BY id DESC LIMIT 15")):
        print(f"{time.strftime('%m-%d %H:%M', time.localtime(event['at']))}  {event['task_id']}  {event['kind']}")


def orchestrator_command(flow, args):
    if args.command == "launch":
        instructions = args.instructions
        if args.instructions_file:
            with open(args.instructions_file, encoding="utf-8") as f:
                instructions = f.read()
        run = flow.launch_step(args.id, args.role, args.model, (instructions or "").strip())
        if not run:
            print(f"{args.id}: the {args.role} was not started; the task on the board says why")
            return 1
        confirmed = f"started, worker {run['handle']}" if run["handle"] else "start not confirmed yet"
        print(f"{run['task_id']}: {run['role']} {confirmed}")
    elif args.command == "brief":
        with open(args.file, encoding="utf-8") as f:
            flow.write_brief(f.read())
    elif args.command == "orchestrator":
        flow.orchestrator_ready() if args.action == "ready" else flow.retire_orchestrator()
    else:
        flow.reload()
        task = flow.board_task(args.id)
        if not task:
            raise FlowError(f"There is no task {args.id} on the board")
        if args.command == "wait":
            if not flow.record_wait(task["id"], args.text):
                print(f"{task['id']}: the board already says why it waits")
        else:
            flow.orchestrator_question(task["id"], args.text)
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_exec"]:
        return agent_runners.exec_command(argv[1:])
    parser = argparse.ArgumentParser(
        prog="kanvas_flow.py",
        description="Run agents on approved Kanvas tasks, each in its own worktree and branch. "
                    "CI and merging are not automated, so a task with dependencies is not started.")
    parser.add_argument("--board", help="absolute path of the shared kanvas.json (default: $KANVAS_BOARD)")
    parser.add_argument("--repo", help="repository the worktrees belong to (default: the board's)")
    parser.add_argument("--config", help=f"settings (default: {flow_settings.CONFIG_FILE} in the repository, "
                                         "else your own file for this board)")
    parser.add_argument("--state", help="folder for the database and results (default: in your user state folder)")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    run = sub.add_parser("run", help="watch the board and dispatch")
    run.add_argument("--once", action="store_true", help="one pass, then exit")
    sub.add_parser("status", help="tasks, runs and the latest events")
    logs = sub.add_parser("logs", help="what a task's agents printed")
    logs.add_argument("id")
    resume = sub.add_parser("resume", help="let a stopped task try again")
    resume.add_argument("id")
    sub.add_parser("env", help="print the line that points a shell's agents at the shared board")
    launch = sub.add_parser("launch", help="start a task's next agent (the Orchestrator's command)")
    launch.add_argument("id")
    launch.add_argument("role", help=", ".join(launch_requests.LAUNCH_ROLES))
    launch.add_argument("--model", help="one of the allowed 'models'")
    extra = launch.add_mutually_exclusive_group()
    extra.add_argument("--instructions", help="extra instructions for the agent, not for the Reviewer")
    extra.add_argument("--instructions-file", help="the same, read from a file")
    for name, help_text in (("wait", "record on a task why it waits"), ("ask", "put a question to the human")):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("id")
        command.add_argument("text")
    brief = sub.add_parser("brief", help="replace the Orchestrator's brief, in one step")
    brief.add_argument("--file", required=True)
    own = sub.add_parser("orchestrator", help="ready: it took over; retire: replace it, its context is full")
    own.add_argument("action", choices=("ready", "retire"))
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1
    try:
        if args.command == "env":
            board = resolve_board(args.board)
            print(f"$env:KANVAS_BOARD = '{board}'" if os.name == "nt" else f"export KANVAS_BOARD={shlex.quote(board)}")
            return 0
        flow = build(args)
        try:
            if args.command == "run":
                flow.require_skills()
                lock = agent_runners.try_lock(os.path.join(flow.state_dir, "dispatcher.lock"))
                if not lock:
                    raise FlowError("Another dispatcher is already running for this board")
                defaults = f"built-in defaults (yours would be {flow_settings.user_config_path(flow.board_path, flow.repo)})"
                print(f"Board: {flow.board_path}\nState: {flow.state_dir}\n"
                      f"Config: {flow.config_path or defaults}", flush=True)
                try:
                    flow.tick() if args.once else flow.run_forever()
                except KeyboardInterrupt:
                    print("Stopped. Agents already started keep running; start again to collect them.")
                finally:
                    lock.close()
            elif args.command == "resume":
                chat = flow.orchestrator()["handle"]
                if chat and os.environ.get("ORCA_TERMINAL_HANDLE") == chat:
                    raise FlowError("Only the human resumes a stopped task")
                flow.resume(args.id.upper())
            elif args.command == "status":
                print_status(flow)
            elif args.command != "logs":
                with agent_runners.state_lock(os.path.join(flow.state_dir, "flow.lock")):
                    return orchestrator_command(flow, args)
            else:
                for row in flow.store.rows("SELECT * FROM logs WHERE run_key LIKE ? ORDER BY id",
                                           args.id.upper() + ":%"):
                    print(f"--- {row['run_key']}\n{row['text']}")
        finally:
            flow.close()
    except (FlowError, KanvasError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0
