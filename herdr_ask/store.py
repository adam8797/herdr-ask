"""Shared on-disk state: every question, plus which inbox panes are running.

All writers take an exclusive file lock and replace the file atomically, so
readers (the inbox polls) never see a half-written file.

The store is keyed by the Herdr server's socket path, so questions from
separate Herdr sessions never mix.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import time

from . import compat

STATE_VERSION = 1
# Delivered/finished questions are kept this long so `herdr-ask show` works.
KEEP_FINISHED_SECONDS = 7 * 24 * 3600


def base_dir() -> str:
    explicit = os.environ.get("HERDR_ASK_HOME")
    if explicit:
        return explicit
    state_home = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state_home, "herdr-ask")


def socket_path() -> str:
    path = os.environ.get("HERDR_SOCKET_PATH")
    if path:
        return path
    config_home = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    session = os.environ.get("HERDR_SESSION")
    if session:
        return os.path.join(config_home, "herdr", "sessions", session, "herdr.sock")
    return os.path.join(config_home, "herdr", "herdr.sock")


def server_key() -> str:
    return hashlib.sha256(os.path.realpath(socket_path()).encode()).hexdigest()[:12]


def empty_state() -> dict:
    return {"version": STATE_VERSION, "questions": {}, "inboxes": {}}


def new_id(existing) -> str:
    while True:
        qid = "q_" + secrets.token_hex(3)
        if qid not in existing:
            return qid


class Store:
    def __init__(self, directory: str | None = None, backend: str | None = None):
        from . import backend as backends
        self.backend = backend or backends.detect()
        self.dir = directory or os.path.join(base_dir(), backends.get(self.backend).store_key())
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.path = os.path.join(self.dir, "state.json")
        self.lock_path = os.path.join(self.dir, ".lock")

    def read(self) -> dict:
        try:
            state = self._load()
        except FileNotFoundError:
            return empty_state()
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Never crash on a corrupt file; keep a copy for inspection.
            # (A file we can't open is not corrupt: that error propagates.)
            with contextlib.suppress(OSError):
                os.replace(self.path, self.path + ".corrupt")
            return empty_state()
        state.setdefault("questions", {})
        state.setdefault("inboxes", {})
        return state

    def _load(self) -> dict:
        for attempt in range(50):
            try:
                with open(self.path, encoding="utf-8") as f:
                    return json.load(f)
            except PermissionError:
                # Windows: a writer is replacing the file right now. Not corruption.
                if not compat.WINDOWS or attempt == 49:
                    raise
                time.sleep(0.02)
        raise AssertionError("unreachable")

    def mtime(self) -> float:
        try:
            return os.stat(self.path).st_mtime_ns
        except FileNotFoundError:
            return 0

    def _write(self, state: dict) -> None:
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, sort_keys=True)
        compat.replace(tmp, self.path)

    @contextlib.contextmanager
    def transaction(self):
        """Lock, load, yield the state for modification, then save.

        If the body raises, nothing is written.
        """
        with open(self.lock_path, "a+") as lock:
            compat.lock(lock)
            try:
                state = self.read()
                yield state
                prune(state)
                self._write(state)
            finally:
                compat.unlock(lock)


def prune(state: dict, now: float | None = None) -> None:
    now = now or time.time()
    questions = state["questions"]
    for qid in list(questions):
        q = questions[qid]
        finished = q.get("delivered_at") or q.get("closed_at")
        if finished and now - finished > KEEP_FINISHED_SECONDS:
            del questions[qid]


# --- question queries -------------------------------------------------------

def is_open(q: dict) -> bool:
    """Waiting for the user."""
    return q.get("status") == "pending"


def is_undelivered(q: dict) -> bool:
    """Answered (or declined) by the user but not yet seen by the agent."""
    return (
        q.get("status") in ("answered", "dismissed")
        and not q.get("delivered_at")
        and not q.get("closed_at")
    )


def ordered(questions) -> list[dict]:
    return sorted(questions, key=lambda q: (q.get("created_at", 0), q.get("seq", 0), q["id"]))


def pending_in_workspace(state: dict, workspace_id: str) -> list[dict]:
    return ordered(
        q for q in state["questions"].values()
        if is_open(q) and q.get("workspace_id") == workspace_id
    )
