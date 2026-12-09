"""The inbox pane: a curses UI listing every open question in a workspace.

`InboxModel` holds the drafts and key handling (no curses, unit-testable);
`render` turns it into styled rows; `App` runs the curses loop.
"""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time

from . import config, deliver, herdr
from .store import Store, is_open, pending_in_workspace

# --- model --------------------------------------------------------------------


class Draft:
    """The user's in-progress answer to one question."""

    def __init__(self, q: dict):
        self.q = q
        self.reset()

    # shape
    @property
    def kind(self) -> str:
        return self.q["type"]

    @property
    def labels(self) -> list[str]:
        return [o["label"] for o in self.q.get("options", [])]

    @property
    def other_slot(self) -> int | None:
        return len(self.labels) if self.q.get("allow_other") else None

    @property
    def n_slots(self) -> int:
        return len(self.labels) + (1 if self.q.get("allow_other") else 0)

    def reset(self) -> None:
        q = self.q
        self.declined = False
        self.selected: set[int] = set()
        self.other = ""
        self.text = ""
        self.cursor = 0  # highlighted option (choice)
        d = q.get("default")
        if self.kind == "choice":
            values = d if isinstance(d, list) else ([d] if d else [])
            for v in values:
                if v in self.labels:
                    self.selected.add(self.labels.index(v))
                elif self.other_slot is not None:
                    self.selected.add(self.other_slot)
                    self.other = v
            self.cursor = min(self.selected) if self.selected else 0
            self.pos = len(self.other)
        else:
            self.text = d or ""
            self.pos = len(self.text)

    # state
    @property
    def on_other(self) -> bool:
        return self.kind == "choice" and self.cursor == self.other_slot

    @property
    def editing_text(self) -> bool:
        return self.kind in ("short", "open") or self.on_other

    @property
    def buffer(self) -> str:
        return self.other if self.kind == "choice" else self.text

    @buffer.setter
    def buffer(self, value: str) -> None:
        if self.kind == "choice":
            self.other = value
        else:
            self.text = value

    def answered(self) -> bool:
        if self.declined:
            return True
        if self.kind == "choice":
            if not self.selected:
                return False
            return self.other_slot not in self.selected or bool(self.other.strip())
        return bool(self.text.strip())

    def value(self):
        if self.kind == "choice":
            vals = []
            for i in sorted(self.selected):
                vals.append(self.other.strip() if i == self.other_slot else self.labels[i])
            return vals if self.q.get("multi") else vals[0]
        return self.text.strip() if self.kind == "short" else self.text.rstrip()

    def is_modified(self) -> bool:
        snapshot = (self.declined, set(self.selected), self.other, self.text)
        self_copy = Draft(self.q)
        return snapshot != (self_copy.declined, self_copy.selected, self_copy.other, self_copy.text)

    # editing
    def choose(self, i: int) -> None:
        self.declined = False
        if self.q.get("multi"):
            self.selected ^= {i}
        else:
            self.selected = {i}

    def insert(self, s: str) -> None:
        if self.kind == "short":
            s = s.replace("\n", " ")
        buf = self.buffer
        self.buffer = buf[: self.pos] + s + buf[self.pos:]
        self.pos += len(s)
        self.declined = False
        if self.on_other and self.other:
            if self.q.get("multi"):
                self.selected.add(self.other_slot)
            else:
                self.selected = {self.other_slot}

    def backspace(self) -> None:
        if self.pos > 0:
            buf = self.buffer
            self.buffer = buf[: self.pos - 1] + buf[self.pos:]
            self.pos -= 1
        self._other_cleared()

    def delete(self) -> None:
        buf = self.buffer
        self.buffer = buf[: self.pos] + buf[self.pos + 1:]
        self._other_cleared()

    def clear(self) -> None:
        self.buffer = ""
        self.pos = 0
        self._other_cleared()

    def _other_cleared(self) -> None:
        if self.on_other and not self.other:
            self.selected.discard(self.other_slot)

    def line_col(self) -> tuple[int, int]:
        before = self.buffer[: self.pos]
        return before.count("\n"), len(before) - (before.rfind("\n") + 1)

    def move_line(self, delta: int) -> bool:
        """Move the cursor a line up/down in multi-line text. False at an edge."""
        lines = self.buffer.split("\n")
        row, col = self.line_col()
        row += delta
        if row < 0 or row >= len(lines):
            return False
        self.pos = sum(len(l) + 1 for l in lines[:row]) + min(col, len(lines[row]))
        return True


class InboxModel:
    def __init__(self):
        self.drafts: dict[str, Draft] = {}
        self.order: list[str] = []
        self.focus = 0
        self.message = ""
        self.message_at = 0.0

    def sync(self, questions: list[dict]) -> None:
        """Bring the draft list in line with the open questions, keeping edits."""
        focused = self.focused_id()
        by_pane: dict[str, float] = {}
        for q in questions:
            t = q.get("created_at", 0)
            by_pane[q["pane_id"]] = min(t, by_pane.get(q["pane_id"], t))
        questions = sorted(questions, key=lambda q: (by_pane[q["pane_id"]], q["pane_id"],
                                                     q.get("created_at", 0), q.get("seq", 0)))
        ids = [q["id"] for q in questions]
        for q in questions:
            if q["id"] in self.drafts:
                self.drafts[q["id"]].q = q
            else:
                self.drafts[q["id"]] = Draft(q)
        for qid in list(self.drafts):
            if qid not in ids:
                del self.drafts[qid]
        old_order = self.order
        self.order = ids
        if focused in ids:
            self.focus = ids.index(focused)
        elif focused is not None and old_order:
            # Focus the question that followed the one that went away.
            idx = old_order.index(focused)
            later = [q for q in old_order[idx:] if q in ids]
            self.focus = ids.index(later[0]) if later else max(0, len(ids) - 1)
        self.focus = min(self.focus, max(0, len(ids) - 1))

    def focused_id(self) -> str | None:
        return self.order[self.focus] if self.order else None

    def current(self) -> Draft | None:
        qid = self.focused_id()
        return self.drafts[qid] if qid else None

    def ready(self) -> list[Draft]:
        return [self.drafts[i] for i in self.order if self.drafts[i].answered()]

    def say(self, msg: str) -> None:
        self.message, self.message_at = msg, time.time()

    def move(self, delta: int) -> None:
        if self.order:
            self.focus = (self.focus + delta) % len(self.order)

    def collect(self) -> list[tuple[str, str, object]]:
        out = []
        for d in self.ready():
            if d.declined:
                out.append((d.q["id"], "dismissed", None))
            else:
                out.append((d.q["id"], "answered", d.value()))
        return out

    def handle(self, key: str) -> str | None:
        """Apply a key. Returns "submit", "quit", "editor" or None."""
        if key == "ctrl-s":
            return "submit"
        if key in ("ctrl-q", "ctrl-c"):
            return "quit"
        d = self.current()
        if d is None:
            return None
        if key == "tab":
            self.move(1)
        elif key == "btab":
            self.move(-1)
        elif key == "ctrl-x":
            d.declined = not d.declined
        elif key == "ctrl-r":
            d.reset()
        elif key == "ctrl-e":
            return "editor" if d.editing_text else None
        elif key == "pgdn":
            self.move(1)
        elif key == "pgup":
            self.move(-1)
        elif d.kind == "choice":
            self._choice_key(d, key)
        else:
            self._text_key(d, key)
        return None

    def _choice_key(self, d: Draft, key: str) -> None:
        if key == "up":
            if d.cursor > 0:
                d.cursor -= 1
                d.pos = len(d.other)
            else:
                self.move(-1)
        elif key == "down":
            if d.cursor < d.n_slots - 1:
                d.cursor += 1
                d.pos = len(d.other)
            else:
                self.move(1)
        elif d.on_other:
            if key == "enter":
                if d.other.strip():
                    if not d.q.get("multi"):
                        d.selected = {d.other_slot}
                        self.move(1)
            elif not self._edit_key(d, key) and len(key) == 1 and key.isprintable():
                d.insert(key)
        elif key in (" ", "enter"):
            d.choose(d.cursor)
            if key == "enter" and not d.q.get("multi"):
                self.move(1)
        elif len(key) == 1 and key.isdigit() and 1 <= int(key) <= len(d.labels):
            d.cursor = int(key) - 1
            d.choose(d.cursor)
        elif key in ("backspace", "delete"):
            d.selected.discard(d.cursor) if d.q.get("multi") else d.selected.clear()

    def _text_key(self, d: Draft, key: str) -> None:
        if key == "enter":
            if d.kind == "open":
                d.insert("\n")
            else:
                self.move(1)
        elif key == "up":
            if not (d.kind == "open" and d.move_line(-1)):
                self.move(-1)
        elif key == "down":
            if not (d.kind == "open" and d.move_line(1)):
                self.move(1)
        elif self._edit_key(d, key):
            pass
        elif len(key) == 1 and key.isprintable():
            d.insert(key)

    @staticmethod
    def _edit_key(d: Draft, key: str) -> bool:
        if key == "backspace":
            d.backspace()
        elif key == "delete":
            d.delete()
        elif key == "left":
            d.pos = max(0, d.pos - 1)
        elif key == "right":
            d.pos = min(len(d.buffer), d.pos + 1)
        elif key in ("home", "ctrl-a"):
            d.pos = d.buffer.rfind("\n", 0, d.pos) + 1
        elif key == "end":
            nl = d.buffer.find("\n", d.pos)
            d.pos = len(d.buffer) if nl < 0 else nl
        elif key == "ctrl-u":
            d.clear()
        elif key == "ctrl-w":
            buf = d.buffer[: d.pos].rstrip()
            cut = max(buf.rfind(" "), buf.rfind("\n")) + 1
            d.buffer = d.buffer[:cut] + d.buffer[d.pos:]
            d.pos = cut
            d._other_cleared()
        else:
            return False
        return True


# --- rendering ----------------------------------------------------------------

def _wrap(text: str, width: int) -> list[str]:
    import textwrap
    out = []
    for para in text.split("\n"):
        out.extend(textwrap.wrap(para, max(10, width)) or [""])
    return out


def _chunks(line: str, width: int) -> list[str]:
    """Hard-wrap so a cursor position maps to exactly one cell."""
    width = max(1, width)
    return [line[i: i + width] for i in range(0, len(line) // width * width + 1, width)] or [""]


def _age(ts: float, now: float) -> str:
    s = max(0, int(now - ts))
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def render(model: InboxModel, width: int, now: float | None = None):
    """Body rows as lists of (text, style) segments, the row range of each
    question, and the cursor (row, col) when the focused field takes text."""
    now = now or time.time()
    rows: list[list[tuple[str, str]]] = []
    spans: dict[str, tuple[int, int]] = {}
    cursor = None
    last_pane = None
    total = len(model.order)
    for idx, qid in enumerate(model.order):
        d = model.drafts[qid]
        q = d.q
        focused = idx == model.focus
        if q["pane_id"] != last_pane:
            if rows:
                rows.append([])
            agent = q.get("agent") or q["pane_id"]
            who = agent if agent == q["pane_id"] else f"{agent} · {q['pane_id']}"
            rows.append([("● ", "accent"), (who, "accent_bold"), (f"  asked {_age(q.get('created_at', now), now)}", "dim")])
            last_pane = q["pane_id"]
        start = len(rows)
        marker = "▶ " if focused else "  "
        if d.declined:
            state = ("  ✗ declined", "warn")
        elif d.answered():
            state = ("  ✓ ready", "ok")
        else:
            state = ("", "")
        head = f"[{q['header']}] " if q.get("header") else ""
        kind = {"choice": "pick several" if q.get("multi") else "pick one", "short": "short answer", "open": "open answer"}[d.kind]
        qlines = _wrap(head + q["question"], width - 4)
        for i, line in enumerate(qlines):
            seg = [(marker if i == 0 else "  ", "accent" if focused else ""), (line, "bold" if focused else "")]
            if i == len(qlines) - 1:
                seg += [(f"  ({idx + 1}/{total} · {kind})", "dim"), state]
            rows.append(seg)
        if q.get("details"):
            for line in _wrap(q["details"], width - 6):
                rows.append([("    ", ""), (line, "dim")])

        indent = "    "
        if d.kind == "choice":
            for i in range(d.n_slots):
                is_other = i == d.other_slot
                sel = i in d.selected
                if q.get("multi"):
                    box = "[x] " if sel else "[ ] "
                else:
                    box = "(•) " if sel else "( ) "
                here = focused and d.cursor == i
                pointer = "› " if here else "  "
                if is_other:
                    label = "Other: "
                    prefix = f"{indent}{pointer}{box}{label}"
                    text_w = max(5, width - len(prefix) - 1)
                    chunks = _chunks(d.other, text_w) if (here or d.other) else [""]
                    for j, ch in enumerate(chunks):
                        lead = prefix if j == 0 else " " * len(prefix)
                        hint = "type your own answer" if (not d.other and here) else ""
                        rows.append([(lead[:len(indent) + 2], "accent" if here else ""),
                                     (lead[len(indent) + 2:], "ok" if sel else ""),
                                     (ch, "input" if here else ""), (hint, "dim")])
                    if here:
                        r, c = 0, d.pos
                        cursor = (len(rows) - len(chunks) + c // text_w, len(prefix) + c % text_w)
                    continue
                label = d.labels[i]
                num = f"{i + 1}. " if i < 9 else "   "
                desc = q["options"][i].get("description")
                line = [(indent + pointer, "accent" if here else ""), (box, "ok" if sel else ""),
                        (num, "dim"), (label, "bold" if sel else "")]
                if desc:
                    line.append((f" — {desc}", "dim"))
                rows.append(line)
        else:
            text_w = max(5, width - len(indent) - 3)
            if not d.text and not focused:
                rows.append([(indent + "▏ ", "dim"), ("(no answer)", "dim")])
            else:
                first_row = len(rows)
                lines = d.text.split("\n")
                for li, line in enumerate(lines):
                    for ch in _chunks(line, text_w):
                        rows.append([(indent + "▏ ", "accent" if focused else "dim"), (ch, "input" if focused else "")])
                if not d.text and focused:
                    hint = "type here · Enter for a new line · Ctrl-E opens $EDITOR" if d.kind == "open" else "type here"
                    rows[-1].append((hint, "dim"))
                if focused:
                    lrow, col = d.line_col()
                    r = first_row + sum(len(_chunks(l, text_w)) for l in lines[:lrow]) + col // text_w
                    cursor = (r, len(indent) + 2 + col % text_w)
        if q.get("default") is not None and d.is_modified():
            dflt = q["default"]
            dflt = ", ".join(dflt) if isinstance(dflt, list) else dflt
            rows.append([(indent, ""), (f"default: {dflt.splitlines()[0][:60]} (Ctrl-R restores)", "dim")])
        spans[qid] = (start, len(rows))
        rows.append([])
    return rows, spans, cursor


def help_line(model: InboxModel) -> str:
    d = model.current()
    move = "Tab/↑↓ move"
    if d is None:
        return "Ctrl-Q hide"
    if d.kind == "choice" and not d.on_other:
        edit = "Space/Enter/1-9 select" if not d.q.get("multi") else "Space toggle"
    elif d.kind == "open":
        edit = "Enter newline · Ctrl-E editor"
    else:
        edit = "type to answer"
    return f"{move} · {edit} · Ctrl-S send ready · Ctrl-X decline · Ctrl-R reset · Ctrl-Q hide"


# --- curses app ------------------------------------------------------------------

KEYMAP = {}


def _init_keymap(curses) -> None:
    KEYMAP.update({
        curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_LEFT: "left", curses.KEY_RIGHT: "right",
        curses.KEY_BTAB: "btab", curses.KEY_BACKSPACE: "backspace", curses.KEY_DC: "delete",
        curses.KEY_HOME: "home", curses.KEY_END: "end", curses.KEY_ENTER: "enter",
        curses.KEY_RESIZE: "resize", curses.KEY_PPAGE: "pgup", curses.KEY_NPAGE: "pgdn",
    })


def norm_key(k) -> str | None:
    if isinstance(k, int):
        return KEYMAP.get(k)
    if k in ("\n", "\r"):
        return "enter"
    if k == "\t":
        return "tab"
    if k in ("\x7f", "\x08"):
        return "backspace"
    if k == "\x1b":
        return "esc"
    if len(k) == 1 and 0 < ord(k) < 32:
        return "ctrl-" + chr(ord(k) + 96)
    return k


class App:
    def __init__(self, store: Store, workspace: str, cfg: dict):
        self.store = store
        self.ws = workspace
        self.cfg = cfg
        self.model = InboxModel()
        self.top = 0
        self.mtime = None
        self.empty_since: float | None = None

    def reload(self) -> None:
        m = self.store.mtime()
        if m != self.mtime:
            self.mtime = m
            self.model.sync(pending_in_workspace(self.store.read(), self.ws))

    # actions
    def submit(self, scr) -> None:
        answers = self.model.collect()
        if not answers:
            self.model.say("Nothing ready to send: answer or decline (Ctrl-X) a question first.")
            return
        self.model.say("Sending…")
        self.draw(scr)
        now = time.time()
        sent = []
        with self.store.transaction() as st:
            for qid, status, value in answers:
                q = st["questions"].get(qid)
                if q and is_open(q):
                    q["status"], q["answer"], q["answered_at"] = status, value, now
                    sent.append(dict(q))
        panes = sorted({q["pane_id"] for q in sent if q.get("mode") == "notify"})
        results = [deliver.flush(self.store, p, self.cfg) for p in panes]
        n_agents = len({q["pane_id"] for q in sent})
        deferred = sum(1 for r in results if r.startswith("deferred"))
        msg = f"Sent {len(sent)} answer{'s' if len(sent) != 1 else ''} to {n_agents} agent{'s' if n_agents != 1 else ''}."
        if deferred:
            msg += " Busy agents get theirs when they go idle."
        self.model.say(msg)
        self.reload()

    def editor(self, scr, curses) -> None:
        d = self.model.current()
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(d.buffer)
            path = f.name
        curses.def_prog_mode()
        curses.endwin()
        try:
            subprocess.call([*editor.split(), path])
            with open(path, encoding="utf-8") as f:
                text = f.read().rstrip("\n")
        except OSError as e:
            text = None
            self.model.say(f"Could not run {editor}: {e}")
        finally:
            os.unlink(path)
            curses.reset_prog_mode()
            scr.refresh()
        if text is not None:
            if d.kind == "short":
                text = " ".join(text.split())
            d.clear()
            d.insert(text)

    # drawing
    def draw(self, scr) -> None:
        import curses
        h, w = scr.getmaxyx()
        scr.erase()
        if h < 4 or w < 20:
            scr.addstr(0, 0, "herdr-ask: pane too small"[: w - 1])
            scr.refresh()
            return
        n = len(self.model.order)
        ready = len(self.model.ready())
        title = f" herdr-ask · {n} open question{'s' if n != 1 else ''}"
        if ready:
            title += f" · {ready} ready (Ctrl-S sends)"
        self._put(scr, 0, 0, title.ljust(w), "title", w)

        body_h = h - 3
        if not n:
            self._put(scr, 2, 2, self.model.message or "No questions waiting.", "ok", w - 2)
        rows, spans, cursor = render(self.model, w - 1)
        qid = self.model.focused_id()
        if qid in spans:
            s, e = spans[qid]
            if cursor:
                if cursor[0] < self.top:
                    self.top = cursor[0]
                elif cursor[0] >= self.top + body_h:
                    self.top = cursor[0] - body_h + 1
            if e - s <= body_h:
                if s < self.top:
                    self.top = max(0, s - 1)
                elif e > self.top + body_h:
                    self.top = e - body_h
            elif not cursor:
                self.top = s
        self.top = max(0, min(self.top, max(0, len(rows) - body_h)))
        for i, row in enumerate(rows[self.top: self.top + body_h]):
            x = 0
            for text, style in row:
                if x >= w - 1:
                    break
                self._put(scr, 1 + i, x, text, style, w - 1 - x)
                x += len(text)
        if n and self.model.message and time.time() - self.model.message_at < 6:
            self._put(scr, h - 2, 0, " " + self.model.message, "ok", w - 1)
        self._put(scr, h - 1, 0, (" " + help_line(self.model)).ljust(w), "footer", w - 1)
        if cursor and self.top <= cursor[0] < self.top + body_h:
            curses.curs_set(1)
            scr.move(1 + cursor[0] - self.top, min(cursor[1], w - 2))
        else:
            curses.curs_set(0)
        scr.refresh()

    def _put(self, scr, y, x, text, style, maxw) -> None:
        if maxw <= 0:
            return
        try:
            scr.addstr(y, x, text[:maxw], self.styles.get(style, 0))
        except Exception:
            pass  # writing the bottom-right cell raises; harmless

    def _init_styles(self, curses) -> None:
        self.styles = {"": 0, "bold": curses.A_BOLD, "dim": curses.A_DIM,
                       "title": curses.A_REVERSE | curses.A_BOLD, "footer": curses.A_REVERSE,
                       "input": curses.A_UNDERLINE}
        accent = ok = warn = 0
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            curses.init_pair(1, curses.COLOR_CYAN, bg)
            curses.init_pair(2, curses.COLOR_GREEN, bg)
            curses.init_pair(3, curses.COLOR_YELLOW, bg)
            accent, ok, warn = curses.color_pair(1), curses.color_pair(2), curses.color_pair(3)
        self.styles.update({"accent": accent, "accent_bold": accent | curses.A_BOLD, "ok": ok, "warn": warn})

    # loop
    def loop(self, scr) -> str:
        import curses
        _init_keymap(curses)
        self._init_styles(curses)
        curses.raw()  # Ctrl-S/Ctrl-Q/Ctrl-C reach us
        scr.keypad(True)
        scr.timeout(300)
        while True:
            self.reload()
            if not self.model.order:
                self.empty_since = self.empty_since or time.time()
                if time.time() - self.empty_since >= float(self.cfg.get("close_delay", 1.2)):
                    if release(self.store, self.ws, only_if_empty=True):
                        return "done"
                    self.empty_since = None
                    self.mtime = None
                    continue
            else:
                self.empty_since = None
            self.draw(scr)
            try:
                k = scr.get_wch()
            except curses.error:
                continue
            key = norm_key(k)
            if key is None or key == "resize":
                continue
            action = self.model.handle(key)
            if action == "submit":
                self.submit(scr)
            elif action == "editor":
                self.editor(scr, curses)
            elif action == "quit":
                release(self.store, self.ws, only_if_empty=False)
                return "hidden"


# --- process lifecycle ----------------------------------------------------------

def claim(store: Store, ws: str) -> bool:
    """Register this process as the workspace's inbox. False if another runs."""
    with store.transaction() as st:
        rec = st["inboxes"].get(ws)
        if rec and rec.get("pid") and rec.get("pid") != os.getpid() and deliver.inbox_alive(rec):
            return False
        st["inboxes"][ws] = {
            "state": "running", "pid": os.getpid(), "host": socket.gethostname(),
            "pane_id": os.environ.get("HERDR_PANE_ID"), "since": time.time(),
        }
        return True


def release(store: Store, ws: str, only_if_empty: bool) -> bool:
    """Unregister, atomically checking no question arrived meanwhile."""
    with store.transaction() as st:
        if only_if_empty and pending_in_workspace(st, ws):
            return False
        rec = st["inboxes"].get(ws)
        if rec and rec.get("pid") == os.getpid():
            del st["inboxes"][ws]
        return True


def run_inbox() -> int:
    import curses
    ws = os.environ.get("HERDR_ASK_WORKSPACE") or os.environ.get("HERDR_WORKSPACE_ID")
    if not ws:
        print("herdr-ask inbox: no workspace (HERDR_ASK_WORKSPACE / HERDR_WORKSPACE_ID)", file=sys.stderr)
        return 1
    os.environ.setdefault("ESCDELAY", "25")
    store = Store()
    cfg = config.load()

    def _term(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _term)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _term)
    if not claim(store, ws):
        result = "duplicate"
    else:
        try:
            result = curses.wrapper(App(store, ws, cfg).loop)
        finally:
            release(store, ws, only_if_empty=False)
    pane = os.environ.get("HERDR_PANE_ID")
    if pane and os.environ.get("HERDR_PLUGIN_ID"):
        herdr.close_plugin_pane(pane)
    return 0
