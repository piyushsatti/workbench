"""snapshot: record which chats are running, so `pi-ops resume` can bring them back after a boot.

Run by the pi-ops-snapshot timer every 2 minutes. Writes <state_dir>/chats.json: a list of
{session, title, cwd, flags, harness, env}. Claude Code chats are found from ~/.claude/sessions;
grok and agy chats from the processes running on a terminal (see harness.py for how each one's
session id is found). ``env`` keeps WORKDB_WORK. Never writes an empty list: a shutdown in
progress would otherwise wipe it.
"""

import glob
import json
import os

from . import harness

# Flags that take a value and are kept for the resume (the title and Remote Control are handled apart).
VALUED = {"--model", "--effort", "--advisor", "--permission-mode", "-n", "--name", "--remote-control"}


def parse(argv, session):
    """Return the snapshot entry for one claude command line, or None when it is not an interactive claude.

    ``--remote-control`` keeps its place as ``@TITLE@``, filled with the title at resume time.
    """
    if not argv or os.path.basename(argv[0]) != "claude":
        return None
    flags, title, i = [], None, 1
    while i < len(argv):
        a = argv[i]
        if a in VALUED and i + 1 < len(argv):
            if a in ("-n", "--name"):
                title = argv[i + 1]
            elif a == "--remote-control":
                flags += [a, "@TITLE@"]
            else:
                flags += [a, argv[i + 1]]
            i += 2
        elif a in ("--resume", "-r"):
            i += 2
        else:
            i += 1
    return {"session": session, "title": title or session[:8], "flags": flags}


def running(sessions_dir="~/.claude/sessions", proc="/proc"):
    """Return the snapshot entries of the interactive claude chats running now, sorted by title."""
    chats = []
    for path in glob.glob(os.path.join(os.path.expanduser(sessions_dir), "*.json")):
        try:
            with open(path, encoding="utf8") as handle:
                info = json.load(handle)
            with open(f"{proc}/{info['pid']}/cmdline", "rb") as handle:
                argv = [a.decode() for a in handle.read().split(b"\0") if a]
            cwd = os.readlink(f"{proc}/{info['pid']}/cwd")
        except (OSError, ValueError, KeyError):
            continue
        if info.get("kind") != "interactive":
            continue
        entry = parse(argv, info["sessionId"])
        if entry:
            entry["cwd"] = cwd
            entry["harness"] = "claude"
            env = harness.environ_of(info["pid"]) if proc == "/proc" else {}
            if env:
                entry["env"] = env
            chats.append(entry)
    return sorted(chats + running_others(proc), key=lambda c: c["title"])


def on_terminal(pid, proc="/proc"):
    """True when a process's standard input is a terminal (a chat, not a background run)."""
    try:
        return os.readlink(f"{proc}/{pid}/fd/0").startswith("/dev/pts/")
    except OSError:
        return False


def running_others(proc="/proc", host=None):
    """Return the snapshot entries of the interactive grok and agy chats running now.

    Neither CLI takes a title: the title is <host>:<WORKDB_WORK> when the chat has
    one, else <harness>:<first 8 characters of its session id>.
    """
    import socket
    host = host or socket.gethostname().split(".")[0]
    chats = []
    for pid in filter(str.isdigit, os.listdir(proc)):
        try:
            with open(f"{proc}/{pid}/cmdline", "rb") as handle:
                argv = [a.decode() for a in handle.read().split(b"\0") if a]
            exe = os.readlink(f"{proc}/{pid}/exe") if os.path.exists(f"{proc}/{pid}/exe") else ""
        except OSError:
            continue
        h = harness.of_argv(argv, exe)
        if not h or h.name == "claude" or not h.interactive(argv) or not on_terminal(pid, proc):
            continue
        session = h.session_id(int(pid), argv, proc)
        if not session:
            continue
        try:
            cwd = os.readlink(f"{proc}/{pid}/cwd")
        except OSError:
            continue
        env = harness.environ_of(pid) if proc == "/proc" else {}
        work = env.get("WORKDB_WORK")
        entry = {"session": session, "title": f"{host}:{work}" if work else f"{h.name}:{session[:8]}",
                 "flags": h.strip(argv), "cwd": cwd, "harness": h.name}
        if env:
            entry["env"] = env
        chats.append(entry)
    return chats


def write(chats, out):
    """Write the snapshot atomically; return False (and write nothing) when the list is empty."""
    if not chats:
        return False
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf8") as handle:
        json.dump(chats, handle, indent=1)
    os.replace(tmp, out)
    return True
