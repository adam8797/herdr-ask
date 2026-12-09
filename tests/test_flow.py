import json
import os
import subprocess
import sys
import threading
import time

import pytest

from conftest import BIN

from herdr_ask import agent_api, deliver, hooks
from herdr_ask.config import DEFAULTS


def answer(store, qid, value, status="answered"):
    with store.transaction() as st:
        st["questions"][qid].update(status=status, answer=value, answered_at=time.time())


def test_ask_returns_immediately_and_opens_inbox_once(world, store):
    p = world.cli("ask", "Which DB?", "-o", "Postgres", "-o", "SQLite", "-d", "Postgres", "--format", "json")
    res = json.loads(p.stdout)
    assert res["inbox"] == "opened" and len(res["ids"]) == 1
    q = store.read()["questions"][res["ids"][0]]
    assert q["type"] == "choice" and q["default"] == "Postgres"
    assert q["agent"] == "claude" and q["workspace_id"] == "w1" and q["mode"] == "notify"

    opens = world.calls("plugin", "pane", "open")
    assert len(opens) == 1
    args = opens[0]
    for flag, val in [("--plugin", "herdr-ask"), ("--entrypoint", "inbox"), ("--placement", "split"),
                      ("--workspace", "w1"), ("--target-pane", "w1:p1"), ("--direction", "right")]:
        assert args[args.index(flag) + 1] == val
    assert "--no-focus" in args
    assert world.calls("notification", "show")

    # A second agent asking while the inbox is (being) opened doesn't open another.
    p = world.cli("ask", "Name?", pane="w1:p2")
    assert "Queued 1 question" in p.stdout and "[herdr-ask]" in p.stdout
    assert len(world.calls("plugin", "pane", "open")) == 1


@pytest.mark.skipif(sys.version_info < (3, 11), reason="config.toml needs tomllib (3.11+)")
def test_config_file_changes_placement(world, store):
    with open(os.path.join(world.world["config_dir"], "config.toml"), "w") as f:
        f.write('placement = "popup"\nwidth = "70%"\nfocus = true\nnotify = false\n')
    world.cli("ask", "Name?")
    args = world.calls("plugin", "pane", "open")[0]
    assert args[args.index("--placement") + 1] == "popup"
    assert args[args.index("--width") + 1] == "70%"
    assert "--focus" in args and "--target-pane" not in args
    assert not world.calls("notification", "show")


def test_spec_with_several_questions(world, store):
    spec = {"questions": [
        {"question": "Which DB?", "header": "DB", "options": [{"label": "Postgres", "description": "relational"}, "SQLite"]},
        {"question": "Anything else?", "type": "open"},
    ]}
    p = world.cli("ask", "--spec", "-", "--format", "json", input=json.dumps(spec))
    ids = json.loads(p.stdout)["ids"]
    assert len(ids) == 2
    bad = world.cli("ask", "--spec", '{"question": "x", "options": ["a"]}', check=False)
    assert bad.returncode == 2 and "at least 2 options" in bad.stderr


def test_ask_outside_herdr_fails_cleanly(world):
    p = world.cli("ask", "Hi?", pane=None, check=False)
    assert p.returncode == 2 and "HERDR_PANE_ID" in p.stderr


def test_answers_delivered_to_idle_agent_once(world, store):
    ids = agent_api.ask(store, "w1:p1", {"questions": ["A?", "B?"]}, cfg=DEFAULTS)["ids"]
    answer(store, ids[0], "yes")
    answer(store, ids[1], None, status="dismissed")
    assert deliver.flush(store, "w1:p1", DEFAULTS) == "delivered 2"
    [msg] = world.prompts("w1:p1")
    assert f'{ids[0]} (A?): "yes"' in msg and "declined" in msg
    # Nothing is typed twice, and the agent sees nothing new via the CLI.
    assert deliver.flush(store, "w1:p1", DEFAULTS) == "nothing to deliver"
    assert agent_api.collect(store, "w1:p1") == []


def test_busy_agent_gets_answers_when_idle(world, store):
    [qid] = agent_api.ask(store, "w1:p2", {"question": "Q?"}, cfg=DEFAULTS)["ids"]
    answer(store, qid, "later")
    assert deliver.flush(store, "w1:p2", DEFAULTS).startswith("deferred")
    assert world.prompts() == []
    # Herdr reports the agent going idle; the event hook delivers.
    event = {"type": "pane.agent_status_changed", "data": {"pane_id": "w1:p2", "agent_status": "idle"}}
    world.cli("hook", pane=None, HERDR_PLUGIN_EVENT="pane.agent_status_changed",
              HERDR_PLUGIN_EVENT_JSON=json.dumps(event), HERDR_PLUGIN_ID="herdr-ask")
    assert len(world.prompts("w1:p2")) == 1
    # A later status change doesn't repeat it.
    world.cli("hook", pane=None, HERDR_PLUGIN_EVENT="pane.agent_status_changed",
              HERDR_PLUGIN_EVENT_JSON=json.dumps(event))
    assert len(world.prompts("w1:p2")) == 1


def test_blocked_agent_is_not_typed_into(world, store):
    [qid] = agent_api.ask(store, "w1:p1", {"question": "Q?"}, cfg=DEFAULTS)["ids"]
    answer(store, qid, "x")
    world.set_status("w1:p1", "blocked")
    assert deliver.flush(store, "w1:p1", DEFAULTS) == "deferred (agent is blocked)"
    assert hooks.on_status_changed(store, {"pane_id": "w1:p1", "agent_status": "blocked"}) == "agent is blocked"


def test_plain_shell_falls_back_to_pane_run(world, store):
    world.world["no_agent"] = ["w1:p1"]
    world.save()
    [qid] = agent_api.ask(store, "w1:p1", {"question": "Q?"}, cfg=DEFAULTS)["ids"]
    answer(store, qid, "x")
    assert deliver.flush(store, "w1:p1", DEFAULTS) == "delivered 1"
    assert world.calls("pane", "run")


def test_poll_mode_is_never_typed_in(world, store):
    p = world.cli("ask", "Q?", "--mode", "poll", "--format", "json")
    [qid] = json.loads(p.stdout)["ids"]
    answer(store, qid, "polled")
    assert deliver.flush(store, "w1:p1", DEFAULTS) == "nothing to deliver"
    p = world.cli("answers", "--format", "json")
    assert json.loads(p.stdout) == [{"id": qid, "question": "Q?", "status": "answered", "answer": "polled"}]
    assert "No new answers" in world.cli("answers").stdout


def test_wait_blocks_until_answered(world, store):
    [qid] = agent_api.ask(store, "w1:p1", {"question": "Q?"}, mode="wait", cfg=DEFAULTS)["ids"]
    threading.Timer(0.4, answer, (store, qid, "done")).start()
    out = agent_api.wait(store, "w1:p1", [qid], timeout=5, poll=0.05)
    assert out == {"answers": [{"id": qid, "question": "Q?", "status": "answered", "answer": "done"}], "pending": []}
    assert world.prompts() == []  # the waiting caller got it, so nothing is typed in


def test_wait_timeout_falls_back_to_notify(world, store):
    p = world.cli("ask", "Q?", "--wait", "--timeout", "0.3")
    assert "Timed out" in p.stdout
    [q] = store.read()["questions"].values()
    assert q["status"] == "pending" and q["mode"] == "notify"


def test_cancel_and_list(world, store):
    ids = agent_api.ask(store, "w1:p1", {"questions": ["A?", "B?"]}, cfg=DEFAULTS)["ids"]
    assert len(agent_api.status(store, "w1:p1")) == 2
    assert world.cli("cancel", ids[0]).stdout.startswith("Withdrew 1")
    assert [r["id"] for r in agent_api.status(store, "w1:p1")] == [ids[1]]
    # Another pane can't cancel these.
    assert agent_api.cancel(store, "w1:p2") == []


def test_closed_pane_drops_its_questions(world, store):
    [qid] = agent_api.ask(store, "w1:p2", {"question": "Q?"}, cfg=DEFAULTS)["ids"]
    event = {"data": {"pane_id": "w1:p2"}}
    world.cli("hook", pane=None, HERDR_PLUGIN_EVENT="pane.closed", HERDR_PLUGIN_EVENT_JSON=json.dumps(event))
    q = store.read()["questions"][qid]
    assert q["status"] == "cancelled"


def test_startup_prunes_and_reopens(world, store):
    a = agent_api.ask(store, "w1:p1", {"question": "Keep?"}, cfg=DEFAULTS)["ids"][0]
    b = agent_api.ask(store, "w1:p2", {"question": "Gone?"}, cfg=DEFAULTS)["ids"][0]
    del world.world["panes"]["w1:p2"]
    world.save()
    with store.transaction() as st:
        st["inboxes"] = {}  # the old inbox died with the server
    before = len(world.calls("plugin", "pane", "open"))
    world.cli("hook", pane=None, HERDR_PLUGIN_EVENT="startup")
    st = store.read()
    assert st["questions"][a]["status"] == "pending"
    assert st["questions"][b]["status"] == "cancelled"
    assert len(world.calls("plugin", "pane", "open")) == before + 1


def test_open_failure_is_reported_and_retried(world, store):
    world.world["fail_open"] = True
    world.save()
    p = world.cli("ask", "Q?")
    assert "could not open the inbox pane" in p.stdout
    world.world["fail_open"] = False
    world.save()
    assert world.cli("ask", "Again?", "--format", "json").stdout.count('"opened"') == 1


def test_install_cli_shim_follows_plugin_root(world, tmp_path):
    bindir = tmp_path / "bin"
    world.cli("install-cli", "--dir", str(bindir), pane=None,
              HERDR_PLUGIN_ID="herdr-ask", HERDR_PLUGIN_ROOT=os.path.dirname(os.path.dirname(BIN)))
    shim = bindir / ("herdr-ask.cmd" if os.name == "nt" else "herdr-ask")
    p = subprocess.run([str(shim), "--version"], env=world.env(), capture_output=True, text=True)
    assert p.stdout.strip().startswith("herdr-ask ")


def test_install_cli_windows_shim(world, tmp_path):
    bindir = tmp_path / "bin"
    world.cli("install-cli", "--windows", "--dir", str(bindir), pane=None)
    text = (bindir / "herdr-ask.cmd").read_bytes().decode()
    assert text.startswith("@echo off\r\n") and "\n" not in text.replace("\r\n", "")
    assert f'"{sys.executable}" "%HERDR_ASK_ROOT%\\bin\\herdr-ask" %*' in text
    assert os.path.join(world.env()["HERDR_ASK_HOME"], "plugin-root") in text


def test_mcp_server(world, store):
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ask_user_async", "arguments": {
            "questions": [{"question": "Pick", "options": [{"label": "a"}, {"label": "b"}], "multi_select": True, "default": ["a"]}]}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ask_user_async", "arguments": {
            "questions": [{"question": "Pick", "options": ["only"]}]}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_answers", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 6, "method": "bogus"},
    ]
    p = subprocess.run([sys.executable, BIN, "mcp"], env=world.env(), capture_output=True, text=True,
                       input="\n".join(json.dumps(m) for m in msgs) + "\n", timeout=30)
    out = {r["id"]: r for r in map(json.loads, p.stdout.splitlines())}
    assert set(out) == {1, 2, 3, 4, 5, 6}
    assert out[1]["result"]["serverInfo"]["name"] == "herdr-ask"
    assert [t["name"] for t in out[2]["result"]["tools"]] == ["ask_user_async", "get_answers", "list_questions", "cancel_questions"]
    queued = json.loads(out[3]["result"]["content"][0]["text"])["queued"]
    q = store.read()["questions"][queued[0]]
    assert q["multi"] is True and q["default"] == ["a"]
    assert out[4]["result"]["isError"] and "at least 2" in out[4]["result"]["content"][0]["text"]
    assert json.loads(out[5]["result"]["content"][0]["text"]) == {"answers": [], "still_open": queued}
    assert out[6]["error"]["code"] == -32601
