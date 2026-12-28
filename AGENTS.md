# Working on Kanvas

Kanvas is a task board shared by humans and AI agents. This file is for agents and contributors changing Kanvas itself. The instructions Kanvas gives to agents in other projects live in `skill/SKILL.md`.

## Layout

| Path | What it is |
|------|------------|
| `kanvas.py` | The command people, services and skills run. It only starts `kanvas_board`. Python 3.8+, standard library only |
| `kanvas_board/` | The board, one module per subject. At the top, what everything shares and the entry point: `cli.py`, `installation.py`, `release.py`, `errors.py`, `text_files.py`, `user_state.py` |
| `kanvas_board/board/` | The board itself: the file (`board_files.py`), its rules (`board_model.py`) and its images (`image_files.py`) |
| `kanvas_board/commands/` | The commands that read and write the board, and `init` / `import` / `export` (`project_setup.py`, `canvas_import.py`, `snapshot_export.py`) |
| `kanvas_board/server/` | The server (`board_server.py`, `request_handler.py`), `serve` and `open`, the login service, Tailscale and the Engram proxy |
| `kanvas_board/activity/` | What agents did: `orca_activity.py`, `git_changes.py`, `agent_events.py` |
| `kanvas.html` | The whole browser board in one file: CSS, markup and JavaScript. Built from `page/` and committed, so using Kanvas needs no build |
| `page/` | The sources of `kanvas.html`, split by subject: the markup in `*.html`, the styles in `css/`, the script in `js/` |
| `build_page.py` | Joins `page/` into `kanvas.html`, in the order listed in its `SOURCES`; `--check` writes nothing and fails if the page is out of date. Python 3.8+, standard library only |
| `skill/SKILL.md` | Agent skill that `init` installs into projects |
| `kanvas_flow.py` | The command of the dispatcher that runs agents on approved tasks (this fork). It only starts `kanvas_dispatch`. Python 3.8+, standard library only |
| `kanvas_dispatch/` | The dispatcher, one module per subject; not part of the `kanvas-board` package. `dispatcher.py` holds the `Dispatcher` class, its state and the pass over the board. Beside it, what everything shares: the command line (`flow_cli.py`), the settings, the errors, the run store, names and checklists |
| `kanvas_dispatch/steps/` | The steps of a pass, each a class `Dispatcher` inherits (`planning.py`, `launching.py`, `run_checks.py` and others). `orchestration.py` keeps the board's Orchestrator and messages it, `launch_requests.py` is its `launch` command and `merged_cleanup.py` removes finished worktrees |
| `kanvas_dispatch/adapters/` | What talks to the outside: agents (`agent_runners.py`), Orca worktrees and the Orchestrator's chat (`worktrees.py`, `orchestrator_host.py`), git and GitHub (`git_commands.py`, `pull_requests.py`) |
| `kanvas-flow.json` | The dispatcher's settings: allowed models, retest command, agent and model per role |
| `tests/test_flow.py`, `tests/test_orchestrator.py`, `tests/stub_orca.py`, `tests/stub_gh.py` | Dispatcher tests, with a fake runner, stand-in `orca` and `gh` programs and a bare repository as the remote; they start no real agent and reach no network |
| `tests/test_lint.py` | The lint step: no command or link that gets `kanvas-board` from PyPI, the original project only credited in the README, no flag that weakens the browser, no comments in the dispatcher's files, the page build and the test runner, one place that looks up the shown card, no git range built inline in the dispatcher (`revision_range` refuses an empty end), no module over 800 lines (subfolders included), sibling modules imported as modules, no two files told apart by their absolute paths in the two packages, no agent started by the dispatcher outside `orchestration worker-start` and the one Orchestrator start, and a `kanvas.html` that matches its sources, each at most 800 lines, each script parsing on its own |
| `tests/test_page.py` | Tests for `build_page.py`, on a copy of the sources |
| `examples/sample.json` | Demo board, also used by the tests |
| `examples/drone.json` | The board in the README, its screenshots and the skill's examples |
| `tests/test_kanvas.py` | Test suite (`unittest`) |
| `run_tests.py` | Runs the suite several test classes at a time, each in a process of its own with temporary state folders. Python 3.8+, standard library only |
| `tests/test_modules.py` | The two packages: each module imports on its own, Python 3.8 grammar, the service command, the copy `init` installs, the built wheel (needs `uv`) and the dispatcher's test command |
| `tests/test_memory.py`, `tests/test_memory_browser.py`, `tests/fake_engram.py` | Tests of the Memory view and of the server's read-only Engram proxy, against a stand-in daemon |
| `tests/test_worktree.py` | Which board a git worktree, submodule or bare repository finds |
| `tests/test_open.py` | Tests for `kanvas open`, with a stand-in `systemctl` and `tailscale`; they start no real service |
| `tests/layout_stats.py`, `tests/fixtures/` | Graph clutter measurements and the boards they run on |
| `pyproject.toml` | The `kanvas-board` package, which installs the `kanvas` command. Its wheel holds `kanvas_board/`, `kanvas.py`, `kanvas.html` and `SKILL.md`. Its version comes from `VERSION` in `kanvas_board/release.py`, and the `VERSION` file must match. hatchling is needed only to build it |
| `tests/check_installed.py` | Runs an installed `kanvas` command through `init`, subfolders, `export`, `serve` (with a second project joining it) and the project copy |

## Rules

- **Zero dependencies.** `kanvas.py` and `kanvas_board/` use only the standard library and must run on Python 3.8 on Linux, macOS and Windows. `kanvas.html` loads nothing from the network.
- **Never edit `kanvas.html` by hand.** Edit its sources in `page/`, run `python build_page.py` and commit both. A new source goes in `SOURCES` in `build_page.py`. No source passes 800 lines, and each file in `js/` holds whole statements.
- **One format, two writers.** `kanvas_board/board/board_files.py` (`canonical`, `dumps`) and `page/js/model.js` (`canonical`, `serialize`) must produce byte-identical files. Change both together; `test_html_serializer_matches_python` checks it.
- **The CLI enforces the agent workflow.** Agents can propose, start, finish (with a summary), pause, note and add dependencies, and they can edit, withdraw and rewire proposals until a human approves them. Approving, changing approved tasks and marking done stay human-only, in the browser. Turning YOLO on approves the chain's proposals; a proposal an agent links into the chain later stays a proposal.
- **Only the dispatcher sends work back** from review to in progress. `send_back` lives in `kanvas_dispatch/dispatcher.py` and has no CLI command. The dispatcher starts and finishes its tasks through the CLI, under the same rules as agents, so dispatched agents only add notes and write their result file.
- **Only the dispatcher publishes, and only accepted work.** With `pull_requests` on, it pushes a task's branch and opens its pull request after the human marks it done. It never merges, never force-pushes and never pushes the base branch. It notes the result on the done task with its own function, because `note` refuses done tasks.
- **Done is not merged.** YOLO marks tasks done without review, so the dispatcher never starts a dependent task because its dependency is done.
- **The dispatcher keeps the rules; the Orchestrator decides.** Agents are Orca orchestration workers, started with `orchestration worker-start` through the `Runner` interface; the `command` runner only runs the retest command and starts no agent. The one other start is the Orchestrator's own chat, in `orchestrator_host.OrcaHost.start_orchestrator`. The result file, not a message, decides what happens to a task. No step may need a memory or cloud service.
- **Never turn the browser's sandbox or web security off**, in code, tests or workflows.
- **No comments** in `kanvas_flow.py`, `kanvas_dispatch/`, `build_page.py` and `run_tests.py`, or in `test_flow.py`, `test_orchestrator.py`, `stub_orca.py`, `stub_gh.py`, `test_lint.py`, `test_modules.py` and `test_page.py` under `tests/`; only shebangs, license headers and lint directives.
- **The dispatcher never runs an agent in the main clone**, and never deletes a worktree that holds changes or ignored files other than what can be rebuilt (`merged_cleanup.DISPOSABLE`). It removes a task's worktree and branch only when the task is done, reviewed, retested and merged into the base branch, and never with `--force`.
- **Role prompts are global skills**, `kanvas-<role>/SKILL.md` in `~/.agents/skills`: keep no copy in the repository. Tests use temporary skill folders, never the real one.
- **A new module goes in the subfolder of its subject.** `installation.py` and `flow_settings.py` stay at the top of their packages, because they find other files from their own path.
- **Import a sibling module, not its names** (`from kanvas_board.board import board_files`, then `board_files.mutate`), except exception classes. A test patches a name in the module that owns it, and a copied name would not see the patch.
- **Scripts, not modules, run Kanvas by path.** The login service, the dispatcher's `_exec` child and its `kanvas.py` calls name `kanvas.py`, `kanvas_flow.py` or the installed command.
- **A project's copy adds no file.** `kanvas.py` turns bytecode caching off before it imports `kanvas_board`.
- **Writes are safe.** Every CLI write goes through `mutate()`: lock, load, change, atomic replace. Failed commands leave the file untouched. Browser saves are compare-and-swap through the server (`If-Match`, 409 with the current board, the change is replayed).
- **Never edit a user's existing files.** `init` only creates files that do not exist yet, apart from the skill copies it owns.

## Testing

```bash
python run_tests.py                       # test classes in parallel, several times faster
python -m unittest discover -s tests -v   # one test at a time, as CI does
```

A test must pass with others running beside it: it uses its own temporary folders and a free port. A test class that looks for a running Kanvas on ports where it started none, as `kanvas open` does, is listed in `SEARCHES_NEIGHBOUR_PORTS` in `run_tests.py`, which runs it alone.

`tests/test_browser.py` runs `kanvas.html` in headless Chrome against `kanvas.py serve` and checks loading, the task panel, saving notes, failed saves and live updates from the CLI. It runs Chrome with its sandbox on; never turn the sandbox off. It skips where it finds no Chrome or Chromium; `KANVAS_TEST_CHROME` names the browser to use, and the Linux CI jobs set it so the test runs there.

When changing `pyproject.toml`, or how `kanvas_board/installation.py` finds `kanvas.py`, `kanvas.html` and `SKILL.md`, build and install the package and check the installed command, as CI does on Linux, macOS and Windows:

```bash
uv build && uv tool install --force dist/*.whl
python tests/check_installed.py
```

The graph layout lives in `page/js/layout.js`, the "Graph layout" section of `kanvas.html`, which must stay free of DOM and app state so it runs under Node. When changing it, compare the clutter before and after:

```bash
python tests/layout_stats.py -v          # crossings, arrows under cards, straight arrows and bends, per board and flow
python tests/layout_stats.py --manual    # the same for the manual layout, where cards keep their file order
python tests/layout_stats.py --unfolded  # the same with every lane's finished tasks shown, as when all their stubs are open
```

`LayoutTests` fails if crossings, arrows under cards or bends exceed its ceilings; lower them when the layout improves. In the browser console, `kanvasLayoutStats()` measures the board on screen.

For changes to the page, run `python build_page.py`, then also check it in a browser:

```bash
cp examples/sample.json /tmp/demo/kanvas.json
cd /tmp/demo && python /path/to/kanvas.py serve
```

Then exercise both views, the task panel, and live updates by running CLI commands (`start`, `note`, `finish`) in another terminal while the page is open. Opening `kanvas.html` directly (file mode) and `kanvas.py export` (read-only snapshot) are separate code paths worth a look when touching storage or rendering.

## Releasing

No package is published. People install from the `main` branch of this repository with `uv tool install --force git+https://github.com/chof16/Kanvas`, so what is merged there is what they get. To release a new version, set it in `kanvas_board/release.py` (`VERSION = "..."`) and in the `VERSION` file: `status` and `serve` compare it with each project's copy.

## Cursor Cloud specific instructions

- Python 3 and Node.js are preinstalled; no setup step is needed.
- Run long-lived `kanvas.py serve` processes in tmux with `--no-open`, and use `--port` to keep test boards out of a Kanvas that is already running: `serve` opens its board in any Kanvas it finds on that port or the 19 after it.
- Headless Chrome (`google-chrome --headless=new`) works for screenshots of `http://127.0.0.1:<port>/<folder>/`.
