"""herdr-core / Herdr desktop app backend.

Terminals and agents: `hc` (herdr-core). The window, where the inbox is a mod
pane: `herdr-app`. Both are documented in their repos; JSON shapes used here:

* ``hc get <t> --json``: a Terminal (``address``, ``status``, ``state``,
  ``labels``, ``name``, ...). Errors: ``{"error": {"kind", "message", "hint"}}``
  on stderr; ``kind`` is ``not_found`` for a removed terminal.
* ``hc send <t> <text> --json``: pastes the text and presses Enter. Refuses with
  ``kind`` ``blocked`` (a person is needed) without typing.
* ``herdr-app ls``: ``{"spaces": [{"id", "name", "tabs": [{"id", "terminals":
  [{"terminal", "pane", "status", "app", "name"}]}]}]}``.
* ``herdr-app do <command> '<json args>'``: prints what it made (``{"pane"}``,
  ``{"space", "tab"}``) or ``{"error": "..."}`` and exits 1.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time

from . import compat, herdr
from .backend import DELIVERABLE, Outcome

MOD_NAME = "herdr-ask"
INBOX_TITLE = "Agent questions"
# A mod pane starts running only once it is shown, so a fresh inbox in a tab
# nobody is looking at can't report in. Until then we ask the app whether its
# pane still exists.
SEEN_FRESH = 20


def hc_bin() -> str:
    return os.environ.get("HERDR_ASK_HC_BIN") or shutil.which("hc") or "hc"


def app_bin() -> str:
    # Inside WSL the app is the Windows program, reached through WSL's interop.
    return (os.environ.get("HERDR_ASK_APP_BIN") or shutil.which("herdr-app")
            or (compat.in_wsl() and shutil.which("herdr-app.exe")) or "herdr-app")


def hc(*args: str, timeout: float = 15) -> herdr.Result:
    return herdr.call([hc_bin(), *args], timeout=timeout, name="hc")


def app(*args: str, timeout: float = 15) -> herdr.Result:
    return herdr.call([app_bin(), *args], timeout=timeout, name="herdr-app")


def app_do(command: str, args: dict) -> herdr.Result:
    return app("do", command, json.dumps(args))


_ls_cache: tuple[float, dict | None] = (0.0, None)


def app_ls(max_age: float = 2.0) -> dict | None:
    global _ls_cache
    if time.time() - _ls_cache[0] < max_age:
        return _ls_cache[1]
    r = app("ls", timeout=5)
    data = r.data if r.ok and isinstance(r.data, dict) else None
    _ls_cache = (time.time(), data)
    return data


def find_terminal(address: str) -> tuple[dict | None, dict | None, dict | None]:
    """(space, tab, terminal entry) for a terminal shown in the app."""
    world = app_ls() or {}
    for space in world.get("spaces") or []:
        for tab in space.get("tabs") or []:
            for t in tab.get("terminals") or []:
                if t.get("terminal") == address:
                    return space, tab, t
    return None, None, None


def status_of(terminal: dict) -> str | None:
    """hc 0.1.23 reports status as {"app", "msg", "state"}; older sources show a bare string."""
    status = terminal.get("status")
    if isinstance(status, dict):
        status = status.get("state")
    return status if isinstance(status, str) else None


def waiter_name(address: str) -> str:
    return ("herdr-ask-" + re.sub(r"[^a-z0-9_.-]", "-", address.lower()))[:32]


class CoreBackend:
    name = "core"
    caller_env = "HC_TERMINAL_ID"

    def caller(self) -> str:
        return os.environ.get("HC_TERMINAL_ID", "")

    def store_key(self) -> str:
        session = re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("HC_SESSION") or "default")
        return f"core-{session}"

    # --- reading -----------------------------------------------------------

    def _get(self, address: str) -> herdr.Result:
        return hc("get", address, "--json", timeout=10)

    def workspace_of(self, address: str) -> str | None:
        space, _, _ = find_terminal(address)
        if space and space.get("id"):
            return space["id"]
        r = self._get(address)
        if r.ok:
            labels = herdr.find_key(r.data, "labels") or {}
            if isinstance(labels, dict) and labels.get("herdr.space"):
                return labels["herdr.space"]
        return None

    def agent_label(self, address: str) -> str:
        _, _, t = find_terminal(address)
        for key in ("name", "app"):
            if t and isinstance(t.get(key), str) and t[key].strip():
                return t[key].strip()
        r = self._get(address)
        if r.ok and isinstance(r.data, dict):
            status = r.data.get("status")
            app = status.get("app") if isinstance(status, dict) else None
            for v in (r.data.get("name"), r.data.get("template"), app):
                if isinstance(v, str) and v.strip():
                    return v.strip()
        return address

    def pane_state(self, address: str) -> tuple[bool, str | None]:
        r = self._get(address)
        if r.ok:
            data = r.data if isinstance(r.data, dict) else {}
            if data.get("state") == "finished":
                return False, None
            return True, status_of(data)
        if herdr.is_not_found(r):
            return False, None
        return True, "unknown"  # can't tell: try, hc refuses if blocked

    # --- acting --------------------------------------------------------------

    def deliver(self, address: str, text: str) -> Outcome:
        r = hc("send", address, text, "--json", timeout=30)
        if r.ok:
            return Outcome("delivered")
        if herdr.is_not_found(r):
            return Outcome("gone", "agent terminal is gone")
        return Outcome("deferred", r.message or r.error_code)

    def open_inbox(self, space: str, target: str | None, cfg: dict) -> Outcome:
        props = {"space": space}
        pane = None
        if cfg.get("placement") != "tab" and target:
            _, _, t = find_terminal(target)
            pane = t.get("pane") if t else None
        if pane:
            r = app_do("pane.split", {"direction": cfg.get("direction", "right"), "pane": pane,
                                      "mod": MOD_NAME, "props": props})
        else:
            r = app_do("tab.new", {"space": space, "name": INBOX_TITLE, "mod": MOD_NAME,
                                   "props": props, "focus": bool(cfg.get("focus"))})
        if not r.ok:
            return Outcome("failed", r.message or r.error_code)
        made = r.data if isinstance(r.data, dict) else {}
        rec = {"kind": "mod", "pane": made.get("pane"), "tab": made.get("tab"), "seen": 0}
        if rec["pane"]:
            app_do("pane.rename", {"pane": rec["pane"], "name": INBOX_TITLE})
        if pane and not cfg.get("focus") and target:
            app_do("pane.focus", {"terminal": target})  # give the keyboard back to the agent
        return Outcome("opened", record=rec)

    def inbox_alive(self, rec: dict) -> bool:
        if rec.get("kind") != "mod":
            return False
        if time.time() - rec.get("seen", 0) < SEEN_FRESH:
            return True
        # Not shown yet, or gone: renaming it to its own name is harmless
        # and fails when it no longer exists.
        if rec.get("pane"):
            return app_do("pane.rename", {"pane": rec["pane"], "name": INBOX_TITLE}).ok
        if rec.get("tab"):
            return app_do("tab.rename", {"id": rec["tab"], "name": INBOX_TITLE}).ok
        return False

    def notify(self, title: str, body: str) -> None:
        """The inbox mod posts the app notification when it sees a new question."""

    def after_deferred(self, store, address: str) -> None:
        """herdr-core has no plugin hooks: start a hidden terminal that waits
        for the agent to stop working, then delivers."""
        argv = [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                             "bin", "herdr-ask"),
                "core-wait", "--pane", address, "--store", store.dir]
        hc("run", "--bg", "--rm", "--no-parent", "--no-notify", "--name", waiter_name(address),
           "--cwd", os.path.expanduser("~"), "--", *argv, timeout=15)
        # If one is already waiting, the name is taken and this fails: fine.


def wait_and_deliver(store, address: str, cfg: dict, max_seconds: float = 24 * 3600) -> str:
    """Body of the hidden waiter terminal (`herdr-ask core-wait`)."""
    from . import deliver
    from .store import is_undelivered

    backend = deliver.backend_for(store)
    deadline = time.time() + max_seconds
    while time.time() < deadline:
        pending = [q for q in store.read()["questions"].values()
                   if q.get("pane_id") == address and q.get("mode") == "notify" and is_undelivered(q)]
        if not pending:
            return "nothing left to deliver"
        exists, status = backend.pane_state(address)
        if not exists:
            deliver.drop_pane(store, address, "agent terminal is gone")
            return "agent terminal is gone"
        if status in DELIVERABLE:
            result = deliver.flush(store, address, cfg, spawn_waiter=False)
            if result.startswith("delivered"):
                continue
            time.sleep(3)
        elif status == "working":
            hc("wait", address, "--timeout", "600", timeout=660)
        else:  # blocked: a person is answering a dialog
            time.sleep(5)
    return "gave up"
