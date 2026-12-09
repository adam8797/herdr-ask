"""Thin wrapper around the `herdr` CLI.

The documented JSON shapes are incomplete, so responses are searched for
keys (`find_key`) rather than read at fixed paths.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field

from . import PLUGIN_ID, compat


def herdr_bin() -> str:
    return (
        os.environ.get("HERDR_BIN_PATH")
        or os.environ.get("HERDR_ASK_HERDR_BIN")
        or shutil.which("herdr")
        or "herdr"
    )


@dataclass
class Result:
    ok: bool
    code: int
    data: object = None
    stdout: str = ""
    stderr: str = ""
    error: dict = field(default_factory=dict)

    @property
    def error_code(self) -> str:
        if not self.error:
            return ""
        # herdr says "code", herdr-core says "kind".
        return str(self.error.get("code") or self.error.get("kind") or "")

    @property
    def message(self) -> str:
        if self.error.get("message"):
            return str(self.error["message"])
        return (self.stderr or self.stdout).strip()[:300]


def _parse(text: str):
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Some tools print a JSON error after other lines.
        last = text.splitlines()[-1].strip()
        if last.startswith("{"):
            try:
                return json.loads(last)
            except json.JSONDecodeError:
                return None
        return None


def call(argv: list[str], timeout: float = 15, name: str | None = None) -> Result:
    """Run a CLI that prints JSON; errors may be {"error": {...}} or {"error": "text"}."""
    name = name or os.path.basename(argv[0])
    try:
        argv = compat.command(argv[0]) + list(argv[1:])
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return Result(False, 127, error={"code": "not_installed", "message": f"{name} is not on PATH"})
    except subprocess.TimeoutExpired:
        return Result(False, 124, error={"code": "timeout", "message": f"{name} {' '.join(argv[1:3])} timed out"})
    data = _parse(p.stdout)
    err = _parse(p.stderr)
    error = {}
    for blob in (err, data):
        if isinstance(blob, dict) and blob.get("error"):
            e = blob["error"]
            error = e if isinstance(e, dict) else {"code": "failed", "message": str(e)}
            break
    ok = p.returncode == 0 and not error
    if not ok and not error:
        error = {"code": "failed", "message": (p.stderr or p.stdout).strip()[:300]}
    return Result(ok, p.returncode, data, p.stdout, p.stderr, error)


def run(*args: str, timeout: float = 15) -> Result:
    r = call([herdr_bin(), *args], timeout=timeout, name="herdr")
    if r.code == 127:
        r.error = {"code": "herdr_not_found", "message": "herdr is not on PATH"}
    return r


def find_key(obj, key, default=None):
    """Depth-first search for the first value stored under `key`."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            found = find_key(v, key, None)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_key(v, key, None)
            if found is not None:
                return found
    return default


def is_not_found(r: Result) -> bool:
    if r.ok:
        return False
    text = f"{r.error_code} {r.message}".lower()
    return ("not_found" in text or "not found" in text or "no such" in text or "unknown pane" in text
            or "no terminal" in text or "was removed" in text)


# --- queries ----------------------------------------------------------------

def pane_get(pane_id: str) -> Result:
    return run("pane", "get", pane_id)


def pane_state(pane_id: str) -> tuple[bool, str | None]:
    """(exists, agent_status). Status is None when Herdr reports none.

    If Herdr can't be reached at all we assume the pane exists, so a
    transient error never throws questions away.
    """
    r = pane_get(pane_id)
    if r.ok:
        return True, find_key(r.data, "agent_status")
    if is_not_found(r):
        return False, None
    return True, None


def agent_label(pane_id: str) -> str:
    """Best-effort human name for the agent in a pane (falls back to the id)."""
    r = run("agent", "get", pane_id, timeout=5)
    if r.ok:
        for key in ("name", "agent_name", "label", "agent_kind", "kind", "agent"):
            v = find_key(r.data, key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return pane_id


def workspace_of(pane_id: str) -> str | None:
    env = os.environ.get("HERDR_WORKSPACE_ID")
    if env and os.environ.get("HERDR_PANE_ID") == pane_id:
        return env
    r = pane_get(pane_id)
    if r.ok:
        ws = find_key(r.data, "workspace_id")
        if isinstance(ws, str):
            return ws
    # Pane ids look like "w1:p3".
    if ":" in pane_id:
        return pane_id.split(":", 1)[0]
    return env


def config_dir() -> str | None:
    env = os.environ.get("HERDR_PLUGIN_CONFIG_DIR")
    if env and os.environ.get("HERDR_PLUGIN_ID") == PLUGIN_ID:
        return env
    r = run("plugin", "config-dir", PLUGIN_ID, timeout=5)
    if not r.ok:
        return None
    if isinstance(r.data, (dict, list)):
        for key in ("config_dir", "path", "dir"):
            v = find_key(r.data, key)
            if isinstance(v, str):
                return v
        return None
    if isinstance(r.data, str):
        return r.data
    out = r.stdout.strip()
    return out or None


# --- actions ----------------------------------------------------------------

def agent_prompt(pane_id: str, text: str) -> Result:
    """Type `text` into the agent and submit it (Herdr sends the Enter)."""
    return run("agent", "prompt", pane_id, text, timeout=20)


def pane_run(pane_id: str, text: str) -> Result:
    """Fallback for panes Herdr doesn't recognize as agents: text + Enter."""
    return run("pane", "run", pane_id, text, timeout=20)


def open_inbox(workspace_id: str, target_pane: str | None, cfg: dict) -> Result:
    args = [
        "plugin", "pane", "open",
        "--plugin", PLUGIN_ID,
        "--entrypoint", "inbox",
        "--placement", cfg["placement"],
        "--workspace", workspace_id,
        "--env", f"HERDR_ASK_WORKSPACE={workspace_id}",
        "--focus" if cfg["focus"] else "--no-focus",
    ]
    if target_pane and cfg["placement"] == "split":
        args += ["--target-pane", target_pane, "--direction", cfg["direction"]]
    for dim in ("width", "height"):
        if cfg.get(dim):
            args += [f"--{dim}", str(cfg[dim])]
    return run(*args)


def close_plugin_pane(pane_id: str) -> Result:
    return run("plugin", "pane", "close", pane_id, timeout=5)


def notify(title: str, body: str, sound: str = "request") -> Result:
    return run("notification", "show", title[:80], "--body", body[:240], "--sound", sound, timeout=5)
