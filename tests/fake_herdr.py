#!/usr/bin/env python3
"""Stand-in for the `herdr` CLI used by the tests.

World state comes from $FAKE_HERDR_STATE (JSON):
    {"panes": {"w1:p1": {"workspace_id": "w1", "agent_status": "idle", "name": "claude"}},
     "config_dir": "/path", "no_agent": ["w1:p9"]}
Every call is appended to $FAKE_HERDR_LOG as a JSON array of argv.
"""
import json
import os
import sys


def out(obj, code=0):
    print(json.dumps(obj))
    sys.exit(code)


def err(code, message):
    print(json.dumps({"error": {"code": code, "message": message}}), file=sys.stderr)
    sys.exit(1)


def main():
    argv = sys.argv[1:]
    with open(os.environ["FAKE_HERDR_LOG"], "a") as f:
        f.write(json.dumps(argv) + "\n")
    with open(os.environ["FAKE_HERDR_STATE"]) as f:
        world = json.load(f)
    panes = world.get("panes", {})
    cmd = argv[:2]

    if cmd == ["pane", "get"]:
        p = panes.get(argv[2])
        if not p:
            err("not_found", "pane not found")
        out({"id": "cli", "result": {"type": "pane_info", "pane": {"pane_id": argv[2], **p}}})
    if cmd == ["agent", "get"]:
        p = panes.get(argv[2])
        if not p or argv[2] in world.get("no_agent", []):
            err("not_found", "agent not found")
        out({"id": "cli", "result": {"type": "agent_info", "agent": {"pane_id": argv[2], "name": p.get("name")}}})
    if cmd == ["agent", "prompt"]:
        if argv[2] not in panes:
            err("not_found", "pane not found")
        if argv[2] in world.get("no_agent", []):
            err("agent_not_found", "no agent in pane")
        if panes[argv[2]].get("agent_status") == "blocked":
            err("agent_blocked", "agent is blocked")
        out({"id": "cli", "result": {"type": "ok"}})
    if cmd == ["pane", "run"]:
        if argv[2] not in panes:
            err("not_found", "pane not found")
        out({"id": "cli", "result": {"type": "ok"}})
    if argv[:3] == ["plugin", "pane", "open"]:
        if world.get("fail_open"):
            err("plugin_disabled", "plugin is disabled")
        out({"id": "cli", "result": {"type": "ok"}})
    if argv[:3] == ["plugin", "pane", "close"]:
        out({"id": "cli", "result": {"type": "ok"}})
    if cmd == ["plugin", "config-dir"]:
        if world.get("config_dir"):
            print(world["config_dir"])
            sys.exit(0)
        err("not_found", "plugin not installed")
    if cmd == ["notification", "show"]:
        out({"id": "cli", "result": {"type": "notification_show", "shown": True, "reason": "shown"}})
    err("unknown", f"fake herdr does not know: {' '.join(argv)}")


if __name__ == "__main__":
    main()
