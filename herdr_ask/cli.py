"""Command line: `herdr-ask <command>`."""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__, agent_api, compat
from .questions import SpecError, human_summary
from .store import Store, base_dir

AGENT_HINT = (
    "The user will answer in the 'Agent questions' pane whenever they get to it. "
    "Don't wait: carry on with work that doesn't depend on the answer. "
    "The answers will arrive as a new message starting with \"[herdr-ask]\" "
    "(or run `herdr-ask answers` to check)."
)
POLL_HINT = "Run `herdr-ask answers` later to collect the answers."


def _pane(args) -> str:
    from . import backend
    return args.pane or backend.get().caller()


def _emit(args, data, text: str) -> None:
    if getattr(args, "format", "text") == "json":
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(text)


def _spec_from_args(args):
    if args.spec is not None:
        src = args.spec
        if src == "-":
            src = sys.stdin.read()
        elif src.startswith("@"):
            with open(src[1:], encoding="utf-8") as f:
                src = f.read()
        try:
            return json.loads(src)
        except json.JSONDecodeError as e:
            raise SpecError(f"--spec is not valid JSON: {e}") from e
    if not args.question:
        raise SpecError("give a question, or --spec JSON")
    q = {"question": args.question, "options": args.option or []}
    if args.type:
        q["type"] = args.type
    if args.multi:
        q["multi"] = True
    if args.other:
        q["allow_other"] = True
    if args.default:
        q["default"] = args.default if (args.multi and len(args.default) > 1) else args.default[0]
    if args.header:
        q["header"] = args.header
    if args.details:
        q["details"] = args.details
    return q


def cmd_ask(args) -> int:
    store = Store()
    pane = _pane(args)
    mode = "wait" if args.wait else args.mode
    res = agent_api.ask(store, pane, _spec_from_args(args), mode=mode, open_inbox=not args.no_open)
    if args.wait:
        out = agent_api.wait(store, pane, res["ids"], timeout=args.timeout)
        data = {**res, **out}
        text = human_summary(agent_api.show(store, res["ids"]))
        if out["pending"]:
            text += "\n\nTimed out; still waiting on: " + ", ".join(out["pending"]) + ". " + AGENT_HINT
        _emit(args, data, text)
        return 0
    ids = ", ".join(res["ids"])
    text = f"Queued {len(res['ids'])} question(s) for the user: {ids}\n"
    text += AGENT_HINT if mode == "notify" else POLL_HINT
    if res["inbox"] not in ("opened", "running", "not opened"):
        text += f"\nWarning: {res['inbox']}"
    _emit(args, res, text)
    return 0


def cmd_answers(args) -> int:
    store = Store()
    recs = agent_api.collect(store, _pane(args), set(args.ids) or None, peek=args.peek)
    if not recs:
        _emit(args, [], "No new answers yet.")
        return 0
    text = human_summary(agent_api.show(store, [r["id"] for r in recs]))
    _emit(args, recs, text)
    return 0


def cmd_list(args) -> int:
    store = Store()
    recs = agent_api.status(store, _pane(args), include_done=args.all)
    if not recs:
        _emit(args, [], "No open questions.")
        return 0
    _emit(args, recs, human_summary(agent_api.show(store, [r["id"] for r in recs])))
    return 0


def cmd_show(args) -> int:
    st = Store().read()
    qs = [st["questions"][i] for i in args.ids if i in st["questions"]]
    _emit(args, agent_api.show(Store(), args.ids), human_summary(qs) or "Not found.")
    return 0 if qs else 1


def cmd_wait(args) -> int:
    store = Store()
    out = agent_api.wait(store, _pane(args), args.ids or None, timeout=args.timeout)
    text = human_summary(agent_api.show(store, [a["id"] for a in out["answers"]])) or "No answers."
    if out["pending"]:
        text += "\nStill waiting on: " + ", ".join(out["pending"])
    _emit(args, out, text)
    return 0


def cmd_cancel(args) -> int:
    if not args.ids and not args.all:
        raise agent_api.AskError("give question ids, or --all")
    done = agent_api.cancel(Store(), _pane(args), None if args.all else set(args.ids))
    _emit(args, done, f"Withdrew {len(done)} question(s)." if done else "Nothing to withdraw.")
    return 0


def cmd_inbox(args) -> int:
    from .inbox import run_inbox
    return run_inbox()


def cmd_open_inbox(args) -> int:
    from . import config, deliver, herdr
    ws = os.environ.get("HERDR_WORKSPACE_ID") or (herdr.workspace_of(os.environ["HERDR_PANE_ID"]) if os.environ.get("HERDR_PANE_ID") else None)
    if not ws:
        print("no workspace in context", file=sys.stderr)
        return 1
    print(deliver.ensure_inbox(Store(), ws, os.environ.get("HERDR_PANE_ID"), config.load()))
    return 0


def cmd_hook(args) -> int:
    from .hooks import run_hook
    return run_hook()


def cmd_mcp(args) -> int:
    from .mcp import serve
    return serve()


SHIM = """#!/bin/sh
# Installed by the herdr-ask plugin. Runs the currently installed plugin copy.
root="$(cat "${HERDR_ASK_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/herdr-ask}/plugin-root" 2>/dev/null)"
if [ -z "$root" ] || [ ! -f "$root/bin/herdr-ask" ]; then
  echo "herdr-ask: plugin not found; run 'herdr plugin action invoke herdr-ask.install-cli'" >&2
  exit 1
fi
exec python3 "$root/bin/herdr-ask" "$@"
"""


# Windows: a .cmd file. Paths are fixed at install time; the plugin-root file
# still says which copy runs, as on Unix.
SHIM_CMD = """@echo off
rem Installed by herdr-ask. Runs the herdr-ask copy named in plugin-root.
setlocal
set "HERDR_ASK_ROOT="
if exist "{rootfile}" set /p HERDR_ASK_ROOT=<"{rootfile}"
if not defined HERDR_ASK_ROOT goto missing
if not exist "%HERDR_ASK_ROOT%\\bin\\herdr-ask" goto missing
"{python}" "%HERDR_ASK_ROOT%\\bin\\herdr-ask" %*
exit /b %ERRORLEVEL%
:missing
echo herdr-ask: not found; run "bin\\herdr-ask install-cli" again from your herdr-ask checkout 1>&2
exit /b 1
"""


CHECKOUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def remember_plugin_root(root: str | None = None) -> None:
    """Record where the plugin lives so the PATH shim survives updates."""
    if root is None and os.environ.get("HERDR_PLUGIN_ID") == "herdr-ask":
        root = os.environ.get("HERDR_PLUGIN_ROOT")
    if not root:
        return
    path = os.path.join(base_dir(), "plugin-root")
    try:
        with open(path, encoding="utf-8") as f:
            if f.read().strip() == root:
                return
    except OSError:
        pass
    os.makedirs(base_dir(), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(root + "\n")


def cmd_install_cli(args) -> int:
    from . import herdr
    if os.environ.get("HERDR_PLUGIN_ID") != "herdr-ask":
        remember_plugin_root(CHECKOUT)  # run from a checkout (e.g. desktop-only use)
    target_dir = args.dir or os.path.expanduser("~/.local/bin")
    os.makedirs(target_dir, exist_ok=True)
    if compat.WINDOWS or args.windows:
        target = os.path.join(target_dir, "herdr-ask.cmd")
        text = SHIM_CMD.format(rootfile=os.path.join(base_dir(), "plugin-root"), python=sys.executable)
        with open(target, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(text)
    else:
        target = os.path.join(target_dir, "herdr-ask")
        with open(target, "w", encoding="utf-8") as f:
            f.write(SHIM)
        os.chmod(target, 0o755)
    msg = f"Installed {target}"
    norm = os.path.normcase
    if norm(os.path.normpath(target_dir)) not in {norm(os.path.normpath(p)) for p in os.environ.get("PATH", "").split(os.pathsep) if p}:
        msg += f" ({target_dir} is not on PATH"
        msg += ": add it in Settings > System > About > Advanced system settings > Environment Variables)" if compat.WINDOWS else ")"
    print(msg)
    if os.environ.get("HERDR_PLUGIN_ID"):
        herdr.notify("herdr-ask", msg, sound="none")
    return 0


def _json_arg(value: str):
    if value == "-":
        value = sys.stdin.read()
    return json.loads(value)


def cmd_gui(args) -> int:
    from . import config, deliver, gui
    store = Store()
    try:
        if args.gui_cmd == "list":
            out = gui.listing(store, args.space)
        elif args.gui_cmd == "submit":
            out = gui.submit(store, args.space, _json_arg(args.answers), config.load())
        elif args.gui_cmd == "release":
            out = gui.release(store, args.space)
        elif args.gui_cmd == "pin":
            out = gui.pin(store, args.space, not args.off)
        elif args.gui_cmd == "adopt":
            out = gui.adopt(store, args.space)
        else:  # open
            out = {"inbox": deliver.ensure_inbox(store, args.space, args.target, config.load())}
    except (gui.AnswerError, json.JSONDecodeError) as e:
        out = {"error": str(e)}
    print(json.dumps(out, ensure_ascii=False))
    return 1 if "error" in out else 0


def cmd_open(args) -> int:
    """Open the questions pane for this agent's space, even with nothing to answer."""
    from . import backend, config, deliver, gui
    store = Store()
    b = deliver.backend_for(store)
    pane = backend.get().caller()
    space = b.workspace_of(pane) if pane else None
    if not space:
        print("herdr-ask open: run it in a terminal inside Herdr", file=sys.stderr)
        return 1
    res = deliver.ensure_inbox(store, space, pane, config.load())
    if res not in ("opened", "running"):
        print(f"herdr-ask: {res}", file=sys.stderr)
        return 1
    if store.backend == "core":  # the desktop pane can be pinned; keep it open while empty
        gui.pin(store, space, True)
    print(f"Questions pane {res}" + (" (pinned)" if store.backend == "core" else ""))
    return 0


def cmd_core_wait(args) -> int:
    from . import config
    from .core import wait_and_deliver
    print(wait_and_deliver(Store(args.store, "core"), args.pane, config.load()))
    return 0


def app_home() -> str:
    return os.environ.get("HERDR_APP_HOME") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-app")


def cmd_install_desktop(args) -> int:
    import shutil
    src = os.path.join(CHECKOUT, "desktop", "herdr-ask")
    home = args.app_home or os.environ.get("HERDR_APP_HOME")
    if not home and compat.in_wsl():
        # The Windows app keeps its mods on the Windows side, and runs mod
        # commands in WSL: install there, pointing at this (Linux) checkout.
        win = compat.windows_home_from_wsl()
        if not win:
            print("herdr-ask: inside WSL, but the Windows home folder wasn't found; pass "
                  "--app-home /mnt/c/Users/<you>/.config/herdr-app", file=sys.stderr)
            return 1
        home = os.path.join(win, ".config", "herdr-app")
        print(f"WSL: installing into the Windows app's folder {home}")
        print("(the app must have \"wsl\" set in settings.json, so the mod's commands run in this distribution)")
    dest = os.path.join(home or app_home(), "mods", "herdr-ask")
    os.makedirs(dest, exist_ok=True)
    for name in sorted(os.listdir(src)):
        if name.endswith((".js", ".json", ".svg")):
            shutil.copyfile(os.path.join(src, name), os.path.join(dest, name))
    # How the mod runs this program, whatever PATH the app has.
    with open(os.path.join(dest, "cli.json"), "w", encoding="utf-8") as f:
        json.dump({"argv": [sys.executable, os.path.join(CHECKOUT, "bin", "herdr-ask"), "--backend", "core"]}, f)
    print(f"Installed the desktop inbox mod in {dest}")
    print(f"Check it with: herdr-app check {dest}")
    return 0


def cmd_install(args) -> int:
    """install-cli, plus install-desktop when the desktop app is here."""
    import shutil
    rc = cmd_install_cli(args)
    if rc:
        return rc
    has_app = (args.app_home or os.environ.get("HERDR_APP_HOME") or shutil.which("herdr-app")
               or (compat.in_wsl() and shutil.which("herdr-app.exe")) or os.path.isdir(app_home()))
    if not has_app:
        print("No Herdr desktop app found; skipped the desktop pane (run install-desktop later if you add it).")
        return 0
    return cmd_install_desktop(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="herdr-ask", description="Ask the user questions asynchronously from a herdr pane.")
    p.add_argument("--version", action="version", version=f"herdr-ask {__version__}")
    p.add_argument("--backend", choices=["tui", "core"],
                   help="tui: Herdr in a terminal; core: herdr-core / the Herdr desktop app (default: detected)")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="<command>")

    def common(sp, pane=True):
        sp.add_argument("--format", choices=["text", "json"], default="text", help="output format")
        if pane:
            sp.add_argument("--pane", help="asking agent's pane id (default: $HERDR_PANE_ID)")

    a = sub.add_parser("ask", help="queue question(s) for the user (returns immediately)",
                       description="Queue one question from flags, or several with --spec JSON.")
    a.add_argument("question", nargs="?", help="the question text")
    a.add_argument("-t", "--type", choices=["choice", "short", "open"],
                   help="choice (with --option), short (one line) or open (multi-line); default: choice if options given, else short")
    a.add_argument("-o", "--option", action="append", help="an option for a choice question (repeat)")
    a.add_argument("--multi", action="store_true", help="allow several options to be selected")
    a.add_argument("--other", action="store_true", help="let the user type their own answer to a choice question")
    a.add_argument("-d", "--default", action="append", help="default answer, pre-filled for the user (repeat for multi)")
    a.add_argument("--header", help="short tag shown next to the question, e.g. 'Database'")
    a.add_argument("--details", help="extra context shown under the question")
    a.add_argument("--spec", help='JSON {"questions":[...]}; "-" reads stdin, "@file" reads a file')
    a.add_argument("--wait", action="store_true", help="block until answered (default: return immediately)")
    a.add_argument("--timeout", type=float, help="with --wait: give up after this many seconds")
    a.add_argument("--mode", choices=["notify", "poll"], default="notify",
                   help="notify (default): answers are typed into your input when you're idle; poll: collect with `herdr-ask answers`")
    a.add_argument("--no-open", action="store_true", help=argparse.SUPPRESS)
    common(a)
    a.set_defaults(func=cmd_ask)

    s = sub.add_parser("answers", help="collect answers you haven't seen yet")
    s.add_argument("ids", nargs="*")
    s.add_argument("--peek", action="store_true", help="don't mark them as seen")
    common(s)
    s.set_defaults(func=cmd_answers)

    s = sub.add_parser("list", help="your open and unseen questions")
    s.add_argument("--all", action="store_true", help="include finished ones")
    common(s)
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="show questions and answers by id")
    s.add_argument("ids", nargs="+")
    common(s, pane=False)
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("wait", help="block until questions are answered")
    s.add_argument("ids", nargs="*", help="default: all your open questions")
    s.add_argument("--timeout", type=float)
    common(s)
    s.set_defaults(func=cmd_wait)

    s = sub.add_parser("cancel", help="withdraw open questions")
    s.add_argument("ids", nargs="*")
    s.add_argument("--all", action="store_true")
    common(s)
    s.set_defaults(func=cmd_cancel)

    s = sub.add_parser("open", help="open the questions pane now (desktop app: pinned open)")
    s.set_defaults(func=cmd_open)

    s = sub.add_parser("install", help="install-cli, plus install-desktop if the desktop app is installed")
    s.add_argument("--dir", help="where the command goes (default: ~/.local/bin)")
    s.add_argument("--app-home", help="the desktop app's folder (default: $HERDR_APP_HOME or ~/.config/herdr-app)")
    s.add_argument("--windows", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_install)

    s = sub.add_parser("install-cli", help="put a herdr-ask command in ~/.local/bin")
    s.add_argument("--dir")
    s.add_argument("--windows", action="store_true", help=argparse.SUPPRESS)  # tests: write the .cmd shim
    s.set_defaults(func=cmd_install_cli)

    s = sub.add_parser("install-desktop", help="install the inbox mod into the Herdr desktop app")
    s.add_argument("--app-home", help="the app's folder (default: $HERDR_APP_HOME or ~/.config/herdr-app)")
    s.set_defaults(func=cmd_install_desktop)

    g = sub.add_parser("gui")
    gsub = g.add_subparsers(dest="gui_cmd", required=True)
    for name in ("list", "submit", "release", "open", "pin", "adopt"):
        gs = gsub.add_parser(name)
        gs.add_argument("--space", required=True)
        if name == "submit":
            gs.add_argument("--answers", required=True, help='JSON [{"id", "status", "answer"}] or "-"')
        if name == "open":
            gs.add_argument("--target", help="open beside this terminal")
        if name == "pin":
            gs.add_argument("--off", action="store_true", help="unpin")
    g.set_defaults(func=cmd_gui)

    s = sub.add_parser("core-wait")
    s.add_argument("--pane", required=True)
    s.add_argument("--store", required=True)
    s.set_defaults(func=cmd_core_wait)

    s = sub.add_parser("mcp", help="run as an MCP server (stdio)")
    s.set_defaults(func=cmd_mcp)

    for name, fn in (("inbox", cmd_inbox), ("open-inbox", cmd_open_inbox), ("hook", cmd_hook)):
        s = sub.add_parser(name)
        s.set_defaults(func=fn)
    return p


def main(argv=None) -> int:
    compat.utf8_stdio()
    remember_plugin_root()
    args = build_parser().parse_args(argv)
    if args.backend:
        os.environ["HERDR_ASK_BACKEND"] = args.backend
    try:
        return args.func(args) or 0
    except (SpecError, agent_api.AskError) as e:
        print(f"herdr-ask: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
