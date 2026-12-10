"""Commands the Herdr desktop app's inbox mod runs (`herdr-ask gui ...`).

The mod draws the UI; reading and changing questions stays here so the
desktop inbox and the TUI inbox share one queue and one set of rules.
Every command prints one JSON object.
"""
from __future__ import annotations

import time

from . import deliver
from .store import Store, is_open, pending_in_workspace

PUBLIC = ("id", "type", "question", "header", "details", "options", "multi", "allow_other",
          "default", "pane_id", "agent", "created_at", "seq")


def listing(store: Store, space: str) -> dict:
    """Open questions in a space. Also records that the inbox is showing."""
    with store.transaction() as st:
        rec = st["inboxes"].get(space)
        if rec and rec.get("kind") == "mod":
            rec["seen"] = time.time()
        questions = pending_in_workspace(st, space)
    return {
        "store": store.dir,
        "space": space,
        "questions": [{k: q.get(k) for k in PUBLIC} for q in questions],
        "inbox": rec,
    }


class AnswerError(ValueError):
    pass


def _check(q: dict, status: str, answer):
    if status == "dismissed":
        return None
    if status != "answered":
        raise AnswerError(f"{q['id']}: status must be answered or dismissed")
    if q["type"] == "choice" and q.get("multi"):
        if not (isinstance(answer, list) and answer and all(isinstance(a, str) and a.strip() for a in answer)):
            raise AnswerError(f"{q['id']}: expected a non-empty list of choices")
        values = answer
    else:
        if not (isinstance(answer, str) and answer.strip()):
            raise AnswerError(f"{q['id']}: expected a non-empty answer")
        values = [answer]
    if q["type"] == "choice":
        labels = {o["label"] for o in q.get("options", [])}
        others = [v for v in values if v not in labels]
        if others and not q.get("allow_other") or len(others) > 1:
            raise AnswerError(f"{q['id']}: {others[0]!r} is not one of the options")
    if q["type"] == "short":
        return " ".join(answer.split())
    if q["type"] == "open":
        return answer.rstrip()
    return answer


def submit(store: Store, space: str, answers: list, cfg: dict) -> dict:
    """Record answers ([{id, status, answer}]) and deliver them."""
    if not isinstance(answers, list):
        raise AnswerError("answers must be a list")
    now = time.time()
    sent = []
    with store.transaction() as st:
        checked = []
        for a in answers:
            if not isinstance(a, dict) or a.get("id") not in st["questions"]:
                continue  # withdrawn or already answered elsewhere
            q = st["questions"][a["id"]]
            if not is_open(q) or q.get("workspace_id") != space:
                continue
            checked.append((q, a.get("status", "answered"), _check(q, a.get("status", "answered"), a.get("answer"))))
        for q, status, value in checked:
            q["status"], q["answer"], q["answered_at"] = status, value, now
            sent.append(dict(q))
    panes = sorted({q["pane_id"] for q in sent if q.get("mode") == "notify"})
    results = {p: deliver.flush(store, p, cfg) for p in panes}
    st = store.read()
    return {
        "sent": len(sent),
        "agents": len({q["pane_id"] for q in sent}),
        "deferred": sum(1 for r in results.values() if r.startswith("deferred")),
        "remaining": len(pending_in_workspace(st, space)),
    }


def _hand_record(pinned: bool) -> dict:
    """A pane herdr-ask didn't open (command palette): known only by its polling."""
    now = time.time()
    return {"kind": "mod", "pane": None, "tab": None, "state": "open", "since": now, "seen": now, "pinned": pinned}


def pin(store: Store, space: str, on: bool) -> dict:
    """Keep the space's pane open when empty (or stop keeping it)."""
    with store.transaction() as st:
        rec = st["inboxes"].get(space)
        if rec is None:
            rec = st["inboxes"][space] = _hand_record(on)
        rec["pinned"] = on
        return {"pinned": on}


def adopt(store: Store, space: str) -> dict:
    """A pane opened by hand registers itself, pinned, so questions go to it
    (instead of opening another) and it doesn't close for being empty."""
    from .deliver import backend_for, inbox_alive
    backend = backend_for(store)
    with store.transaction() as st:
        rec = st["inboxes"].get(space)
        if rec and inbox_alive(rec, backend=backend):
            return {"adopted": False, "inbox": rec}  # herdr-ask's own pane is up too
        rec = st["inboxes"][space] = _hand_record(True)
        return {"adopted": True, "inbox": rec}


def release(store: Store, space: str) -> dict:
    """Forget the space's inbox if nothing is left, atomically with new asks."""
    with store.transaction() as st:
        pending = pending_in_workspace(st, space)
        if pending:
            return {"released": False, "pending": len(pending)}
        if (st["inboxes"].get(space) or {}).get("pinned"):
            return {"released": False, "pinned": True}
        rec = st["inboxes"].pop(space, None) or {}
        return {"released": True, "pane": rec.get("pane"), "tab": rec.get("tab")}
