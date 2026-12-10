"""The herdr-core / desktop app backend, against tests/fake_core.py."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import BIN, ROOT

FAKE = os.path.join(ROOT, "tests", "fake_core.py")


class Core:
    def __init__(self, tmp_path):
        self.dir = tmp_path
        bindir = tmp_path / "bin"
        bindir.mkdir()
        # Copies named hc.py / herdr-app.py: the fake acts as the tool it's named after,
        # and herdr-ask runs .py tools with its own Python (no shebangs on Windows).
        for name in ("hc", "herdr-app"):
            shutil.copy(FAKE, bindir / f"{name}.py")
        self.hc, self.app = str(bindir / "hc.py"), str(bindir / "herdr-app.py")
        self.state_path = tmp_path / "core.json"
        self.log_path = tmp_path / "core.log"
        self.log_path.write_text("")
        self.world = {"terminals": {
            "t1": {"status": "idle", "space": "s1", "tab": "c1", "pane": "p1", "app": "claude-code"},
            "t2": {"status": "working", "space": "s1", "tab": "c2", "pane": "p2", "app": "codex"},
            "t3": {"status": "idle", "space": "s2", "tab": "c3", "pane": "p3", "app": "pi"},
        }}
        self.save()

    def save(self):
        self.state_path.write_text(json.dumps(self.world))

    def load(self):
        self.world = json.loads(self.state_path.read_text())
        return self.world

    def calls(self, *prefix):
        rows = [json.loads(l) for l in self.log_path.read_text().splitlines() if l.strip()]
        return [r for r in rows if r[: len(prefix)] == list(prefix)]

    def sends(self, t=None):
        return [c[3] for c in self.calls("hc", "send") if t is None or c[2] == t]

    def env(self, terminal="t1", **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR", "HC_"))}
        env.update({
            "HERDR_ASK_HOME": str(self.dir / "state"),
            "HERDR_ASK_HC_BIN": self.hc,
            "HERDR_ASK_APP_BIN": self.app,
            "HERDR_ASK_CONFIG": os.devnull,
            "FAKE_CORE_STATE": str(self.state_path),
            "FAKE_CORE_LOG": str(self.log_path),
        })
        if terminal:
            env.update({"HC_TERMINAL_ID": terminal, "HC_SCOPE": "x", "HC_TERMINAL_SOCKET": "/tmp/x.sock"})
        env.update(extra)
        return env

    def cli(self, *args, terminal="t1", input=None, check=True, **extra):
        p = subprocess.run([sys.executable, BIN, *args], env=self.env(terminal, **extra),
                           capture_output=True, text=True, input=input, timeout=30)
        if check and p.returncode != 0:
            raise AssertionError(f"herdr-ask {args} failed ({p.returncode}): {p.stdout} {p.stderr}")
        return p

    def gui(self, *args, check=True):
        p = self.cli("--backend", "core", "gui", *args, terminal=None, check=check)
        return json.loads(p.stdout)

    def state(self):
        files = list((self.dir / "state").glob("*/state.json"))
        assert len(files) == 1, files
        assert files[0].parent.name == "core-default"
        return json.loads(files[0].read_text())


@pytest.fixture
def core(tmp_path):
    return Core(tmp_path)


def ask(core, *args, terminal="t1"):
    return json.loads(core.cli("ask", *args, "--format", "json", terminal=terminal).stdout)


def test_ask_from_desktop_agent_opens_mod_pane_beside_it(core):
    res = ask(core, "Which DB?", "-o", "Postgres", "-o", "SQLite", "-d", "Postgres")
    assert res["workspace"] == "s1" and res["inbox"] == "opened"
    q = core.state()["questions"][res["ids"][0]]
    assert q["pane_id"] == "t1" and q["agent"] == "claude-code"
    [split] = core.calls("herdr-app", "do", "pane.split")
    assert json.loads(split[3]) == {"direction": "right", "pane": "p1", "mod": "herdr-ask", "props": {"space": "s1"}}
    assert core.calls("herdr-app", "do", "pane.rename")
    # Keyboard goes back to the agent.
    assert json.loads(core.calls("herdr-app", "do", "pane.focus")[0][3]) == {"terminal": "t1"}
    inbox = core.state()["inboxes"]["s1"]
    assert inbox["kind"] == "mod" and inbox["pane"] == "p90"


def test_second_ask_reuses_inbox_even_before_it_is_shown(core):
    ask(core, "One?")
    # The mod hasn't run yet (no "seen"), but its pane exists.
    res = ask(core, "Two?", terminal="t2")
    assert res["inbox"] == "running"
    assert len(core.calls("herdr-app", "do", "pane.split")) == 1
    # Another space gets its own inbox.
    assert ask(core, "Three?", terminal="t3")["inbox"] == "opened"


def test_closed_inbox_pane_is_reopened(core):
    ask(core, "One?")
    core.load()
    core.world["mod_panes"] = []  # the person closed it
    core.save()
    assert ask(core, "Two?")["inbox"] == "opened"


@pytest.mark.skipif(sys.version_info < (3, 11), reason="config.toml needs tomllib (3.11+)")
def test_tab_placement_and_app_not_running(core, tmp_path):
    # No herdr on PATH: settings come from $XDG_CONFIG_HOME/herdr-ask/config.toml.
    (tmp_path / "xdg" / "herdr-ask").mkdir(parents=True)
    (tmp_path / "xdg" / "herdr-ask" / "config.toml").write_text('placement = "tab"\n')
    xdg = dict(HERDR_ASK_CONFIG="", XDG_CONFIG_HOME=str(tmp_path / "xdg"))
    p = core.cli("ask", "Q?", "--format", "json", **xdg)
    assert json.loads(p.stdout)["inbox"] == "opened"
    [new] = core.calls("herdr-app", "do", "tab.new")
    assert json.loads(new[3]) == {"space": "s1", "name": "Agent questions", "mod": "herdr-ask",
                                  "props": {"space": "s1"}, "focus": False}
    assert core.state()["inboxes"]["s1"]["tab"] == "c90"

    core.load()
    core.world["app_down"] = True
    core.world["mod_tabs"] = []
    core.save()
    p = core.cli("ask", "Again?", **xdg)
    assert "could not open the inbox pane: no Herdr window is running" in p.stdout


def test_gui_list_submit_and_release(core):
    a = ask(core, "Which DB?", "-o", "Postgres", "-o", "SQLite")["ids"][0]
    b = ask(core, "Name?", terminal="t2")["ids"][0]
    ask(core, "Elsewhere?", terminal="t3")

    listing = core.gui("list", "--space", "s1")
    assert [q["id"] for q in listing["questions"]] == [a, b]
    assert listing["questions"][0]["options"][0]["label"] == "Postgres"
    assert core.state()["inboxes"]["s1"]["seen"] > 0
    assert core.gui("release", "--space", "s1") == {"released": False, "pending": 2}

    out = core.gui("submit", "--space", "s1", "--answers", json.dumps([
        {"id": a, "status": "answered", "answer": "SQLite"},
        {"id": b, "status": "answered", "answer": "  billing   svc "},
    ]))
    assert out == {"sent": 2, "agents": 2, "deferred": 1, "remaining": 0}
    # t1 is idle: answered at once. t2 is working: a hidden waiter terminal will.
    [msg] = core.sends("t1")
    assert msg.startswith("[herdr-ask]") and '"SQLite"' in msg
    assert core.sends("t2") == []
    [run] = core.calls("hc", "run")
    assert run[run.index("--name") + 1] == "herdr-ask-t2"
    assert "--no-parent" in run and "--bg" in run and run[-5:-1] == ["core-wait", "--pane", "t2", "--store"]
    assert core.state()["questions"][b]["answer"] == "billing svc"

    assert core.gui("release", "--space", "s1") == {"released": True, "pane": "p90", "tab": None}
    assert "s1" not in core.state()["inboxes"]


def test_waiter_delivers_when_agent_stops_working(core):
    b = ask(core, "Name?", terminal="t2")["ids"][0]
    core.gui("submit", "--space", "s1", "--answers", json.dumps([{"id": b, "status": "answered", "answer": "x"}]))
    run = core.calls("hc", "run")[0]
    store = run[run.index("--store") + 1]
    p = core.cli("core-wait", "--pane", "t2", "--store", store, terminal="t99")
    assert p.stdout.strip() == "nothing left to deliver"
    assert core.calls("hc", "wait", "t2")
    assert len(core.sends("t2")) == 1
    assert core.state()["questions"][b]["delivered_at"]


def test_refused_send_is_retried_later(core):
    core.world["terminals"]["t1"]["refuse"] = "blocked"
    core.save()
    a = ask(core, "Q?")["ids"][0]
    out = core.gui("submit", "--space", "s1", "--answers", json.dumps([{"id": a, "status": "dismissed"}]))
    assert out["deferred"] == 1
    q = core.state()["questions"][a]
    assert q["status"] == "dismissed" and not q.get("delivered_at") and "blocked" in q["delivery_error"]
    assert core.calls("hc", "run")


def test_gone_agent_and_bad_answers(core):
    a = ask(core, "Pick", "-o", "x", "-o", "y")["ids"][0]
    # "z" alone would be a valid "Other" answer; a blank one never is.
    bad = core.gui("submit", "--space", "s1", "--answers", json.dumps([{"id": a, "answer": "  "}]), check=False)
    assert "non-empty answer" in bad["error"]
    assert core.state()["questions"][a]["status"] == "pending"
    del core.world["terminals"]["t1"]
    core.save()
    out = core.gui("submit", "--space", "s1", "--answers", json.dumps([{"id": a, "answer": "x"}]))
    assert out["sent"] == 1 and out["deferred"] == 0
    assert core.state()["questions"][a]["delivery_error"] == "agent pane is gone"


def test_answers_and_mcp_use_the_terminal_id(core):
    a = ask(core, "Q?", "--mode", "poll")["ids"][0]
    core.gui("submit", "--space", "s1", "--answers", json.dumps([{"id": a, "answer": "polled"}]))
    assert core.sends() == []
    assert json.loads(core.cli("answers", "--format", "json").stdout)[0]["answer"] == "polled"

    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "ask_user_async", "arguments": {"questions": [{"question": "Via MCP?"}]}}}]
    p = subprocess.run([sys.executable, BIN, "mcp"], env=core.env("t3"), capture_output=True, text=True,
                       input=json.dumps(msgs[0]) + "\n", timeout=30)
    [qid] = json.loads(json.loads(p.stdout)["result"]["content"][0]["text"])["queued"]
    assert core.state()["questions"][qid]["workspace_id"] == "s2"


def test_install_desktop(core, tmp_path):
    home = tmp_path / "app"
    core.cli("install-desktop", "--app-home", str(home), terminal=None)
    mod = home / "mods" / "herdr-ask"
    assert (mod / "main.js").exists() and (mod / "mod.json").exists()
    argv = json.loads((mod / "cli.json").read_text())["argv"]
    assert argv[1].endswith(os.path.join("bin", "herdr-ask")) and argv[2:] == ["--backend", "core"]
    p = subprocess.run([*argv, "--version"], capture_output=True, text=True)
    assert p.stdout.startswith("herdr-ask ")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="WSL is Linux; fakes it with shell scripts")
def test_install_desktop_from_wsl_targets_the_windows_app(core, tmp_path):
    winhome = tmp_path / "c" / "Users" / "me"
    winhome.mkdir(parents=True)
    fakes = tmp_path / "wslbin"
    fakes.mkdir()
    (fakes / "cmd.exe").write_text("#!/bin/sh\nprintf 'C:\\\\Users\\\\me\\r\\n'\n")
    (fakes / "wslpath").write_text(f"#!/bin/sh\n[ \"$2\" = 'C:\\Users\\me' ] && echo {winhome}\n")
    for f in fakes.iterdir():
        f.chmod(0o755)
    env = dict(WSL_DISTRO_NAME="Ubuntu", HERDR_APP_HOME="", PATH=f"{fakes}{os.pathsep}{os.environ['PATH']}")
    p = core.cli("install-desktop", terminal=None, **env)
    assert "WSL" in p.stdout
    mod = winhome / ".config" / "herdr-app" / "mods" / "herdr-ask"
    assert json.loads((mod / "cli.json").read_text())["argv"][0] == sys.executable


NODE = shutil.which("node")
LOGIC = Path(ROOT, "mods", "herdr-ask", "logic.js")


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_mod_logic_unit_tests():
    p = subprocess.run([NODE, "--test", str(Path(ROOT, "tests", "js", "logic.test.mjs"))],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_mod_answers_are_accepted_by_gui_submit(core):
    """The mod's drafts (defaults, one declined) go through `gui submit` as the mod sends them."""
    ids = ask(core, "x", "--spec", json.dumps({"questions": [
        {"question": "DB?", "options": ["Postgres", "SQLite"], "default": "SQLite"},
        {"question": "Tags?", "options": ["a", "b"], "multi": True, "allow_other": True, "default": ["b", "mine"]},
        {"question": "Name?", "type": "short", "default": "  billing   svc "},
        {"question": "Notes?", "type": "open"},
    ]}))["ids"]
    listing = core.gui("list", "--space", "s1")
    script = (f"import * as L from {json.dumps(LOGIC.as_uri())};\n"
              "const qs = JSON.parse(process.argv[1]).questions;\n"
              "const out = qs.map((q) => { const d = L.initialDraft(q); if (q.type === 'open') d.declined = true;"
              " return L.answerFor(q, d); });\n"
              "console.log(JSON.stringify(out));")
    p = subprocess.run([NODE, "--input-type=module", "-e", script, json.dumps(listing)],
                       capture_output=True, text=True, timeout=60, check=True)
    out = core.gui("submit", "--space", "s1", "--answers", p.stdout)
    assert out["sent"] == 4 and out["remaining"] == 0
    qs = core.state()["questions"]
    assert [qs[i].get("answer") for i in ids] == ["SQLite", ["b", "mine"], "billing svc", None]
    assert qs[ids[3]]["status"] == "dismissed"


def test_install_does_cli_and_desktop(core, tmp_path):
    home, bindir = tmp_path / "app", tmp_path / "bin2"
    p = core.cli("install", "--dir", str(bindir), "--app-home", str(home), terminal=None)
    assert (bindir / ("herdr-ask.cmd" if os.name == "nt" else "herdr-ask")).exists()
    assert (home / "mods" / "herdr-ask" / "cli.json").exists()
    assert "Installed the desktop inbox mod" in p.stdout


def test_pinned_pane_is_not_released_when_empty(core):
    a = ask(core, "Q?")["ids"][0]
    assert core.gui("pin", "--space", "s1") == {"pinned": True}
    core.gui("submit", "--space", "s1", "--answers", json.dumps([{"id": a, "status": "dismissed"}]))
    assert core.gui("release", "--space", "s1") == {"released": False, "pinned": True}
    assert core.gui("pin", "--space", "s1", "--off") == {"pinned": False}
    assert core.gui("release", "--space", "s1")["released"] is True


def test_pane_opened_by_hand_is_adopted_pinned_and_reused(core):
    out = core.gui("adopt", "--space", "s1")
    assert out["adopted"] is True and out["inbox"]["pinned"] is True and out["inbox"]["pane"] is None
    assert core.gui("list", "--space", "s1")["inbox"]["pinned"] is True
    # A question now goes to that pane instead of opening another.
    assert ask(core, "Q?")["inbox"] == "running"
    assert core.calls("herdr-app", "do", "pane.split") == []
    # Adopting again while it is showing changes nothing.
    assert core.gui("adopt", "--space", "s1")["adopted"] is False


def test_open_command_opens_pinned_pane(core):
    p = core.cli("open")
    assert "opened (pinned)" in p.stdout
    assert core.calls("herdr-app", "do", "pane.split")
    rec = core.state()["inboxes"]["s1"]
    assert rec["pinned"] is True and rec["pane"] == "p90"
    assert "running" in core.cli("open").stdout
