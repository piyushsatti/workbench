"""Machine-specific settings for pi-ops, kept out of the code.

Read from ``$PI_OPS_CONFIG`` or ``~/.config/pi-ops/config.json``; every key is optional. State (logs, the chat
snapshot, queued record lines, copies of closed helpers' notes) goes under ``state_dir``,
``~/.local/state/pi-ops`` by default. ``config.example.json`` beside this package shows every key.
"""

import json
import os
import socket

DEFAULTS = {
    "workdir": "~",                 # folder new helper chats start in, and resumed chats' default folder
    "status_dir": "{workdir}/sessions",  # where each work's <work>-status.md lives
    "host": "",                     # the host part of chat titles (host:work); default: this machine's short name
    "protected": [],                # blocks pi-ops never sends to, exits, restarts, compacts or renames
    "pane_check": "~/.local/bin/rex-pane-check",  # a pane guard for sends, used when the file exists; "" turns it off
    "speaker": "",                  # first sentence of every message pi-ops writes to a chat, e.g. "This is the lead."
    "state_dir": "~/.local/state/pi-ops",
    "commands": {                   # program run for each harness; a name on PATH or a path
        "claude": "claude",
        "grok": "grok",
        "agy": "agy",
    },
    "record_file": "",              # where broadcast and helper record lines go; default: <state_dir>/pending-records.jsonl
    "resume": {
        "base_flags": [],           # flags every resumed chat gets, e.g. ["--permission-mode", "auto"]
        "first": [],                # titles resumed first, in this order
        "layout": {},               # title -> [Rex session label, window label]; default: the title's work part for both
        "before": [],               # commands (argv lists) run once before resuming, e.g. a database container
    },
    "quotes": {
        "checker": "",              # path of a quote checker script with a main() (see quotes.py)
        "graph": "",
        "inventory": "",
        "remap_from": "",           # transcript folder prefix written on another machine, mapped to this one by session id
        "projects": "~/.claude/projects",
    },
}


def _expand(value):
    return os.path.expanduser(value) if isinstance(value, str) else value


def load(path=None, environ=None):
    """Return the settings: defaults, overlaid by the config file, with ``~`` and ``{workdir}`` expanded.

    ``PI_OPS_PROTECTED`` (comma-separated blocks) adds to ``protected``.
    """
    environ = os.environ if environ is None else environ
    path = path or environ.get("PI_OPS_CONFIG") or os.path.expanduser("~/.config/pi-ops/config.json")
    loaded = {}
    if os.path.isfile(path):
        with open(path, encoding="utf8") as handle:
            loaded = json.load(handle)
    cfg = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for key, value in loaded.items():
        if isinstance(cfg.get(key), dict) and isinstance(value, dict):
            cfg[key].update(value)
        else:
            cfg[key] = value
    for key in ("workdir", "pane_check", "state_dir", "record_file"):
        cfg[key] = _expand(cfg[key])
    cfg["status_dir"] = _expand(cfg["status_dir"].replace("{workdir}", cfg["workdir"]))
    cfg["quotes"] = {k: _expand(v) for k, v in cfg["quotes"].items()}
    cfg["commands"] = {k: _expand(v) for k, v in cfg["commands"].items()}
    cfg["host"] = cfg["host"] or socket.gethostname().split(".")[0]
    cfg["protected"] = set(cfg["protected"]) | set(filter(None, environ.get("PI_OPS_PROTECTED", "").split(",")))
    cfg["record_file"] = cfg["record_file"] or os.path.join(cfg["state_dir"], "pending-records.jsonl")
    return cfg


def say(cfg, text):
    """Prefix ``text`` with the configured speaker sentence, if any."""
    return f"{cfg['speaker']} {text}" if cfg.get("speaker") else text
