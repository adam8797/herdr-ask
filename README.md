# herdr-ask

Asynchronous questions from coding agents, answered in a [Herdr](https://herdr.dev) pane.

An agent queues a question and **keeps working**. A pane listing every open
question appears next to it; you answer whenever you get to it, several at
once if you like. The agent that asked is told the answer. When nothing is left
to answer, the pane closes itself.

![The inbox pane](docs/inbox.png)

- **Question types:** multiple choice (single or multi-select, always with an
  "Other" free-text option), short answer (one line), open-ended (multi-line).
- **Defaults:** agents can pre-fill an answer; accepting it is just Ctrl-S.
- **Batch submit:** Ctrl-S sends every answered question at once, across agents.
- **Non-blocking by default:** `--wait` (or `wait: true` over MCP) blocks when
  an agent truly can't continue.
- **Delivery:** answers are typed into the agent as one message starting with
  `[herdr-ask]` once it's idle. If it's busy, they're held until Herdr reports
  it idle (via the `pane.agent_status_changed` event). Agents can also collect
  answers themselves with `herdr-ask answers`.

Requirements: Herdr 0.9+ (Linux, macOS) or the Herdr desktop app (also Windows, see below), `python3` 3.9+ on PATH (3.11+ to read
`config.toml`). No other dependencies.

## Install

```sh
herdr plugin install adam8797/herdr-ask          # or, from a checkout:
herdr plugin link /path/to/herdr-ask

# Put the `herdr-ask` command on PATH (~/.local/bin) so agents can call it:
herdr plugin action invoke herdr-ask.install-cli
```

The installed command is a small shim that always runs the currently
installed plugin, so it keeps working across `herdr plugin update`.

Optional keybinding to re-open the pane after hiding it, in
`~/.config/herdr/config.toml`:

```toml
[[keys.command]]
key = "prefix+a"
type = "plugin_action"
command = "herdr-ask.open"
description = "agent questions"
```

## Herdr desktop app

The desktop app runs agents on herdr-core rather than the terminal server, and
its panes are JavaScript mods. herdr-ask ships one: the same inbox as a native
pane, with clickable options, text boxes and a Send button (⌘↵).

```sh
git clone https://github.com/adam8797/herdr-ask && cd herdr-ask
bin/herdr-ask install    # `herdr-ask` on PATH (~/.local/bin) for agents, and
                         # the mod, into ~/.config/herdr-app/mods/herdr-ask
herdr-app check ~/.config/herdr-app/mods/herdr-ask
```

Agents use the same `herdr-ask` command and MCP server. herdr-ask detects the
desktop app by `HC_TERMINAL_ID` in the agent's environment (`--backend core`
forces it). Then:

- The question opens the inbox mod in a split beside the asking agent
  (`placement = "tab"` gives it its own tab), via `herdr-app do`. Focus stays
  on the agent unless `focus = true`.
- Answers go to the agent with `hc send`. One that is busy gets them when it
  stops: a hidden herdr-core terminal (`herdr-ask-<terminal>`) waits with
  `hc wait` and then delivers.
- The pane lists the questions of its space, refreshes when the state folder
  changes, and closes itself when they're all answered, unless it is
  pinned (the Pin button in its top bar).
- To open it with nothing to answer: "Agent questions" in the command
  palette, or `herdr-ask open` in a terminal of that space. A pane opened by
  hand starts pinned, and new questions go to it.

Tested live on Linux with herdr-app 0.1.21 and herdr-core 0.1.23: the pane
opens beside the asking agent, answers are delivered with `hc send`, the
hidden waiter delivers and removes itself, and the pane closes when empty.
Not yet tried live: Windows, WSL and macOS, and the waiter's `hc wait` on an
agent that is busy for real (tested with fakes). Spaces on a remote machine
aren't supported yet: herdr-ask runs, and keeps its queue, on this machine.
Please open an issue if something doesn't work.

### Windows

The desktop app runs on Windows; so does herdr-ask with it (Python 3.9+ from
python.org or the Store). In PowerShell, from a checkout:

```powershell
py bin\herdr-ask install   # herdr-ask.cmd in %USERPROFILE%\.local\bin, and the mod
```

Add `%USERPROFILE%\.local\bin` to your user PATH if `install` says it
isn't there, then open a new terminal. Passing JSON on a Windows command line
is fragile (PowerShell and cmd.exe both re-quote it), so on Windows give agents
the MCP server, or have them use `--spec @file.json` / `--spec -` with stdin
rather than inline `--spec '{...}'`.

With the app's `wsl` setting, agents, `hc` and the mod's commands run inside
your Linux distribution. Install from there instead: `bin/herdr-ask install` inside
WSL. It finds the Windows
app's folder (`/mnt/c/Users/<you>/.config/herdr-app`) by itself; pass
`--app-home` if it can't. If the app can't watch herdr-ask's state folder
inside WSL, the pane still refreshes every 5 seconds.

The terminal version of Herdr doesn't run on Windows, so neither does the
terminal inbox.

## Teach your agents to use it

Either give the agent the CLI (works with any agent that can run shell
commands) by adding [`AGENTS-SNIPPET.md`](AGENTS-SNIPPET.md) to its
`CLAUDE.md` / `AGENTS.md`, or register the MCP server, which adds
`ask_user_async`, `get_answers`, `list_questions` and `cancel_questions` tools:

```sh
claude mcp add herdr-ask -- herdr-ask mcp       # Claude Code
```

The agent must run inside a Herdr pane: herdr-ask uses `HERDR_PANE_ID` to
know whom to answer.

## Agent CLI

```sh
# Multiple choice with a default (returns immediately with the question id)
herdr-ask ask "Which database?" -o Postgres -o SQLite -d Postgres --header DB

# Multi-select, allowing a custom answer
herdr-ask ask "Which suites should I run?" -o unit -o integration -o e2e --multi -d unit

# Short and open-ended
herdr-ask ask "Service name?" -d billing-svc
herdr-ask ask "Any constraints for the migration?" -t open --details "downtime, data that must not move"

# Several at once
herdr-ask ask --spec '{"questions": [
  {"question": "Which database?", "options": [{"label": "Postgres", "description": "matches the others"}, "SQLite"], "default": "Postgres"},
  {"question": "Service name?", "type": "short"},
  {"question": "Anything else?", "type": "open"}]}'

herdr-ask ask "Deploy now?" -o yes -o no --wait --timeout 600   # block (rare)
herdr-ask ask "..." --mode poll   # never type into me; I'll run `herdr-ask answers`

herdr-ask answers            # answers you haven't seen yet (marks them seen)
herdr-ask list               # your open / unseen questions
herdr-ask show q_1a2b3c      # full question and answer, even after delivery
herdr-ask wait [ids]         # block until answered
herdr-ask cancel q_1a2b3c    # withdraw a question (or --all)
```

Every command takes `--format json`. Spec fields per question: `question`
(required), `type` (`choice` | `short` | `open`, inferred), `header`, `details`,
`options` (strings or `{label, description}`), `multi`,
`default` (an option label, a list of labels for multi, or text; a default
that isn't an option pre-fills "Other"). Up to 10
questions per call.

The message an agent receives looks like:

```
[herdr-ask] The user answered 2 of your queued questions: q_6f5b7b (Which database?): "Postgres"; q_dc6252 (Any constraints?): "No downtime on weekdays.\nKeep the audit table." (These answer questions you asked earlier with herdr-ask; continue accordingly.)
```

It is a single line (line breaks in answers are escaped) because some agent
UIs submit on a newline. Long answers are truncated with a pointer to
`herdr-ask show`.

## Answering (inbox keys)

| Key | Action |
| --- | --- |
| Tab / Shift-Tab, ↑ ↓ | move between questions (↑ ↓ also move through options and lines) |
| Space, Enter, 1–9 | select an option (Enter on a single-choice question also moves on) |
| typing | answer text questions, or the "Other" option |
| Enter | new line in open-ended answers |
| Ctrl-E | edit the current text answer in `$EDITOR` |
| Ctrl-S | send every answer marked ✓ ready |
| Ctrl-X | decline the question (the agent is told) |
| Ctrl-R | restore the agent's default |
| Ctrl-U / Ctrl-W | clear the answer / delete a word |
| Ctrl-Q | hide the pane; questions stay open, the next question (or `herdr-ask.open`) re-opens it |

A question counts as ready when it has an answer, including a pre-filled
default, or is declined. Unanswered questions stay in the pane after Ctrl-S.

There is one inbox per Herdr workspace. It opens beside the asking agent and
shows questions from every agent in that workspace, grouped by agent.

## Settings

`config.toml` in the directory printed by `herdr plugin config-dir herdr-ask`, or
`~/.config/herdr-ask/config.toml` (the desktop app reads only this one, as
does anything run without `herdr` on PATH). With the desktop app,
`placement` is `split` or `tab`:

```toml
placement = "split"   # split | tab | overlay | zoomed | popup
direction = "right"   # for splits: right | down
# width = "60%"       # for popups
# height = 20
focus = false         # move focus to the inbox when it opens
notify = true         # Herdr notification when a question arrives
close_delay = 1.2     # seconds the "sent" message shows before the pane closes
max_delivery_chars = 2000
```

## How it works

- State lives in `~/.local/state/herdr-ask/<server>/state.json`
  (`$HERDR_ASK_HOME` overrides), keyed by the Herdr server's socket so
  sessions don't mix. Writers take a file lock; files are replaced atomically.
- `herdr-ask ask` records the questions, then opens the inbox with
  `herdr plugin pane open` unless that workspace's inbox process is alive.
- The inbox polls the state file, keeps your in-progress edits when
  questions arrive or are withdrawn, and exits (closing its pane) when none
  are left. That check runs under the lock, so a question asked at that
  moment re-opens the pane rather than getting lost.
- On submit, answers are written, then delivered with `herdr agent prompt`
  to agents that are idle, done or unknown (`herdr pane run` if the pane has no
  recognised agent). Agents that are working or blocked get theirs from the
  `pane.agent_status_changed` hook later. A claim on each question prevents
  double delivery.
- `pane.closed` cancels the closed pane's questions. On server startup,
  questions whose panes are gone are dropped, deliveries are retried and
  inboxes re-opened.

- Desktop app: the mod (`mods/herdr-ask/`) only draws. It runs
  `herdr-ask gui list|submit|release` (the command line comes from `cli.json`,
  written by `install-desktop`), so both versions share one queue and one
  delivery engine. The pane stamps the inbox record every few seconds; a
  record that goes stale counts as closed, and the next question re-opens it.

## Development

```sh
python3 -m pytest          # fakes herdr, hc and herdr-app (tests/fake_*.py)
node --test tests/js/logic.test.mjs
```

The tests drive the real curses UI in a pseudo-terminal, and run the mod's
answer logic (`mods/herdr-ask/logic.js`) against `herdr-ask gui submit`
when `node` is installed. `main.js` type-checks against herdr-app's
`api/released/*.d.ts` (`tsc --checkJs`, mapping the `herdr` module to
`herdr.d.ts`).

## License

MIT, see [LICENSE](LICENSE).
