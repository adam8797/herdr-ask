"""User settings, read from config.toml in the plugin's config directory.

    herdr plugin config-dir herdr-ask   # prints the directory
"""
from __future__ import annotations

import os

DEFAULTS = {
    # Where the inbox opens: split | tab | overlay | zoomed | popup.
    # (A popup grabs all keyboard input, so it is not the default.)
    "placement": "split",
    # For splits: which side of the asking agent's pane.
    "direction": "right",
    # Optional size for popups, e.g. "60%" or 20 (cells).
    "width": None,
    "height": None,
    # Move keyboard focus to the inbox when it opens.
    "focus": False,
    # Show a Herdr notification when an agent asks something.
    "notify": True,
    # Seconds the "sent" message stays up before the pane closes.
    "close_delay": 1.2,
    # Longest message typed into an agent; longer answers are truncated
    # and the agent is told how to read the full text.
    "max_delivery_chars": 2000,
}

_VALID = {
    "placement": {"split", "tab", "overlay", "zoomed", "popup"},
    "direction": {"right", "down"},
}


def load(config_dir: str | None = None) -> dict:
    cfg = dict(DEFAULTS)
    path = os.environ.get("HERDR_ASK_CONFIG")
    if not path:
        if config_dir is None:
            from .herdr import config_dir as find_dir
            config_dir = find_dir()
        if config_dir:
            path = os.path.join(config_dir, "config.toml")
        if not path or not os.path.exists(path):
            # Desktop app, or no herdr on PATH: the XDG config folder.
            xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
            path = os.path.join(xdg, "herdr-ask", "config.toml")
    if not path or not os.path.exists(path):
        return cfg
    try:
        import tomllib
    except ImportError:  # Python < 3.11: settings are optional
        return cfg
    try:
        with open(path, "rb") as f:
            user = tomllib.load(f)
    except (OSError, ValueError):
        return cfg
    for key, value in user.items():
        if key not in DEFAULTS:
            continue
        if key in _VALID and value not in _VALID[key]:
            continue
        cfg[key] = value
    return cfg
