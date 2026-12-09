"""Operations an agent performs: ask, collect answers, wait, cancel.

Shared by the CLI and the MCP server. Every function works on the questions
of one agent pane.
"""
from __future__ import annotations

import time

from . import config, deliver
from .questions import answer_record, normalize_spec
from .store import Store, is_open, is_undelivered, new_id, ordered


class AskError(Exception):
    pass


def ask(store: Store, pane_id: str, spec, mode: str = "notify", open_inbox: bool = True,
        cfg: dict | None = None) -> dict:
    """Queue questions; returns {"ids": [...], "inbox": "..."} immediately."""
    backend = deliver.backend_for(store)
    if not pane_id:
        raise AskError("not running inside Herdr (neither HERDR_PANE_ID nor HC_TERMINAL_ID is set); pass --pane")
    if mode not in ("notify", "poll", "wait"):
        raise AskError("mode must be notify, poll or wait")
    questions = normalize_spec(spec)
    cfg = cfg or config.load()
    workspace = backend.workspace_of(pane_id)
    if not workspace:
        raise AskError(f"could not tell which workspace pane {pane_id} is in")
    agent = backend.agent_label(pane_id)
    now = time.time()
    batch = "b_" + str(int(now * 1000))
    ids = []
    with store.transaction() as st:
        for i, q in enumerate(questions):
            qid = new_id(st["questions"])
            st["questions"][qid] = {
                **q,
                "id": qid,
                "batch": batch,
                "seq": i,
                "pane_id": pane_id,
                "workspace_id": workspace,
                "agent": agent,
                "created_at": now,
                "status": "pending",
                "answer": None,
                "mode": mode,
            }
            ids.append(qid)

    inbox = "not opened"
    if open_inbox:
        inbox = deliver.ensure_inbox(store, workspace, pane_id, cfg)
    if cfg.get("notify"):
        first = questions[0]["question"]
        more = f" (+{len(questions) - 1} more)" if len(questions) > 1 else ""
        backend.notify(f"{agent} has a question", first + more)
    return {"ids": ids, "workspace": workspace, "inbox": inbox}


def mine(state: dict, pane_id: str) -> list[dict]:
    return ordered(q for q in state["questions"].values() if q.get("pane_id") == pane_id)


def collect(store: Store, pane_id: str, ids=None, peek: bool = False) -> list[dict]:
    """Answered-but-undelivered questions; marks them delivered unless peek."""
    now = time.time()
    with store.transaction() as st:
        out = []
        for q in mine(st, pane_id):
            if ids and q["id"] not in ids:
                continue
            if is_undelivered(q):
                out.append(answer_record(q))
                if not peek:
                    q["delivered_at"] = now
                    q["delivered_via"] = "collect"
                    q.pop("claimed_at", None)
        return out


def status(store: Store, pane_id: str, include_done: bool = False) -> list[dict]:
    st = store.read()
    out = []
    for q in mine(st, pane_id):
        if not include_done and not (is_open(q) or is_undelivered(q)):
            continue
        rec = answer_record(q)
        rec["delivered"] = bool(q.get("delivered_at"))
        out.append(rec)
    return out


def show(store: Store, ids) -> list[dict]:
    st = store.read()
    return [answer_record(st["questions"][i]) for i in ids if i in st["questions"]]


def cancel(store: Store, pane_id: str, ids=None) -> list[str]:
    now = time.time()
    done = []
    with store.transaction() as st:
        for q in mine(st, pane_id):
            if is_open(q) and (not ids or q["id"] in ids):
                q["status"] = "cancelled"
                q["closed_at"] = now
                done.append(q["id"])
    return done


def wait(store: Store, pane_id: str, ids=None, timeout: float | None = None,
         poll: float = 0.5) -> dict:
    """Block until the given (default: all open) questions are answered.

    On timeout, the questions still open switch to notify mode so the
    agent is still told later. Returns {"answers": [...], "pending": [...]}.
    """
    st = store.read()
    if not ids:
        ids = [q["id"] for q in mine(st, pane_id) if is_open(q) or is_undelivered(q)]
    ids = list(ids)
    unknown = [i for i in ids if i not in st["questions"] or st["questions"][i].get("pane_id") != pane_id]
    if unknown:
        raise AskError(f"unknown question id(s) for this pane: {', '.join(unknown)}")
    with store.transaction() as st:
        for i in ids:
            if is_open(st["questions"][i]):
                st["questions"][i]["mode"] = "wait"
    deadline = None if timeout is None else time.time() + timeout
    while True:
        st = store.read()
        still = [i for i in ids if i in st["questions"] and is_open(st["questions"][i])]
        if not still or (deadline is not None and time.time() >= deadline):
            break
        time.sleep(poll)
    with store.transaction() as st:
        for i in still:
            if i in st["questions"] and is_open(st["questions"][i]):
                st["questions"][i]["mode"] = "notify"
    answers = collect(store, pane_id, ids=set(ids) - set(still))
    return {"answers": answers, "pending": still}
