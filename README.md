<h1>
<picture>
<source media="(prefers-color-scheme: dark)" srcset="img/kanvas-dark.svg">
<img src="img/kanvas.svg" alt="Kanvas" height="56">
</picture>
</h1>

A task board you share with your AI coding agents. Agents plan and report through a small CLI; you approve, steer and review in an interactive board in your browser.

One JSON file, one Python script, one HTML page. No accounts, no build step, no dependencies.

![The dependency graph of a project that trains a drone to fly itself: simulation, training, evaluation and flight tests](img/graph.png)

## Why

AI agents do their best work in a terminal, but a project needs a plan that outlives a single chat: what is left, what depends on what, what was decided and why. Kanvas keeps that plan in `kanvas.json` next to your code, where you and any number of agents work on it together.

- **You stay in control.** Agents propose tasks and you approve them. Agents finish tasks and you review them. Only you mark work done, unless you hand a chain of tasks over with YOLO, and even then the task at its end comes back to you for review.
- **Agents cannot break the board.** They change it through `kanvas.py`, which enforces the workflow and rejects invalid moves with a clear message.
- **Live.** Agent changes appear in the browser within a second, and your edits are on disk immediately for the agent's next command.
- **Agent-agnostic.** Claude Code, Codex, Cursor, Gemini CLI, OpenCode, GitHub Copilot, or anything that runs shell commands. Use several at once; notes record who did what.
- **Git-friendly.** The board is plain, stably formatted JSON. Commit it with the code and your history shows how the plan evolved.

## Quick start

### The easy way: let your agent set it up

The easiest way to start is just to open Claude Code, Codex, Cursor, Gemini CLI or OpenCode in your project's folder and paste into the chat:

> Set up Kanvas in this project with `uvx --from git+https://github.com/chof16/Kanvas kanvas init` (https://github.com/chof16/Kanvas), then follow `.agents/skills/kanvas/SKILL.md` and plan the work with me on the board.

The agent should then guide you.

### Formal quickstart

Kanvas works on Linux, macOS and Windows. You need a browser, [git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/), which installs Kanvas from this repository and downloads Python too if your computer has none. Without git, [download the ZIP](#other-ways-to-install-and-update) instead.

**1. Install uv** (once). On macOS and Linux, run this in a terminal:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Windows, run this in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then close the terminal and open a new one.

**2. Install Kanvas** (once):

```bash
uv tool install --force git+https://github.com/chof16/Kanvas
```

This gives you the `kanvas` command. If the terminal later cannot find it, run `uv tool update-shell` and open a new terminal.

**3. Open the board.** Go to your project's folder and run:

```bash
cd path/to/your-project
kanvas init
kanvas serve
```

`init` creates the board, `kanvas.json`, and installs the agent skill in `.agents/skills/kanvas/`: instructions for your agents and their own copy of Kanvas, so agents need nothing installed. Commit `kanvas.json` and `.agents/` with your project.

Agents that support skills pick the skill up automatically, and `init` creates an `AGENTS.md` that points the others to it. If your project already has an `AGENTS.md`, `init` leaves it untouched and, when the file does not mention the skill yet, prints this line for you to add:

```
Plan and track work on the Kanvas board; follow .agents/skills/kanvas/SKILL.md.
```

`serve` opens the board in your browser. Keep it running while you work; Ctrl+C stops it. Run `kanvas serve` in your other projects too: their boards open in the same Kanvas, each at its own address such as `http://127.0.0.1:8765/my-project/`, and the terminal is free again right away. Switch boards from the menu on the board's name, or with Shift+← and Shift+→, or keep each in a tab of its own. Choose **Close current board** in that menu, or run `kanvas close` in the project, to close it without deleting its files. Closing the last board stops Kanvas; `kanvas serve` opens it again.

**4. Ask your agent:**

> Interview me about this project and plan it on the Kanvas board.

The plan arrives as proposals. Approve the ones you want, and tell the agent to start working.

### Other ways to install and update

Try Kanvas without installing it:

```bash
uvx --from git+https://github.com/chof16/Kanvas kanvas init
uvx --from git+https://github.com/chof16/Kanvas kanvas serve
```

Install it with pipx instead of uv, which needs git too:

```bash
pipx install --force git+https://github.com/chof16/Kanvas
```

Without uv or git, you need Python 3.8 or newer. [Download the ZIP](https://github.com/chof16/Kanvas/archive/refs/heads/main.zip) or clone this repository and run its `kanvas.py` in your project's folder; from then on, use the project's copy (type `python3` where `python` is missing):

```bash
python path/to/kanvas.py init
python .agents/skills/kanvas/kanvas.py serve
```

To update, run the install command again, then `kanvas init` again in each project to refresh the copy its agents use:

```bash
uv tool install --force git+https://github.com/chof16/Kanvas
```

With pipx, run its command above again. If you installed the `kanvas-board` package from PyPI, the same command switches you to this repository: run it, then `kanvas init` in each project.

`kanvas status` and `kanvas serve` remind you when a project's copy differs from the installed `kanvas`: they suggest `kanvas init` when the copy is older, and the `uv tool install` command above when it is newer.

## How it works

```mermaid
flowchart LR
    agent["AI agents"] -- "kanvas.py start / finish / propose / note" --> board[("kanvas.json")]
    you["You"] -- "browser" --> page["kanvas.html"]
    page <-- "kanvas serve" --> board
```

Every task moves through five states. A to-do task whose dependencies are unfinished shows as blocked, and becomes ready by itself once they are done.

| State | Color and mark | Who moves it there |
|-------|----------------|--------------------|
| Proposed | purple, dashed circle | An agent proposes it |
| To do | blue, empty circle (gray and struck through while blocked) | You approve it |
| Doing | orange, half-filled circle | An agent starts it, or you do |
| Review | pink, three-quarters-filled circle | The agent finishes it, with a summary of what it did |
| Done | green, filled circle with a check | You accept it, or send it back with feedback |

Agents may propose tasks and groups, start ready tasks, finish or pause tasks in progress, add notes and add dependencies. Until you approve a proposal, they may also revise, withdraw or rewire it, so you can reshape a plan together in the conversation and the board follows. **Ask for changes** on a proposal leaves your request as a note: agents see it in `status`, revise the proposal, and their next note answers it, unless it starts with `Waiting:`. Everything else belongs to you: approving, changing approved tasks, marking done. Feedback you leave when sending a task back becomes a note the agent reads when it picks the task up again.

Each task in progress shows who started it. A task you start in the board shows you, and agents leave it alone until you ask one to work on it; that agent's `start` then takes it over.

## The board

![Reviewing a finished task](img/review.png)

- **Graph view.** One swimlane per group, laid out by dependency depth, flowing left to right or top to bottom (switch under Display, or press `L`). The automatic layout orders the cards for fewer crossings and straighter arrows, and arrows that skip levels run between cards. A swimlane with three or more finished tasks folds them into one stub, such as "8 done": click it to show them, and again to fold them. Arrows from folded tasks are left out, since a finished dependency holds nothing up, and a task you open from a link, the bell or search shows even when its swimlane is folded. Set the card order to Manual under Display (or press `M`) to order the cards yourself: drag a card up or down within its level, or into another swimlane to change its group, and drag a swimlane by its name to reorder the groups. Your order is saved in `kanvas.json`, and right-clicking empty space offers to start from the automatic order. The spacing slider under Display, or `[` and `]`, compresses or extends the space between dependency levels. Hover or select a task to highlight everything it depends on and everything waiting for it. A dependency that another dependency already implies (C needs A and B, and B needs A) stays in the file but is drawn only while A or C is selected, as a dashed arrow. Each card has a dot on its incoming and outgoing side: drag one onto another card to add a dependency in that direction (cycles are refused). Click an arrow to open or remove the dependency.
- **Board view.** Kanban columns by state. Drag cards between columns, or approve every proposal at once. Marking the open task done or sending it back opens the next task in the Review column, within the current filters, so you can go through everything waiting for review one task after another; Undo comes back to it. On a phone, one column fills the screen, and a row above the columns gives every state with its count; tap one to go to its column. On a touch screen, hold a card until it lifts, then drag it to a column or to a state in that row; let go without moving to open its menu.
- **Agents view.** Under `kanvas serve`, on a computer with [Orca](#cli), the Agents button shows what is running right now: each task, its worktrees, their agents, and the workers and subagents each one created, with every agent's state, how long it has been in it, the tool in use and its last message. Agents that are blocked or waiting for you come first. A worktree with a parent in Orca shows under it, and also under its own task. A worktree named `<task ID> · <Role>` in Orca gives its agents that role, and agents of a task that Kanvas Flow started say so. Agents of worktrees that have no task and hang under none are listed under **Not linked to a task**. The header's task filters do not apply to this view. In the other views, a card says how many agents are working on its task, with a mark when one is blocked or waiting; a worktree without a task of its own counts for the task it hangs under. Exported boards and `kanvas.html` opened as a file have no Agents view. Its **Timeline** lists what agents did, also while no browser was open: started, created a child, blocked or waiting, resumed, finished, or disappeared without finishing. A task's panel lists its own. A toast announces what a top-level agent does, and any agent that is blocked or disappeared; other child agents and subagents only reach the timeline.
- **New tasks.** Choose what a new task depends on and what it blocks by searching, or with **Pick on graph**: click cards to add or remove them, then press Done (or Enter), or Cancel (or Escape) to keep the earlier choice. Choices that would create a cycle are dimmed, with the reason on hover.
- **Task panel.** Title, Markdown description, state, group, dependencies and the notes timeline. Approve or ask for changes, start, send to review, mark done, or send back with feedback.
- **Changes.** With `kanvas serve`, the task panel lists the files changed in the task's worktrees, committed or not, with the lines added and removed, and clicking a file shows its diff. A worktree belongs to a task when its branch, folder or Orca name holds the task's ID. Changes are counted from where the branch left the branch it started from, when git records it (`branch.<name>.base`), else the default branch, and the panel names the one used. Files git ignores never show. A diff is cut at 200 KB, a binary file or a link that leads out of the worktree has none, and at most 500 files are listed. The list refreshes every 2 seconds while the task is open, and only reads the repository. On a computer with Orca, it also shows the worktree's pull request and checks. It needs git 2.26 or newer.
- **Images.** Paste or drop an image into a description or a note, and it shows there; click it to see it at full size. Agents attach screenshots with `attach`. See [Images](#images).
- **Questions from agents.** When an agent needs your answer to go on, it runs `ask` and asks in its chat. Its card turns from Doing to **Waiting for you** and shows the question, a toast announces it, the bell lists it above the work to review, across every open board, and the browser tab's title counts the agents waiting, as in `(1) My project · Kanvas`. You reply in the agent's chat, and the card goes back to Doing with the agent's next note, unless that note starts with `Waiting:`. If that chat is gone, Dismiss in the task panel clears the question.
- **Right-click menus.** On a card: state actions, YOLO, a new task that depends on it or blocks it, adding and removing dependencies, copying the ID, deleting. On an arrow (left or right click): the two tasks it connects are highlighted and shown in the menu; click either one to open it, or remove the connection. On empty space: a new task in that group, a new group, or deleting that group (its tasks stay without a group unless you choose to delete them too).
- **Undo and redo.** Ctrl+Z undoes your last change in the browser, Ctrl+Shift+Z or Ctrl+Y redoes it, and the arrows next to New task do the same. On a Mac, these and the page's other Ctrl shortcuts use ⌘, as the page shows. The toast that confirms a change has an Undo button for that change. Changes agents made in the meantime are kept: an undo only touches what your change touched, and refuses if an agent has changed that since. Inside a text field, Ctrl+Z undoes typing as usual.
- **YOLO.** "YOLO up to here…" on a card (right-click menu or task panel) hands that task and everything it depends on to the agents: the tasks they finish on the way are done without review. The YOLO task itself comes back to you for review, so a YOLO run ends with one review of the result, and YOLO stops applying once that task is in review. YOLO on a task further along takes over the chain: the YOLO marks inside it go, so only the last task comes back for review. Turning it on approves the chain's current proposals and marks the other tasks waiting for review as done. A proposal an agent links into the chain later waits for your approval; one you link yourself is approved with the link. The task carries a YOLO tag and the tasks it covers a lightning icon; the same menu turns it off. To make agents stop before a task, choose "YOLO before this…", or right-click any task of a YOLO chain and switch it from **Do it too** to **Stop before**: agents finish everything it depends on and wait for you, and the card shows a STOP tag inside a dashed ring. Switching back lets the agents do it too.
- **Everything else.** Filter by state, search (press `/`), hide finished work, groups with their own ID prefixes (from the menu on the board name), light, dark or system theme, keyboard shortcuts (press `?`), arrow keys to move from card to card and Enter to move into its panel (Tab goes round the panel, Escape comes back out), and links: `#TR-02` in the URL opens that task.

![The board view in dark mode](img/board-dark.png)

There are three ways to open it:

| | |
|---|---|
| `kanvas serve` | Any browser, live two-way sync. Concurrent changes from agents and the browser merge automatically. |
| Open `kanvas.html` directly | The project has a copy in `.agents/skills/kanvas/`. In Chrome or Edge, choose your `kanvas.json` and the page reads and writes it in place, with live updates. Other browsers edit a copy in the tab; **Save** downloads it. |
| `kanvas export` | A single self-contained, read-only HTML snapshot to share or attach to a pull request. |

## On your phone

Kanvas can open your boards on your phone, or on another computer, through [Tailscale](https://tailscale.com), a free private network between your own devices.

1. Install Tailscale on the computer that runs Kanvas and on your phone ([downloads](https://tailscale.com/download)), and sign in to the same account on both.
2. In the board, choose **Open on your phone…** in the menu on the board's name, then **Open to my phone**.
3. Scan the QR code with the phone's camera.

`kanvas serve --tailscale` opens Kanvas to your phone from the start and prints the QR code in the terminal. Under the QR code are the board's address by the computer's Tailscale name, such as `http://my-computer.tail1234.ts.net:8765/my-project/`, and by its Tailscale IP, in case the name does not resolve. Your other open boards are there too.

Kanvas listens only on this computer and on its Tailscale address, so your home or café network cannot reach it, and it answers only to this computer's own names. It has no password: anyone on your Tailscale network can open and edit your boards, and read the diffs of their tasks' worktrees, including new files that git does not ignore. Opening new boards, and opening Kanvas to phones, stay with the computer.

### If the phone cannot connect

The computer's firewall is probably blocking Kanvas. Kanvas uses port 8765, or the next free one up to 8784; the dialog shows which. Allow those ports from Tailscale's addresses (`100.64.0.0/10`) only:

| System | What to do |
|--------|------------|
| Windows | The first time, Windows asks whether Python may communicate on networks: allow it. If you missed that, run in PowerShell as administrator: `New-NetFirewallRule -DisplayName "Kanvas over Tailscale" -Direction Inbound -Protocol TCP -LocalPort 8765-8784 -RemoteAddress 100.64.0.0/10 -Action Allow` |
| macOS | The firewall is off unless you turned it on. If it is on, macOS asks whether Python may accept incoming connections: choose Allow. If you missed that, add Python under System Settings > Network > Firewall > Options. |
| Ubuntu, Debian, Mint (ufw) | `sudo ufw allow in on tailscale0 to any port 8765:8784 proto tcp` |
| Fedora, RHEL (firewalld) | `sudo firewall-cmd --permanent --add-rich-rule='rule family="ipv4" source address="100.64.0.0/10" port port="8765-8784" protocol="tcp" accept'`, then `sudo firewall-cmd --reload` |
| NixOS | In your configuration: `networking.firewall.interfaces.tailscale0.allowedTCPPortRanges = [ { from = 8765; to = 8784; } ];`, then rebuild |

Then pick **Open on your phone…** again and scan.

### Keep Kanvas running

For the phone to reach your boards, Kanvas has to be running on the computer. Instead of leaving a terminal open, let it start when you log in:

```bash
kanvas service install --tailscale
```

It then runs in the background with the boards you opened before, and opens them to your phone as soon as Tailscale is connected. A board you open later with `kanvas serve` joins it and is remembered too. Leave out `--tailscale` to keep the boards on this computer only. `kanvas service status` says whether it is set up and running, and `kanvas service uninstall` removes it.

This needs Kanvas installed with `uv tool install --force git+https://github.com/chof16/Kanvas`, as in [Quick start](#quick-start), so the service has a lasting command to run. On each system it uses the usual mechanism for your own programs, without administrator rights:

| System | What `service install` sets up |
|--------|------------|
| Linux | A systemd user service, `~/.config/systemd/user/kanvas.service`; `systemctl --user status kanvas` and `journalctl --user -u kanvas` show how it is doing. It starts when you log in; to start it at boot, before you log in, run `loginctl enable-linger $USER` once. On NixOS, the same command works. |
| macOS | A LaunchAgent, `~/Library/LaunchAgents/kanvas.plist`, logging to `~/Library/Logs/Kanvas.log` |
| Windows | A Task Scheduler task named `kanvas` that runs at logon without a window |

The browser's **Open to my phone** and **Stop opening to phones** are remembered the same way, so you can also change phone access from the board.

### Open a board from any folder

```bash
kanvas open          # this folder's board; outside a project, the list of open boards with their links
kanvas open mapa     # a board by its name, or the start of its name, from any folder
```

A board's name is the one in its address, such as `mapa` in `http://127.0.0.1:8765/mapa/`; capitals do not matter. `open` prints the board's link for this computer, and for Tailscale while Kanvas is open to phones, then opens it in your browser. Over SSH, or on Linux without a screen, it only prints them. When Kanvas is not running, `open` starts the service set up by `kanvas service install`; without one, it says which command to run. It never creates a board.

#### From Windows

To open the boards of another computer, the hub, from PowerShell, add this function to your profile (`notepad $PROFILE`) and put your own user and computer in the first line. It needs the hub's Kanvas installed with `uv tool install` and open over Tailscale (`kanvas service install --tailscale`), and SSH access to the hub. Nothing is installed on Windows.

```powershell
$KanvasHub = "user@hub"
function kanvas {
    param([string]$Name)
    $out = ssh $KanvasHub "~/.local/bin/kanvas open $Name"
    $out
    $link = $out | Select-String -Pattern 'Tailscale:\s+(\S+)' | Select-Object -First 1
    if ($link) { Start-Process $link.Matches[0].Groups[1].Value }
}
```

`kanvas mapa` opens that board in your Windows browser, and `kanvas` alone opens the list of boards.

## Project memory

If your agents keep memories in [Engram](https://github.com/Gentleman-Programming/engram), the board can show what they remember about the project. **Memory…** in the board menu (click the board's name) lists the recent memories by day, searches them, filters them by type and shows each one in full. A task's panel lists the memories that mention its ID.

Kanvas only reads. It asks the Engram daemon on your computer, at `http://127.0.0.1:7437` or at the address in `KANVAS_ENGRAM_URL`, for the project Engram names for the board's folder, and refuses memories of other projects. Whoever can open the board, a phone on your Tailscale network included, can read that project's memories. If Engram is not running, the Memory view says so and the rest of the board works as usual.

## CLI

You type `kanvas <command>`; `kanvas -h` lists the commands and `kanvas <command> -h` explains one. Agents run the same commands through the project's copy, `python .agents/skills/kanvas/kanvas.py <command>`, so cloud agents and teammates who never installed Kanvas can work on the board too. Messages name the command you typed: `kanvas ...` for the installed command, `python .agents/skills/kanvas/kanvas.py ...` for the project's copy.

| Command | Purpose |
|---------|---------|
| `status` | Overview: doing, waiting for review, ready, blocked, proposed, problems |
| `ready` / `blocked` | What can start now / what waits on what |
| `show ID` | Details, dependencies and notes |
| `list [STATE or GROUP]` | Tasks by group, optionally filtered |
| `start ID [-m NOTE]` | To do to doing, or take over a task you started in the board |
| `finish ID -m SUMMARY` | Doing to review, or to done for tasks a YOLO task depends on; the summary is required and kept as a note |
| `pause ID [-m NOTE]` | Doing back to to do |
| `note ID TEXT` | Append a note; descriptions stay as the human wrote them |
| `attach ID IMAGE [IMAGE ...] [-m TEXT]` | Append a note with images, such as screenshots; PNG, JPEG, GIF and WebP up to 10 MB |
| `ask ID QUESTION` | Show that the agent waits for your reply in its conversation, until the next note that does not start with `Waiting:` |
| `propose GROUP TITLE [DESC] [--deps ID ...]` | Propose a task |
| `add-group NAME [--prefix XX]` | Create a group |
| `batch` | Propose many groups and tasks from JSON on stdin |
| `depend ID ON [ON ...]` | Add dependencies |
| `edit ID [--title T] [--group G] [--desc D]` | Revise a proposal that is not approved yet |
| `withdraw ID [ID ...]` | Delete proposals that are not approved yet |
| `undepend ID ON [ON ...]` | Remove dependencies from a proposal |
| `check` | Validate the board; exit code 1 on errors |
| `serve [--port N] [--host H] [--tailscale]` | Open the board in the browser; when Kanvas already runs for another project, open the board there and return. In a project without a board, offer to create one first. `--tailscale` also opens the boards to your phone over Tailscale |
| `open [NAME] [--port N]` | Open a board in the browser and print its links: this folder’s, or one by name from any folder; outside a project, list them |
| `close [--port N]` | Close the current project’s board (or `-b PATH`) without deleting its file; closing the last board stops Kanvas |
| `serve --saved` | Serve only the boards open last time, without a project of its own; what `service` runs |
| `service install [--tailscale]` / `uninstall` / `status` | Start Kanvas when you log in, so your boards are always open; `--tailscale` also opens them to your phone |
| `init [DIR]` | Set up Kanvas in a project, or refresh the agents' copy after an update |
| `import FILE.canvas` | Migrate a Kanvas 0.x Obsidian board |
| `export [FILE.html]` | Write a read-only snapshot |

`init` creates `kanvas.json` and installs the agent skill in `.agents/skills/kanvas/` (a copy of `kanvas.py`, the `kanvas_board/` package, `kanvas.html` and `SKILL.md`), and a copy of `SKILL.md` in `.claude/skills/` for Claude Code, which reads skills only from there. Codex, Cursor, Gemini CLI, OpenCode and GitHub Copilot read `.agents/skills/`. When the project has no `AGENTS.md`, it creates one that points agents to the skill. Run without a folder, it picks the folder that already holds a board (the current folder or one above it), else the top folder of the git repository, else the current folder; `kanvas init .` keeps the current folder, for one board per subproject. Apart from the skill files it installs, it never modifies an existing file.

In a project without a board, `serve` asks whether to create one, then opens it. Without a person at the terminal, it fails with a message naming `kanvas init`.

One Kanvas serves the boards of all your projects. The first `serve` starts it and keeps running; a `serve` in another project finds it, opens its board there and returns. Each board's address is named after its project folder, and `http://127.0.0.1:8765/` lists the open boards. Kanvas remembers that list, and whether it was open to phones, in `boards.json` in your user folder (`~/.local/state/kanvas/` on Linux, `~/Library/Application Support/Kanvas/` on macOS, `%LOCALAPPDATA%\Kanvas\` on Windows), so the next start reopens them. Closed boards are removed from the remembered list. Their URL names stay reserved for the original board paths, including across restarts, so an old tab cannot edit another project with the same folder name. While Kanvas runs, a board whose file is deleted or moved is removed within a few seconds, even without a browser open. A brief gap while an editor replaces the file, unreadable files and invalid JSON do not close a board. Closing or removing the last board stops the server after a short delay so open tabs can show that it closed. Board closing is available only on the computer running Kanvas. A login service does not restart this clean shutdown; run `kanvas serve` to open a board again.

Text arguments also accept `--stdin` and `--file PATH`, read as UTF-8 on every platform, which is the reliable way to pass multi-line or non-ASCII text from any shell. Notes and proposals are signed with `--as NAME` or the `KANVAS_AGENT` environment variable. The CLI finds `kanvas.json` in the current directory or any parent. In a git worktree it uses the main checkout's `kanvas.json`, at the same folder within the project, so every worktree works on the board you have open; if the main checkout has none there, it uses the worktree's own. `--board PATH` or `KANVAS_BOARD` point elsewhere.

On a computer with Orca, `http://127.0.0.1:8765/<board>/api/activity` reports, as JSON, the agents running in the worktrees of the board's repository: each worktree's ID, parent and children, branch, linked pull request and board tasks, and each agent's state, current tool, last message and subagents. It reads `orca worktree ps`, at most once every 2 seconds, and changes nothing. Anyone who can open the board can read it, phones included, and the last message can quote a tool's output. Without Orca, or when it fails or takes more than 5 seconds, the answer is `"available": false` with the reason, and the board works as before.

`kanvas serve` records those events itself. It uses the readings that open pages ask for, and with no page open it reads every 5 seconds, so an agent that lives less than that can be missed. The last 500 events of each board are kept in Kanvas's state folder (`KANVAS_STATE_DIR` changes it), never in `kanvas.json`, and `http://127.0.0.1:8765/<board>/api/events?after=<number>` returns the newer ones. A subagent that leaves while its parent stays counts as finished, since Orca does not say when one is done. No disappearance is recorded for an agent that is missing when Kanvas cannot be sure: in a list Orca cut short, or in the first reading after Orca failed or Kanvas restarted.

Writes take a short lock and replace the file atomically, so several agents and the browser can work at the same time without losing changes.

## Automation with Kanvas Flow

`kanvas_flow.py`, added in this fork, runs agents on the board's approved tasks. It needs [Orca](https://github.com/stablyai/orca) with orchestration, git and Python 3.8 or later, and runs from a checkout of this repository.

```bash
python kanvas_flow.py --board /absolute/path/to/kanvas.json run
```

Two things share the work:

- **The Orchestrator**, an agent on a stronger model (`claude-opus-5-6` by default), decides what runs, when, with which model and with which context. It starts every other agent and answers their questions.
- **The dispatcher**, the `run` command, keeps the rules. It refuses a start that is out of order, reads each agent's result, moves the tasks, runs `test_command`, pushes and removes what is finished. It starts no agent but the Orchestrator.

There is one Orchestrator per board, in its own Orca terminal and worktree, and it owns an Orca orchestration Run, so Orca shows the other agents under it. Orca wakes it when a worker reports, asks or stops. The dispatcher turns off Claude Code's prompt suggestions in its worktree, because Orca holds messages back while one is shown. The dispatcher sends it a message about each proposal, change request, approval, reply of yours and step that waits, once, and tells it when a task finishes while others wait. While no agent runs, it repeats the steps that still wait, after 15 minutes and then less and less often, up to every two hours, so a task held for memory is looked at again; a step that waits for your answer is not repeated. It keeps a brief of what it decided in the state folder. If its chat ends, or it says its context is full, a new one reads the brief and takes over the same Run. If it cannot be started twice in a row, or Orca does not answer for `start_grace_seconds` (30), agents already running go on, nothing new starts, and each waiting task says why, and says so again when it is back. An agent's note that starts with `Waiting:` says why a task waits: it answers no question and no request for changes.

For each approved, unblocked task there is one worktree and one branch, `tarea/<ID>-<slug>`. The task moves to Doing when its Coder starts, and the roles run in turn:

| Role | When | Then |
|------|------|------|
| Planner | on a proposal, and again when you ask for changes | you approve the proposal |
| Coder | task in Doing | the task goes to Review |
| Reviewer | task in Review | on to Simplifier, or sent back to Coder |
| Simplifier | after the review passes | retest with `test_command` |

There is no limit on how many run at once: the Orchestrator chooses from the files the tasks touch and the memory and CPU that are free, and a task it holds says why, once until an agent starts on it or you reply. It can give the Coder, the Planner and the Simplifier extra instructions, never the Reviewer. It cannot approve, mark done, push, merge, or skip the review or the retest.

A failed Simplifier or retest goes back to the Simplifier. When the Simplifier reports that the reviewed work itself is broken, or the Reviewer rejects it, it goes back to the Coder. Both count towards `max_loops`.

An agent whose context is almost full writes a `handover` result: what is done, what is left and why. The dispatcher closes it and tells the Orchestrator, which starts a new agent for the same step with that text, in the same worktree (a Planner gets a new one). This does not count towards `max_loops`; after three handovers in a row for one step, the task asks you.

A task is picked up only when its description has two lists, under `## Tests to implement` and `## Flows to test`; approving the task approves them, and the Reviewer has to pass every item. After the retest you mark the task done. After 3 failed attempts, or when it cannot go on, the task shows that it waits for you: reply with a note to let it try again. **Send back** restarts the Coder in the same worktree. Moving a running task yourself stops its agent.

Each agent is an Orca orchestration worker. It writes its result file and then sends its end message (`worker_done`); the result file decides what happens to the task, and the dispatcher waits for the end message before it closes the worker, noting in its log when none came. While a question the Orchestrator put to you is open, the agent that waits for it is not timed out. An agent that waits for a person, for a permission or an answer, puts one notice on its task saying which role waits and in which worktree to answer it; a card in Doing is highlighted as waiting for you until the agent goes on. Time spent waiting does not count against the run timeout.

The Planner never runs in your main clone. Each run gets a temporary worktree on a `kanvas-flow/planner/` branch, removed afterwards. If it holds changes or commits, or cannot be removed, it is kept and the task says so.

When a task is done and its branch is merged into `base_branch`, its worktree and branch are removed from Orca, and a note says so. A worktree with uncommitted files, a working agent or ignored files is kept, and the note says why; what can be rebuilt (`__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.venv`, `node_modules`) does not count. A branch merged by squash or rebase does not count as merged, so its worktree stays. With a remote `base_branch`, the dispatcher fetches it at most every 5 minutes to see the merge.

In Orca, the Orchestrator's worktree is a child of the worktree you started Kanvas Flow from, a task's worktree (and a Planner's temporary one) is a child of the Orchestrator's, and its display name says which role is working: `VS-08 · Coder`, `VS-08 · Reviewer`, `VS-08 · Simplifier`, `VS-08 · Retest`, and `VS-08 · Ready` when it waits for you to accept it. The parent is the worktree, not the conversation in it. A worktree you renamed keeps your name, and its comment is left to the agents. If Orca refuses the parent or the name, the task runs anyway and the log says why. `parent_worktree` in `kanvas-flow.json` names another parent, as an absolute path or an Orca selector such as `branch:main`; `none` gives no parent, as does starting from outside Orca.

CI and merging are not automated. So nothing counts as merged, and **a task that depends on another is not started**, even when the other is done, by you or by YOLO.

| Command | What it does |
|---------|--------------|
| `run [--once]` | Watch the board and dispatch; `--once` makes one pass |
| `status` | Tasks, running agents and recent events |
| `logs ID` | What a task's agents printed |
| `resume ID` | Let a stopped task, or a failed pull request, try again |
| `env` | Print the line that sets `KANVAS_BOARD`, so agents you start yourself use the same board |

The Orchestrator has its own commands, which you do not need: `launch ID ROLE` (with `--model` and `--instructions`), `wait ID "why"`, `ask ID "question"`, `brief --file F` and `orchestrator ready` or `retire`.

Every role is told to hand file reading to an Orca worker on its `reader` model (`claude-haiku-5-5` for Claude; empty for another agent until you set it, and then the agent reads for itself). What it reports about the code is kept as Markdown in the state folder, with the commit it describes, so later runs can find code to reuse; the prompts treat it as out of date for files changed since, and the Reviewer still reads the diff itself. Planner and Simplifier must leave that summary.

Summaries stay private to their project unless its `kanvas-flow.json` sets `share_summaries` to `true`. Then agents working on your other projects are pointed to them. Turning it off stops that at once.

Runs, events and logs are kept in SQLite in your user state folder (`~/.local/state/kanvas-flow/` on Linux; `KANVAS_FLOW_HOME` changes it), never in the repository. Restarting it collects the agents already running and starts nothing twice.

The settings come from one file: the one given with `--config`, else `kanvas-flow.json` in the repository, else your own file for that board. With none, the defaults apply. Your own file keeps Kanvas Flow out of the project: it is `<repository folder>-<board hash>.json`, named like the board's state folder, in `~/.config/kanvas-flow/` (`XDG_CONFIG_HOME` changes it; `%APPDATA%\kanvas-flow\` on Windows). `run` prints its path when no file is found. A file created while the dispatcher runs is read after a restart.

It sets `models` (the models a role or a launch may use, `claude-opus-5-6` and `claude-sonnet-5-6`), `max_loops` (3), `base_branch`, `test_command` (empty: the Reviewer retests), `share_summaries` (false), `pull_requests` (false), `parent_worktree` (where you start it) and, for each role, `runner`, `agent`, `model`, `effort` and `reader`. Every role defaults to Claude, the Orchestrator on `claude-opus-5-6` and the others on `claude-sonnet-5-6`; add a model to `models` to use it. An old `parallel` setting is ignored. You can set another agent Orca can launch, since agents report only through the Kanvas CLI, git and a result file. So far it has been tested with stand-in agents only. `skills_folder` (`~/.agents/skills`) is where the role prompts are. Changes to the file apply from the next run of an agent.

### Who pushes, who opens the pull request and who merges

| Step | Who does it |
|------|-------------|
| Commit on the task's branch | the agents |
| Push the branch and open the pull request | the dispatcher, after you mark the task done, when `pull_requests` is `true` |
| Merge | you, never an agent or the dispatcher |

Marking a task done stops its agent. No agent pushes, opens a pull request or merges.

### Pull requests

With `"pull_requests": true`, marking a task done after its retest passed pushes its branch and opens one pull request against `base_branch`, then notes the link on the task. It needs the [GitHub CLI](https://cli.github.com/) signed in with a token that may write pull requests ("Pull requests: Read and write", or `repo` for a classic token), and the base branch already on the remote. The remote is the one `base_branch` names (`origin/main`), else the one the local branch tracks, else `origin`.

- Only the task's branch is pushed, never with force, and the base branch is never pushed. Nothing is merged.
- The body follows the repository's pull request template when it has one (`.github/`, the root or `docs/`): the summary, the approved tests and flows, and what was not tested go under the matching headings, or are added at the end. It names the commits made after the review or the retest. Where the retest's commit was not recorded (a `test_command` retest run by an earlier version), it says so and names none.
- A task you mark done before its review, Simplifier and retest finished gets no pull request; a note says which step is missing.
- If the push or GitHub refuses, a note gives the reason and the branch stays as it is. Restart the dispatcher or run `resume ID` to try again. An existing pull request for the branch is reused.
- A task that YOLO marks done gets none. To publish it, move it back to Review and mark it done yourself. Tasks already done when you turn the setting on get none either.

### See what an agent did

`status`, `logs` and `resume` need to know the board: set `KANVAS_BOARD` to its absolute path, or put `--board /absolute/path/to/kanvas.json` before the command. The output below comes from a run with stand-in agents, with the home folder shown as `/home/you`; a real agent prints much more.

`status` is the dispatcher's own, not the board's `kanvas status`:

```bash
python kanvas_flow.py status
```

```
State: /home/you/.local/state/kanvas-flow/drone-20c9a91d0d
TR-02  review  loops 0  tarea/TR-02-train-the-first-policy
running: TR-02 reviewer (claude)
12-25 12:25  TR-02  stage worktree
12-25 12:25  TR-02  stage code
12-25 12:25  TR-02  coder starting
12-25 12:25  TR-02  stage review
12-25 12:25  TR-02  coder succeeded
12-25 12:25  TR-02  reviewer starting
```

It shows what the dispatcher last recorded: each task with its stage, loop count and branch, the runs still open, and the last 15 events. It does not say whether `run` is alive: a `running:` line stays there when nothing is watching. Nor does it say why a task stopped. For `needs_human`, the question is on the task on the board; for `held`, the reason is printed only in the `run` terminal.

`logs` shows what a task's agents printed:

```bash
python kanvas_flow.py logs TR-02
```

```
--- TR-02:coder:2026-10-24T16:05:00Z:1
Added a note to TR-02 (2 notes)
coder for TR-02: ok
```

A run's output is there only once the run finishes, and only its last 20,000 characters. A running agent's output is not there yet, a cancelled run (the task was held or sent back) leaves none, and an unknown ID prints nothing.

`resume` lets a stopped task try again:

```bash
python kanvas_flow.py resume TR-02
```

```
TR-02: stage queued
```

On a task at `held` or `needs_human` it resets the loop count, and the work starts at the next `run` pass. On a task whose pull request failed it prints nothing, and the next `run` pass tries the pull request again. On any other task it fails, with a message such as `Error: TR-02 is at stage 'review'; only a stopped task can be resumed` or `Error: XX-99 is not tracked`.

### Role skills

The five role prompts are not in this repository. The dispatcher reads them from your skills folder, so all your projects share them. Before the first run, write these:

| File in the skills folder | It has to tell the agent to |
|---------------------------|-----------------------------|
| `kanvas-orchestrator/SKILL.md` | take over its Run and read its brief; start agents only with `launch`; run tasks that change the same files one after another and say why one waits; watch free memory and CPU; answer workers or `ask` the human once; rewrite its brief after each decision; never approve, mark done, push, merge or skip a step |
| `kanvas-planner/SKILL.md` | rewrite the proposal's description to say what the task achieves and when it is finished, ending with `## Tests to implement` (what is tested, at which level, what it proves) and `## Flows to test` (steps and expected result); change no file; `propose` the parts of an idea that is too large; report "ask" when it cannot write the lists |
| `kanvas-coder/SKILL.md` | follow AGENTS.md; implement every approved test and flow; run the tests; commit on its branch and leave nothing uncommitted; not push, merge or change branch |
| `kanvas-reviewer/SKILL.md` | change no file; check the branch's diff and every approved test and flow by ID; put what must be fixed in a note; report "ok" only when nothing must be |
| `kanvas-simplifier/SKILL.md` | simplify only what the branch changed; keep every test and flow working and weaken no test; run the tests and commit; not push, merge or change branch |

The four task roles also say who pushes, who opens the pull request and who merges, as in the table above, and that marking a task done stops its agent.

Each file starts with frontmatter (`name`, `description`, and `disable-model-invocation: true` so that no agent uses it unasked), which the dispatcher leaves out of the prompt. To each prompt it adds the task, its tests and flows, the latest notes, the board commands, the result file's format and the rules it depends on. To call them yourself in Claude Code, link each folder into `~/.claude/skills/`.

A missing or empty skill stops `run` before any agent starts and names it. If one goes missing while it runs, that role is not started and the task says so. An edit applies from the next agent started.

## File format

```json
{
  "kanvas": 1,
  "title": "Learning to fly",
  "groups": [
    {
      "id": "TR",
      "name": "Training"
    }
  ],
  "tasks": [
    {
      "id": "TR-02",
      "title": "Train the first policy",
      "state": "review",
      "group": "TR",
      "deps": ["TR-01", "SM-03"],
      "desc": "- [x] Passes every gate on most random courses\n- [x] Copes with wind up to 8 m/s",
      "notes": [
        {
          "at": "2026-10-25T08:20:00Z",
          "by": "codex",
          "text": "The policy flies the course on its own: 92 of 100 random courses through every gate."
        }
      ],
      "started": {
        "at": "2026-10-24T16:05:00Z",
        "by": "codex"
      }
    }
  ]
}
```

States are `proposed`, `todo`, `doing`, `review` and `done`; blocked is computed. `"yolo": true` on a task puts it and everything it depends on under YOLO, and `"yolo_before": true` puts only what it depends on under YOLO, so agents stop before the task. `"at"` and `"by"` on a task say when it was created and by whom: the agent that proposed it, or `"human"` for tasks made in the browser. `"started"` says who started the task's current run and when, with `"human"` for a start in the browser; it goes when the task goes back to to do. A note edited in the browser gets an `"edited"` time next to its original `"at"`. A new task takes the highest number in its group plus one, so when the last task of a group is deleted or rejected, the next new task gets its ID. The CLI and the browser write the same canonical formatting, so diffs show only real changes. Unknown fields are preserved. See [`examples/drone.json`](examples/drone.json) for a complete board.

### Images

When creating a task or writing or editing a note, paste or drop images into the editor to preview them. Remove any you do not want before saving; they are uploaded only when you create the task or save the note, so cancelling before then leaves no images behind. New-note drafts keep their previews when you switch tasks. Images added to existing task descriptions are uploaded when pasted or dropped.

Images live next to the board, in a `kanvas-files/` folder, each named by a hash of its bytes, such as `kanvas-files/3f9a1c0b7d2e4a51.png`. Descriptions and notes show them with ordinary Markdown, `![login form](kanvas-files/3f9a1c0b7d2e4a51.png)`, so `kanvas.json` stays small and readable. The same image added twice is one file, and a file never changes once written. Commit `kanvas-files/` with `kanvas.json`.

- PNG, JPEG, GIF and WebP, up to 10 MB each. SVG is refused, since it can carry scripts.
- Only the board's own images show. Images from the web stay links, so the page still loads nothing from the network.
- `kanvas serve` shows them, and `kanvas export` puts them inside the snapshot, so it stays one file to share. A `kanvas.html` opened directly cannot reach the folder and shows the images as text.
- Deleting a note or a description leaves its images in the folder, so undo can bring them back. `kanvas check` lists the images nothing uses any more, and those referred to but missing.

## Migrating from Kanvas 0.x (Obsidian)

```bash
kanvas init
kanvas import Project.canvas
```

Card colors become states, groups come from the canvas groups, arrows become dependencies, and existing task IDs are kept. The `.canvas` file is left untouched. Once you are happy with the result, delete `Project.canvas`, `canvas-tool.py`, `RULES.md`, the Kanvas instructions in `CLAUDE.md` / `AGENTS.md`, and the `.obsidian/plugins/canvas-watcher` plugin.

## Development

```bash
python -m unittest discover -s tests -v
```

The suite is standard library only, and the browser tests run Chrome with its sandbox on; one test also runs the browser's serializer under Node.js when it is installed, to check that both sides write identical files. Contributor notes are in [AGENTS.md](AGENTS.md).

## License

MIT. Kanvas began as [XMihura/Kanvas](https://github.com/XMihura/Kanvas); this repository is developed on its own.
