import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FAKE = os.path.join(ROOT, "tests", "fake_herdr.py")
BIN = os.path.join(ROOT, "bin", "herdr-ask")


class World:
    def __init__(self, tmp_path):
        self.dir = tmp_path
        self.state_path = tmp_path / "world.json"
        self.log_path = tmp_path / "herdr.log"
        self.log_path.write_text("")
        self.world = {
            "panes": {
                "w1:p1": {"workspace_id": "w1", "agent_status": "idle", "name": "claude"},
                "w1:p2": {"workspace_id": "w1", "agent_status": "working", "name": "codex"},
            },
            "config_dir": str(tmp_path / "config"),
        }
        os.makedirs(self.world["config_dir"], exist_ok=True)
        self.save()

    def save(self):
        self.state_path.write_text(json.dumps(self.world))

    def set_status(self, pane, status):
        self.world["panes"][pane]["agent_status"] = status
        self.save()

    def calls(self, *prefix):
        out = [json.loads(l) for l in self.log_path.read_text().splitlines() if l.strip()]
        return [c for c in out if c[: len(prefix)] == list(prefix)]

    def prompts(self, pane=None):
        return [c[3] for c in self.calls("agent", "prompt") if pane is None or c[2] == pane]

    def env(self, pane="w1:p1", **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR", "HC_"))}
        env.update({
            "HERDR_ASK_HERDR_BIN": FAKE,
            "HERDR_ASK_HOME": str(self.dir / "state"),
            "HERDR_SOCKET_PATH": str(self.dir / "herdr.sock"),
            "FAKE_HERDR_STATE": str(self.state_path),
            "FAKE_HERDR_LOG": str(self.log_path),
        })
        if pane:
            env.update({"HERDR_PANE_ID": pane, "HERDR_WORKSPACE_ID": pane.split(":")[0], "HERDR_ENV": "1"})
        env.update(extra)
        return env

    def cli(self, *args, pane="w1:p1", input=None, check=True, **extra):
        p = subprocess.run([sys.executable, BIN, *args], env=self.env(pane, **extra),
                           capture_output=True, text=True, input=input, timeout=30)
        if check and p.returncode != 0:
            raise AssertionError(f"herdr-ask {args} failed ({p.returncode}): {p.stderr}")
        return p


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    for k in list(os.environ):
        if k.startswith("HERDR"):
            monkeypatch.delenv(k)
    for k, v in w.env().items():
        monkeypatch.setenv(k, v)
    os.chmod(FAKE, 0o755)
    return w


@pytest.fixture
def store(world):
    from herdr_ask.store import Store
    return Store()
