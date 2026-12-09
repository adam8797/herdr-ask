"""Drive the real curses inbox in a pseudo-terminal."""
import os
import select
import subprocess
import sys
import time

import pytest

pty = pytest.importorskip("pty", reason="no pseudo-terminals (Windows)")
termios = pytest.importorskip("termios", reason="no pseudo-terminals (Windows)")

from conftest import BIN  # noqa: E402

from herdr_ask import agent_api  # noqa: E402
from herdr_ask.config import DEFAULTS  # noqa: E402


def spawn_inbox(world, **extra):
    master, slave = pty.openpty()
    import fcntl, struct, termios
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 100, 0, 0))
    env = world.env("w1:p9", HERDR_ASK_WORKSPACE="w1", HERDR_PLUGIN_ID="herdr-ask", TERM="xterm-256color",
                    HERDR_ASK_CONFIG=os.devnull, **extra)
    proc = subprocess.Popen([sys.executable, BIN, "inbox"], stdin=slave, stdout=slave, stderr=slave,
                            env=env, close_fds=True, start_new_session=True)
    os.close(slave)
    return proc, master


def read_until(master, needle: bytes, timeout=5.0) -> bytes:
    buf = b""
    end = time.time() + timeout
    while time.time() < end:
        r, _, _ = select.select([master], [], [], 0.1)
        if r:
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            buf += chunk
            if needle in buf:
                return buf
    raise AssertionError(f"did not see {needle!r}; got {buf[-500:]!r}")


def drain(master, seconds: float, proc=None) -> bytes:
    """Read the screen for a while, like a terminal would. macOS ptys buffer
    little, so an unread pty blocks the inbox mid-redraw. Stops early if proc exits."""
    buf = b""
    end = time.time() + seconds
    while time.time() < end and not (proc and proc.poll() is not None):
        r, _, _ = select.select([master], [], [], 0.05)
        if r:
            try:
                buf += os.read(master, 65536)
            except OSError:
                break
    return buf


def wait_exit(proc, master, timeout=10):
    drain(master, timeout, proc)
    return proc.wait(timeout=1)


def send(master, *chunks):
    for c in chunks:
        os.write(master, c.encode() if isinstance(c, str) else c)
        drain(master, 0.15)


def test_answer_several_in_one_submit_then_pane_closes(world, store):
    ids = agent_api.ask(store, "w1:p1", {"questions": [
        {"question": "Which database?", "options": ["Postgres", "SQLite"], "default": "SQLite"},
        {"question": "Service name?"},
        {"question": "Anything else?", "type": "open"},
    ]}, cfg=DEFAULTS, open_inbox=False)["ids"]
    [other] = agent_api.ask(store, "w1:p2", {"question": "Run migrations?", "options": ["yes", "no"]},
                            cfg=DEFAULTS, open_inbox=False)["ids"]

    proc, master = spawn_inbox(world)
    try:
        read_until(master, b"Which database?")
        # Q1 keeps its default. Q2: type a name. Q3: two lines. Q4 (other agent): pick "no".
        send(master, "\t", "billing", "\t", "line one", "\r", "line two", "\t", "2")
        drain(master, 0.5)
        send(master, "\x13")  # Ctrl-S
        wait_exit(proc, master)
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)

    st = store.read()
    got = {i: (st["questions"][i]["status"], st["questions"][i]["answer"]) for i in ids + [other]}
    assert got == {
        ids[0]: ("answered", "SQLite"),
        ids[1]: ("answered", "billing"),
        ids[2]: ("answered", "line one\nline two"),
        other: ("answered", "no"),
    }
    # The idle agent got one message with its three answers; the working one waits.
    [msg] = world.prompts("w1:p1")
    assert '"SQLite"' in msg and '"billing"' in msg and '"line one\\nline two"' in msg
    assert world.prompts("w1:p2") == []
    # No questions left: the inbox unregistered and closed its own pane.
    assert st["inboxes"] == {}
    assert ["plugin", "pane", "close", "w1:p9"] in world.calls("plugin", "pane", "close")


def test_inbox_stays_while_questions_remain_and_picks_up_new_ones(world, store):
    [a] = agent_api.ask(store, "w1:p1", {"question": "First?"}, cfg=DEFAULTS, open_inbox=False)["ids"]
    proc, master = spawn_inbox(world)
    try:
        read_until(master, b"First?")
        assert store.read()["inboxes"]["w1"]["pid"] == proc.pid
        # A new question shows up live; the open inbox is reused.
        res = agent_api.ask(store, "w1:p1", {"question": "Second?"}, cfg=DEFAULTS)
        assert res["inbox"] == "running"
        read_until(master, b"Second?")
        send(master, "ok")
        os.write(master, b"\x13")  # Ctrl-S, then read the confirmation ourselves
        read_until(master, b"1 answer to 1 agent")
        drain(master, 1.5)
        assert proc.poll() is None  # "Second?" is still open
        send(master, "\x11")  # Ctrl-Q hides the inbox; the question stays open
        wait_exit(proc, master)
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)
    st = store.read()
    assert st["questions"][a]["status"] == "answered"
    assert [q["status"] for q in st["questions"].values() if q["id"] != a] == ["pending"]
    assert st["inboxes"] == {}
    # The next question reopens it.
    assert agent_api.ask(store, "w1:p1", {"question": "Third?"}, cfg=DEFAULTS)["inbox"] == "opened"


def test_second_inbox_for_same_workspace_exits(world, store):
    agent_api.ask(store, "w1:p1", {"question": "Q?"}, cfg=DEFAULTS, open_inbox=False)
    p1, m1 = spawn_inbox(world)
    try:
        read_until(m1, b"Q?")
        p2, m2 = spawn_inbox(world)
        assert p2.wait(timeout=10) == 0
        os.close(m2)
        assert p1.poll() is None
    finally:
        p1.kill()
        os.close(m1)
