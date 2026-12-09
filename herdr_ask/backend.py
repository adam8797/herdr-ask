"""Which Herdr an agent runs under, and how to reach it.

* ``tui``: Herdr, the terminal multiplexer. Agents see ``HERDR_PANE_ID``;
  the ``herdr`` CLI, plugin panes and event hooks are available.
* ``core``: herdr-core, as used by the Herdr desktop app. Agents see
  ``HC_TERMINAL_ID``; ``hc`` runs terminals and ``herdr-app`` drives the
  window, where the inbox is a mod pane.

Every backend speaks of "panes" and "workspaces": for ``core`` a pane is a
terminal address (``t7``) and a workspace is an app space id.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from . import herdr

# Agent statuses in which typing into the agent is safe. "working" would land
# mid-turn; "blocked" means it is waiting on a permission prompt.
DELIVERABLE = {"idle", "done", "unknown", "error", None}


@dataclass
class Outcome:
    """Result of trying to deliver text, or to open the inbox."""
    state: str            # delivered | deferred | gone | opened | failed
    detail: str = ""
    record: dict | None = None  # for opened: what to remember about the inbox


class TuiBackend:
    name = "tui"
    caller_env = "HERDR_PANE_ID"

    def caller(self) -> str:
        return os.environ.get("HERDR_PANE_ID", "")

    def store_key(self) -> str:
        from .store import server_key
        return server_key()

    def workspace_of(self, pane: str) -> str | None:
        return herdr.workspace_of(pane)

    def agent_label(self, pane: str) -> str:
        return herdr.agent_label(pane)

    def pane_state(self, pane: str) -> tuple[bool, str | None]:
        return herdr.pane_state(pane)

    def deliver(self, pane: str, text: str) -> Outcome:
        r = herdr.agent_prompt(pane, text)
        if not r.ok and r.error_code not in ("agent_blocked", "agent_prompt_stalled", "timeout"):
            # Not recognised as an agent (e.g. plain shell or unsupported CLI).
            r = herdr.pane_run(pane, text)
        if r.ok or r.error_code == "agent_prompt_stalled":
            # "stalled" means the text was submitted but no turn was observed.
            return Outcome("delivered")
        if herdr.is_not_found(r):
            return Outcome("gone", "agent pane is gone")
        return Outcome("deferred", r.message or r.error_code)

    def open_inbox(self, workspace: str, target: str | None, cfg: dict) -> Outcome:
        r = herdr.open_inbox(workspace, target, cfg)
        if r.ok:
            return Outcome("opened")
        return Outcome("failed", r.message or r.error_code)

    def inbox_alive(self, rec: dict) -> bool:
        return False  # the pid check in deliver.inbox_alive covers TUI inboxes

    def notify(self, title: str, body: str) -> None:
        herdr.notify(title, body)

    def after_deferred(self, store, pane: str) -> None:
        """The pane.agent_status_changed hook delivers later; nothing to do."""


_BACKENDS = {}


def get(name: str | None = None):
    name = name or detect()
    if name not in _BACKENDS:
        if name == "tui":
            _BACKENDS[name] = TuiBackend()
        elif name == "core":
            from .core import CoreBackend
            _BACKENDS[name] = CoreBackend()
        else:
            raise ValueError(f"unknown backend {name!r} (tui or core)")
    return _BACKENDS[name]


def detect() -> str:
    explicit = os.environ.get("HERDR_ASK_BACKEND")
    if explicit:
        return explicit
    if os.environ.get("HERDR_PANE_ID"):
        return "tui"
    if os.environ.get("HC_TERMINAL_ID"):
        return "core"
    return "tui"
