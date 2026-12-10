# Agent questions (herdr-ask)

Coding agents ask you questions without stopping their work, and you answer them in a
pane beside them whenever you get to it. The pane appears when an agent asks, lists
every open question in the space grouped by the agent that asked, with the agent's
suggested answer already filled in, and sends all your answers in one go: each agent
gets its own as a message typed into its terminal. When nothing is left to answer it
fades away and closes, unless you pinned it open.

![Agent questions](preview.png)

## What you see

A mod pane, usually split to the right of the asking agent's terminal, titled
"Agent questions" (the pane's own title bar; the mod doesn't repeat it). Everything
is drawn in `theme()` colors on `surface`, base text 13px in `foreground`.

1. **Top bar**, `chrome` background, 14px side padding, 9px top and bottom, a 1px
   `border` line under it. Left: "4 open · 3 ready" in `muted`, 12px (empty when
   nothing is open). Right, 10px apart:
   - **Pin** button: 24px tall, 9px padding, 7px corners, 1px border, a 13px Lucide
     "pin" icon then the word. Unpinned: "Pin", `border` outline, `surface` fill,
     icon and text `muted`. Pinned: "Pinned", `accent` outline, `selected` fill,
     `accent` icon, `foreground` text.
   - Shortcut hint "Ctrl+↵" ("⌘↵" on macOS) in `dim`, 11px. Shown only with open questions.
   - **Send** button: 28px tall, 12px padding, 7px corners, 12.5px medium. Reads
     "Send 3" with `solid` fill and `solid_foreground` text when 3 answers are
     ready, plain "Send" in `raised`/`muted` when none are, "Sending…" while sending.
2. **Question list**, scrollable, 14px padding at the sides and top. One group per
   agent, 18px apart, agents in order of their first question:
   - Group header: an 8px round status dot in the theme color of the agent's status
     (`working`, `blocked`, `done`, `idle`; `dim` when unknown), the agent's name
     semibold ("claude-code"), then in `dim` 12px "t8 · working · asked 3m ago".
   - Cards, 10px apart: `background` fill, 10px corners, 12px padding, 1px border,
     `border` color, or `accent` once the card is ready to send.
     - Card header: an optional tag the agent set ("Database": 11px, `raised` fill,
       `muted`, 4px corners), the kind in `dim` 11px ("pick one", "pick any",
       "short answer", "open answer"), the question in 13.5px semibold, and at the
       right "✓ ready" in `done` or "declined" in `blocked`, both 11.5px.
     - Optional details under it, 12px `muted`.
     - Choice options as rows (8px by 6px padding, 7px corners, `selected` fill when
       chosen, `hover` fill under the pointer): a 16px indicator, the label (medium
       when chosen) and an optional description in `dim` 12px. Single choice: a round
       indicator with an 8px `accent` dot centered in it. Multi-select: a square with
       4px corners, `accent` fill and a 12px bold "✓" in `accent_foreground`. Choice
       questions that allow it end with an "Other" row: the indicator, "Other" in
       `muted`, and a 30px text field ("Your own answer").
     - Short answer: a 32px one-line field. Open answer: a text area that grows from
       3 to 12 lines. Both 7px corners, `input` border, placeholder "Type an answer".
     - Under the answer, small bordered buttons (22px tall, 8px padding, `border`
       outline, `muted` text, 11.5px): "Decline" ("Answer instead" once declined),
       and "Use suggested answer" when you've changed a question that had a default.
       A declined card dims its answer area to 45%.
3. **Status line** at the bottom, only when there is something to say: 12px, a 1px
   line above, e.g. "Sent 3 answers to 2 agents. Busy agents get theirs when they
   finish." in `muted`, or an error in `blocked`.

With nothing open the list is replaced by a centered "No questions waiting." in
`muted` ("Loading…" before the first read).

## How it behaves

- **Appearing:** when an agent asks and the space has no live pane, the pane is
  split to the right of that agent's terminal and the keyboard goes back to the agent.
  An app notification says "claude-code has a question" (clicking it focuses the
  pane). Further questions land in the same pane.
- **Answering:** defaults are pre-filled, so a question with a default is ready as
  it arrives. Click an option; in single choice it replaces the pick. Typing in
  "Other" selects it. Ctrl+Enter or Ctrl+S anywhere in the pane (Cmd on macOS), or
  the Send button, sends every ready card at once, across agents. Cards that aren't
  ready stay. Sending with nothing ready says "Nothing to send yet: answer or decline
  a question first."
- **Delivery** (done by the herdr-ask command, not the mod): an idle agent gets one
  line typed into its input, `[herdr-ask] The user answered 2 of your queued
  questions: …`. A working agent gets it when it stops: a hidden terminal waits for
  it. Agent status only changes the header dot and text; blocked agents' cards look
  the same as the rest.
- **Motion** (all native transitions): new cards fade in (180ms) while sliding 24px in
  from the right (240ms, ease-out). Answered or withdrawn cards fade and slide out to
  the right while the space they took closes smoothly (240ms), so the cards below
  glide up rather than jump. An agent's whole group closes the same way with its last
  card. The pane's contents fade and slide in from the right when it opens.
- **Closing:** once everything is answered or withdrawn, the status line shows for
  1.2s, the contents fade out over the last 180ms, and the pane closes itself. A new
  question during that time cancels the close.
- **Pin:** pinned, the pane stays open when empty. Unpinning an empty pane closes it.
  A pane opened by hand ("Agent questions" in the command palette, or `herdr-ask
  open` in a terminal) starts pinned and receives new questions instead of a second
  pane being opened. It stays on the space it was opened in.
- Edits survive: questions arriving or being withdrawn never reset what you've typed
  or picked in other cards.

## Built from

- **Requires the herdr-ask command** (Python 3.9+, no dependencies) from
  https://github.com/adam8797/herdr-ask. It holds the queue and does delivery; the
  mod only draws. Install with `git clone … && cd herdr-ask && bin/herdr-ask
  install`, which puts `herdr-ask` in `~/.local/bin` and copies this mod into
  `~/.config/herdr-app/mods/herdr-ask/` with a `cli.json`:
  `{"argv": ["/usr/bin/python3", "/path/to/herdr-ask/bin/herdr-ask", "--backend", "core"]}`.
  Without `cli.json` the mod runs `herdr-ask --backend core` from PATH.
- **Files:** `mods/herdr-ask/main.js` (the view), `logic.js` (pure draft logic, no
  imports), `mod.json`, `pin.svg` (Lucide "pin", ISC).
- **`mod.json`:** `{"place": "none", "focusable": true, "palette": [{"title": "Agent
  questions", "command": "tab.new", "args": {"name": "Agent questions", "mod":
  "herdr-ask"}, "words": "herdr-ask ask answer inbox"}]}`.
- **`props`:** `{space}` when herdr-ask opens the pane. No props means opened by hand.
- **The contract**, all through `exec(argv[0], [...argv.slice(1), "gui", …])`, each
  printing one JSON object (or `{"error": "…"}` with exit 1):
  - `gui list --space S` → `{store, space, questions: [{id, type: "choice"|"short"|"open",
    question, header, details, options: [{label, description}], multi, allow_other,
    default, pane_id, agent, created_at, seq}], inbox: {kind, pane, tab, seen, pinned} | null}`.
    It also stamps `inbox.seen`; herdr-ask treats a pane not seen for 20s as gone.
  - `gui submit --space S --answers '[{"id", "status": "answered"|"dismissed", "answer"}]'`
    → `{sent, agents, deferred, remaining}`. `answer` is an option label (single), a
    list of labels and Other text (multi), or text.
  - `gui release --space S` → `{released: true, pane, tab}` or `{released: false,
    pending | pinned}`. Only on `released: true` does the mod close the pane.
  - `gui pin --space S [--off]` → `{pinned}`. `gui adopt --space S` registers a
    hand-opened pane, pinned.
- **`herdr` functions:** `exec`, `readTextFile`, `appHome`, `props`, `spaces`,
  `panes`, `agents` (status dot), `run` (`pane.close`, `tab.close`), `notify`,
  `theme`, `watchFolder` (on `store`, re-read on change), `checking`, `window`
  (platform for the shortcut hint). A 5s `cx.timer.every` re-reads as a fallback and
  keeps `seen` fresh.
- **gpui-kit:** `View`, `div`, `svg`, `v_flex`, `h_flex`, `InputState`/`Input`,
  `TextareaState`/`Textarea` (`set_auto_grow(3, 12)`), `.transition("opacity" |
  "left" | "height", {duration, easing})`, `.on_size_change`, `.overflow_hidden`.
- The pane is opened by the herdr-ask command with `herdr-app do pane.split
  {direction: "right", pane, mod: "herdr-ask", props: {space}}`, renamed with
  `pane.rename`, and focus returned with `pane.focus {terminal}`.
- **Runs programs:** yes, `exec` of the herdr-ask command (which runs `hc` and
  `herdr-app`). It reads `~/.local/state/herdr-ask/` (or `$HERDR_ASK_HOME`),
  outside its own folder. No network.

## Watch out

- The mod is useless without the herdr-ask command: the pane shows "herdr-ask: could
  not run …". Copying only `mods/herdr-ask/` from this repo is not enough.
- Text states (`InputState`, `TextareaState`) are created once per question when it
  arrives, never in `render`, and `release()`d after the card has finished leaving,
  not when it disappears from the list, or the leaving card draws a dead field.
- Keep the draft object per question and mutate it in place: the text fields'
  `change` handlers hold it. "Use suggested answer" must `Object.assign` into it.
- Every `flex_1` column inside a row needs `min_w(0)` (the question beside its
  "✓ ready" badge, an option's label and description beside its indicator). Without
  it the column is as wide as its unwrapped text and long questions run off the card.
- `items_center`/`justify_center` do nothing on a plain `div`: the radio dot ends up in
  the top-left corner. Use `h_flex` for the indicator box.
- `.transition` only animates later changes. Draw new cards at opacity 0 and +24px,
  then switch them to 1 and 0 about 40ms later with `cx.timer.after`. To close a
  gap, pin the card's wrapper to the height `on_size_change` last reported, then set
  it to 0 a tick later. The gap above each card and below each group must live inside
  those clipping wrappers, not in a flex `gap`, or the list snaps by that gap at the end.
- `theme()` is typed `Record<string, string>`: cast it to `` Record<string, `#${string}`> ``
  for `tsc --checkJs`.
- `cmd` in a keystroke is the platform key: Command on macOS but Super on Linux and
  Windows, so matching only `cmd-enter` makes Ctrl+Enter do nothing there. Match
  `ctrl-enter` and `ctrl-s` too. And text fields take Enter themselves: Ctrl+Enter
  typed in one arrives as the field's `submit` event with `secondary: true`, not as
  a key event on the pane, so send from that event as well. The hint asks
  `window()?.platform` to say "⌘↵" or "Ctrl+↵".
- A pane opened by hand has no pane id in the store, so closing it means closing
  every `herdr-ask` mod pane in that space's tabs (`panes()` where `p.mod` matches).
- Remote spaces (`machine` set) aren't supported: the queue lives on this computer.
- Tested on Linux with herdr-app 0.1.21 and herdr-core 0.1.23. Windows and macOS
  are covered by the command's tests, not tried in the app.

## Done when

- `herdr-app check ~/.config/herdr-app/mods/herdr-ask` passes.
- From an agent's terminal, `herdr-ask ask "Which DB?" -o Postgres -o SQLite -d
  SQLite` returns at once, and the pane splits in to the right of that terminal
  with the card sliding in, SQLite pre-selected and "✓ ready" showing, while the
  keyboard stays in the agent.
- A second `herdr-ask ask "Name?" -t short -d svc` adds a card to the same pane
  ("2 open · 2 ready").
- Ctrl+Enter sends both: the agent's input receives one `[herdr-ask] The user
  answered 2 of your queued questions: …` line, the cards slide out, and the pane
  fades and closes about a second later.
- `herdr-ask cancel <id>` on the top of two cards: it slides out to the right and
  the second card glides up without a jump.
- `herdr-ask open` opens an empty, pinned pane showing "No questions waiting.".
  Clicking "Pinned" closes it. "Agent questions" from the command palette opens one
  pinned too.
- Answering a question while its agent is working delivers when the agent stops.
