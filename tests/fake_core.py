#!/usr/bin/env python3
"""Stand-in for `hc` (herdr-core) and `herdr-app`, chosen by the name it runs as.

World state comes from $FAKE_CORE_STATE (JSON):
    {"terminals": {"t1": {"status": "idle", "space": "s1", "tab": "c1", "pane": "p1",
                          "app": "claude-code"}},
     "mod_panes": [], "mod_tabs": []}
Every call is appended to $FAKE_CORE_LOG as [tool, *argv].
"""
import json
import os
import sys

tool = os.path.basename(sys.argv[0]).removesuffix(".py")
argv = sys.argv[1:]
STATE = os.environ["FAKE_CORE_STATE"]


def load():
    with open(STATE) as f:
        return json.load(f)


def save(world):
    with open(STATE, "w") as f:
        json.dump(world, f)


def out(obj):
    print(json.dumps(obj))
    sys.exit(0)


def hc_err(kind, message):
    print(json.dumps({"error": {"kind": kind, "message": message, "hint": ""}}), file=sys.stderr)
    sys.exit(1)


def app_err(message):
    print(json.dumps({"error": message}))
    sys.exit(1)


with open(os.environ["FAKE_CORE_LOG"], "a") as f:
    f.write(json.dumps([tool, *argv]) + "\n")
world = load()
terms = world.setdefault("terminals", {})

if tool == "hc":
    cmd = argv[0]
    if cmd == "get":
        t = terms.get(argv[1])
        if not t:
            hc_err("not_found", f"no terminal {argv[1]!r}")
        # hc 0.1.23 shape: status is an object, null when no agent reports.
        st = t.get("status")
        status = {"app": t.get("app"), "msg": None, "state": st} if st else None
        out({"address": argv[1], "status": status, "state": t.get("state", "live"),
             "labels": {"herdr.space": t["space"], "herdr.tab": t["tab"]}, "name": t.get("name")})
    if cmd == "send":
        t = terms.get(argv[1])
        if not t:
            hc_err("not_found", f"no terminal {argv[1]!r}")
        if t.get("refuse") or t.get("status") == "blocked":
            hc_err(t.get("refuse") or "blocked", f"{argv[1]} is blocked")
        out({"status": t.get("status"), "turn": 3, "started": True})
    if cmd == "run":
        name = argv[argv.index("--name") + 1]
        if name in world.get("running", []):
            hc_err("conflict", f"name {name} is taken")
        world.setdefault("running", []).append(name)
        save(world)
        out({"address": "t99"})
    if cmd == "wait":
        # The agent finishes its turn.
        terms[argv[1]]["status"] = "idle"
        save(world)
        out({"reason": "idle"})
    hc_err("usage", f"fake hc does not know {cmd}")

if tool == "herdr-app":
    if argv[0] == "ls":
        spaces = {}
        for addr, t in terms.items():
            s = spaces.setdefault(t["space"], {"id": t["space"], "name": t["space"], "tabs": {}})
            tab = s["tabs"].setdefault(t["tab"], {"id": t["tab"], "terminals": []})
            tab["terminals"].append({"terminal": addr, "pane": t["pane"], "status": t.get("status"),
                                     "app": t.get("app"), "name": t.get("name")})
        out({"spaces": [{**s, "tabs": list(s["tabs"].values())} for s in spaces.values()], "recent": []})
    if argv[0] == "do":
        cmd, args = argv[1], json.loads(argv[2]) if len(argv) > 2 else {}
        if world.get("app_down"):
            app_err("no Herdr window is running")
        if cmd == "pane.split":
            pane = f"p{90 + len(world.get('mod_panes', []))}"
            world.setdefault("mod_panes", []).append(pane)
            save(world)
            out({"pane": pane})
        if cmd == "tab.new":
            tab = f"c{90 + len(world.get('mod_tabs', []))}"
            world.setdefault("mod_tabs", []).append(tab)
            save(world)
            out({"space": args.get("space"), "tab": tab})
        if cmd == "pane.rename":
            known = {t["pane"] for t in terms.values()} | set(world.get("mod_panes", []))
            if args.get("pane") not in known:
                app_err(f"no pane {args.get('pane')}")
            out({})
        if cmd == "tab.rename":
            if args.get("id") not in world.get("mod_tabs", []):
                app_err(f"no tab {args.get('id')}")
            out({})
        if cmd == "pane.focus":
            out({})
        app_err(f"fake herdr-app does not know {cmd}")
    app_err("usage")
sys.exit(2)
