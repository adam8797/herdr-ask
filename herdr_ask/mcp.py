"""Minimal MCP server (stdio, JSON-RPC 2.0) exposing herdr-ask as tools.

Register with an agent that runs inside a herdr pane, e.g. for Claude Code:

    claude mcp add herdr-ask -- herdr-ask mcp

The server inherits HERDR_PANE_ID (Herdr) or HC_TERMINAL_ID (herdr-core, the
desktop app) from the agent, which is how answers find their way back to it.
"""
from __future__ import annotations

import json
import os
import sys

from . import __version__, agent_api
from .questions import SpecError

QUESTION_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "description": "The question, as a complete sentence."},
        "type": {
            "type": "string", "enum": ["choice", "short", "open"],
            "description": "choice: pick from options; short: one-line answer; open: free-form, multi-line answer. Default: choice if options are given, else short.",
        },
        "header": {"type": "string", "description": "Very short tag shown with the question, e.g. 'Database' (max 40 chars)."},
        "details": {"type": "string", "description": "Optional extra context shown under the question."},
        "options": {
            "type": "array",
            "description": "For choice questions: 2-20 options.",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "description": {"type": "string", "description": "What choosing this means."},
                },
                "required": ["label"],
            },
        },
        "multi_select": {"type": "boolean", "description": "Choice questions: allow several options."},
        "allow_other": {"type": "boolean", "description": "Ignored: choice questions always let the user type their own answer."},
        "default": {
            "description": "Pre-filled answer the user can accept as-is: option label(s) for choice questions, text otherwise. Give one whenever you have a sensible guess.",
            "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
        },
    },
    "required": ["question"],
}

TOOLS = [
    {
        "name": "ask_user_async",
        "description": (
            "Ask the user one or more questions WITHOUT blocking. The questions appear in a herdr pane, "
            "where the user answers whenever they're ready (they may answer several at once). This returns "
            "immediately with question ids: keep working on anything that doesn't depend on the answers. "
            "When the user answers, the answers arrive as a new user message that starts with \"[herdr-ask]\"; "
            "you can also call get_answers. Prefer this over stopping to ask when you can make progress "
            "meanwhile. Set wait=true only if you truly cannot continue without the answer."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "questions": {"type": "array", "items": QUESTION_SCHEMA, "minItems": 1, "maxItems": 10},
                "wait": {"type": "boolean", "description": "Block until answered (default false)."},
                "timeout_seconds": {"type": "number", "description": "With wait=true: stop waiting after this long."},
                "deliver": {
                    "type": "string", "enum": ["message", "poll"],
                    "description": "message (default): answers are sent to you as a user message when you're idle. poll: they're held until you call get_answers.",
                },
            },
            "required": ["questions"],
        },
    },
    {
        "name": "get_answers",
        "description": "Return answers to your herdr-ask questions that you haven't seen yet, and mark them seen.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {"type": "array", "items": {"type": "string"}, "description": "Limit to these question ids."},
                "wait": {"type": "boolean", "description": "Block until these (default: all open) questions are answered."},
                "timeout_seconds": {"type": "number"},
            },
        },
    },
    {
        "name": "list_questions",
        "description": "List your herdr-ask questions that are still open or whose answers you haven't seen.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "cancel_questions",
        "description": "Withdraw open questions that no longer matter (e.g. you found the answer yourself).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {"type": "array", "items": {"type": "string"}},
                "all": {"type": "boolean"},
            },
        },
    },
]


def _rename(q):
    if isinstance(q, dict) and "multi_select" in q:
        q = {**q, "multi": q["multi_select"]}
    return q


def call_tool(store, pane: str, name: str, args: dict) -> str:
    if name == "ask_user_async":
        questions = [_rename(q) for q in args.get("questions") or []]
        wait = bool(args.get("wait"))
        mode = "wait" if wait else ("poll" if args.get("deliver") == "poll" else "notify")
        res = agent_api.ask(store, pane, {"questions": questions}, mode=mode)
        if not wait:
            how = ("You'll receive the answers as a message starting with \"[herdr-ask]\" once the user submits them."
                   if mode == "notify" else "Call get_answers later to collect them.")
            return json.dumps({"queued": res["ids"], "note": "Questions queued; keep working. " + how})
        out = agent_api.wait(store, pane, res["ids"], timeout=args.get("timeout_seconds"))
        return json.dumps(out, ensure_ascii=False)
    if name == "get_answers":
        ids = args.get("ids") or None
        if args.get("wait"):
            return json.dumps(agent_api.wait(store, pane, ids, timeout=args.get("timeout_seconds")), ensure_ascii=False)
        answers = agent_api.collect(store, pane, set(ids) if ids else None)
        open_ = [q["id"] for q in agent_api.status(store, pane) if q["status"] == "pending"]
        return json.dumps({"answers": answers, "still_open": open_}, ensure_ascii=False)
    if name == "list_questions":
        return json.dumps(agent_api.status(store, pane), ensure_ascii=False)
    if name == "cancel_questions":
        ids = None if args.get("all") else set(args.get("ids") or [])
        if ids is not None and not ids:
            raise agent_api.AskError("give ids, or all=true")
        return json.dumps({"withdrawn": agent_api.cancel(store, pane, ids)})
    raise agent_api.AskError(f"unknown tool {name}")


def handle(store, pane: str, msg: dict):
    """Returns a response dict, or None for notifications."""
    mid = msg.get("id")
    method = msg.get("method")
    if mid is None:
        return None
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "herdr-ask", "version": __version__},
            "instructions": (
                "Use ask_user_async to ask the user questions without stopping your work. "
                "Answers arrive later as a user message starting with [herdr-ask]."
            ),
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = msg.get("params") or {}
        try:
            text = call_tool(store, pane, params.get("name"), params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": text}]}
        except (SpecError, agent_api.AskError) as e:
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve() -> int:
    from . import backend
    from .store import Store
    store = Store()
    pane = backend.get().caller()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            try:
                out = handle(store, pane, msg)
            except Exception as e:  # keep serving
                out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": str(e)}}
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
