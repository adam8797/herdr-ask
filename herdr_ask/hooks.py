"""Herdr event and startup hooks."""
from __future__ import annotations

import json
import os

from . import config, deliver, herdr
from .store import Store, is_open, is_undelivered


def _payload() -> dict:
    try:
        return json.loads(os.environ.get("HERDR_PLUGIN_EVENT_JSON") or "{}")
    except json.JSONDecodeError:
        return {}


def on_status_changed(store: Store, payload: dict) -> str:
    pane = herdr.find_key(payload, "pane_id")
    status = herdr.find_key(payload, "agent_status")
    if not isinstance(pane, str):
        return "no pane in event"
    if status not in deliver.DELIVERABLE:
        return f"agent is {status}"
    # Cheap check before loading config / calling herdr.
    if not any(q.get("pane_id") == pane and q.get("mode") == "notify" and is_undelivered(q)
               for q in store.read()["questions"].values()):
        return "nothing to deliver"
    return deliver.flush(store, pane, config.load(), status_hint=status)


def on_pane_closed(store: Store, payload: dict) -> str:
    pane = herdr.find_key(payload, "pane_id")
    if not isinstance(pane, str):
        return "no pane in event"
    return f"dropped {deliver.drop_pane(store, pane)}"


def on_startup(store: Store) -> str:
    """Prune questions whose panes vanished, retry deliveries, reopen inboxes."""
    st = store.read()
    panes = {q["pane_id"] for q in st["questions"].values() if is_open(q) or is_undelivered(q)}
    cfg = config.load()
    report = []
    for pane in sorted(panes):
        exists, _ = herdr.pane_state(pane)
        if not exists:
            report.append(f"{pane}: dropped {deliver.drop_pane(store, pane, 'agent pane gone after restart')}")
            continue
        report.append(f"{pane}: {deliver.flush(store, pane, cfg)}")
    st = store.read()
    # Inbox processes did not survive the restart.
    with store.transaction() as tx:
        tx["inboxes"] = {k: v for k, v in tx["inboxes"].items() if deliver.inbox_alive(v)}
    by_ws: dict[str, str] = {}
    for q in st["questions"].values():
        if is_open(q):
            by_ws.setdefault(q["workspace_id"], q["pane_id"])
    for ws, pane in by_ws.items():
        report.append(f"inbox {ws}: {deliver.ensure_inbox(store, ws, pane, cfg)}")
    return "; ".join(report) or "nothing to do"


def run_hook() -> int:
    store = Store()
    event = os.environ.get("HERDR_PLUGIN_EVENT", "")
    payload = _payload()
    if event == "startup":
        result = on_startup(store)
    elif event == "pane.agent_status_changed":
        result = on_status_changed(store, payload)
    elif event == "pane.closed":
        result = on_pane_closed(store, payload)
    else:
        result = f"ignored event {event!r}"
    print(f"herdr-ask {event or 'hook'}: {result}")
    return 0
