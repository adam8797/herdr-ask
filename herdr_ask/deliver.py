"""Opening the inbox pane and delivering answers back to agents."""
from __future__ import annotations

import os
import socket
import time

from . import herdr
from .questions import delivery_message
from .store import Store, is_open, is_undelivered, ordered

# Statuses in which typing into the agent is safe. "working" would queue our
# text mid-turn; "blocked" means it's waiting on a permission prompt.
DELIVERABLE = {"idle", "done", "unknown", None}
OPENING_GRACE = 15  # seconds an "opening" inbox record counts as alive
CLAIM_TTL = 60      # seconds a delivery claim blocks other deliverers


# --- inbox pane ---------------------------------------------------------------

def inbox_alive(rec: dict | None, now: float | None = None) -> bool:
    if not rec:
        return False
    now = now or time.time()
    if rec.get("state") == "opening":
        return now - rec.get("since", 0) < OPENING_GRACE
    pid = rec.get("pid")
    if not pid or rec.get("host") != socket.gethostname():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def ensure_inbox(store: Store, workspace_id: str, target_pane: str | None, cfg: dict) -> str:
    """Open the inbox for a workspace unless one is already up.

    Returns "running", "opened" or an error message.
    """
    with store.transaction() as st:
        if inbox_alive(st["inboxes"].get(workspace_id)):
            return "running"
        token = os.urandom(4).hex()
        st["inboxes"][workspace_id] = {"state": "opening", "since": time.time(), "token": token}
    r = herdr.open_inbox(workspace_id, target_pane, cfg)
    if r.ok:
        return "opened"
    with store.transaction() as st:
        rec = st["inboxes"].get(workspace_id)
        if rec and rec.get("token") == token:
            del st["inboxes"][workspace_id]
    return f"could not open the inbox pane: {r.message or r.error_code}"


# --- delivery -----------------------------------------------------------------

def _claim(store: Store, pane_id: str) -> list[dict]:
    now = time.time()
    with store.transaction() as st:
        claimed = []
        for q in st["questions"].values():
            if (
                q.get("pane_id") == pane_id
                and q.get("mode") == "notify"
                and is_undelivered(q)
                and now - q.get("claimed_at", 0) > CLAIM_TTL
            ):
                q["claimed_at"] = now
                claimed.append(dict(q))
        return ordered(claimed)


def _finish(store: Store, ids, **fields) -> None:
    with store.transaction() as st:
        for qid in ids:
            q = st["questions"].get(qid)
            if q:
                q.pop("claimed_at", None)
                q.update(fields)


def flush(store: Store, pane_id: str, cfg: dict, status_hint: str | None = "") -> str:
    """Type any undelivered answers for `pane_id` into its agent, if it is idle.

    `status_hint` is the agent status from an event payload; "" means unknown,
    so the pane is asked.
    """
    batch = _claim(store, pane_id)
    if not batch:
        return "nothing to deliver"
    ids = [q["id"] for q in batch]
    if status_hint == "":
        exists, status = herdr.pane_state(pane_id)
        if not exists:
            _finish(store, ids, closed_at=time.time(), delivery_error="agent pane is gone")
            return "agent pane is gone"
    else:
        status = status_hint
    if status not in DELIVERABLE:
        _finish(store, ids)
        return f"deferred (agent is {status})"

    text = delivery_message(batch, cfg.get("max_delivery_chars", 2000))
    r = herdr.agent_prompt(pane_id, text)
    if not r.ok and r.error_code not in ("agent_blocked", "agent_prompt_stalled", "timeout"):
        # Not recognised as an agent (e.g. plain shell or unsupported CLI).
        r = herdr.pane_run(pane_id, text)
    if r.ok or r.error_code == "agent_prompt_stalled":
        # "stalled" means the text was submitted but no turn was observed.
        _finish(store, ids, delivered_at=time.time(), delivered_via="prompt")
        return f"delivered {len(ids)}"
    if herdr.is_not_found(r):
        _finish(store, ids, closed_at=time.time(), delivery_error="agent pane is gone")
        return "agent pane is gone"
    _finish(store, ids, delivery_error=r.message or r.error_code)
    return f"deferred ({r.error_code or 'error'})"


def drop_pane(store: Store, pane_id: str, reason: str = "agent pane closed") -> int:
    now = time.time()
    n = 0
    with store.transaction() as st:
        for q in st["questions"].values():
            if q.get("pane_id") == pane_id and (is_open(q) or is_undelivered(q)):
                if is_open(q):
                    q["status"] = "cancelled"
                q["closed_at"] = now
                q["delivery_error"] = reason
                n += 1
    return n
